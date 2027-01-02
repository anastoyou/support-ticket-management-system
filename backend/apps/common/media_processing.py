"""
Watermarks and compresses uploaded photos and videos after the upload has been answered.

An upload only saves the file and a MediaProcessingJob row. One background thread in the web
server (started in config/asgi.py) then writes the finished file next to the original and swaps
it in under the same name, so links that were already sent out keep working. The job row is
deleted once that is done; rows left behind by a restart are picked up when the server starts.
"""
import logging
import os
import subprocess
import tempfile
import threading
import time

from django.db import close_old_connections, transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp'}
VIDEO_EXTENSIONS = {'.mp4', '.mov', '.webm', '.avi', '.mkv', '.m4v'}
MAX_IMAGE_SIDE = 1920
MAX_ATTEMPTS = 3
FFMPEG_TIMEOUT = 30 * 60
RETRY_DELAY = 30

# Held while deciding whether a media file is still waiting, and while swapping in the result,
# so a rotation made by a user in the meantime is never lost or applied twice.
file_lock = threading.Lock()

_wake = threading.Event()
_worker = None


class MediaChanged(Exception):
    """The file or its rotation changed while it was being processed."""


def _extension(name):
    return os.path.splitext(name or '')[1].lower()


def queue_media(media):
    """Ask for a newly uploaded file to be watermarked and compressed in the background."""
    from .models import MediaProcessingJob
    ext = _extension(media.file_url.name if media.file_url else '')
    if ext not in IMAGE_EXTENSIONS | VIDEO_EXTENSIONS:
        MediaProcessingJob.objects.filter(media=media).delete()
        return
    MediaProcessingJob.objects.update_or_create(media=media, defaults={
        'is_video': ext in VIDEO_EXTENSIONS,
        'queued_at': timezone.now(),
        'attempts': 0,
        'last_error': '',
    })
    transaction.on_commit(_wake.set)


# ---------------------------------------------------------------------------
# Rendering

def watermark_lines(media, when):
    """Proof text: work order, uploader's first name, upload time and store."""
    user = media.uploaded_by
    first_name = (user.first_name or '').strip() if user else ''
    full_name = (user.full_name or '').split() if user else []
    name = first_name or (full_name[0] if full_name else '') or (user.username if user else '') or 'User'

    ticket = media.ticket
    store = ticket.store.store_name if ticket and ticket.store else ''
    lines = [f"WO: {ticket.work_order_no}"] if ticket and ticket.work_order_no else []
    return lines + [
        f"Uploaded by: {name}",
        f"Date: {timezone.localtime(when).strftime('%d/%m/%Y %I:%M %p')}",
        f"Location: {store or 'Maintenance'}",
    ]


