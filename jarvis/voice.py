"""Optional offline transcription for explicit push-to-talk recordings."""

import base64
import binascii
import os
import tempfile
import threading
from pathlib import Path

MAX_AUDIO_BYTES = 1_500_000


class VoiceError(Exception):
    pass


class Transcriber:
    def __init__(self):
        self.lock = threading.Lock()
        self.model = None

    def transcribe(self, encoded):
        if not isinstance(encoded, str) or len(encoded) > 4 * (MAX_AUDIO_BYTES + 2) // 3:
            raise VoiceError("Recording exceeds the local transcription limit.")
        try:
            audio = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise VoiceError("Invalid audio encoding.") from exc
        if len(audio) > MAX_AUDIO_BYTES or not audio.startswith(bytes.fromhex("1a45dfa3")):
            raise VoiceError("Send a supported WebM recording.")
        model_dir = Path(os.environ.get("JARVIS_STT_MODEL_DIR", ""))
        if not model_dir.is_absolute() or not model_dir.is_dir():
            raise VoiceError("Voice unavailable. Set JARVIS_STT_MODEL_DIR to an existing local Whisper model.")
        if not self.lock.acquire(blocking=False):
            raise VoiceError("Transcription is already running.")
        try:
            if self.model is None:
                try:
                    from faster_whisper import WhisperModel
                except ImportError as exc:
                    raise VoiceError("Voice unavailable. Install requirements-voice.txt first.") from exc
                self.model = WhisperModel(str(model_dir), device="cpu", compute_type="int8", local_files_only=True)
            with tempfile.TemporaryDirectory(prefix="jarvis-audio-") as directory:
                recording = Path(directory) / "capture.webm"
                recording.write_bytes(audio)
                segments, _ = self.model.transcribe(str(recording), vad_filter=True, without_timestamps=True)
                text = " ".join(segment.text.strip() for segment in segments).strip()
            return text[:16_384]
        except VoiceError:
            raise
        except Exception as exc:
            raise VoiceError("Local transcription failed. Check the audio format and model files.") from exc
        finally:
            self.lock.release()
