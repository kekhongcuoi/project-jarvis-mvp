import os
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from jarvis.computer_input import EditorAction, WindowsEditor
from jarvis.computer_use import (
    ComputerObserver,
    ObservationError,
    Window,
    WindowsObserver,
    normalize_exclusions,
    read_controls,
)


class ComputerUseTests(unittest.TestCase):
    def test_exclusions_and_invalid_targets_precede_native_access(self):
        observer = ComputerObserver()
        with patch("jarvis.computer_use.WindowsObserver") as adapter:
            for name, exclusions in (("Keepass.exe", "keepass.exe"), ("consent.exe", "")):
                with self.assertRaises(ObservationError) as denied:
                    observer.capture(name, exclusions)
                self.assertEqual(denied.exception.code, "excluded_app")
            with self.assertRaises(ValueError):
                observer.capture(r"C:\Temp\notepad.exe", "")
            adapter.assert_not_called()
        self.assertEqual(normalize_exclusions(" Foo.exe,foo.exe, Bar.exe "), "foo.exe,bar.exe")

    def test_only_one_observation_can_run_at_a_time(self):
        observer = ComputerObserver()
        entered = threading.Event()
        release = threading.Event()

        def capture(executable):
            entered.set()
            self.assertTrue(release.wait(4))
            return {"executable": executable}

        with (patch("jarvis.computer_use.sys.platform", "win32"),
              patch("jarvis.computer_use.WindowsObserver") as adapter):
            adapter.return_value.observe.side_effect = capture
            outcomes = []
            thread = threading.Thread(target=lambda: outcomes.append(observer.capture("notepad.exe", "")))
            thread.start()
            try:
                self.assertTrue(entered.wait(4))
                with self.assertRaises(ObservationError) as busy:
                    observer.capture("notepad.exe", "")
                self.assertEqual(busy.exception.code, "observation_busy")
            finally:
                release.set()
                thread.join(5)
            self.assertEqual(outcomes, [{"executable": "notepad.exe", "native_editor": False}])

    def test_rejects_focus_changes_before_or_after_capture(self):
        target = Window(1, 10, "notepad.exe", "Expected", (0, 0, 800, 600), "Monitor2", 1920, 1080, 144)
        observer = object.__new__(WindowsObserver)
        observer.user32 = Mock()
        observer.screenshot = Mock(return_value={"mime": "image/jpeg"})
        changed = replace(target, handle=2)
        for frames, captures in (((target, changed), 0), ((target, target, changed), 1)):
            with self.subTest(frames=frames):
                observer.active_window = Mock(side_effect=frames)
                observer.screenshot.reset_mock()
                with patch("jarvis.computer_use.inspect_ui", return_value=([], "available")):
                    with self.assertRaises(ObservationError) as error:
                        observer.observe("notepad.exe")
                self.assertEqual(error.exception.code, "target_changed")
                self.assertEqual(observer.screenshot.call_count, captures)
        observer.active_window = Mock(return_value=target)
        observer.screenshot.reset_mock()
        with patch("jarvis.computer_use.inspect_ui", return_value=([], "protected")):
            with self.assertRaises(ObservationError) as error:
                observer.observe("notepad.exe")
        self.assertEqual(error.exception.code, "protected_window")
        observer.screenshot.assert_not_called()

    def test_control_tree_omits_foreign_processes_and_editor_text(self):
        box = SimpleNamespace(left=0, top=0, right=10, bottom=10)

        def control(kind, pid, name):
            return SimpleNamespace(
                CurrentProcessId=pid, CurrentIsOffscreen=False, CurrentIsPassword=False,
                CurrentControlType=kind, CurrentBoundingRectangle=box, CurrentName=name,
                CurrentIsEnabled=True, CurrentHasKeyboardFocus=False, CurrentNativeWindowHandle=42,
            )

        edit = control(50004, 10, "Confidential editor contents")
        foreign = control(50000, 11, "Foreign")
        button = control(50000, 10, "Open")
        walker = Mock()
        walker.GetFirstChildElement.return_value = None
        walker.GetNextSiblingElement.side_effect = [foreign, button, None]
        records, status = read_controls(walker, edit, 10)
        self.assertEqual(status, "available")
        self.assertEqual([(record["type"], record["name"]) for record in records], [("edit", ""), ("button", "Open")])

    def test_editor_schema_rejects_shortcuts_newlines_and_unknown_actions(self):
        for kind, text in (("shell", ""), ("type_text", "hello\n"), ("click", "unapproved"), ("type_text", "a" * 129)):
            with self.subTest(kind=kind, text=text), self.assertRaises(ValueError):
                EditorAction.parse(kind, text)
        self.assertEqual(EditorAction.parse("type_text", "Xin chào 🌱").text, "Xin chào 🌱")

    def test_delegation_only_moves_the_caret_when_needed(self):
        for initial_selection in ((0, 0), (4, 4)):
            with self.subTest(initial_selection=initial_selection):
                runner = object.__new__(WindowsEditor)
                runner.require_target = Mock()
                runner.text = Mock(return_value="note")
                runner.selection = Mock(side_effect=(initial_selection, (4, 4)))
                runner.message = Mock()
                result = runner.apply(EditorAction("ensure_end"))
                self.assertEqual(result, {
                    "state": "verified", "action": "ensure_end", "moved": initial_selection != (4, 4),
                })
                if initial_selection == (4, 4):
                    runner.message.assert_not_called()
                else:
                    runner.message.assert_called_once_with(0xB1, 4, 4)

    def test_expired_editor_grant_blocks_input_before_win32(self):
        runner = object.__new__(WindowsEditor)
        runner.stop = threading.Event()
        runner.deadline = 0
        with self.assertRaises(ObservationError) as error:
            runner.message(0xC2)
        self.assertEqual(error.exception.code, "workflow_timeout")

    @unittest.skipUnless(sys.platform == "win32", "Requires Windows")
    def test_windows_observer_binds_native_apis(self):
        observer = WindowsObserver()
        self.assertIsNotNone(observer.user32.GetForegroundWindow)


    @unittest.skipUnless(
        sys.platform == "win32" and os.environ.get("JARVIS_TEST_INTERACTIVE_DESKTOP") == "1",
        "Requires an interactive Windows test session",
    )
    def test_capture_known_window_on_windows(self):
        import ctypes
        import time
        import tkinter
        from ctypes import wintypes

        root = tkinter.Tk()
        self.addCleanup(root.destroy)
        root.title("JARVIS observation test fixture")
        root.geometry("400x200+100+100")
        root.update()
        root.lift()
        root.focus_force()
        native = WindowsObserver()
        native.user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        native.user32.GetAncestor.restype = wintypes.HWND
        hwnd = native.user32.GetAncestor(root.winfo_id(), 2)
        for _ in range(10):
            root.update()
            if native.user32.GetForegroundWindow() == hwnd:
                break
            time.sleep(0.05)
        else:
            self.skipTest("Runner has no usable foreground desktop session")

        create_window = native.user32.CreateWindowExW
        create_window.argtypes = (
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        )
        create_window.restype = wintypes.HWND
        button = create_window(0, "Button", "Fixture button", 0x50010000, 12, 12, 140, 35, hwnd, None, None, None)
        self.assertTrue(button)
        edit = create_window(0, "Edit", "Initial", 0x50810000, 12, 55, 200, 35, hwnd, None, None, None)
        self.assertTrue(edit)
        observer = ComputerObserver()

        def pump(result):
            deadline = time.monotonic() + 10
            while not result.done() and time.monotonic() < deadline:
                root.update()
                time.sleep(0.02)
            return result.result(timeout=1)

        with ThreadPoolExecutor(max_workers=1) as executor:
            snapshot = pump(executor.submit(observer.capture, Path(sys.executable).name, ""))
            window, target = observer.editor_target(snapshot["capture_id"], consume=True)
            self.assertEqual(target, edit)
            native.user32.SetFocus.argtypes = (wintypes.HWND,)
            native.user32.SetFocus.restype = wintypes.HWND
            native.user32.SetFocus(edit)
            stop = threading.Event()
            runner = WindowsEditor(window, target, stop)
            self.assertEqual(pump(executor.submit(runner.run, EditorAction("press_end")))["state"], "verified")
            checked = pump(executor.submit(runner.run, EditorAction("ensure_end")))
            self.assertEqual(checked, {"state": "verified", "action": "ensure_end", "moved": False})
            action = EditorAction("type_text", " Xin chào")
            self.assertEqual(pump(executor.submit(runner.run, action))["state"], "verified")
            stop.set()
            with self.assertRaises(ObservationError) as error:
                pump(executor.submit(runner.run, action))
            self.assertEqual(error.exception.code, "action_stopped")
        self.assertEqual(snapshot["active_window"]["title"], root.title())
        self.assertGreater(snapshot["screen_width"], 0)
        self.assertGreater(snapshot["active_window"]["dpi"], 0)
        self.assertTrue(snapshot["image"]["base64"].startswith("/9j/"))
        self.assertIn("Fixture button", [control["name"] for control in snapshot["controls"]])


if __name__ == "__main__":
    unittest.main()
