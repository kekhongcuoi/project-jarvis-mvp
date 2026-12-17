# JARVIS desktop development and installation

## Windows developer setup

Use Windows 10 22H2 or Windows 11, Python 3.11, Node.js 22 LTS, Rust stable with the MSVC toolchain, Microsoft C++ Build Tools with Desktop development with C++, and Microsoft Edge WebView2. See the [Tauri prerequisites](https://v2.tauri.app/start/prerequisites/) and [Ollama Windows requirements](https://docs.ollama.com/windows).

Clone the repository, open PowerShell in the repository root, and run these once.

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
npm --prefix apps\desktop ci
```

Double-click `start-desktop.cmd`. It builds and opens the native dev window. The app starts its own Python backend on a loopback port and controls that process. It connects to an existing local Ollama instance. If your model lives on drive D and you start Ollama there with port 11436, set **Địa chỉ Ollama** to `http://127.0.0.1:11436` and **Tên model** to the tag shown by `ollama list` on that port. Use **Kết nối lại** to refresh status.

The first Rust build can take several minutes. Subsequent launches reuse build artifacts. Closing a window hides it. In the system tray, use **Open chat**, **Toggle overlay**, or **Quit JARVIS**. Quit stops the Python backend owned by the shell, while independently started Ollama stays available.

## Desktop tools

The default app aliases are `notepad`, `calculator`, and `explorer`. Web search sends exactly the entered terms to the default browser and its search provider. To enable text reads, set `JARVIS_ALLOWED_ROOTS` to explicit folders before running the desktop app. Installed JARVIS uses the user environment setting, while developer runs can also use `.env`. Only regular UTF-8 files up to 64 KiB are supported. The desktop does not use model output to choose file paths or launch apps.

## Memories in chat

JARVIS gives your saved memories to the local Ollama model with each desktop chat message. When they do not all fit in about 2,000 characters, it sends the ones that share words with your message, and each memory is shortened to 500 characters. Deleting a memory removes it from later messages, although recent chat turns may still mention it. Set `JARVIS_TOOLS_ENABLED=false` to chat without memories. The CLI does not send memories to the model.

## Observe a window on Windows

Enable **Cho phép quan sát theo yêu cầu** in **Cài đặt** and click **Lưu quyền quan sát**. In **Quan sát màn hình**, enter the target executable such as `notepad.exe`, click **Quan sát cửa sổ**, and switch to that app within three seconds. JARVIS checks that the selected app is in the foreground and shows one same-window preview, monitor information, and available accessibility controls. Use **Xóa bản xem trước** to clear it immediately. The preview clears after one minute.

Observation starts disabled. The exclusion list accepts comma-separated executable names, and turning observation off is independent of chat and voice. The preview and controls stay in this desktop session, outside chat, the model, and disk storage. An app may expose a limited accessibility tree or block capture. Use only windows you intend to view. The installer includes the observation dependencies. On a developer checkout, install them with:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-computer-use.txt
```

## Supervised Notepad input

Enable **Cho phép xác nhận từng thao tác Notepad** in **Cài đặt**. Observe an active `notepad.exe` window with one native editor and select an action under **Thao tác trong Notepad**. After checking the target and exact text in the approval dialog, select **Cho phép một lần** and return to Notepad within three seconds. JARVIS checks the original window and editor before sending an action, then checks the result. Observe again before another action. Use **Dừng điều khiển** to stop a pending action. A verified change in an open document can be undone in Notepad.

This increment supports a single control-scoped click, movement of the caret to the document end, and appending printable text at the end of a document. The browser, other applications and editors exposed through unsupported controls provide no supervised input option here.

## Run an approved Notepad workflow

Choose **Workflow: chuyển con trỏ rồi thêm văn bản** after observing Notepad. Review the exact text and approve once for the two listed steps. The existing task runner verifies the caret before it attempts to append, then verifies the complete edit. It stops when the target, focus, permission or postcondition fails. Follow the task in **Chẩn đoán**, or stop it with either **Dừng** in task history or **Dừng điều khiển**. Task history records step results and failure codes without the text entered in Notepad.

For scoped delegation, choose **Ủy quyền: tự chọn bước để thêm văn bản**. The approval binds one captured Notepad window and the exact text. JARVIS checks whether the caret is already at the end and only moves it if needed. The run expires after 15 seconds and stops on loss of focus, revocation, or failed verification. The permission is consumed on use and never persists as a setting.

## Optional voice and avatar

- For push-to-talk, install `requirements-voice.txt` into the same Python environment and choose an existing local faster-whisper model folder under **Thư mục model Whisper local** in settings. Click **Micro** to record, **Kết thúc thu** to transcribe, or **Hủy thu** to discard. Recording stops after 15 seconds. Edit the transcript before sending it.
- Enable reading aloud to use an installed local Windows voice. **Dừng đọc** interrupts playback. Language coverage depends on the installed voices. Text chat remains available when voice cannot run.
- Choose **Ảnh 2D** or **Tệp VRM 3D** in settings and load a local PNG/JPEG/WebP or self-contained VRM. With **Tắt**, the renderer is unloaded. Avatar mode persists, while you choose the local asset again after restarting. You can choose a separate asset in the floating window. VRM mouth motion follows local speech state and available speech boundary events. The main-window avatar frame changes color during screen observation, approval review, and input. VRM turns slightly during the activity while otherwise idle when reduced motion is off.

## Windows installer

The **Windows desktop** GitHub Actions workflow runs Windows tests and builds an NSIS installer. If a workflow run succeeds, its artifact is named `jarvis-windows-nsis`. To build it locally on Windows:

```powershell
.\scripts\build-windows.ps1
```

The output is under `apps\desktop\src-tauri\target\release\bundle\nsis`. The Windows CI artifact bundles the transcription runtime. For a local installer with the same runtime, use `-WithVoice`. Whisper and Ollama model weights are supplied separately by the user. Installer signing is separate from the development build. Launch an installed app from Start Menu. Startup is opt-in in settings and starts the installed app in the tray. The app stores its desktop database and logs under its Windows application-data directory. The prototype CLI still uses its own memory database.

## Move CLI memories to the desktop

From the updated checkout containing your original `data\jarvis.sqlite3`, open Command Prompt and run:

```cmd
.venv\Scripts\python.exe -m jarvis export-memories
```

In the main desktop window, expand **Ghi nhớ → Nhập ghi nhớ từ CLI**, choose `jarvis-memories.json`, and click **Nhập ghi nhớ**. Use **Ghi nhớ cũ hơn** to view entries beyond the first 50. Import preserves the text and date of each entry, leaves the CLI database intact, and skips previously imported entries. Keep the JSON file private. Each export supports up to 512 memories, 32,768 characters per memory and 1 MiB total. The command accepts an optional destination path and refuses to overwrite an existing export.

## Verification

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
npm --prefix apps\desktop run build
```

For Windows acceptance, launch the desktop window with Ollama offline, retry with Ollama on port 11436, send two messages, verify history after restart, and verify that closing the chat keeps the tray available. Test 2D and VRM with your own assets, optional voice with both Vietnamese and English, and **Quit** while Ollama is managed separately. On a clean Windows account, run the installer, launch from Start Menu, check optional startup and verify settings/history after reinstalling.

## Revision 2 status

| Phase | Implemented in this slice | Remaining acceptance or scope |
| --- | --- | --- |
| 0 | Repository audit and implementation plan. | See [AUDIT_REPORT.md](../AUDIT_REPORT.md). |
| 1 | Rust/Tauri chat, tray, floating window, health, reconnect, local Ollama settings and shell-owned Python process. | Verify the installed window, tray and lifecycle on Windows. |
| 2 | Authenticated local HTTP, typed request validation, bounded chat, SQLite conversation history, settings and memories, explicit CLI memory migration, expiring one-use deletion approvals, a restricted tool registry, and cancellable streamed chat over a native Tauri channel. | Open an allowlisted app, submit web search explicitly, and read approved UTF-8 text through the verified Windows file handle. Bulk file enumeration and WebSocket event resync remain open. |
| 3 | User-initiated short capture, device selector, optional offline transcription and local voice playback with stop. | Verify Windows microphone/voice behavior with real engines. Wake word remains deferred. |
| 4 | Local image and VRM adapters with default renderer disabled, visual state and cleanup. | Verify real VRM assets on Windows. Detailed expressions and phoneme-level lip sync remain open. |
| 5 | Explicit diagnostics and model-proposed read-only plans with a one-time review, persisted progress and history, cooperative stop. | More tool types, bounded retry and approval-gated write steps remain open. |
| 6 | Windows packaging recipe, CI artifact configuration and opt-in startup. | Clean Windows install/upgrade/uninstall, signing and performance acceptance remain open. |
