import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from jarvis import llm
from jarvis.computer_use import ObservationError, Window
from jarvis.desktop import DesktopCore, DesktopServer
from jarvis.memory import Memory
from jarvis.memory_transfer import export_memories
from jarvis.recall import MAX_CONTEXT_CHARS, memory_context
from jarvis.voice import Transcriber, VoiceError


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"JARVIS_TOOLS_ENABLED": "true"}))
        self.core = DesktopCore(self.directory)
        self.token = "nonsecret-local-test-session-token"
        self.server = DesktopServer(self.core, self.token)
        self.addCleanup(self.server.server_close)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02})
        self.thread.start()
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)

    def call(self, path, body=None, *, token=True, origin=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)
        self.addCleanup(connection.close)
        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {self.token}"
        if origin:
            headers["Origin"] = origin
        if body is not None:
            headers["Content-Type"] = "application/json"
        connection.request("GET" if body is None else "POST", path,
                           None if body is None else json.dumps(body), headers)
        response = connection.getresponse()
        return response.status, json.load(response)

    def test_requires_session_token_and_rejects_browser_origins(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.call("/health", token=False)[0], 401)
        self.assertEqual(self.call("/health", origin="https://example.com")[0], 401)
        self.assertEqual(self.call("/health"), (
            200, {"ok": True, "data": {"api_version": 1, "backend": "ready", "tools_enabled": True}},
        ))

    def test_window_observation_uses_existing_desktop_permissions(self):
        request = {"name": "observe_window", "argument": "notepad.exe"}
        self.assertEqual(self.call("/tools", request, token=False)[0], 401)
        self.assertEqual(self.call("/tools", request)[1]["code"], "observation_disabled")
        self.assertEqual(self.call("/settings", {"observation": "delegated"})[0], 400)
        self.assertEqual(self.call("/settings", {"observation": "observe_only"})[0], 200)
        self.assertEqual(
            self.call("/settings", {"observation_excluded_apps": "Chrome.exe"})[1]["data"][
                "observation_excluded_apps"
            ],
            "chrome.exe",
        )
        with patch.object(self.core.observer, "capture", return_value={"capture_id": "demo"}) as capture:
            self.assertEqual(self.call("/tools", request)[1]["data"]["result"], {"capture_id": "demo"})
            capture.assert_called_once_with("notepad.exe", "chrome.exe")
        self.assertEqual(self.call("/tools", request | {"argument": "chrome.exe"})[1]["code"], "excluded_app")
        with patch.dict(os.environ, {"JARVIS_TOOLS_ENABLED": "false"}):
            self.assertEqual(self.call("/tools", request)[1]["code"], "tools_disabled")
        with patch("jarvis.desktop.llm.chat", return_value='{"steps":["observe_window"]}'):
            self.assertEqual(self.call("/tasks/plan", {"goal": "Observe"})[0], 422)

    def test_editor_approval_is_scoped_revocable_and_single_use(self):
        window = Window(1, 10, "notepad.exe", "Confirmed editor", (0, 0, 800, 600), "Monitor", 1920, 1080, 96)
        request = {"capture_id": "capture", "action": "type_text", "text": "Xin chào"}
        self.assertEqual(self.call("/approvals/editor", request, token=False)[0], 401)
        self.assertEqual(self.call("/approvals/editor", request)[1]["code"], "editor_denied")
        self.assertEqual(self.call("/settings", {"observation": "assist"})[0], 200)
        with (patch.object(self.core.observer, "editor_target", return_value=(window, 10)) as target,
              patch("jarvis.desktop.WindowsEditor") as editor):
            editor.return_value.run.return_value = {"state": "verified"}
            proposal = self.call("/approvals/editor", request)[1]["data"]
            self.assertEqual(proposal["text"], "Xin chào")
            denied = {"token": proposal["token"], "approved": False}
            self.assertEqual(self.call("/approvals/editor/respond", denied)[1]["data"]["state"], "declined")
            editor.assert_not_called()
            self.assertEqual(self.call("/approvals/editor/respond", denied | {"approved": True})[0], 409)

            proposal = self.call("/approvals/editor", request)[1]["data"]
            approval = {"token": proposal["token"], "approved": True}
            self.assertEqual(self.call("/approvals/editor/respond", approval)[1]["data"]["state"], "verified")
            self.assertEqual(editor.return_value.run.call_args.args[0].text, "Xin chào")
            target.assert_called_with("capture", consume=True)
            self.assertEqual(self.call("/approvals/editor/respond", approval)[0], 409)

            proposal = self.call("/approvals/editor", request)[1]["data"]
            self.assertEqual(self.call("/computer-use/stop", {})[0], 200)
            self.assertEqual(
                self.call("/approvals/editor/respond", {"token": proposal["token"], "approved": True})[0], 409,
            )
            self.assertEqual(editor.call_count, 1)

    def test_editor_workflow_uses_verified_checkpoints_and_shared_history(self):
        window = Window(1, 10, "notepad.exe", "Editor", (0, 0, 800, 600), "Monitor", 1920, 1080, 96)
        request = {"capture_id": "capture", "action": "append_note", "text": "Transient text"}
        self.assertEqual(self.call("/settings", {"observation": "assist"})[0], 200)

        def await_task(identifier):
            for _ in range(100):
                entry = next(row for row in self.call("/tasks")[1]["data"] if row["id"] == identifier)
                if entry["status"] != "running":
                    return entry
                time.sleep(0.02)
            self.fail("The editor workflow did not reach a terminal state.")

        def start():
            proposal = self.call("/approvals/editor", request)[1]["data"]
            return self.call("/approvals/editor/respond", {"token": proposal["token"], "approved": True})[1]["data"]["id"]

        with (patch.object(self.core.observer, "editor_target", return_value=(window, 10)),
              patch("jarvis.desktop.WindowsEditor") as editor):
            editor.return_value.run.side_effect = lambda action: {"state": "verified", "action": action.kind}
            result = await_task(start())
            self.assertEqual(result["status"], "completed")
            self.assertEqual([step["name"] for step in result["results"]], ["press_end", "type_text"])
            self.assertNotIn("Transient text", json.dumps(result))
            self.assertEqual(editor.return_value.run.call_args_list[1].args[0].text, "Transient text")
            # Wait for the runner's approval-slot cleanup before a second workflow.
            for _ in range(100):
                if self.core.active_editor_action is None:
                    break
                time.sleep(0.01)
            editor.return_value.run.reset_mock()
            editor.return_value.run.side_effect = ObservationError(409, "focus_lost", "Editor lost focus.")
            result = await_task(start())
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["results"], [
                {"name": "press_end", "result": {"state": "failed", "code": "focus_lost"}},
            ])
            self.assertEqual(editor.return_value.run.call_count, 1)

    def test_delegated_notepad_action_grants_only_the_reviewed_workflow(self):
        window = Window(1, 10, "notepad.exe", "Note", (0, 0, 800, 600), "Monitor", 1920, 1080, 96)
        request = {"capture_id": "capture", "action": "delegated_append", "text": "Approved note"}
        decision = "/approvals/editor/respond"
        self.assertEqual(self.call("/settings", {"observation": "observe_only"})[0], 200)
        self.assertEqual(self.call("/approvals/editor", request)[0], 403)
        self.assertEqual(self.call("/settings", {"observation": "assist"})[0], 200)

        with (patch.object(self.core.observer, "editor_target", return_value=(window, 10)) as target,
              patch.object(self.core, "start_steps", return_value={"id": "task"}) as start):
            self.assertEqual(self.call("/approvals/editor", request | {"action": "ensure_end"})[0], 400)
            proposal = self.call("/approvals/editor", request)[1]["data"]
            self.assertEqual(proposal["scope"], {
                "mode": "delegated_scoped", "application": "notepad.exe", "duration_seconds": 15,
            })
            self.assertEqual(proposal["text"], "Approved note")
            start.assert_not_called()
            approval = {"token": proposal["token"], "approved": True}
            self.assertEqual(self.call(decision, approval | {"text": "Different"})[0], 400)
            self.assertEqual(self.call(decision, approval)[1]["data"], {"id": "task"})
            steps = start.call_args.args[0]
            self.assertEqual([(step.kind, step.text) for step in steps], [
                ("ensure_end", ""), ("type_text", "Approved note"),
            ])
            self.assertEqual(start.call_args.kwargs, {"editor": (window, 10)})
            target.assert_called_with("capture", consume=True)
            self.assertEqual(self.call(decision, approval)[0], 409)
            start.assert_called_once()

    def test_cli_memory_export_and_import(self):
        source = self.directory / "cli.sqlite3"
        output = self.directory / "memories.json"
        cli = Memory(source)
        for _ in range(51):
            cli.save("Ghi nhớ tiếng Việt 📝")
        self.assertEqual(export_memories(output, source), 51)
        with self.assertRaises(FileExistsError):
            export_memories(output, source)
        document = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(self.call("/memories/import", document, token=False)[0], 401)
        with patch.dict(os.environ, {"JARVIS_TOOLS_ENABLED": "false"}):
            self.assertEqual(self.call("/memories/import", document)[0], 403)
        invalid = {**document, "memories": [*document["memories"], {"id": "52"}]}
        self.assertEqual(self.call("/memories/import", invalid)[0], 400)
        self.assertEqual(self.call("/memories")[1]["data"], [])
        self.assertEqual(self.call("/memories/import", document)[1]["data"], {"imported": 51, "skipped": 0})
        newest = self.call("/memories")[1]["data"]
        self.assertEqual(len(newest), 50)
        oldest = self.call("/memories/page", {"before": newest[-1]["id"]})[1]["data"]
        self.assertEqual(oldest, [{
            "id": 1, "content": "Ghi nhớ tiếng Việt 📝", "created_at": document["memories"][0]["created_at"],
        }])
        approval = self.call("/approvals/memory", {"id": 1})[1]["data"]["token"]
        self.assertEqual(self.call("/approvals/respond", {"token": approval, "approved": True})[0], 200)
        reopened = DesktopCore(self.directory)
        self.assertEqual(reopened.import_memories(document), {"imported": 0, "skipped": 51})
        self.assertEqual(len(reopened.memories()), 50)

    def test_settings_persist_and_use_specific_local_provider(self):
        self.assertEqual(self.call("/settings", {"endpoint": "http://example.com"})[0], 400)
        self.assertEqual(self.call("/settings", {"avatar": []})[0], 400)
        self.assertEqual(self.call("/settings", {
            "endpoint": "http://127.0.0.1:11436", "model": "example", "presence": "tray", "avatar": "2d",
        })[0], 200)
        settings = DesktopCore(self.directory).settings()
        self.assertEqual(settings["presence"], "tray")
        self.assertEqual(settings["avatar"], "2d")
        with patch("jarvis.desktop.llm.check_model", side_effect=lambda: self.assertEqual(
            llm.active_settings(), ("http://127.0.0.1:11436", "example")
        )):
            self.assertEqual(self.call("/ollama")[1]["data"]["state"], "ready")

    def test_chat_only_exposes_text_and_persists_successful_turn(self):
        with patch("jarvis.assistant.chat", return_value="response") as model:
            self.assertEqual(self.call("/chat", {"text": "open notepad"})[1]["data"], {"answer": "response"})
            self.assertEqual(model.call_args.args[0][-1]["content"], "open notepad")
        with patch("jarvis.assistant.chat", side_effect=llm.OllamaError(
            llm.OllamaErrorCode.UNREACHABLE, "offline",
        )):
            self.assertEqual(self.call("/chat", {"text": "Failed turn"})[0], 502)
        self.assertEqual(DesktopCore(self.directory).history(), [
            {"role": "user", "content": "open notepad"}, {"role": "assistant", "content": "response"},
        ])
        self.assertEqual(self.call("/chat", {"text": "a" * 100_000})[0], 413)

    def open_stream(self, identifier):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)
        self.addCleanup(connection.close)
        connection.request("POST", "/chat/stream", json.dumps({"id": identifier, "text": "Xin chào"}), {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.token}",
        })
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers["Content-Type"], "application/x-ndjson")
        return response

    def test_chat_stream_delivers_ordered_events_and_persists_completion(self):
        with patch("jarvis.desktop.llm.stream_chat", return_value=iter(("Xin ", "chào"))):
            response = self.open_stream("test-stream")
            events = list(map(json.loads, response))
        self.assertEqual([event["event"] for event in events], ["accepted", "delta", "delta", "completed"])
        self.assertEqual([event["sequence"] for event in events], [1, 2, 3, 4])
        self.assertEqual(events[-1]["answer"], "Xin chào")
        self.assertEqual(self.core.history()[-1]["content"], "Xin chào")

    def test_chat_receives_saved_memories_without_storing_them_in_history(self):
        first = self.call("/memories", {"content": "Mèo của tôi tên Miso"})[1]["data"]["id"]

        def ask():
            with patch("jarvis.desktop.llm.stream_chat", return_value=iter(("Miso",))) as stream:
                list(self.open_stream("test-recall"))
            return stream.call_args.args[0]

        sent = ask()
        self.assertEqual([item["role"] for item in sent], ["system", "user"])
        self.assertIn("Miso", sent[0]["content"])
        self.assertEqual([item["role"] for item in self.core.history()], ["user", "assistant"])
        with patch("jarvis.assistant.chat", return_value="Miso") as chat:
            self.assertEqual(self.call("/chat", {"text": "Mèo tôi tên gì?"})[0], 200)
        self.assertIn("Miso", chat.call_args.args[0][0]["content"])
        self.assertNotIn("system", [item["role"] for item in self.core.history()])
        with patch.dict(os.environ, {"JARVIS_TOOLS_ENABLED": "false"}):
            self.assertNotIn("system", [item["role"] for item in ask()])
        token = self.call("/approvals/memory", {"id": first})[1]["data"]["token"]
        self.call("/approvals/respond", {"token": token, "approved": True})
        self.assertNotIn("system", [item["role"] for item in ask()])

    def test_memory_context_is_bounded_and_prefers_related_notes(self):
        self.assertEqual(memory_context([], "Xin chào"), [])
        filler = [(f"Việc số {index} của tôi " + "x" * 80, "2026-12-01 00:00:00") for index in range(60)]
        related = ("Mèo của tôi tên Miso", "2026-11-01 00:00:00")
        (message,) = memory_context([related, *filler], "Con MÈO của tôi tên gì?")
        self.assertIn("(2026-11-01) Mèo của tôi tên Miso", message["content"])
        self.assertLess(len(message["content"]), MAX_CONTEXT_CHARS + 500)
        self.assertEqual(memory_context([related, *filler], "weather"), [])
        (message,) = memory_context([("a\nb " + "y" * 5000, "2026-12-01 00:00:00")], "hi")
        self.assertIn("a b y", message["content"])
        self.assertLess(len(message["content"]), 1000)

    def test_cancel_chat_prevents_partial_turn_from_being_persisted(self):
        release = threading.Event()

        def stream(_history, stopped):
            yield "partial"
            if not release.wait(3):
                raise AssertionError("test timed out")
            if not stopped():
                yield "discard"

        with patch("jarvis.desktop.llm.stream_chat", side_effect=stream):
            response = self.open_stream("test-held-stream")
            try:
                self.assertEqual(json.loads(response.readline())["event"], "accepted")
                self.assertEqual(json.loads(response.readline())["event"], "delta")
                self.assertEqual(self.call("/chat/cancel", {"id": "test-held-stream"})[0], 200)
            finally:
                release.set()
            self.assertEqual(json.loads(response.readline())["event"], "cancelled")
        self.assertEqual(self.core.history(), [])

    def test_tools_registry_and_chat_only_mode(self):
        self.assertEqual(self.call("/tools", {"name": "unknown"})[0], 404)
        self.assertIn("CPU", self.call("/tools", {"name": "system_info"})[1]["data"]["result"])
        with patch.dict(os.environ, {"JARVIS_TOOLS_ENABLED": "false"}):
            self.assertEqual(self.call("/tools", {"name": "system_info"})[0], 403)
            self.assertEqual(self.call("/memories", {"content": "Disabled"})[0], 403)
            self.assertEqual(self.call("/tasks", {"name": "diagnostics"})[0], 403)

    def test_file_tool_reads_only_approved_text(self):
        directory = self.directory / "allowed"
        directory.mkdir()
        allowed = directory / "note.txt"
        allowed.write_text("Xin chào", encoding="utf-8")
        outside = self.directory / "outside.txt"
        outside.write_text("outside", encoding="utf-8")
        with patch.dict(os.environ, {"JARVIS_ALLOWED_ROOTS": str(directory)}):
            request = {"name": "read_document", "argument": str(allowed)}
            self.assertEqual(self.call("/tools", request)[1]["data"]["result"], "Xin chào")
            self.assertEqual(self.call("/tools", request | {"argument": str(outside)})[0], 403)
            allowed.write_bytes(b"x" * 65_537)
            self.assertEqual(self.call("/tools", request)[0], 400)

    def test_app_and_web_are_explicit_calls_with_bounded_input(self):
        with patch("jarvis.desktop.open_app", return_value="Requested") as opener:
            self.assertEqual(self.call("/tools", {"name": "open_app", "argument": "notepad"})[0], 200)
            opener.assert_called_once_with("notepad")
        with patch("jarvis.desktop.web_search") as search:
            self.assertEqual(self.call("/tools", {"name": "web_search", "argument": "a" * 257})[0], 400)
            search.assert_not_called()

    def test_memory_approval_is_explicit_one_time_and_expires(self):
        identifier = self.call("/memories", {"content": "Nhớ Po"})[1]["data"]["id"]
        approval = self.call("/approvals/memory", {"id": identifier})[1]["data"]
        self.assertEqual(approval["content"], "Nhớ Po")
        denied = {"token": approval["token"], "approved": False}
        self.assertEqual(self.call("/approvals/respond", denied)[1]["data"], {"deleted": False})
        self.assertEqual(self.call("/approvals/respond", denied | {"approved": True})[0], 409)

        with patch("jarvis.desktop.time.monotonic", return_value=200):
            approval = self.call("/approvals/memory", {"id": identifier})[1]["data"]
        with patch("jarvis.desktop.time.monotonic", return_value=261):
            self.assertEqual(self.call("/approvals/respond", {"token": approval["token"], "approved": True})[0], 409)
        self.assertEqual(len(self.call("/memories")[1]["data"]), 1)
        approval = self.call("/approvals/memory", {"id": identifier})[1]["data"]
        result = self.call("/approvals/respond", {"token": approval["token"], "approved": True})
        self.assertEqual(result[1]["data"], {"deleted": True})
        self.assertEqual(self.call("/memories")[1]["data"], [])

    def test_read_only_workflow_supports_history_and_cancellation(self):
        started, release = threading.Event(), threading.Event()

        def system():
            started.set()
            if not release.wait(3):
                raise OSError("test timed out")
            return "system"

        with patch("jarvis.desktop.system_info", side_effect=system):
            identifier = self.call("/tasks", {"name": "diagnostics"})[1]["data"]["id"]
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(self.call("/tasks", {"name": "diagnostics"})[0], 409)
                self.assertEqual(self.call("/tasks/cancel", {"id": identifier})[0], 200)
            finally:
                release.set()
            for _ in range(50):
                state = self.call("/tasks")[1]["data"][0]
                if state["status"] != "running":
                    break
                time.sleep(0.02)
        self.assertEqual(state["status"], "cancelled")
        self.assertEqual(state["results"], [{"name": "system_info", "result": "system"}])
        self.assertEqual(DesktopCore(self.directory).task_history()[0]["status"], "cancelled")

    def test_model_workflow_requires_approval_and_rejects_unknown_steps(self):
        with patch("jarvis.desktop.llm.chat", return_value='{"steps":["unknown"]}'):
            self.assertEqual(self.call("/tasks/plan", {"goal": "Check the system"})[0], 422)
        with patch("jarvis.desktop.llm.chat", return_value='{"steps":["memory_count"]}'):
            rejected = self.call("/tasks/plan", {"goal": "Count memories"})[1]["data"]
            self.assertEqual(self.call("/tasks")[1]["data"], [])
            self.assertEqual(self.call("/tasks/approve", {
                "token": rejected["token"], "approved": False,
            })[1]["data"], {"started": False})
            self.assertEqual(self.call("/tasks/approve", {
                "token": rejected["token"], "approved": True,
            })[0], 409)
            confirmed = self.call("/tasks/plan", {"goal": "Count memories"})[1]["data"]
            self.assertEqual(self.call("/tasks/approve", {
                "token": confirmed["token"], "approved": True,
            })[0], 200)
        for _ in range(50):
            history = self.call("/tasks")[1]["data"]
            if history[0]["status"] != "running":
                break
            time.sleep(0.02)
        self.assertEqual(history[0]["status"], "completed")
        self.assertEqual(history[0]["results"], [
            {"name": "memory_count", "result": {"message": "0 saved memories."}},
        ])

    def test_voice_settings_use_explicit_local_folder(self):
        self.assertEqual(self.call("/settings", {"stt_model": "relative-folder"})[0], 400)
        model = self.directory / "whisper"
        model.mkdir()
        response = self.call("/settings", {"stt_model": str(model)})
        self.assertEqual(response[1]["data"]["stt_model"], str(model))
        with patch.object(self.core.transcriber, "transcribe", return_value="Xin chào") as transcribe:
            self.assertEqual(self.call("/voice/transcribe", {"audio": "mock"})[1]["data"]["text"], "Xin chào")
            transcribe.assert_called_once_with("mock", str(model))
        self.assertEqual(self.call("/settings", {"stt_model": ""})[0], 200)

    def test_voice_refuses_unsupported_input_without_loading_a_model(self):
        self.assertEqual(self.call("/voice/transcribe", {"audio": "aGVsbG8="})[0], 422)
        with self.assertRaises(VoiceError):
            Transcriber().transcribe("not base64")
        self.assertIsNone(self.core.transcriber.model)


class BackendProcessTests(unittest.TestCase):
    def test_launch_handshake_and_authenticated_health(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        token = "nonsecret-process-smoke-session-token"
        executable = os.environ.get("JARVIS_TEST_PACKAGED_BACKEND")
        command = [executable] if executable else [sys.executable, "-m", "jarvis.desktop"]
        env = dict(os.environ, JARVIS_DESKTOP_DATA=directory, JARVIS_DESKTOP_TOKEN=token)
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env) as process:
            try:
                from concurrent.futures import ThreadPoolExecutor

                with ThreadPoolExecutor(max_workers=1) as executor:
                    ready = executor.submit(process.stdout.readline)
                    try:
                        handshake = json.loads(ready.result(timeout=20))
                    except TimeoutError:
                        process.kill()
                        raise
                self.assertEqual(handshake["api_version"], 1)
                connection = http.client.HTTPConnection("127.0.0.1", handshake["port"], timeout=3)
                try:
                    connection.request("GET", "/health", headers={"Authorization": f"Bearer {token}"})
                    response = connection.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(json.load(response)["data"]["backend"], "ready")
                finally:
                    connection.close()
            finally:
                process.terminate()
                process.communicate(timeout=6)


if __name__ == "__main__":
    unittest.main()
