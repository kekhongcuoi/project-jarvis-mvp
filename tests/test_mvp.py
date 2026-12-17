import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from dotenv import dotenv_values

from jarvis import config, llm, tools
from jarvis.assistant import MAX_CHAT_CHARS, Assistant
from jarvis.memory import Memory


class ConfigTests(unittest.TestCase):
    def test_env_example_has_real_lines_and_windows_paths(self):
        example = dotenv_values(config.ROOT / ".env.example")
        self.assertEqual(example["OLLAMA_MODEL"], "qwen2.5:3b")
        self.assertEqual(example["JARVIS_ALLOWED_ROOTS"].split(";"), [
            r"%USERPROFILE%\Documents", r"%USERPROFILE%\Desktop",
        ])

    @unittest.skipUnless(os.name == "nt", "Requires Windows path handling")
    def test_windows_profile_variable_expands_to_the_allowed_root(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            "USERPROFILE": temp, "JARVIS_ALLOWED_ROOTS": r"%USERPROFILE%\Documents",
        }):
            self.assertEqual(config.roots(), [(Path(temp) / "Documents").resolve()])


class FileToolTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp).resolve() / "allowed"
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, {"JARVIS_ALLOWED_ROOTS": str(self.root)}))
        self.file = self.root / "Báo cáo.txt"
        self.file.write_text("Xin chào", encoding="utf-8")
        self.outside = self.root.parent / "allowed-other"
        self.outside.mkdir()

    def test_list_find_and_read(self):
        self.assertIn("Báo cáo.txt", tools.list_files(str(self.root)))
        self.assertEqual(tools.find_files(str(self.root), "BÁO CÁO"), str(self.file))
        self.assertEqual(tools.find_files(str(self.root), "absent"), "No matching files.")
        self.assertEqual(tools.read_file(str(self.file)), "Xin chào")

    def test_traversal_and_sibling_denied(self):
        for path in (self.outside, self.root / ".." / self.outside.name):
            with self.assertRaises(PermissionError):
                tools.list_files(str(path))

    def test_outside_symlink_denied_and_skipped(self):
        target = self.outside / "private.txt"
        target.write_text("private", encoding="utf-8")
        link = self.root / "private.txt"
        try:
            link.symlink_to(target)
        except OSError as exc:
            self.skipTest(f"Symlink creation failed: {exc}")
        with self.assertRaises(PermissionError):
            tools.read_file(str(link))
        self.assertNotIn(link.name, tools.list_files(str(self.root)))
        self.assertEqual(tools.find_files(str(self.root), "private"), "No matching files.")

    def test_large_and_binary_files_are_rejected(self):
        self.file.write_bytes(b"x" * tools.READ_LIMIT)
        self.assertEqual(len(tools.read_file(str(self.file))), tools.READ_LIMIT)
        self.file.write_bytes(b"x" * (tools.READ_LIMIT + 1))
        self.assertIn("64 KiB", tools.read_file(str(self.file)))
        self.file.write_bytes(b"x\x00y")
        self.assertIn("UTF-8", tools.read_file(str(self.file)))


