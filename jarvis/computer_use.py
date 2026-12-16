"""Explicit, transient observation of the selected foreground Windows application."""

import base64
import ctypes
import re
import secrets
import sys
import threading
import time
from ctypes import wintypes
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from io import BytesIO
from queue import Empty, Queue

import psutil

EXECUTABLE = re.compile(r"[a-z0-9][a-z0-9 ._-]{0,119}\.exe\Z", re.ASCII)
MAX_CONTROLS = 48
MAX_IMAGE_BYTES = 1024 * 1024

# These processes cover JARVIS itself and sensitive Windows UI surfaces.
EXCLUDED_APPS = frozenset({
    "project jarvis.exe", "jarvis-desktop.exe", "jarvis-backend.exe", "msedgewebview2.exe",
    "lockapp.exe", "logonui.exe", "credentialuibroker.exe", "consent.exe",
    "lsass.exe", "winlogon.exe", "securityhealthsystray.exe",
})


class ObservationError(Exception):
    def __init__(self, status, code, message):
        super().__init__(message)
        self.status = status
        self.code = code


def executable_name(value):
    name = value.strip().lower()
    if not EXECUTABLE.fullmatch(name):
        raise ValueError("Enter an executable name such as notepad.exe, without its folder path.")
    return name


def normalize_exclusions(raw):
    names = [executable_name(name) for name in raw.split(",") if name.strip()]
    if len(names) > 24:
        raise ValueError("Exclude up to 24 executable names.")
    return ",".join(dict.fromkeys(names))


@dataclass(frozen=True)
class Window:
    handle: int
    pid: int
    executable: str
    title: str
    bounds: tuple[int, int, int, int]
    monitor_id: str
    screen_width: int
    screen_height: int
    dpi: int


class MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("monitor", wintypes.RECT),
        ("work", wintypes.RECT), ("flags", wintypes.DWORD),
        ("device", wintypes.WCHAR * 32),
    ]


class WindowsObserver:
    def __init__(self):
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        signatures = {
            "GetForegroundWindow": (wintypes.HWND, ()),
            "GetWindowThreadProcessId": (wintypes.DWORD, (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))),
            "GetWindowTextW": (ctypes.c_int, (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)),
            "GetWindowRect": (wintypes.BOOL, (wintypes.HWND, ctypes.POINTER(wintypes.RECT))),
            "GetDpiForWindow": (wintypes.UINT, (wintypes.HWND,)),
            "MonitorFromWindow": (wintypes.HANDLE, (wintypes.HWND, wintypes.DWORD)),
            "GetMonitorInfoW": (wintypes.BOOL, (wintypes.HANDLE, ctypes.POINTER(MonitorInfo))),
            "SetThreadDpiAwarenessContext": (wintypes.HANDLE, (wintypes.HANDLE,)),
        }
        for name, (result, arguments) in signatures.items():
            function = getattr(self.user32, name)
            function.restype = result
            function.argtypes = arguments

    def active_window(self, expected_executable):
        handle = self.user32.GetForegroundWindow()
        pid = wintypes.DWORD()
        if not handle or not self.user32.GetWindowThreadProcessId(handle, ctypes.byref(pid)):
            raise ObservationError(409, "no_active_window", "No foreground window is available.")

        # Reject out-of-scope processes before reading any window content or title.
        try:
            executable = psutil.Process(pid.value).name().lower()
        except (psutil.NoSuchProcess, psutil.AccessDenied) as exc:
            raise ObservationError(409, "target_unavailable", "Could not identify the foreground app.") from exc
        if executable != expected_executable:
            raise ObservationError(409, "target_changed", "Bring the selected app to the foreground and try again.")

        bounds = wintypes.RECT()
        monitor = self.user32.MonitorFromWindow(handle, 0)
        info = MonitorInfo()
        info.size = ctypes.sizeof(info)
        if (not monitor or not self.user32.GetMonitorInfoW(monitor, ctypes.byref(info))
                or not self.user32.GetWindowRect(handle, ctypes.byref(bounds))):
            raise ObservationError(409, "target_unavailable", "The window is no longer visible on a display.")
        title = ctypes.create_unicode_buffer(256)
        self.user32.GetWindowTextW(handle, title, len(title))
        return Window(
            handle, pid.value, executable, title.value,
            (bounds.left, bounds.top, bounds.right, bounds.bottom),
            info.device, info.monitor.right - info.monitor.left, info.monitor.bottom - info.monitor.top,
            self.user32.GetDpiForWindow(handle),
        )

    @staticmethod
    def verify_window(before, after):
        if before != after:
            raise ObservationError(409, "target_changed", "The target changed during observation. Try again.")

    @staticmethod
    def screenshot(window):
        from PIL import ImageGrab

        left, top, right, bottom = window.bounds
        width, height = right - left, bottom - top
        if width <= 0 or height <= 0 or width * height > 24_000_000:
            raise ObservationError(422, "capture_size", "Choose a visible window with a smaller capture area.")
        with ImageGrab.grab(window=window.handle) as image:
            image.thumbnail((1440, 1000))
            with BytesIO() as output:
                image.save(output, format="JPEG", quality=78)
                data = output.getvalue()
            if not data or len(data) > MAX_IMAGE_BYTES:
                raise ObservationError(422, "capture_size", "The screenshot exceeded the preview limit.")
            return {
                "mime": "image/jpeg", "width": image.width, "height": image.height,
                "base64": base64.b64encode(data).decode("ascii"),
            }

    def observe(self, executable):
        # Use a physical-pixel coordinate scope on this worker thread only.
        prior_context = self.user32.SetThreadDpiAwarenessContext(-4)
        if not prior_context:
            raise ObservationError(503, "dpi_unavailable", "Windows could not establish the display scale.")
        try:
            window = self.active_window(executable)
            controls, uia_status = inspect_ui(window)
            self.verify_window(window, self.active_window(executable))
            if uia_status == "protected":
                raise ObservationError(403, "protected_window", "Close or dismiss password fields before observing.")
            image = self.screenshot(window)
            self.verify_window(window, self.active_window(executable))
        finally:
            self.user32.SetThreadDpiAwarenessContext(prior_context)
        active_window = asdict(window)
        for key in ("handle", "pid", "monitor_id", "screen_width", "screen_height"):
            active_window.pop(key)
        return {
            "_window": window,
            "version": 1, "capture_id": secrets.token_hex(12), "timestamp": datetime.now(UTC).isoformat(),
            "capture_status": "completed", "monitor_id": window.monitor_id,
            "screen_width": window.screen_width, "screen_height": window.screen_height,
            "active_window": active_window, "image": image,
            "uia_status": uia_status, "controls": controls,
        }


