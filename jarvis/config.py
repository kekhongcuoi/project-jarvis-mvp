import json
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")
OLLAMA_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b").strip()


def expand_path(raw):
    path = Path(os.path.expandvars(raw.strip().strip('"'))).expanduser()
    if not path.is_absolute():
        raise ValueError("Use an absolute path.")
    return path.resolve()


def roots():
    raw = os.getenv("JARVIS_ALLOWED_ROOTS", "")
    return [expand_path(value) for value in raw.split(";") if value.strip()]


def tools_enabled():
    return os.getenv("JARVIS_TOOLS_ENABLED", "true").strip().lower() in {"true", "1"}


def apps():
    data = json.loads((ROOT / "config" / "apps.json").read_text(encoding="utf-8"))
    permitted = {value.strip().casefold() for value in os.getenv(
        "JARVIS_ALLOWED_APPS", "notepad,calculator,explorer").split(",")}
    return {key: value for key, value in data.items() if key in permitted}