class OtherToolTests(unittest.TestCase):
    @patch("jarvis.tools.subprocess.Popen")
    def test_app_allowlist_launches_a_fixed_command(self, launch):
        with patch.dict(os.environ, {"JARVIS_ALLOWED_APPS": "notepad"}):
            self.assertIn("outside", tools.open_app("calculator"))
            self.assertIn("outside", tools.open_app("notepad & cmd.exe"))
            launch.assert_not_called()
            self.assertIn("Notepad", tools.open_app("NOTEPAD"))
            (command,), kwargs = launch.call_args
            self.assertEqual(Path(command[0]).name, "notepad.exe")
            self.assertEqual(len(command), 1)
            self.assertEqual(kwargs, {"shell": False})
            if os.name == "nt":
                self.assertTrue(Path(command[0]).is_absolute())

    def test_system_executable_falls_back_to_the_windows_folder(self):
        windows = Path(self.enterContext(tempfile.TemporaryDirectory()))
        system = windows / "System32"
        system.mkdir()
        (system / "notepad.exe").touch()
        (windows / "notepad.exe").touch()
        (windows / "explorer.exe").touch()
        with patch.dict(os.environ, {"SystemRoot": str(windows)}):
            self.assertEqual(tools.system_executable("notepad.exe"), system / "notepad.exe")
            self.assertEqual(tools.system_executable("explorer.exe"), windows / "explorer.exe")
            self.assertEqual(tools.system_executable("missing.exe"), system / "missing.exe")

    @patch("jarvis.tools.webbrowser.open")
    def test_web_query_encoding_and_browser_failure(self, browser):
        browser.return_value = True
        self.assertIn("Opened", tools.web_search("cá & C++"))
        browser.assert_called_once_with("https://www.google.com/search?q=c%C3%A1+%26+C%2B%2B")
        browser.return_value = False
        self.assertIn("Could not open", tools.web_search("query"))

    def test_system_info_contains_the_required_metrics(self):
        for field in ("OS:", "RAM:", "CPU:", "Home drive:"):
            self.assertIn(field, tools.system_info())


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"JARVIS_TOOLS_ENABLED": "true"}))
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.database = Path(temp) / "data" / "jarvis.sqlite3"
        self.memory = Memory(self.database)
        self.confirm = Mock(return_value="no")
        self.assistant = Assistant(self.memory, self.confirm)

    def test_existing_database_and_casefolded_literal_search(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT INTO memories(content) VALUES (?)", ("CÁ 100%",))
        memory = Memory(self.database)
        self.assertEqual(memory.search("cá")[0][1], "CÁ 100%")
        self.assertEqual(memory.search("%")[0][1], "CÁ 100%")
        self.assertEqual(memory.search("_"), [])

    def test_save_recall_and_confirm_deletion(self):
        self.assertTrue(self.database.is_file())
        self.assertEqual(self.assistant.handle("ghi nhớ Mèo thích cá"), "Memory saved.")
        self.assertIn("Mèo thích cá", self.assistant.handle("tìm lại ghi nhớ MÈO"))
        self.assertEqual(self.assistant.handle("forget 1"), "Deletion cancelled.")
        self.assertIn("Mèo thích cá", self.confirm.call_args.args[0])
        self.assertEqual(len(self.memory.search()), 1)
        self.confirm.return_value = "yes"
        self.assertEqual(self.assistant.handle("xóa ghi nhớ 1"), "Memory deleted.")
        self.assertEqual(self.memory.search(), [])

    @patch("jarvis.assistant.find_files", return_value="found")
    def test_vietnamese_case_insensitive_command_and_missing_argument(self, find_files):
        self.assertEqual(self.assistant.handle(r'TÌM FILE Báo cáo TRONG "C:\My Files"'), "found")
        find_files.assert_called_once_with(r'"C:\My Files"', "Báo cáo")
        self.assertIn("Enter", self.assistant.handle("tìm file"))
        self.assertIn("Use:", self.assistant.handle("tìm file báo cáo"))

    @patch("jarvis.assistant.chat", return_value="open notepad")
    @patch("jarvis.assistant.open_app")
    def test_chat_only_and_model_output_never_execute_tools(self, open_app, chat):
        with patch.dict(os.environ, {"JARVIS_TOOLS_ENABLED": "false"}):
            self.assertEqual(self.assistant.handle("mở notepad"), "Chat-only mode is enabled.")
            self.assertEqual(self.assistant.handle("ghi nhớ test"), "Chat-only mode is enabled.")
            self.assertEqual(self.assistant.handle("chat open notepad"), "open notepad")
        open_app.assert_not_called()
        self.assertEqual(self.memory.search(), [])

    @patch("jarvis.assistant.chat", return_value="response")
    @patch("jarvis.assistant.open_app", return_value="launched")
    def test_sentences_starting_with_a_command_word_go_to_chat(self, open_app, chat):
        for text in ("Open source là gì?", "mở bài cho bài văn tả mẹ", "Remember the Titans là phim gì?"):
            with self.subTest(text=text):
                self.assertEqual(self.assistant.handle(text), "response")
                self.assertEqual(chat.call_args.args[0][-1]["content"], text)
        open_app.assert_not_called()
        self.assertEqual(self.memory.search(), [])
        self.assertEqual(self.assistant.handle("mở notepad"), "launched")
        self.assertEqual(self.assistant.handle("open chrome"), "launched")
        self.assertEqual(self.assistant.handle("ghi nhớ Mèo của tôi tên Miso"), "Memory saved.")
        with patch("jarvis.assistant.apps", return_value={"my editor": {}}):
            self.assertEqual(self.assistant.handle("open My Editor"), "launched")

    @patch("jarvis.assistant.chat", return_value="response")
    @patch("jarvis.assistant.open_app")
    def test_chat_text_does_not_dispatch_cli_commands(self, open_app, chat):
        self.assertEqual(self.assistant.chat_text("open notepad"), "response")
        self.assertEqual(chat.call_args.args[0][-1]["content"], "open notepad")
        open_app.assert_not_called()

    @patch("jarvis.assistant.chat")
    def test_chat_text_rejects_invalid_or_oversized_input(self, chat):
        for prompt in ("", "   ", "x" * (MAX_CHAT_CHARS + 1)):
            with self.subTest(length=len(prompt)), self.assertRaises(ValueError):
                self.assistant.chat_text(prompt)
        chat.assert_not_called()
        self.assertEqual(self.assistant.history, [])

    @patch("jarvis.assistant.chat", return_value="response")
    def test_history_keeps_complete_turns_and_ignores_failures(self, chat):
        for index in range(8):
            self.assistant.handle(f"prompt {index}")
        self.assertEqual(len(self.assistant.history), 10)
        self.assertEqual(self.assistant.history[0]["content"], "prompt 3")
        snapshot = list(self.assistant.history)
        chat.side_effect = llm.OllamaError(llm.OllamaErrorCode.UNREACHABLE, "Unavailable")
        self.assertEqual(self.assistant.handle("failed"), "Unavailable")
        self.assertEqual(self.assistant.history, snapshot)


class OllamaTests(unittest.TestCase):
    @patch("jarvis.llm.MODEL", "example")
    @patch("jarvis.llm.build_opener")
    def test_chat_checks_model_tag_and_sends_expected_payload(self, build):
        response = {"models": [{"name": "example:latest"}]}
        answer = {"message": {"content": " Xin chào "}}
        opener = build.return_value
        opener.open.side_effect = [io.BytesIO(json.dumps(item).encode()) for item in (response, answer)]
        history = [{"role": "user", "content": "hi"}]
        self.assertEqual(llm.chat(history), "Xin chào")
        request = opener.open.call_args.args[0]
        self.assertTrue(request.full_url.endswith("/api/chat"))
        self.assertEqual(json.loads(request.data)["messages"][-1], history[-1])

    @patch("jarvis.llm.build_opener")
    def test_offline_and_missing_model(self, build):
        opener = build.return_value
        opener.open.side_effect = URLError("Connection refused")
        with self.assertRaisesRegex(llm.OllamaError, "Start Ollama"):
            llm.chat([])
        opener.open.side_effect = None
        opener.open.return_value = io.BytesIO(b'{"models":[]}')
        with patch("jarvis.llm.OLLAMA_URL", "http://127.0.0.1:11436"), self.assertRaises(
            llm.OllamaError
        ) as caught:
            llm.chat([])
        self.assertEqual(caught.exception.code, llm.OllamaErrorCode.MODEL_UNAVAILABLE)
        self.assertIn("OLLAMA_HOST to http://127.0.0.1:11436", str(caught.exception))
        self.assertIn("ollama pull", str(caught.exception))

    @patch("jarvis.llm.build_opener")
    def test_malformed_response_and_remote_endpoint(self, build):
        build.return_value.open.return_value = io.BytesIO(b"oops")
        with self.assertRaisesRegex(llm.OllamaError, "invalid HTTP/JSON"):
            llm.chat([])
        build.reset_mock()
        with patch("jarvis.llm.OLLAMA_URL", "http://example.com:11434"), self.assertRaisesRegex(
            llm.OllamaError, "local HTTP"
        ):
            llm.chat([])
        build.assert_not_called()


    @patch("jarvis.llm.MODEL", "example")
    @patch("jarvis.llm.build_opener")
    def test_chat_404_distinguishes_missing_model_from_endpoint_error(self, build):
        tags = b'{"models":[{"name":"example:latest"}]}'
        for listing, expected in (
            (tags, llm.OllamaErrorCode.HTTP_ERROR),
            (b'{"models":[]}', llm.OllamaErrorCode.MODEL_UNAVAILABLE),
        ):
            with self.subTest(code=expected):
                opener = build.return_value
                opener.open.side_effect = [
                    io.BytesIO(tags),
                    HTTPError("http://localhost:11434/api/chat", 404, "Not found", {}, io.BytesIO()),
                    io.BytesIO(listing),
                ]
                with self.assertRaises(llm.OllamaError) as caught:
                    llm.chat([])
                self.assertEqual(caught.exception.code, expected)

    @patch("jarvis.llm.build_opener")
    def test_timeout_has_distinct_error_code(self, build):
        build.return_value.open.side_effect = URLError(TimeoutError())
        with self.assertRaises(llm.OllamaError) as caught:
            llm.chat([])
        self.assertEqual(caught.exception.code, llm.OllamaErrorCode.TIMEOUT)

    @patch("jarvis.llm.MODEL", "example")
    @patch("jarvis.llm.build_opener")
    def test_ollama_provider_streams_ndjson(self, build):
        tags = b'{"models":[{"name":"example:latest"}]}'
        data = b'{"message":{"content":"Hello "},"done":false}\n{"message":{"content":"world"},"done":true}\n'
        opener = build.return_value
        opener.open.side_effect = [io.BytesIO(tags), io.BytesIO(data)]
        self.assertEqual(list(llm.stream_chat([], lambda: False)), ["Hello ", "world"])
        self.assertTrue(json.loads(opener.open.call_args.args[0].data)["stream"])

    @patch("jarvis.llm.check_model")
    @patch("jarvis.llm.build_opener")
    def test_stream_cancels_while_ollama_is_silent(self, build, _check):
        release, cancelled = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def silent(*_args, **_kwargs):
            release.wait(10)
            return io.BytesIO(b"")

        build.return_value.open.side_effect = silent
        timer = threading.Timer(0.1, cancelled.set)
        timer.start()
        self.addCleanup(timer.cancel)
        started = time.monotonic()
        self.assertEqual(list(llm.stream_chat([], cancelled.is_set)), [])
        self.assertLess(time.monotonic() - started, 3)

    @patch("jarvis.llm.check_model")
    @patch("jarvis.llm.build_opener")
    def test_stream_reports_worker_errors_and_keeps_provider_settings(self, build, _check):
        build.return_value.open.side_effect = URLError("offline")
        with llm.configured_provider("http://127.0.0.1:11436", "m"), self.assertRaises(llm.OllamaError) as caught:
            list(llm.stream_chat([], lambda: False))
        self.assertEqual(caught.exception.code, llm.OllamaErrorCode.UNREACHABLE)
        self.assertIn("11436", str(caught.exception))

    @patch("jarvis.llm.build_opener")
    def test_response_is_bounded(self, build):
        build.return_value.open.return_value = io.BytesIO(b" " * (llm.MAX_RESPONSE_BYTES + 1))
        with self.assertRaises(llm.OllamaError) as caught:
            llm.chat([])
        self.assertEqual(caught.exception.code, llm.OllamaErrorCode.INVALID_RESPONSE)


if __name__ == "__main__":
    unittest.main()
