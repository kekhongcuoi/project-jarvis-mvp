import os
import platform
import stat
import subprocess
import webbrowser
from pathlib import Path
from urllib.parse import urlencode

import psutil

from .config import apps, expand_path, roots

READ_LIMIT = 64 * 1024


def system_executable(name):
    # Most built-in apps live in System32, while explorer.exe is in the Windows folder.
    windows = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    candidates = [windows / "System32" / name, windows / name]
    return next((path for path in candidates if path.is_file()), candidates[0])


def open_app(name):
    table = apps()
    app = table.get(name.strip().casefold())
    if app is None:
        return "App is outside the allowlist. Available aliases: " + ", ".join(table)

    command = app["command"]
    if not isinstance(command, list) or not command or not all(isinstance(arg, str) for arg in command):
        raise ValueError("Configure an executable and fixed arguments in config/apps.json.")
    executable = Path(os.path.expandvars(command[0]))
    if os.name == "nt":
        if executable.suffix.casefold() != ".exe":
            raise ValueError("Windows allowlist entries must point to .exe files.")
        if not executable.is_absolute():
            if executable.name != command[0]:
                raise ValueError("Use an absolute executable path or a Windows system executable name.")
            executable = system_executable(command[0])
    subprocess.Popen([str(executable), *command[1:]], shell=False)
    return f"Launch requested for {app['label']}."


def web_search(query):
    query = query.strip()
    if not query:
        return "Enter a search query."
    if not webbrowser.open("https://www.google.com/search?" + urlencode({"q": query})):
        return "Could not open the default browser."
    return f"Opened browser search for: {query}"


def system_info():
    disk = psutil.disk_usage(Path.home().anchor)
    return (
        f"OS: {platform.platform()} | RAM: {psutil.virtual_memory().percent}% used | "
        f"CPU: {psutil.cpu_percent(interval=0.2)}% | "
        f"Home drive: {disk.free / 2**30:.1f} / {disk.total / 2**30:.1f} GiB free"
    )


def safe_path(raw):
    path = expand_path(raw)
    if not any(path.is_relative_to(root) for root in roots()):
        raise PermissionError("Path is outside JARVIS_ALLOWED_ROOTS in .env.")
    return path


def safe_entries(folder):
    for path in folder.iterdir():
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        # Includes Windows directory junctions and other reparse points.
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            continue
        if stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode):
            yield path, info


def list_files(folder):
    path = safe_path(folder)
    if not path.is_dir():
        return "Folder not found."
    rows = sorted(
        safe_entries(path),
        key=lambda entry: (not stat.S_ISDIR(entry[1].st_mode), entry[0].name.casefold()),
    )
    return "\n".join(
        f"[DIR] {item.name}" if stat.S_ISDIR(info.st_mode) else f"[FILE] {item.name} ({info.st_size} B)"
        for item, info in rows[:50]
    ) or "Folder is empty."


def find_files(folder, keyword):
    path = safe_path(folder)
    if not path.is_dir():
        return "Folder not found."
    keyword = keyword.strip().casefold()
    if not keyword:
        return "Enter a filename to find."
    pending = [path]
    found = []
    while pending:
        for item, info in safe_entries(pending.pop()):
            if stat.S_ISDIR(info.st_mode):
                pending.append(item)
            elif keyword in item.name.casefold():
                found.append(str(item))
                if len(found) == 30:
                    return "\n".join(found)
    return "\n".join(found) or "No matching files."


def read_file(raw):
    path = safe_path(raw)
    if not path.is_file():
        return "File not found."
    with path.open("rb") as handle:
        data = handle.read(READ_LIMIT + 1)
    if len(data) > READ_LIMIT:
        return "Text files must be 64 KiB or smaller."
    if b"\x00" in data:
        return "Choose a UTF-8 text file."
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return "Choose a UTF-8 text file."
