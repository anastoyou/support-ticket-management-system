import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useSelector } from 'react-redux';
import {
  Power, Server, Database, RefreshCw, Loader2, AlertTriangle, CheckCircle2, XCircle, ShieldOff,
} from 'lucide-react';
import type { RootState } from '../../store';

const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000/api';

type Target = 'server' | 'db' | 'all';
type RestartStatus = 'running' | 'success' | 'failed' | 'unknown';

interface ServiceInfo {
  key: 'server' | 'db';
  label: string;
  service_name: string;
  state: string;
}

interface LastRestart {
  target: Target;
  started_at: string;
  started_by: string;
  status: RestartStatus;
  log: string[];
}

interface StatusResponse {
  supported: boolean;
  services: ServiceInfo[];
  last_restart: LastRestart | null;
}

const TARGET_TEXT: Record<Target, { title: string; detail: string }> = {
  server: {
    title: 'Restart the app server?',
    detail: 'Everyone using the app is disconnected for about 30 seconds while the server restarts.',
  },
  db: {
    title: 'Restart the database?',
    detail: 'Requests fail for a few seconds while the database restarts. Unsaved work in open forms may need to be submitted again.',
  },
  all: {
    title: 'Restart the database and the app server?',
    detail: 'The database restarts first, then the app server. Everyone is disconnected for about a minute.',
  },
};

const TARGET_LABEL: Record<Target, string> = {
  server: 'App server',
  db: 'Database',
  all: 'Database + app server',
};

const stateChip = (state: string) => {
  const s = state.toUpperCase();
  if (s === 'RUNNING') return 'text-secondary bg-secondary-container';
  if (s === 'STOPPED') return 'text-error bg-error-container';
  if (s.endsWith('_PENDING')) return 'text-tertiary bg-tertiary-container/10';
  return 'text-on-surface-variant bg-surface-container-high';
};

const stateText = (state: string) =>
  state === 'MISSING' ? 'Not installed' : state.replace(/_/g, ' ').toLowerCase().replace(/^\w/, (c) => c.toUpperCase());

const formatTime = (iso?: string) => {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString();
};

