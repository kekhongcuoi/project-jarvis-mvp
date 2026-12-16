"""Read an explicitly selected document through its verified file handle."""

import os
import stat
import sys
from pathlib import Path

from .config import roots
from .tools import READ_LIMIT, safe_path


def opened_path(handle):
    if os.name == "nt":
        # Windows can rename a directory between path resolution and opening.
        # Query the opened handle before reading any bytes.
        import ctypes
        import msvcrt
        from ctypes import wintypes

        final_name = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
        final_name.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
        final_name.restype = wintypes.DWORD
        native_handle = msvcrt.get_osfhandle(handle.fileno())
        length = final_name(native_handle, None, 0, 0)
        if not 0 < length < 32_768:
            raise PermissionError("Could not verify the opened document.")
        buffer = ctypes.create_unicode_buffer(length + 1)
        copied = final_name(native_handle, buffer, len(buffer), 0)
        if not 0 < copied < len(buffer):
            raise PermissionError("Could not verify the opened document.")
        name = buffer.value
        extended = chr(92) * 2 + "?" + chr(92)
        if name.startswith(extended + "UNC" + chr(92)):
            name = chr(92) * 2 + name[len(extended) + 4:]
        elif name.startswith(extended):
            name = name[len(extended):]
        return Path(name)
    if sys.platform == "linux":
        return Path(os.readlink(f"/proc/self/fd/{handle.fileno()}"))
    raise PermissionError("This platform cannot verify opened documents.")


def read_document(user_path):
    target = safe_path(user_path)
    if not target.is_file():
        raise FileNotFoundError("Document does not exist.")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(target, flags), "rb") as handle:
        file_state = os.fstat(handle.fileno())
        path = opened_path(handle)
        if not stat.S_ISREG(file_state.st_mode) or not any(path.is_relative_to(folder) for folder in roots()):
            raise PermissionError("The opened document is outside the configured roots.")
        if file_state.st_size > READ_LIMIT:
            raise ValueError("Documents must be 64 KiB or smaller.")
        data = handle.read(READ_LIMIT + 1)
    if b"\x00" in data or len(data) > READ_LIMIT:
        raise ValueError("Documents must be UTF-8 text and 64 KiB or smaller.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Choose a UTF-8 text document.") from exc