# Keep names only for common interactive control labels. Never read values or document text.
NAMED_CONTROL_TYPES = {
    50000: "button", 50002: "checkbox", 50003: "combo box", 50005: "hyperlink",
    50007: "list item", 50011: "menu item", 50013: "radio button", 50019: "tab item",
    50024: "tree item", 50031: "split button",
}


UNNAMED_CONTROL_TYPES = {50004: "edit", 50008: "list", 50030: "document"}


def inspect_ui(window):
    try:
        import comtypes
        from comtypes.client import CreateObject, GetModule
    except ImportError:
        return [], "unavailable"

    try:
        comtypes.CoInitializeEx(2)
        try:
            library = GetModule("UIAutomationCore.dll")
            automation = CreateObject(library.CUIAutomation, interface=library.IUIAutomation)
            walker = automation.ControlViewWalker
            root = automation.ElementFromHandle(window.handle)
            element = walker.GetFirstChildElement(root)
            return read_controls(walker, element, window.pid)
        finally:
            comtypes.CoUninitialize()
    except (comtypes.COMError, ImportError, OSError, AttributeError, ValueError):
        return [], "unavailable"


def read_controls(walker, element, pid):
    controls = []
    siblings = []
    scanned = 0
    while (element or siblings) and scanned < 160 and len(controls) < MAX_CONTROLS:
        if not element:
            element = walker.GetNextSiblingElement(siblings.pop())
            continue
        scanned += 1
        if element.CurrentProcessId != pid or element.CurrentIsOffscreen:
            element = walker.GetNextSiblingElement(element)
            continue
        if element.CurrentIsPassword:
            return [], "protected"
        kind = element.CurrentControlType
        control_type = NAMED_CONTROL_TYPES.get(kind) or UNNAMED_CONTROL_TYPES.get(kind)
        if control_type:
            bounds = element.CurrentBoundingRectangle
            controls.append({
                "type": control_type,
                "name": (element.CurrentName or "")[:120] if kind in NAMED_CONTROL_TYPES else "",
                "_native_handle": element.CurrentNativeWindowHandle if kind == 50004 else 0,
                "enabled": bool(element.CurrentIsEnabled),
                "focused": bool(element.CurrentHasKeyboardFocus),
                "bounds": [bounds.left, bounds.top, bounds.right, bounds.bottom],
            })
        child = walker.GetFirstChildElement(element)
        if child:
            siblings.append(element)
            element = child
        else:
            element = walker.GetNextSiblingElement(element)
    return controls, "limited" if element or siblings else "available"


class ComputerObserver:
    def __init__(self):
        self.slot = threading.Lock()
        self.target_lock = threading.Lock()
        self.target = None
        self.revision = 0

    def editor_target(self, capture_id, consume=False):
        with self.target_lock:
            saved = self.target
            if not saved or saved[0] != capture_id or saved[1] <= time.monotonic():
                raise ObservationError(
                    409, "observation_expired", "Observe the Notepad window again before controlling it.",
                )
            if consume:
                self.target = None
            return saved[2:]

    def capture(self, executable, exclusions):
        name = executable_name(executable)
        if name in EXCLUDED_APPS or name in exclusions.split(","):
            raise ObservationError(403, "excluded_app", "That executable is excluded from screen observation.")
        if sys.platform != "win32":
            raise ObservationError(503, "windows_required", "Screen observation requires Windows.")
        if not self.slot.acquire(blocking=False):
            raise ObservationError(409, "observation_busy", "A screen observation is already running.")
        result = Queue(maxsize=1)
        with self.target_lock:
            self.revision += 1
            revision = self.revision
            self.target = None

        def observe():
            try:
                result.put(WindowsObserver().observe(name))
            except ObservationError as exc:
                result.put(exc)
            except (ImportError, OSError, AttributeError, ValueError):
                result.put(ObservationError(503, "capture_unavailable", "The selected window could not be captured."))
            finally:
                self.slot.release()

        try:
            threading.Thread(target=observe, name="jarvis-observer", daemon=True).start()
        except RuntimeError:
            self.slot.release()
            raise ObservationError(503, "capture_unavailable", "Could not start screen observation.") from None
        try:
            outcome = result.get(timeout=8)
        except Empty:
            raise ObservationError(504, "observation_timeout", "The selected window did not respond.") from None
        if isinstance(outcome, ObservationError):
            raise outcome
        window = outcome.pop("_window", None)
        editors = {
            handle
            for control in outcome.get("controls", [])
            if (handle := control.pop("_native_handle", 0)) and control["enabled"]
        }
        with self.target_lock:
            outcome["native_editor"] = bool(window and len(editors) == 1 and revision == self.revision)
            if outcome["native_editor"]:
                self.target = (outcome["capture_id"], time.monotonic() + 60, window, editors.pop())
        return outcome