export const ServerControlView: React.FC = () => {
  const token = useSelector((state: RootState) => state.auth.token);
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [forbidden, setForbidden] = useState(false);
  // True while the API cannot be reached (expected while the app server restarts).
  const [unreachable, setUnreachable] = useState(false);
  const [confirmTarget, setConfirmTarget] = useState<Target | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Set after this page starts a restart, so the result banner is shown once it ends.
  const [watching, setWatching] = useState(false);
  const logRef = useRef<HTMLPreElement>(null);

  const load = useCallback(async () => {
    if (!token) return;
    try {
      const res = await fetch(`${API_URL}/common/system/status/`, {
        headers: { Authorization: `Token ${token}` },
      });
      if (res.status === 403) {
        setForbidden(true);
        return;
      }
      if (!res.ok) {
        // 502/503 from the proxy while the app server is down
        setUnreachable(true);
        return;
      }
      setStatus(await res.json());
      setUnreachable(false);
    } catch {
      setUnreachable(true);
    } finally {
      setLoading(false);
    }
  }, [token]);

  const restartRunning = status?.last_restart?.status === 'running';
  const busy = submitting || restartRunning || (watching && unreachable);

  // Poll fast while a restart is under way, slowly otherwise.
  useEffect(() => {
    load();
    const id = window.setInterval(load, busy ? 3000 : 15000);
    return () => window.clearInterval(id);
  }, [load, busy]);

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight;
  }, [status?.last_restart?.log?.length]);

  const startRestart = async (target: Target) => {
    setConfirmTarget(null);
    setSubmitting(true);
    setError(null);
    try {
      const res = await fetch(`${API_URL}/common/system/restart/`, {
        method: 'POST',
        headers: { Authorization: `Token ${token}`, 'Content-Type': 'application/json' },
        body: JSON.stringify({ target }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(data.message || data.detail || 'The restart could not be started.');
        return;
      }
      setWatching(true);
      setStatus((prev) => (prev ? { ...prev, last_restart: data.last_restart } : prev));
    } catch {
      setError('Could not reach the server to start the restart.');
    } finally {
      setSubmitting(false);
    }
  };

  if (forbidden) {
    return (
      <div className="p-6 flex flex-col items-center justify-center gap-2 text-center min-h-[60vh]">
        <ShieldOff className="w-8 h-8 text-on-surface-variant" />
        <h2 className="text-sm font-semibold text-on-surface">No access</h2>
        <p className="text-xs text-on-surface-variant">You do not have permission to restart the servers.</p>
      </div>
    );
  }

  const last = status?.last_restart ?? null;
  const unsupported = status !== null && !status.supported;
  const disabled = busy || unsupported || loading;

  return (
    <div className="p-6 min-h-screen flex flex-col gap-6">
      {/* Header */}
      <div className="flex flex-wrap justify-between items-center gap-3 border-b border-outline-variant pb-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-on-surface">Server Control</h1>
          <p className="text-xs text-on-surface-variant">
            Restart the app server and the database. This does not pull or deploy new code.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={load}
            className="border border-outline bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-medium px-3 py-2 rounded flex items-center gap-2 cursor-pointer"
          >
            <RefreshCw className="w-4 h-4" />
            <span>Refresh</span>
          </button>
          <button
            type="button"
            disabled={disabled}
            onClick={() => setConfirmTarget('all')}
            className="bg-error hover:bg-error-container text-on-error hover:text-on-error-container text-xs font-medium px-3 py-2 rounded flex items-center gap-2 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed min-w-37"
          >
            {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <Power className="w-4 h-4" />}
            <span>Restart both</span>
          </button>
        </div>
      </div>

      {unsupported && (
        <div className="p-3 rounded border border-outline-variant bg-surface-container-high text-xs text-on-surface flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 text-tertiary shrink-0" />
          <span>Restarting is only available when the backend runs on the Windows server.</span>
        </div>
      )}

      {error && (
        <div className="p-3 rounded bg-error-container text-on-error-container text-xs flex items-start gap-2">
          <XCircle className="w-4 h-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {watching && unreachable && (
        <div className="p-3 rounded bg-tertiary-container/10 text-tertiary text-xs flex items-center gap-2">
          <Loader2 className="w-4 h-4 animate-spin shrink-0" />
          <span>The app server is restarting. This page reconnects by itself when it is back.</span>
        </div>
      )}

      {watching && !unreachable && last && last.status !== 'running' && (
        <div
          className={`p-3 rounded text-xs flex items-center gap-2 ${last.status === 'success'
            ? 'bg-secondary-container text-on-secondary-container'
            : 'bg-error-container text-on-error-container'}`}
        >
          {last.status === 'success' ? <CheckCircle2 className="w-4 h-4 shrink-0" /> : <XCircle className="w-4 h-4 shrink-0" />}
          <span>
            {last.status === 'success'
              ? `${TARGET_LABEL[last.target]} restarted successfully.`
              : `${TARGET_LABEL[last.target]} restart did not finish cleanly. See the log below.`}
          </span>
        </div>
      )}

      {/* Services */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {loading && !status
          ? [0, 1].map((i) => (
            <div key={i} className="p-4 rounded border border-outline-variant bg-surface-container flex flex-col gap-3">
              <div className="h-4 w-32 rounded bg-outline-variant animate-pulse" />
              <div className="h-3 w-48 rounded bg-outline-variant animate-pulse" />
              <div className="h-8 w-28 rounded bg-outline-variant animate-pulse" />
            </div>
          ))
          : (status?.services ?? []).map((svc) => {
            const Icon = svc.key === 'db' ? Database : Server;
            const missing = svc.state === 'MISSING';
            return (
              <div key={svc.key} className="p-4 rounded border border-outline-variant bg-surface-container flex flex-col gap-3">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-center gap-2.5 min-w-0">
                    <Icon className="w-4 h-4 text-on-surface-variant shrink-0" />
                    <div className="min-w-0">
                      <p className="text-xs font-medium text-on-surface">{svc.label}</p>
                      <p className="text-xs text-on-surface-variant truncate">Service: {svc.service_name || '-'}</p>
                    </div>
                  </div>
                  <span className={`px-2 py-0.5 rounded text-xs font-medium shrink-0 ${unreachable && svc.key === 'server' && watching
                    ? stateChip('STOP_PENDING') : stateChip(svc.state)}`}
                  >
                    {unreachable && svc.key === 'server' && watching ? 'Restarting' : stateText(svc.state)}
                  </span>
                </div>
                <div>
                  <button
                    type="button"
                    disabled={disabled || missing}
                    onClick={() => setConfirmTarget(svc.key)}
                    className="border border-outline bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-medium px-3 py-2 rounded flex items-center gap-2 cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    <Power className="w-4 h-4" />
                    <span>Restart {svc.key === 'db' ? 'database' : 'app server'}</span>
                  </button>
                </div>
              </div>
            );
          })}
      </div>

      {/* Last restart log */}
      <div className="rounded border border-outline-variant bg-surface-container flex flex-col">
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-b border-outline-variant bg-surface-container-low">
          <h2 className="text-xs font-semibold text-on-surface">Last restart</h2>
          {last && (
            <span className="text-xs text-on-surface-variant">
              {TARGET_LABEL[last.target]} · {last.started_by} · {formatTime(last.started_at)}
            </span>
          )}
        </div>
        {last ? (
          <pre
            ref={logRef}
            className="p-4 text-xs font-mono text-on-surface whitespace-pre-wrap max-h-80 overflow-y-auto scrollbar-thin"
          >
            {last.log.join('\n') || 'Waiting for output...'}
          </pre>
        ) : (
          <p className="p-8 text-center text-xs text-on-surface-variant">No restart has been run from this page yet.</p>
        )}
      </div>

      {/* Confirm dialog */}
      {confirmTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
          <div className="absolute inset-0 bg-black/50" onClick={() => setConfirmTarget(null)} />
          <div
            role="dialog"
            aria-modal="true"
            className="relative w-full max-w-sm rounded border border-outline-variant bg-surface-container p-5 flex flex-col gap-4 shadow-xl"
          >
            <div className="flex items-start gap-3">
              <AlertTriangle className="w-5 h-5 text-error shrink-0" />
              <div>
                <h3 className="text-sm font-semibold text-on-surface">{TARGET_TEXT[confirmTarget].title}</h3>
                <p className="text-xs text-on-surface-variant mt-1">{TARGET_TEXT[confirmTarget].detail}</p>
              </div>
            </div>
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setConfirmTarget(null)}
                className="border border-outline bg-surface-container hover:bg-surface-container-high text-on-surface text-xs font-medium px-3 py-2 rounded flex items-center gap-2 cursor-pointer"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => startRestart(confirmTarget)}
                className="bg-error hover:bg-error-container text-on-error hover:text-on-error-container text-xs font-medium px-3 py-2 rounded flex items-center gap-2 cursor-pointer"
              >
                <Power className="w-4 h-4" />
                <span>Restart</span>
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default ServerControlView;
