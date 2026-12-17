import json
import threading
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from enum import StrEnum
from http.client import HTTPException
from queue import Empty, Queue
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .config import MODEL, OLLAMA_URL

SYSTEM_PROMPT = (
    "You are JARVIS, a local Windows assistant. Reply in the user's language. "
    "Never claim to have performed an action you did not perform."
)
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
CANCEL_POLL_SECONDS = 0.1
OVERRIDE: ContextVar[tuple[str, str] | None] = ContextVar("ollama_settings", default=None)


@contextmanager
def configured_provider(endpoint, model):
    """Use per-request settings while preserving the CLI's configuration."""
    marker = OVERRIDE.set((endpoint, model))
    try:
        yield
    finally:
        OVERRIDE.reset(marker)


def active_settings():
    return OVERRIDE.get() or (OLLAMA_URL, MODEL)


class OllamaErrorCode(StrEnum):
    INVALID_ENDPOINT = "invalid_endpoint"
    INVALID_MODEL = "invalid_model"
    UNREACHABLE = "unreachable"
    TIMEOUT = "timeout"
    MODEL_UNAVAILABLE = "model_unavailable"
    HTTP_ERROR = "http_error"
    INVALID_RESPONSE = "invalid_response"


class OllamaError(Exception):
    def __init__(self, code: OllamaErrorCode, message: str, *, http_status: int | None = None):
        super().__init__(message)
        self.code = code
        self.http_status = http_status


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def loopback_endpoint():
    endpoint, _ = active_settings()
    try:
        url = urlsplit(endpoint)
        if (url.scheme != "http" or url.hostname not in {"localhost", "127.0.0.1", "::1"}
                or url.username is not None or url.path or url.query or url.fragment
                or any(character.isspace() for character in endpoint)
                or url.port == 0):
            raise ValueError
    except ValueError:
        raise OllamaError(
            OllamaErrorCode.INVALID_ENDPOINT,
            "Set OLLAMA_BASE_URL to a local HTTP address, such as http://localhost:11434.",
        ) from None
    return endpoint


