"""Optional offline transcription for explicit push-to-talk recordings."""

import base64
import binascii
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
        self.model_path = None

    def transcribe(self, encoded, configured_path=""):
        if not isinstance(encoded, str) or len(encoded) > 4 * (MAX_AUDIO_BYTES + 2) // 3:
            raise VoiceError("Recording exceeds the local transcription limit.")
        try:
            audio = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise VoiceError("Invalid audio encoding.") from exc
        if len(audio) > MAX_AUDIO_BYTES or not audio.startswith(bytes.fromhex("1a45dfa3")):
            raise VoiceError("Send a supported WebM recording.")
        model_dir = Path(configured_path)
        if (not model_dir.is_absolute() or model_dir.drive.startswith(chr(92) * 2)
                or not model_dir.is_dir()):
            raise VoiceError("Voice unavailable. Select an existing local Whisper model folder in Settings.")
        if not self.lock.acquire(blocking=False):
            raise VoiceError("Transcription is already running.")
        try:
            if self.model_path != model_dir:
                try:
                    from faster_whisper import WhisperModel
                except ImportError as exc:
                    raise VoiceError("Voice unavailable. Install requirements-voice.txt first.") from exc
                self.model = WhisperModel(str(model_dir), device="cpu", compute_type="int8", local_files_only=True)
                self.model_path = model_dir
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
