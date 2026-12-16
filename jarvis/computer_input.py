"""Supervised input for one identified native Notepad editor."""

import ctypes
import time
from ctypes import wintypes
from dataclasses import dataclass, replace

from .computer_use import ObservationError, WindowsObserver

MAX_EDIT_UNITS = 4096
MAX_INSERT_UNITS = 128
INPUT_APP = "notepad.exe"
EDITOR_WORKFLOW_SECONDS = 15


@dataclass(frozen=True)
class EditorAction:
    kind: str
    text: str = ""

    @classmethod
    def parse(cls, kind, text):
        if kind not in ("click", "press_end", "type_text"):
            raise ValueError("Choose an available editor action.")
        if kind != "type_text":
            if text != "":
                raise ValueError("Only the insert action accepts text.")
        elif (not isinstance(text, str) or not text or not text.isprintable()
                or len(text.encode("utf-16-le")) > MAX_INSERT_UNITS * 2):
            raise ValueError("Enter up to 128 UTF-16 units of printable text without line breaks.")
        return cls(kind, text)


class GuiThreadInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("flags", wintypes.DWORD),
        *((name, wintypes.HWND) for name in ("active", "focus", "capture", "menu", "move_size", "caret")),
        ("caret_rect", wintypes.RECT),
    ]