@contextmanager
def ollama_response(endpoint, timeout, payload=None):
    base_url = loopback_endpoint()
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(base_url + endpoint, data=body, headers={"Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({}), NoRedirects()).open(request, timeout=timeout) as response:
            yield response
    except HTTPError as exc:
        with exc:
            raise OllamaError(
                OllamaErrorCode.HTTP_ERROR,
                f"Ollama at {base_url} returned HTTP {exc.code} for {endpoint}.",
                http_status=exc.code,
            ) from exc
    except TimeoutError as exc:
        raise OllamaError(OllamaErrorCode.TIMEOUT, f"Ollama at {base_url} timed out.") from exc
    except URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise OllamaError(OllamaErrorCode.TIMEOUT, f"Ollama at {base_url} timed out.") from exc
        raise OllamaError(
            OllamaErrorCode.UNREACHABLE,
            f"Could not reach Ollama at {base_url}. Start Ollama and check OLLAMA_BASE_URL.",
        ) from exc
    except OSError as exc:
        raise OllamaError(
            OllamaErrorCode.UNREACHABLE,
            f"Could not reach Ollama at {base_url}. Start Ollama and check OLLAMA_BASE_URL.",
        ) from exc
    except (HTTPException, ValueError, UnicodeError, RecursionError) as exc:
        raise OllamaError(
            OllamaErrorCode.INVALID_RESPONSE, f"Ollama at {base_url} returned an invalid HTTP/JSON response.",
        ) from exc



def request_json(endpoint, timeout, payload=None):
    with ollama_response(endpoint, timeout, payload) as response:
        data = response.read(MAX_RESPONSE_BYTES + 1)
        if len(data) > MAX_RESPONSE_BYTES:
            raise OllamaError(OllamaErrorCode.INVALID_RESPONSE, "Ollama response exceeded 2 MiB.")
        return json.loads(data)


def model_tag(name):
    return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"


def check_model():
    endpoint, model = active_settings()
    if not model:
        raise OllamaError(OllamaErrorCode.INVALID_MODEL, "Set OLLAMA_MODEL in .env.")
    listing = request_json("/api/tags", timeout=3)
    models = listing.get("models") if isinstance(listing, dict) else None
    if not isinstance(models, list):
        raise OllamaError(
            OllamaErrorCode.INVALID_RESPONSE, f"Ollama at {endpoint} returned an invalid model list.",
        )
    requested = model_tag(model)
    available = [entry for entry in models if isinstance(entry, dict)
                 and requested in (entry.get("name"), entry.get("model"))]
    if OVERRIDE.get() and (any(entry.get("remote_host") or entry.get("remote_model") for entry in available)
                           or model.casefold().endswith(("-cloud", ":cloud"))):
        raise OllamaError(OllamaErrorCode.INVALID_MODEL, "Choose an installed, local Ollama model.")
    if not available:
        raise OllamaError(
            OllamaErrorCode.MODEL_UNAVAILABLE,
            f"Model {model} is unavailable on Ollama at {endpoint}. "
            f"Set OLLAMA_HOST to {endpoint} in your terminal, then run ollama list "
            f"or ollama pull {model} on that same server.",
        )


def chat(history):
    endpoint, model = active_settings()
    check_model()
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, *history],
        "stream": False,
    }
    try:
        result = request_json("/api/chat", timeout=120, payload=payload)
    except OllamaError as exc:
        if exc.http_status == 404:
            # The model may have been removed after the initial tags check.
            try:
                check_model()
            except OllamaError as check_error:
                if check_error.code == OllamaErrorCode.MODEL_UNAVAILABLE:
                    raise check_error from exc
        raise
    message = result.get("message") if isinstance(result, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise OllamaError(
            OllamaErrorCode.INVALID_RESPONSE, f"Ollama at {endpoint} returned an empty or invalid chat response.",
        )
    return content.strip()


def stream_chat(history, cancelled):
    """Yield text fragments from a bounded local Ollama NDJSON response."""
    _endpoint, model = active_settings()
    check_model()
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, *history],
        "stream": True,
    }
    if cancelled():
        return

    # Ollama stays silent while it loads a model, so a blocking read cannot notice
    # cancellation. Read on a worker and poll here instead.
    finished = object()
    items = Queue()
    abandoned = threading.Event()

    def read():
        outcome = finished
        try:
            for content in read_chat_stream(payload, abandoned.is_set):
                items.put(content)
        except Exception as exc:  # Re-raised on the consuming thread.
            outcome = exc
        items.put(outcome)

    threading.Thread(target=copy_context().run, args=(read,), name="jarvis-chat-stream", daemon=True).start()
    try:
        while not cancelled():
            try:
                item = items.get(timeout=CANCEL_POLL_SECONDS)
            except Empty:
                continue
            if item is finished:
                return
            if isinstance(item, Exception):
                raise item
            yield item
    finally:
        abandoned.set()


def read_chat_stream(payload, cancelled):
    """Read one Ollama response, closing it at the next line after cancellation."""
    received = 0
    with ollama_response("/api/chat", timeout=120, payload=payload) as response:
        while not cancelled():
            line = response.readline(MAX_RESPONSE_BYTES + 1)
            received += len(line)
            if cancelled():
                return
            if not line or received > MAX_RESPONSE_BYTES:
                break
            item = json.loads(line)
            if not isinstance(item, dict) or "error" in item:
                break
            message = item.get("message")
            content = message.get("content") if isinstance(message, dict) else None
            if isinstance(content, str) and content:
                yield content
            if item.get("done") is True:
                return
    if not cancelled():
        raise OllamaError(OllamaErrorCode.INVALID_RESPONSE, "Ollama did not complete the bounded chat stream.")
