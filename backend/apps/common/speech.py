"""
Local speech-to-text (Whisper via faster-whisper). No paid API, no internet at run time.

The model lives inside the project at  backend/models/whisper-<size>/
(set WHISPER_MODEL_SIZE in .env: tiny | base | small | medium | large-v3, default "medium").
If the folder is missing it is downloaded there once, then reused offline.
"""
import os
import tempfile
import threading
from pathlib import Path

from django.conf import settings
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

LANGUAGE_NAMES = {
    "en": "English", "ml": "Malayalam", "ar": "Arabic", "hi": "Hindi", "ur": "Urdu",
    "ta": "Tamil", "te": "Telugu", "kn": "Kannada", "bn": "Bengali", "mr": "Marathi",
    "fr": "French", "es": "Spanish", "de": "German", "ru": "Russian", "zh": "Chinese",
}

_model = None
_lock = threading.Lock()


def _get_model():
    global _model
    with _lock:
        if _model is None:
            from faster_whisper import WhisperModel

            size = os.getenv("WHISPER_MODEL_SIZE", "medium")
            model_dir = Path(settings.BASE_DIR) / "models" / f"whisper-{size}"
            model_dir.mkdir(parents=True, exist_ok=True)
            # download_root keeps the model inside the project; cached after first use.
            _model = WhisperModel(
                size,
                device="cpu",
                compute_type="int8",
                cpu_threads=int(os.getenv("WHISPER_THREADS", min(8, os.cpu_count() or 4))),
                download_root=str(model_dir),
            )
        return _model


def _decode_audio(path, sr=16000):
    """Decode any browser audio (webm/ogg/mp4) to 16 kHz mono float32.

    faster-whisper's own decoder passes `metadata_errors` to av.open(), which newer
    PyAV releases (>=17) no longer accept, so decode here with plain PyAV instead.
    """
    import av
    import numpy as np

    resampler = av.AudioResampler(format="s16", layout="mono", rate=sr)
    chunks = []
    with av.open(path, mode="r") as container:
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):  # flush
            chunks.append(out.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


class TranscribeView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser]

    def post(self, request):
        audio = request.FILES.get("audio")
        if not audio:
            return Response({"detail": "No audio uploaded."}, status=400)

        suffix = Path(audio.name).suffix or ".webm"
        with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
            for chunk in audio.chunks():
                tmp.write(chunk)
            path = tmp.name

        try:
            model = _get_model()
            audio_data = _decode_audio(path)
            if audio_data.size == 0:
                return Response({"language": "Unknown", "original": "", "english": ""})
            # language=None + multilingual=True -> Whisper re-detects the language for each
            # part of the recording, so mixed Arabic/Malayalam/Hindi/English speech works.
            common = dict(
                language=None,
                multilingual=True,
                beam_size=int(os.getenv("WHISPER_BEAM_SIZE", "2")),  # 5 is ~2x slower for little gain
                vad_filter=True,
                condition_on_previous_text=False,
                without_timestamps=True,
            )
            segments, info = model.transcribe(audio_data, task="transcribe", **common)
            original = " ".join(s.text.strip() for s in segments).strip()

            if info.language == "en":
                # Already English: a second (translate) pass would just repeat the work.
                english = original
            else:
                segs, _ = model.transcribe(audio_data, task="translate", **common)
                english = " ".join(s.text.strip() for s in segs).strip()

            return Response({
                "language_code": info.language,
                "language": LANGUAGE_NAMES.get(info.language, info.language),
                "probability": round(info.language_probability, 3),
                "original": original,
                "english": english,
            })
        except ImportError:
            return Response({"detail": "faster-whisper is not installed on the server."}, status=503)
        except Exception as exc:
            return Response({"detail": f"Transcription failed: {exc}"}, status=500)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