def render_image(source, target, lines, angle=0):
    """Write an upright, resized and watermarked JPEG of `source` to `target`."""
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    with Image.open(source) as original:
        img = ImageOps.exif_transpose(original).convert('RGB')
    if angle % 360:
        img = img.rotate(-angle, expand=True)
    img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.LANCZOS)
    width, height = img.size

    font_size = max(16, int(min(width, height) * 0.033))
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", font_size)
    except OSError:
        font = ImageFont.load_default(font_size)

    draw = ImageDraw.Draw(img, 'RGBA')
    boxes = [draw.textbbox((0, 0), line, font=font) for line in lines]
    line_heights = [box[3] - box[1] + int(font_size * 0.2) for box in boxes]
    padding = max(4, font_size // 3)
    left = max(6, width // 120)
    bottom = height - max(6, height // 120)
    right = min(width, left + max(box[2] - box[0] for box in boxes) + padding * 2)
    top = max(0, bottom - sum(line_heights) - padding * 2)

    draw.rectangle([left, top, right, bottom], fill=(0, 0, 0, 160))
    y = top + padding
    for line, line_height in zip(lines, line_heights):
        draw.text((left + padding + 1, y + 1), line, font=font, fill=(0, 0, 0, 220))
        draw.text((left + padding, y), line, font=font, fill=(255, 255, 255, 255))
        y += line_height

    img.save(target, 'JPEG', quality=70, optimize=True)


def _run_ffmpeg(args, cwd=None):
    local = r"C:\ffmpeg\bin\ffmpeg.exe"
    return subprocess.run(
        [local if os.path.exists(local) else 'ffmpeg', '-hide_banner', '-nostdin', *args],
        capture_output=True, text=True, encoding='utf-8', errors='replace',
        cwd=cwd, timeout=FFMPEG_TIMEOUT,
        # Let the web server go first when the CPU is busy.
        creationflags=getattr(subprocess, 'BELOW_NORMAL_PRIORITY_CLASS', 0),
    )


def has_video_stream(source):
    """False for voice notes, which are also saved as .webm."""
    return ' Video: ' in _run_ffmpeg(['-i', source]).stderr


def render_video(source, target, lines, angle=0):
    """
    Write an upright, compressed and watermarked MP4 of `source` to `target` in one encode.
    FFmpeg first applies the rotation a phone stores in the file, as browsers do on playback,
    so `angle` is relative to what the user saw.
    """
    filters = {90: ['transpose=1'], 180: ['hflip', 'vflip'], 270: ['transpose=2']}.get(angle % 360, [])
    filters += [
        'scale=trunc(iw/2)*2:trunc(ih/2)*2',  # H.264 needs even sizes
        r"drawtext=fontfile='C\:/Windows/Fonts/arial.ttf':textfile=watermark.txt:expansion=none:"
        "fontcolor=white:fontsize='min(w,h)/30':line_spacing=5:"
        "box=1:boxcolor=black@0.65:boxborderw=5:x=12:y=h-th-12",
    ]
    with tempfile.TemporaryDirectory() as folder:
        # Read from a file, the text needs no escaping whatever the store is called.
        with open(os.path.join(folder, 'watermark.txt'), 'w', encoding='utf-8', newline='\n') as f:
            f.write('\n'.join(lines))
        result = _run_ffmpeg([
            '-y', '-i', source,
            '-map', '0:v:0', '-map', '0:a:0?',
            '-vf', ','.join(filters),
            '-c:v', 'libx264', '-crf', '28', '-preset', 'fast', '-pix_fmt', 'yuv420p',
            '-threads', str(max(1, (os.cpu_count() or 2) // 2)),
            '-c:a', 'aac',
            '-movflags', '+faststart',  # playback can start before the whole file is downloaded
            target,
        ], cwd=folder)
    if result.returncode != 0 or not os.path.exists(target) or os.path.getsize(target) == 0:
        raise RuntimeError(f"FFmpeg failed ({result.returncode}): {result.stderr[-1500:]}")


# ---------------------------------------------------------------------------
# Worker

def _swap_in(finished, path):
    """Replace the original with the finished file. Windows refuses while someone is reading it."""
    for attempt in range(5):
        try:
            os.replace(finished, path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(1)


def process_job(job):
    from .models import Media, MediaProcessingJob
    media = job.media
    name, angle = media.file_url.name, media.rotation or 0
    path = media.file_url.path

    if not os.path.exists(path):
        logger.warning("Media %s: file is missing, nothing to process: %s", media.pk, path)
        job.delete()
        return

    started, old_size = time.monotonic(), os.path.getsize(path)
    lines = watermark_lines(media, job.queued_at)
    close_old_connections()  # do not hold a database connection during a long encode

    if job.is_video and not has_video_stream(path):
        job.delete()
        return

    finished = f"{path}.processing{'.mp4' if job.is_video else '.jpg'}"
    try:
        (render_video if job.is_video else render_image)(path, finished, lines, angle)
        new_size = os.path.getsize(finished)
        with file_lock:
            if not Media.objects.filter(pk=media.pk, file_url=name, rotation=angle).exists():
                raise MediaChanged
            _swap_in(finished, path)
            with transaction.atomic():
                Media.objects.filter(pk=media.pk).update(rotation=0)
                MediaProcessingJob.objects.filter(pk=job.pk).delete()
    finally:
        if os.path.exists(finished):
            os.remove(finished)
    logger.info("Media %s processed in %.1fs: %d KB -> %d KB",
                media.pk, time.monotonic() - started, old_size // 1024, new_size // 1024)


def process_pending():
    """Process every waiting job, photos first so a long video does not hold them up."""
    from .models import MediaProcessingJob
    waiting = MediaProcessingJob.objects.filter(attempts__lt=MAX_ATTEMPTS).select_related(
        'media__uploaded_by', 'media__ticket__store').order_by('attempts', 'is_video', 'queued_at')
    while (job := waiting.first()) is not None:
        try:
            process_job(job)
        except MediaChanged:
            continue  # replaced, rotated or deleted meanwhile: look at the queue again
        except Exception as err:
            logger.exception("Media %s: processing failed (attempt %d of %d)",
                             job.media_id, job.attempts + 1, MAX_ATTEMPTS)
            # queued_at: leave the job alone if a new file was uploaded meanwhile
            MediaProcessingJob.objects.filter(pk=job.pk, queued_at=job.queued_at).update(
                attempts=job.attempts + 1, last_error=str(err)[-2000:])


def _work():
    from .models import MediaProcessingJob
    first_run = True
    while True:
        _wake.wait()
        _wake.clear()
        try:
            if first_run:
                # Failed files get another chance after a restart.
                MediaProcessingJob.objects.filter(attempts__gt=0).update(attempts=0)
                first_run = False
            process_pending()
        except Exception:  # e.g. the database is restarting: uploads stay queued
            logger.exception("Media worker: trying again in %d seconds", RETRY_DELAY)
            time.sleep(RETRY_DELAY)
            _wake.set()
        finally:
            close_old_connections()


def start_worker():
    """Start the background thread. Called once by the web server, not by manage.py commands."""
    global _worker
    if _worker is None:
        _worker = threading.Thread(target=_work, name='media-worker', daemon=True)
        _worker.start()
        _wake.set()
