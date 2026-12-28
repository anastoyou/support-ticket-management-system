"""
Restart the app service and the database service on the machine Django runs on.

The restart itself is done by scripts/restart_services.bat, started detached:
the app service is the process serving this request, so the script must not be
its child or it would be killed when the service stops. Each restart writes its
own log file; the script's last line ("RESULT: SUCCESS" / "RESULT: FAILED")
tells the status endpoint how it ended.

Service names come from the environment so the same code works on any machine:
    SERVER_RESTART_APP_SERVICE   default "mtracker"
    SERVER_RESTART_DB_SERVICE    default "postgresql-x64-18"
    SERVER_RESTART_PG_ISREADY    default PostgreSQL 18's pg_isready.exe
"""
import json
import logging
import os
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

TARGETS = ("server", "db", "all")

SCRIPT_PATH = Path(__file__).resolve().parent / "scripts" / "restart_services.bat"
LOG_DIR = Path(settings.LOGS_DIR) / "server_restart"
STATE_FILE = LOG_DIR / "last_restart.json"
KEEP_LOGS = 30
# A restart with no RESULT line after this long is treated as abandoned.
STALE_AFTER = timedelta(minutes=10)

# Windows process creation flags
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
CREATE_NO_WINDOW = 0x08000000


class RestartError(Exception):
    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def service_names():
    return {
        "server": os.getenv("SERVER_RESTART_APP_SERVICE", "mtracker").strip(),
        "db": os.getenv("SERVER_RESTART_DB_SERVICE", "postgresql-x64-18").strip(),
    }


def _pg_isready_path():
    return os.getenv(
        "SERVER_RESTART_PG_ISREADY",
        r"C:\Program Files\PostgreSQL\18\bin\pg_isready.exe",
    ).strip()


def is_supported():
    return os.name == "nt"


def get_service_state(name):
    """RUNNING, STOPPED, START_PENDING, ... MISSING if not installed, UNKNOWN on error."""
    if not name or not is_supported():
        return "MISSING"
    try:
        result = subprocess.run(
            ["sc", "query", name],
            capture_output=True, text=True, timeout=15,
            encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("sc query %s failed: %s", name, exc)
        return "UNKNOWN"
    for line in result.stdout.splitlines():
        if line.strip().upper().startswith("STATE"):
            parts = line.split()
            # "STATE : 4  RUNNING"
            return parts[3].upper() if len(parts) >= 4 else "UNKNOWN"
    return "MISSING"


def _read_state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _read_log(path, max_lines=200):
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return lines[-max_lines:]


def last_restart():
    """The most recent restart and how it ended, or None."""
    state = _read_state()
    if not state:
        return None
    lines = _read_log(state.get("log_file", ""))
    result = None
    for line in reversed(lines):
        if line.startswith("RESULT:"):
            result = line.split(":", 1)[1].strip().lower()
            break

    status = result or "running"
    if status == "running":
        started = datetime.fromisoformat(state["started_at"])
        if timezone.now() - started > STALE_AFTER:
            status = "unknown"

    return {
        "target": state.get("target"),
        "started_at": state.get("started_at"),
        "started_by": state.get("started_by"),
        "status": status,  # running | success | failed | unknown
        "log": lines,
    }


def get_status():
    names = service_names()
    labels = {"server": "App server", "db": "Database"}
    services = [
        {
            "key": key,
            "label": labels[key],
            "service_name": names[key],
            "state": get_service_state(names[key]),
        }
        for key in ("server", "db")
    ]
    return {
        "supported": is_supported(),
        "services": services,
        "last_restart": last_restart(),
    }


def _prune_logs():
    logs = sorted(LOG_DIR.glob("restart_*.log"))
    for old in logs[:-KEEP_LOGS]:
        try:
            old.unlink()
        except OSError:
            pass


def start_restart(target, user):
    """Launch the restart script detached and return at once."""
    if target not in TARGETS:
        raise RestartError("Target must be one of: server, db, all.")
    if not is_supported():
        raise RestartError(
            "Restarting services is only available when the backend runs on Windows.", 501)
    if not SCRIPT_PATH.exists():
        raise RestartError(f"Restart script is missing: {SCRIPT_PATH}", 500)

    previous = last_restart()
    if previous and previous["status"] == "running":
        raise RestartError("A restart is already in progress. Wait for it to finish.", 409)

    names = service_names()
    needed = ["server", "db"] if target == "all" else [target]
    for key in needed:
        if get_service_state(names[key]) == "MISSING":
            raise RestartError(
                f"Service '{names[key]}' is not installed on this machine.")

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    now = timezone.now()
    log_file = LOG_DIR / f"restart_{now.strftime('%Y%m%d_%H%M%S_%f')}.log"
    who = f"{getattr(user, 'full_name', '') or user.get_username()} ({getattr(user, 'employee_no', '') or user.pk})"
    log_file.write_text(
        f"Requested by {who} at {now.isoformat()} - target: {target}\n",
        encoding="utf-8",
    )
    STATE_FILE.write_text(json.dumps({
        "target": target,
        "started_at": now.isoformat(),
        "started_by": who,
        "log_file": str(log_file),
    }), encoding="utf-8")

    env = os.environ.copy()
    env.update({
        "APP_SERVICE": names["server"],
        "DB_SERVICE": names["db"],
        "PG_ISREADY": _pg_isready_path(),
        "DB_PORT": str(settings.DATABASES.get("default", {}).get("PORT") or 5432),
    })

    # A hidden console (CREATE_NO_WINDOW), not DETACHED_PROCESS: with no console
    # at all, the script's "start /b" copy never runs and nothing is restarted.
    base_flags = CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    cmd = ["cmd.exe", "/d", "/c", str(SCRIPT_PATH), "launch", target]
    with open(log_file, "ab") as log:
        try:
            subprocess.Popen(
                cmd, cwd=str(SCRIPT_PATH.parent), env=env,
                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                creationflags=base_flags | CREATE_BREAKAWAY_FROM_JOB,
                close_fds=True,
            )
        except OSError:
            # The service's job object may not allow breakaway; the script
            # still detaches itself with "start", so try again without it.
            subprocess.Popen(
                cmd, cwd=str(SCRIPT_PATH.parent), env=env,
                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                creationflags=base_flags,
                close_fds=True,
            )

    logger.warning("Service restart (%s) requested by %s", target, who)
    _prune_logs()
    return last_restart()
