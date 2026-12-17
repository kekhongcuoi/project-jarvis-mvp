# Project JARVIS

A local-first Windows personal assistant with a Tauri desktop application, a Python CLI, Ollama chat, and SQLite memory. The CLI supports Vietnamese and English commands.

## Windows desktop

See [Desktop setup and installer](docs/DESKTOP.md). After setup, double-click `start-desktop.cmd` to open the development build.

## Windows CLI setup

Install Python 3.11 or later and [Ollama](https://ollama.com/download/windows). Open PowerShell in the project folder (the folder containing this README).

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
ollama pull qwen2.5:3b
.\.venv\Scripts\python.exe -m jarvis
```

Start the Ollama desktop app before pulling the model or chatting. If you run Ollama manually, run `ollama serve` in another window. Use `ollama list` to check that the model is installed. You can use tools while Ollama is offline. If a different Python version is installed, use its version with the `py` launcher.

Edit `.env` if needed. For synced or redirected Windows folders, enter their actual absolute paths. You can put copied paths in double quotes in file commands.

| Setting | Example | Behavior |
| --- | --- | --- |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Local HTTP address for Ollama. |
| `OLLAMA_MODEL` | `qwen2.5:3b` | Model name as shown by `ollama list`. |
| `JARVIS_ALLOWED_ROOTS` | `%USERPROFILE%\Documents;%USERPROFILE%\Desktop` | Semicolon-separated Windows folders. An empty value disables file access. |
| `JARVIS_ALLOWED_APPS` | `notepad,calculator,explorer` | Aliases drawn from `config/apps.json`. Custom entries can use absolute executable paths and fixed arguments. |
| `JARVIS_TOOLS_ENABLED` | `true` | Set to `false` for chat-only mode. |

### Ollama on a custom port

If Ollama is already serving on another loopback port, use that same endpoint in the CLI and in JARVIS. For example, run these in PowerShell to inspect Ollama on port 11436.

```powershell
$env:OLLAMA_HOST = "http://127.0.0.1:11436"
ollama list
```

Set `OLLAMA_BASE_URL=http://127.0.0.1:11436` in the project's `.env` and restart JARVIS. If the model is missing, choose an appropriate model and run `ollama pull qwen2.5:3b` in the same PowerShell window. The Ollama server process controls the model storage path. JARVIS does not change model storage or download a model.

## Commands

| English | Vietnamese |
| --- | --- |
| `open notepad` | `mở notepad` |
| `search web Sentinel-2` | `tìm kiếm web Sentinel-2` |
| `system info` | `thông tin hệ thống` |
| `list files "C:\My Documents"` | `liệt kê file "C:\My Documents"` |
| `find file report in "C:\My Documents"` | `tìm file báo cáo trong "C:\My Documents"` |
| `read file "C:\My Documents\notes.txt"` | `đọc file "C:\My Documents\notes.txt"` |
| `remember My cat's name is Miso` | `ghi nhớ Mèo của tôi tên Miso` |
| `recall Miso` / `memories` | `tìm lại ghi nhớ Miso` / `danh sách ghi nhớ` |
| `forget 1` | `xóa ghi nhớ 1` |
| `chat Explain Rust` | `chat Giải thích Rust` |

Use `help` for commands and `exit` to quit. Plain messages go to Ollama. So do `open` or `mở` sentences of several words that do not name an allowed app, and `remember` or `ghi nhớ` messages ending in a question mark. Use `chat` to force a message to Ollama. Browser search sends the query to Google through your default browser. File tools list, find and read UTF-8 files up to 64 KiB. The CLI asks for confirmation with the memory ID and content before it deletes a memory.

The last five successful chat turns are held in memory for the current session. Explicit memories are stored in the local `data/jarvis.sqlite3` database. Keep allowed folders narrow and avoid storing passwords in memories.

## Verification

```powershell
.\.venv\Scripts\python.exe -m compileall -q jarvis tests
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

For the desktop roadmap and the audited baseline, see [Revision 2 Phase 0 audit](AUDIT_REPORT.md).

See [Milestone 0 audit](docs/MILESTONE_0.md) for fixes, test results, and the Windows integration checks.
