"""Authenticated loopback service for the JARVIS desktop application."""

import hashlib
import json
import logging
import os
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import closing
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import llm
from .assistant import HISTORY_LIMIT, MAX_CHAT_CHARS, Assistant
from .computer_input import EDITOR_WORKFLOW_SECONDS, INPUT_APP, EditorAction, WindowsEditor
from .computer_use import ComputerObserver, ObservationError, normalize_exclusions
from .config import tools_enabled
from .desktop_files import read_document
from .memory_transfer import MAX_EXPORT_BYTES, validate_export
from .recall import memory_context
from .tools import open_app, system_info, web_search
from .voice import Transcriber, VoiceError

LOGGER = logging.getLogger(__name__)
MAX_BODY = 96 * 1024
MAX_VOICE_BODY = 2_050_000
MAX_RECALL_ROWS = 1000
MODES = {"hybrid", "tray", "overlay"}
AVATARS = {"none", "2d", "3d"}
WORKFLOW_TOOLS = ("system_info", "ollama_status", "memory_count")


class ApiError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


def exact_fields(data, fields):
    if set(data) != set(fields):
        raise ApiError(400, "invalid_input", "Unexpected or missing request fields.")


def text_field(data, name, limit):
    value = data.get(name)
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ApiError(400, "invalid_input", f"{name} must be nonempty text up to {limit} characters.")
    return value.strip()


