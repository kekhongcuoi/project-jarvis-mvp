import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from .config import MODEL, OLLAMA_URL

SYSTEM_PROMPT = (
    "You are JARVIS, a local Windows assistant. Reply in the user's language. "
    "Never claim to have performed an action you did not perform."
)


class OllamaError(Exception):
    pass


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_json(endpoint, timeout, payload=None):
    try:
        url = urlsplit(OLLAMA_URL)
        if (url.scheme != "http" or url.hostname not in {"localhost", "127.0.0.1", "::1"}
                or url.username is not None or url.path or url.query or url.fragment):
            raise ValueError
        url.port  # Validate the optional port number.
    except ValueError:
        raise OllamaError("Set OLLAMA_BASE_URL to a local HTTP address, such as http://localhost:11434.") from None

    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(OLLAMA_URL + endpoint, data=body, headers={"Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({}), NoRedirects()).open(request, timeout=timeout) as response:
            return json.load(response)
    except HTTPError as exc:
        if exc.code == 404 and endpoint == "/api/chat":
            raise OllamaError(f"Model unavailable. Run: ollama pull {MODEL}") from exc
        raise OllamaError(f"Ollama returned HTTP {exc.code}.") from exc
    except (URLError, OSError) as exc:
        raise OllamaError("Could not reach Ollama. Start Ollama and check OLLAMA_BASE_URL.") from exc
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise OllamaError("Ollama returned invalid JSON.") from exc


def model_tag(name):
    return name if ":" in name.rsplit("/", 1)[-1] else name + ":latest"


def chat(history):
    if not MODEL:
        raise OllamaError("Set OLLAMA_MODEL in .env.")
    listing = request_json("/api/tags", timeout=3)
    models = listing.get("models") if isinstance(listing, dict) else None
    if not isinstance(models, list):
        raise OllamaError("Ollama returned an invalid model list.")
    if not any(isinstance(entry, dict) and model_tag(MODEL) in (entry.get("name"), entry.get("model"))
               for entry in models):
        raise OllamaError(f"Model unavailable. Run: ollama pull {MODEL}")

    payload = {
        "model": MODEL,
        "messages": [{"role": "system", "content": SYSTEM_PROMPT}, *history],
        "stream": False,
    }
    result = request_json("/api/chat", timeout=120, payload=payload)
    message = result.get("message") if isinstance(result, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise OllamaError("Ollama returned an empty or invalid chat response.")
    return content.strip()