class WindowsEditor:
    def __init__(self, window, editor_handle, stop, deadline=None):
        self.observer = WindowsObserver()
        self.window = window
        self.editor_handle = editor_handle
        self.stop = stop
        self.deadline = deadline
        signatures = {
            "GetAncestor": (wintypes.HWND, (wintypes.HWND, wintypes.UINT)),
            "GetClassNameW": (ctypes.c_int, (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)),
            "GetWindowLongPtrW": (ctypes.c_ssize_t, (wintypes.HWND, ctypes.c_int)),
            "GetGUIThreadInfo": (wintypes.BOOL, (wintypes.DWORD, ctypes.POINTER(GuiThreadInfo))),
            "GetClientRect": (wintypes.BOOL, (wintypes.HWND, ctypes.POINTER(wintypes.RECT))),
            "IsWindowVisible": (wintypes.BOOL, (wintypes.HWND,)),
            "IsWindowEnabled": (wintypes.BOOL, (wintypes.HWND,)),
            "SendMessageTimeoutW": (ctypes.c_ssize_t, (
                wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t,
                wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t),
            )),
        }
        for name, (type_, arguments) in signatures.items():
            function = getattr(self.observer.user32, name)
            function.restype = type_
            function.argtypes = arguments

    @property
    def user32(self):
        return self.observer.user32

    def require_active_scope(self):
        if self.stop.is_set():
            raise ObservationError(409, "action_stopped", "The editor action was stopped.")
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ObservationError(408, "workflow_timeout", "The editor workflow deadline expired.")

    def require_target(self, focused, allow_title_change=False):
        self.require_active_scope()
        current = self.observer.active_window(self.window.executable)
        if allow_title_change:
            current = replace(current, title=self.window.title)
        self.observer.verify_window(self.window, current)
        handle = self.editor_handle
        pid = wintypes.DWORD()
        thread = self.user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
        klass = ctypes.create_unicode_buffer(64)
        self.user32.GetClassNameW(handle, klass, len(klass))
        class_name = klass.value.casefold()
        if (not thread or pid.value != self.window.pid
                or self.user32.GetAncestor(handle, 2) != self.window.handle
                or not (class_name == "edit" or class_name.startswith("richedit"))
                or self.user32.GetWindowLongPtrW(handle, -16) & 0x20  # ES_PASSWORD
                or not self.user32.IsWindowEnabled(handle) or not self.user32.IsWindowVisible(handle)):
            raise ObservationError(409, "editor_changed", "The observed native editor is no longer available.")
        if focused:
            info = GuiThreadInfo()
            info.size = ctypes.sizeof(info)
            if not self.user32.GetGUIThreadInfo(thread, ctypes.byref(info)) or info.focus != handle:
                raise ObservationError(409, "focus_lost", "Focus the observed Notepad editor before sending keys.")

    def message(self, message, wparam=0, lparam=0):
        if message != 0x202:  # Allow mouse-up cleanup if a click is interrupted.
            self.require_active_scope()
        reply = ctypes.c_size_t()
        # Abort for hung windows and avoid waiting on the target indefinitely.
        if not self.user32.SendMessageTimeoutW(
            self.editor_handle, message, wparam, lparam, 0x22, 400, ctypes.byref(reply),
        ):
            raise ObservationError(422, "input_unconfirmed", "Windows did not confirm the editor operation.")
        return reply.value

    def selection(self):
        packed = self.message(0xB0)  # EM_GETSEL
        return packed & 0xFFFF, (packed >> 16) & 0xFFFF

    def text(self):
        length = self.message(0x0E)  # WM_GETTEXTLENGTH
        if length > MAX_EDIT_UNITS:
            raise ObservationError(422, "editor_too_large", "Use a Notepad document under 4096 UTF-16 units.")
        buffer = ctypes.create_unicode_buffer(length + 1)
        self.message(0x0D, len(buffer), ctypes.addressof(buffer))  # WM_GETTEXT
        return buffer.value

    def run(self, action):
        prior_context = self.user32.SetThreadDpiAwarenessContext(-4)
        if not prior_context:
            raise ObservationError(503, "dpi_unavailable", "Windows could not establish the display scale.")
        try:
            return self.apply(action)
        finally:
            self.user32.SetThreadDpiAwarenessContext(prior_context)

    def apply(self, action):
        self.require_target(focused=action.kind != "click")
        if action.kind == "click":
            return self.click_editor()
        before = self.text()
        end = len(before.encode("utf-16-le")) // 2
        result = {"state": "verified", "action": action.kind}
        if action.kind in ("press_end", "ensure_end"):
            self.require_target(focused=True)
            move = action.kind == "press_end" or self.selection() != (end, end)
            if move:
                self.message(0xB1, end, end)  # EM_SETSEL
            if self.selection() != (end, end) or self.text() != before:
                raise ObservationError(422, "verification_failed", "The caret position could not be verified.")
            if action.kind == "ensure_end":
                result["moved"] = move
        elif action.kind == "type_text":
            insert_units = len(action.text.encode("utf-16-le")) // 2
            if self.selection() != (end, end) or end + insert_units > MAX_EDIT_UNITS:
                raise ObservationError(409, "editor_selection", "Put the caret at the end without selecting text.")
            text = ctypes.create_unicode_buffer(action.text, insert_units + 1)
            self.require_target(focused=True)
            if self.text() != before or self.selection() != (end, end):
                raise ObservationError(409, "editor_changed", "The document changed before insertion.")
            self.message(0xC2, 1, ctypes.addressof(text))  # EM_REPLACESEL, with undo enabled
            if self.text() != before + action.text:
                raise ObservationError(422, "verification_failed", "Could not verify the inserted text.")
        else:
            raise ObservationError(400, "editor_denied", "Choose an available editor action.")
        self.require_target(focused=True, allow_title_change=action.kind == "type_text")
        return result

    def click_editor(self):
        rectangle = wintypes.RECT()
        if (not self.user32.GetClientRect(self.editor_handle, ctypes.byref(rectangle))
                or rectangle.right <= rectangle.left or rectangle.bottom <= rectangle.top):
            raise ObservationError(409, "editor_changed", "The observed editor no longer has a visible area.")
        x = max(0, min((rectangle.right - rectangle.left) // 2, 32767))
        y = max(0, min((rectangle.bottom - rectangle.top) // 2, 32767))
        position = x | (y << 16)
        self.require_target(focused=False)
        try:
            self.message(0x201, 1, position)  # WM_LBUTTONDOWN
        finally:
            self.message(0x202, 0, position)  # WM_LBUTTONUP
        self.require_target(focused=True)
        return {"state": "verified", "action": "click"}