class DesktopCore:
    def __init__(self, data_dir):
        data_dir.mkdir(parents=True, exist_ok=True)
        self.database = data_dir / "desktop.sqlite3"
        self.assistant = Assistant()
        self.transcriber = Transcriber()
        self.observer = ComputerObserver()
        self.chat_lock = threading.Lock()
        self.stream_lock = threading.Lock()
        self.active_stream = None
        self.approval_lock = threading.Lock()
        self.approvals = {}
        self.workflow_approvals = {}
        self.editor_approval = None
        self.active_editor_action = None
        self.task_lock = threading.Lock()
        self.active_task = None
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS turns (
                    id INTEGER PRIMARY KEY, user TEXT NOT NULL, assistant TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS settings (
                    name TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS desktop_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS imported_cli_memories (
                    fingerprint TEXT PRIMARY KEY
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, status TEXT NOT NULL,
                    results TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP
                );
                UPDATE tasks SET status = 'interrupted' WHERE status = 'running';
            """)

    def connect(self):
        return sqlite3.connect(self.database, timeout=5)

    def history(self, limit=30):
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT user, assistant FROM turns ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        selected = []
        size = 0
        for row in rows:
            size += sum(len(content.encode("utf-8")) for content in row)
            if size > 3 * 1024 * 1024:
                break
            selected.append(row)
        return [{"role": role, "content": content} for row in reversed(selected)
                for role, content in zip(("user", "assistant"), row, strict=True)]

    def chat(self, body):
        exact_fields(body, {"text"})
        prompt = text_field(body, "text", MAX_CHAT_CHARS)
        if not self.chat_lock.acquire(blocking=False):
            raise ApiError(409, "busy", "A chat request is already running.")
        try:
            self.assistant.history = self.history(HISTORY_LIMIT // 2)
            with self.provider():
                answer = self.assistant.chat_text(prompt, self.recall(prompt))
            with closing(self.connect()) as db, db:
                db.execute("INSERT INTO turns(user, assistant) VALUES (?, ?)", (prompt, answer))
            return {"answer": answer}
        finally:
            self.chat_lock.release()

    def streaming_chat(self, body, send):
        exact_fields(body, {"id", "text"})
        identifier = text_field(body, "id", 64)
        prompt = text_field(body, "text", MAX_CHAT_CHARS)
        if not self.chat_lock.acquire(blocking=False):
            raise ApiError(409, "busy", "A chat request is already running.")
        stop = threading.Event()
        with self.stream_lock:
            self.active_stream = (identifier, stop)
        try:
            send("accepted", {})
            history = [
                *self.recall(prompt), *self.history(HISTORY_LIMIT // 2 - 1), {"role": "user", "content": prompt},
            ]
            deltas = []
            with self.provider():
                for delta in llm.stream_chat(history, stop.is_set):
                    if stop.is_set():
                        break
                    deltas.append(delta)
                    send("delta", {"text": delta})
            with self.stream_lock:
                if not stop.is_set():
                    answer = "".join(deltas).strip()
                    if not answer:
                        raise ApiError(502, "empty_response", "Ollama returned an empty reply.")
                    with closing(self.connect()) as db, db:
                        db.execute("INSERT INTO turns(user, assistant) VALUES (?, ?)", (prompt, answer))
                    self.active_stream = None
            if stop.is_set():
                send("cancelled", {})
            else:
                send("completed", {"answer": answer})
        finally:
            with self.stream_lock:
                self.active_stream = None
            self.chat_lock.release()

    def cancel_chat(self, body):
        exact_fields(body, {"id"})
        identifier = text_field(body, "id", 64)
        with self.stream_lock:
            if not self.active_stream or self.active_stream[0] != identifier:
                raise ApiError(409, "chat_inactive", "This chat request is no longer running.")
            self.active_stream[1].set()
        return {"cancellation_requested": True}

    def settings(self):
        result = {
            "presence": "hybrid", "avatar": "none", "endpoint": llm.OLLAMA_URL, "model": llm.MODEL,
            "stt_model": os.environ.get("JARVIS_STT_MODEL_DIR", ""),
            "observation": "off", "observation_excluded_apps": "",
        }
        with closing(self.connect()) as db:
            result.update(dict(db.execute("SELECT name, value FROM settings")))
        return result

    def update_settings(self, body):
        if (not body or set(body) - {
                "presence", "avatar", "endpoint", "model", "stt_model", "observation", "observation_excluded_apps",
            }
                or any(not isinstance(value, str) for value in body.values())
                or ("presence" in body and body["presence"] not in MODES)
                or ("avatar" in body and body["avatar"] not in AVATARS)
                or ("observation" in body and body["observation"] not in {"off", "observe_only", "assist"})):
            raise ApiError(400, "invalid_input", "Choose supported desktop settings.")
        current = self.settings() | body
        model = text_field(current, "model", 160)
        endpoint = text_field(current, "endpoint", 128).rstrip("/")
        if model.casefold().endswith(("-cloud", ":cloud")):
            raise ApiError(400, "invalid_model", "Choose an installed, local Ollama model.")
        try:
            with llm.configured_provider(endpoint, model):
                llm.loopback_endpoint()
        except llm.OllamaError as exc:
            raise ApiError(400, exc.code, str(exc)) from exc
        stt_model = current["stt_model"].strip().strip('"')
        path = Path(stt_model)
        if "stt_model" in body and stt_model and (
            len(stt_model) > 1024 or not path.is_absolute() or path.drive.startswith(chr(92) * 2) or not path.is_dir()
        ):
            raise ApiError(400, "invalid_stt_model", "Choose an existing local Whisper model folder.")
        normalized = {"model": model, "endpoint": endpoint, "stt_model": stt_model}
        if "observation_excluded_apps" in body:
            excluded = body["observation_excluded_apps"]
            if len(excluded) > 3000:
                raise ApiError(400, "invalid_input", "The exclusion list is too long.")
            normalized["observation_excluded_apps"] = normalize_exclusions(excluded)
        body = {name: normalized.get(name, value) for name, value in body.items()}
        with closing(self.connect()) as db, db:
            db.executemany("INSERT OR REPLACE INTO settings(name, value) VALUES (?, ?)", body.items())
        if {"observation", "observation_excluded_apps"} & body.keys():
            with self.approval_lock:
                self.editor_approval = None
                if self.active_editor_action:
                    self.active_editor_action.set()
        return self.settings()

    def provider(self):
        current = self.settings()
        return llm.configured_provider(current["endpoint"], current["model"])

    def ollama_status(self):
        with self.provider():
            _, model = llm.active_settings()
            try:
                llm.check_model()
            except llm.OllamaError as exc:
                return {"state": exc.code, "message": str(exc), "model": model}
            return {"state": "ready", "message": "Ollama is ready.", "model": model}

    @staticmethod
    def require_tools():
        if not tools_enabled():
            raise ApiError(403, "tools_disabled", "Chat-only mode is enabled.")

    def run_tool(self, body):
        self.require_tools()
        name = text_field(body, "name", 40)
        registry = {
            "system_info": (system_info, 0),
            "ollama_status": (self.ollama_status, 0),
            "memory_count": (self.memory_count, 0),
            "open_app": (open_app, 64),
            "web_search": (web_search, 256),
            "read_document": (read_document, 4096),
            "observe_window": (self.observe_window, 124),
        }
        if name not in registry:
            raise ApiError(404, "unknown_tool", "Tool is not registered for the desktop.")
        operation, limit = registry[name]
        exact_fields(body, {"name", "argument"} if limit else {"name"})
        try:
            result = operation(text_field(body, "argument", limit)) if limit else operation()
        except PermissionError as exc:
            raise ApiError(403, "tool_denied", "Tool access was denied by the local policy.") from exc
        except FileNotFoundError as exc:
            raise ApiError(404, "tool_input_missing", "The local document or application was not found.") from exc
        LOGGER.info("Desktop tool completed: %s", name)
        return {"name": name, "result": result}

    def observe_window(self, executable):
        settings = self.settings()
        if settings["observation"] not in {"observe_only", "assist"}:
            raise ApiError(403, "observation_disabled", "Enable screen observation in Settings first.")
        try:
            observation = self.observer.capture(executable, settings["observation_excluded_apps"])
        except ObservationError as exc:
            LOGGER.info("Desktop observation stopped: %s", exc.code)
            raise ApiError(exc.status, exc.code, str(exc)) from exc

        self.require_tools()
        current = self.settings()
        if any(current[key] != settings[key] for key in ("observation", "observation_excluded_apps")):
            raise ApiError(409, "observation_scope_changed", "Observation permissions changed. Start a new capture.")
        return observation

    def require_editor_scope(self):
        self.require_tools()
        settings = self.settings()
        if (settings["observation"] != "assist"
                or INPUT_APP in settings["observation_excluded_apps"].split(",")):
            raise ApiError(403, "editor_denied", "Supervised Notepad input is disabled.")

    def editor_target(self, capture_id, consume=False):
        try:
            window, editor = self.observer.editor_target(capture_id, consume=consume)
        except ObservationError as exc:
            raise ApiError(exc.status, exc.code, str(exc)) from exc
        if window.executable != INPUT_APP:
            raise ApiError(403, "editor_denied", "Choose a native Notepad editor.")
        return window, editor

    def propose_editor_action(self, body):
        exact_fields(body, {"capture_id", "action", "text"})
        capture_id = text_field(body, "capture_id", 24)
        kind = body["action"]
        if kind in ("append_note", "delegated_append"):
            caret = "ensure_end" if kind == "delegated_append" else "press_end"
            steps = (EditorAction(caret), EditorAction.parse("type_text", body["text"]))
        else:
            steps = (EditorAction.parse(kind, body["text"]),)
        with self.approval_lock:
            self.require_editor_scope()
            window, _ = self.editor_target(capture_id)
            if self.active_editor_action:
                raise ApiError(409, "editor_busy", "A supervised action is already running.")
            deadline = time.monotonic() + 25
            token = secrets.token_urlsafe(24)
            self.editor_approval = (token, deadline, capture_id, steps)
        LOGGER.info("Desktop editor action proposed: %s", kind)
        proposal = {
            "token": token, "expires_in": 25, "action": kind, "text": steps[-1].text,
            "window": window.title or window.executable,
        }
        if kind == "delegated_append":
            proposal["scope"] = {
                "mode": "delegated_scoped", "application": INPUT_APP,
                "duration_seconds": EDITOR_WORKFLOW_SECONDS,
            }
        return proposal

    def respond_editor_action(self, body):
        exact_fields(body, {"token", "approved"})
        token = text_field(body, "token", 80)
        if type(body["approved"]) is not bool:
            raise ApiError(400, "invalid_input", "Approval must be a boolean.")
        with self.approval_lock:
            approval = self.editor_approval
            if not approval or not secrets.compare_digest(approval[0], token):
                raise ApiError(409, "approval_expired", "Prepare a new editor action.")
            self.editor_approval = None
            _, deadline, capture_id, steps = approval
            if not body["approved"]:
                return {"state": "declined"}
            if deadline <= time.monotonic():
                raise ApiError(409, "approval_expired", "Prepare a new editor action.")
            self.require_editor_scope()
            if self.active_editor_action:
                raise ApiError(409, "editor_busy", "A supervised action is already running.")
            window, editor = self.editor_target(capture_id, consume=True)
            if len(steps) > 1:
                return self.start_steps(steps, editor=(window, editor))
            action = steps[0]
            stop = threading.Event()
            self.active_editor_action = stop
        try:
            result = WindowsEditor(window, editor, stop).run(action)
        except ObservationError as exc:
            LOGGER.info("Desktop editor action stopped: %s %s", action.kind, exc.code)
            raise ApiError(exc.status, exc.code, str(exc)) from exc
        finally:
            with self.approval_lock:
                self.active_editor_action = None
        LOGGER.info("Desktop editor action verified: %s", action.kind)
        return result

    def stop_editor_action(self, body):
        exact_fields(body, set())
        self.require_tools()
        with self.approval_lock:
            self.editor_approval = None
            if self.active_editor_action:
                self.active_editor_action.set()
        return {"cancellation_requested": True}

    def recall(self, prompt):
        """Give the local model saved memories, except in chat-only mode."""
        if not tools_enabled():
            return []
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT content, created_at FROM desktop_memories ORDER BY id DESC LIMIT ?", (MAX_RECALL_ROWS,)
            ).fetchall()
        return memory_context(rows[::-1], prompt)

    def memory_count(self):
        with closing(self.connect()) as db:
            count = db.execute("SELECT COUNT(*) FROM desktop_memories").fetchone()[0]
        return {"message": f"{count} saved memories."}

    def memories(self):
        self.require_tools()
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                "SELECT id, content, created_at FROM desktop_memories ORDER BY id DESC LIMIT 50"
            )]

    def remember(self, body):
        self.require_tools()
        exact_fields(body, {"content"})
        content = text_field(body, "content", 4096)
        with closing(self.connect()) as db, db:
            identifier = db.execute(
                "INSERT INTO desktop_memories(content) VALUES (?)", (content,)
            ).lastrowid
        return {"id": identifier}

    def memory_page(self, body):
        self.require_tools()
        exact_fields(body, {"before"})
        before = body["before"]
        if type(before) is not int or not 0 < before < 2**63:
            raise ApiError(400, "invalid_input", "Enter a valid memory cursor.")
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                "SELECT id, content, created_at FROM desktop_memories "
                "WHERE id < ? ORDER BY id DESC LIMIT 50", (before,)
            )]

    def import_memories(self, body):
        self.require_tools()
        try:
            records = validate_export(body)
        except ValueError as exc:
            raise ApiError(400, "invalid_memory_export", str(exc)) from exc

        imported = 0
        with closing(self.connect()) as db, db:
            for row in records:
                _, content, created_at = row
                canonical = json.dumps(row, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                fingerprint = hashlib.sha256(canonical).hexdigest()
                inserted = db.execute(
                    "INSERT INTO imported_cli_memories(fingerprint) VALUES (?) ON CONFLICT DO NOTHING",
                    (fingerprint,),
                ).rowcount
                if inserted:
                    db.execute(
                        "INSERT INTO desktop_memories(content, created_at) VALUES (?, ?)",
                        (content, created_at),
                    )
                    imported += 1
        return {"imported": imported, "skipped": len(records) - imported}

    def request_removal(self, body):
        self.require_tools()
        exact_fields(body, {"id"})
        identifier = body["id"]
        if type(identifier) is not int or not 0 < identifier < 2**63:
            raise ApiError(400, "invalid_input", "Enter a valid memory ID.")
        with closing(self.connect()) as db:
            row = db.execute("SELECT content FROM desktop_memories WHERE id = ?", (identifier,)).fetchone()
        if row is None:
            raise ApiError(404, "memory_missing", "Memory was not found.")
        token = secrets.token_urlsafe(24)
        now = time.monotonic()
        with self.approval_lock:
            self.approvals = {k: value for k, value in self.approvals.items() if value[0] > now}
            if len(self.approvals) >= 32:
                raise ApiError(429, "too_many_approvals", "Wait for outstanding approvals to expire.")
            self.approvals[token] = (now + 60, identifier, row[0])
        return {"token": token, "content": row[0], "id": identifier, "expires_in": 60}

    def confirm_removal(self, body):
        self.require_tools()
        exact_fields(body, {"token", "approved"})
        token = text_field(body, "token", 80)
        if type(body["approved"]) is not bool:
            raise ApiError(400, "invalid_input", "Approval must be a boolean.")
        with self.approval_lock:
            approval = self.approvals.pop(token, None)
        if approval is None or approval[0] <= time.monotonic():
            raise ApiError(409, "approval_expired", "Request a new approval.")
        if not body["approved"]:
            LOGGER.info("Desktop memory deletion rejected: id=%d", approval[1])
            return {"deleted": False}
        with closing(self.connect()) as db, db:
            deleted = db.execute(
                "DELETE FROM desktop_memories WHERE id = ? AND content = ?", approval[1:]
            ).rowcount == 1
        LOGGER.info("Desktop memory deletion outcome: id=%d deleted=%s", approval[1], deleted)
        return {"deleted": deleted}

    def transcribe(self, body):
        exact_fields(body, {"audio"})
        try:
            return {"text": self.transcriber.transcribe(body["audio"], self.settings()["stt_model"])}
        except VoiceError as exc:
            raise ApiError(422, "voice_unavailable", str(exc)) from exc

    def task_history(self):
        self.require_tools()
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                "SELECT id, status, results, created_at FROM tasks ORDER BY rowid DESC LIMIT 20"
            ).fetchall()
        return [dict(row, results=json.loads(row["results"])) for row in rows]

    def plan_task(self, body):
        self.require_tools()
        exact_fields(body, {"goal"})
        goal = text_field(body, "goal", 240)
        prompt = (
            "Return only a JSON object with one key steps. Its value must be a list of up to three "
            "distinct read-only operation names. Available names: system_info (system resource overview), "
            "ollama_status (local Ollama readiness), memory_count (number of saved memories). "
            "If the request cannot be handled by these operations, return empty steps. "
            f"User request: {json.dumps(goal, ensure_ascii=False)}"
        )
        if not self.chat_lock.acquire(blocking=False):
            raise ApiError(409, "busy", "Wait for the current chat request.")
        try:
            with self.provider():
                raw_plan = llm.chat([{"role": "user", "content": prompt}])
        finally:
            self.chat_lock.release()

        try:
            plan = json.loads(raw_plan)
        except (ValueError, RecursionError) as exc:
            raise ApiError(422, "invalid_plan", "The model could not produce a supported plan.") from exc
        if not isinstance(plan, dict) or set(plan) != {"steps"} or not isinstance(plan["steps"], list):
            raise ApiError(422, "invalid_plan", "The model could not produce a supported plan.")
        steps = plan["steps"]
        if (not 1 <= len(steps) <= len(WORKFLOW_TOOLS)
                or any(not isinstance(step, str) or step not in WORKFLOW_TOOLS for step in steps)
                or len(set(steps)) != len(steps)):
            raise ApiError(422, "invalid_plan", "The request cannot be handled by the available workflow tools.")

        token = secrets.token_urlsafe(24)
        now = time.monotonic()
        with self.approval_lock:
            self.workflow_approvals = {
                key: value for key, value in self.workflow_approvals.items() if value[0] > now
            }
            if len(self.workflow_approvals) >= 16:
                raise ApiError(429, "too_many_approvals", "Wait for outstanding workflow approvals to expire.")
            self.workflow_approvals[token] = (now + 60, tuple(steps))
        return {"token": token, "steps": steps, "expires_in": 60}

    def confirm_plan(self, body):
        self.require_tools()
        exact_fields(body, {"token", "approved"})
        token = text_field(body, "token", 80)
        if type(body["approved"]) is not bool:
            raise ApiError(400, "invalid_input", "Approval must be a boolean.")
        with self.approval_lock:
            plan = self.workflow_approvals.pop(token, None)
        if plan is None or plan[0] <= time.monotonic():
            raise ApiError(409, "approval_expired", "Create a new workflow plan.")
        if not body["approved"]:
            return {"started": False}
        return self.start_steps(plan[1])

    def start_task(self, body):
        self.require_tools()
        exact_fields(body, {"name"})
        if body["name"] != "diagnostics":
            raise ApiError(404, "unknown_workflow", "Choose the diagnostics workflow.")
        return self.start_steps(("system_info", "ollama_status"))

    def start_steps(self, steps, editor=None):
        with self.task_lock:
            if self.active_task:
                raise ApiError(409, "busy", "A workflow is already running.")
            identifier = secrets.token_hex(12)
            stop = threading.Event()
            with closing(self.connect()) as db, db:
                db.execute("INSERT INTO tasks(id, status, results) VALUES (?, 'running', '[]')", (identifier,))
            self.active_task = (identifier, stop)
            if editor is not None:
                self.active_editor_action = stop
            threading.Thread(target=self.execute_task, args=(identifier, stop, steps, editor), daemon=True).start()
        LOGGER.info("Desktop workflow started: id=%s", identifier)
        return {"id": identifier}

    def execute_task(self, identifier, stop, steps, editor=None):
        results = []
        status = "completed"
        deadline = time.monotonic() + EDITOR_WORKFLOW_SECONDS

        def update(state):
            with closing(self.connect()) as db, db:
                db.execute(
                    "UPDATE tasks SET status = ?, results = ? WHERE id = ?",
                    (state, json.dumps(results), identifier),
                )

        try:
            for step in steps:
                if stop.is_set():
                    break
                if editor is None:
                    results.append(self.run_tool({"name": step}))
                else:
                    self.require_editor_scope()
                    window, handle = editor
                    result = WindowsEditor(window, handle, stop, deadline=deadline).run(step)
                    results.append({"name": step.kind, "result": result})
                update("running")
            if stop.is_set():
                status = "cancelled"
        except (ApiError, ObservationError, OSError, sqlite3.Error) as exc:
            LOGGER.warning("Desktop workflow failed: id=%s", identifier)
            status = "failed"
            if editor is not None:
                results.append({
                    "name": step.kind, "result": {"state": "failed", "code": getattr(exc, "code", "editor_failed")},
                })
        finally:
            try:
                with self.task_lock:
                    try:
                        update("cancelled" if stop.is_set() else status)
                    finally:
                        self.active_task = None
            finally:
                if editor is not None:
                    with self.approval_lock:
                        if self.active_editor_action is stop:
                            self.active_editor_action = None

    def stop_task(self, body):
        self.require_tools()
        exact_fields(body, {"id"})
        identifier = text_field(body, "id", 48)
        with self.task_lock:
            if not self.active_task or self.active_task[0] != identifier:
                raise ApiError(409, "task_inactive", "This workflow is no longer running.")
            self.active_task[1].set()
        return {"cancellation_requested": True}


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(12)
        super().setup()

    def log_message(self, *_args):
        # Avoid standard access logs, which may include untrusted URL content.
        pass

    def respond(self, status, body):
        payload = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(payload)

    def read_json(self):
        length = self.headers.get("Content-Length", "")
        if not length.isascii() or not length.isdecimal() or len(length) > 7:
            raise ApiError(400, "invalid_body", "JSON request size is required.")
        limit = {"/voice/transcribe": MAX_VOICE_BODY, "/memories/import": MAX_EXPORT_BYTES}.get(
            self.path, MAX_BODY
        )
        if int(length) > limit:
            raise ApiError(413, "body_too_large", "Request is too large.")
        if self.headers.get_content_type() != "application/json" or self.headers.get("Transfer-Encoding"):
            raise ApiError(415, "invalid_body", "Send a JSON request.")
        try:
            value = json.loads(self.rfile.read(int(length)))
        except (ValueError, UnicodeError, RecursionError) as exc:
            raise ApiError(400, "invalid_json", "Send valid JSON.") from exc
        if not isinstance(value, dict):
            raise ApiError(400, "invalid_json", "Request must be an object.")
        return value

    @staticmethod
    def health():
        return {
            "backend": "ready", "api_version": 1, "tools_enabled": tools_enabled(),
        }

    def authenticate(self):
        if self.headers.get("Origin") is not None or not secrets.compare_digest(
            self.headers.get("Authorization", "").encode("utf-8"), self.server.authorization
        ):
            raise ApiError(401, "unauthorized", "Desktop session authentication required.")

    def stream_chat(self):
        started = False
        sequence = 0
        identifier = None

        def send(event, data):
            nonlocal started, sequence
            if not started:
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                started = True
            sequence += 1
            payload = {
                "version": 1, "id": identifier, "sequence": sequence, "event": event,
                "timestamp": datetime.now(UTC).isoformat(), **data,
            }
            self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
            self.wfile.flush()

        try:
            self.authenticate()
            body = self.read_json()
            identifier = text_field(body, "id", 64)
            self.server.core.streaming_chat(body, send)
        except (ApiError, llm.OllamaError, sqlite3.Error) as exc:
            code = getattr(exc, "code", "operation_failed")
            message = str(exc) if isinstance(exc, (ApiError, llm.OllamaError)) else "Local storage unavailable."
            try:
                if started:
                    send("error", {"code": code, "message": message})
                else:
                    self.respond(getattr(exc, "status", 502), {"ok": False, "code": code, "message": message})
            except (ConnectionError, TimeoutError):
                return
        except (ConnectionError, TimeoutError):
            return

    def dispatch(self, method):
        try:
            self.authenticate()
            core = self.server.core
            get = {
                "/health": self.health,
                "/ollama": core.ollama_status,
                "/history": core.history,
                "/settings": core.settings,
                "/memories": core.memories,
                "/tasks": core.task_history,
            }
            post = {
                "/chat": core.chat,
                "/chat/cancel": core.cancel_chat,
                "/settings": core.update_settings,
                "/tools": core.run_tool,
                "/memories": core.remember,
                "/memories/import": core.import_memories,
                "/memories/page": core.memory_page,
                "/approvals/memory": core.request_removal,
                "/approvals/respond": core.confirm_removal,
                "/approvals/editor": core.propose_editor_action,
                "/approvals/editor/respond": core.respond_editor_action,
                "/computer-use/stop": core.stop_editor_action,
                "/tasks": core.start_task,
                "/tasks/cancel": core.stop_task,
                "/tasks/plan": core.plan_task,
                "/tasks/approve": core.confirm_plan,
                "/voice/transcribe": core.transcribe,
            }
            operation = (get if method == "GET" else post).get(self.path)
            if operation is None:
                raise ApiError(404, "not_found", "Route was not found.")
            result = operation() if method == "GET" else operation(self.read_json())
            response = 200, {"ok": True, "data": result}
        except ApiError as exc:
            response = exc.status, {"ok": False, "code": exc.code, "message": str(exc)}
        except llm.OllamaError as exc:
            response = 502, {"ok": False, "code": exc.code, "message": str(exc)}
        except ValueError as exc:
            response = 400, {"ok": False, "code": "invalid_input", "message": str(exc)}
        except (OSError, sqlite3.Error):
            LOGGER.warning("Desktop request failed: %s", method)
            response = 500, {"ok": False, "code": "operation_failed", "message": "Local operation failed."}
        try:
            self.respond(*response)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        if self.path == "/chat/stream":
            self.stream_chat()
        else:
            self.dispatch("POST")


class DesktopServer(ThreadingHTTPServer):
    def __init__(self, core, token, port=0):
        if not token or len(token) < 32:
            raise ValueError("A desktop session token is required.")
        self.core = core
        self.authorization = f"Bearer {token}".encode()
        self.slots = threading.BoundedSemaphore(12)
        super().__init__(("127.0.0.1", port), Handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def main():
    logging.basicConfig(level=logging.INFO)
    directory = os.environ.get("JARVIS_DESKTOP_DATA")
    token = os.environ.pop("JARVIS_DESKTOP_TOKEN", "")
    if not directory or not Path(directory).is_absolute() or len(token) < 32:
        print("Start this backend from the JARVIS desktop shell.", file=sys.stderr)
        return 2
    check_voice = os.environ.pop("JARVIS_TEST_VOICE_RUNTIME", "") == "1"
    with DesktopServer(DesktopCore(Path(directory)), token) as server:
        print(json.dumps({"port": server.server_port, "api_version": 1}), flush=True)
        # Reserve stdout for the Rust startup handshake. Native audio libraries may print
        # diagnostics directly to the file descriptor during optional initialization.
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        if check_voice:
            from faster_whisper import WhisperModel

            if not callable(WhisperModel):
                return 2
        server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
