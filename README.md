# Project JARVIS MVP

A local-first Windows personal assistant with a Python terminal interface, Ollama chat, and SQLite memory. The CLI supports Vietnamese and English commands.

## Windows setup

Install Python 3.11 or later and [Ollama](https://ollama.com/download/windows). Open PowerShell in the project folder (the folder containing this README).

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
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

Use `help` for commands and `exit` to quit. Plain messages go to Ollama. Browser search sends the query to Google through your default browser. File tools list, find and read UTF-8 files up to 64 KiB. The CLI asks for confirmation with the memory ID and content before it deletes a memory.

The last five successful chat turns are held in memory for the current session. Explicit memories are stored in the local `data/jarvis.sqlite3` database. Keep allowed folders narrow and avoid storing passwords in memories.

## Verification

```powershell
.\.venv\Scripts\python.exe -m compileall -q jarvis tests
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

See [Milestone 0 audit](docs/MILESTONE_0.md) for fixes, test results, and the Windows integration checks.
