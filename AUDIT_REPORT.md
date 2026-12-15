# Project JARVIS · Revision 2 Phase 0 audit

**Audited baseline** — GitHub `main` at [`7f096cfa249f238a856836184b964b545a6c4dbb`](https://github.com/kekhongcuoi/project-jarvis-mvp/commit/7f096cfa249f238a856836184b964b545a6c4dbb), checked on December 16, 2026 (Asia/Saigon). I downloaded the GitHub source archive, checked its embedded commit and archive integrity, and reviewed all 14 tracked files. The baseline predates Revision 2.

**Decision** — Keep the Python CLI and reuse its working chat path for a narrow, text-only desktop foundation. Isolate chat from command dispatch before connecting the desktop. Separate backend availability, Ollama connectivity, and model availability in the first desktop status view.

Revision 2 §§13–14 govern architecture and phase order. The original security requirements in §6 still apply. The older next-milestone advice in `docs/MILESTONE_0.md` predates the desktop-first roadmap. Phase 0 delivers this report and verification. Application source and configuration were left at the audited revision.

## Architecture and inventory

```mermaid
flowchart TD
    CLI["Python terminal"]
    Core["Assistant and command parser"]
    Config["Dotenv and app allowlist"]
    Ollama["Ollama loopback HTTP"]
    Tools["File, app, web and system tools"]
    Memory["SQLite memories"]
    CLI --> Core
    Config --> Core
    Config --> Tools
    Core --> Ollama
    Core --> Tools
    Core --> Memory
```

| Area | Existing code and behavior | Revision 2 destination |
| --- | --- | --- |
| Entry point | `jarvis/__main__.py` runs the blocking CLI and renders text. `jarvis/__init__.py` marks the Python package. | Keep the CLI for diagnostics. Add Tauri 2/Rust shell and a TypeScript chat, overlay and settings frontend. React is the baseline in §13.2. |
| Assistant | `jarvis/assistant.py` handles English/Vietnamese commands, stores recent turns in process, and renders tool outcomes as strings. Model answers are returned as text. | Reuse the chat behavior through a dedicated entry point, then add conversation, state and tool coordination inside the single Python backend. |
| Provider | `jarvis/llm.py` calls `/api/tags` and non-streaming `/api/chat`. It validates loopback-style endpoints and disables HTTP proxies and redirects. | Keep Ollama local, add a narrow provider interface and actionable health/error results, then add streaming and cancellation with the event contract. |
| Tools and permissions | `jarvis/tools.py` provides app allowlisting, fixed browser search, system info, and read-only file operations. `jarvis/config.py` loads dotenv, approved roots, app aliases and chat-only mode. `config/apps.json` contains three Windows app entries. | Keep policy in the backend. Add typed dispatch, per-tool validation and structured outcomes in Phase 2. |
| Persistence | `jarvis/memory.py` stores explicitly requested memories and timestamps in SQLite, with parameterized SQL and a confirmation prompt for deletion. The default database is repo-local. | Use a Windows application-data location for installed use, preserve existing memories, and introduce independently managed conversation, settings and task data as needed. |
| Supporting files | `.env.example`, `.gitignore`, `requirements.txt`, `README.md`, `docs/MILESTONE_0.md`, and `tests/test_mvp.py` cover the prototype setup and test suite. | Preserve the working developer setup, add Windows verification and update documentation alongside each later change. |

```mermaid
flowchart TD
    Shell["Tauri shell and process lifecycle"]
    UI["Chat, tray and overlay"]
    Gateway["Authenticated loopback API and events"]
    Core["Python assistant core"]
    Policy["Permissions and approvals"]
    Runtime["Registered Windows tools"]
    Storage["Local SQLite"]
    Ollama["Local Ollama"]
    Voice["Optional local voice"]
    Avatar["Optional 2D or VRM renderer"]
    Shell --> UI
    Shell -->|"Owns backend process"| Gateway
    UI <-->|"HTTP and WebSocket"| Gateway
    Gateway <--> Core
    Core --> Ollama
    Core --> Storage
    Core --> Policy
    Policy --> Runtime
    Core <--> Voice
    UI -->|"Visual state and approved cues"| Avatar
```

The target is one Python modular monolith behind the desktop shell. The backend owns task and assistant state. The frontend renders results received from the backend, and avatar adapters consume visual state. Voice and avatar components remain independently optional.

## Prioritized findings

Priority reflects exposure and dependency order. **P1** must be resolved before the affected capability is exposed. **P2** is a core hardening or usability item. **P3** is deferred product work.

| ID | Priority and evidence | Finding and acceptance target |
| --- | --- | --- |
| A1 | **P1 · Reproduced** · `llm.py:23–73`, `config.py:7–10`, `README.md:17–27` | At a non-default URL, missing-model guidance prints a bare pull command without identifying the server that returned the empty list. The Ollama CLI uses `OLLAMA_HOST` while JARVIS reads `OLLAMA_BASE_URL`, so the two can target different servers. A stub also reproduced the same missing-model message for a generic chat HTTP 404 after a successful model listing. Return distinct states for invalid URL, unreachable service, unavailable model and invalid upstream response. Include the configured local endpoint in diagnostics and document how to list/pull from that same server. |
| A2 | **P1 · Code inspection** · `assistant.py:44–88`, `__main__.py:12–18` | The public CLI input handler interprets explicit commands before falling back to chat. A general desktop chat endpoint that calls it would inherit that behavior. Internally, an unmatched tool name falls through to memory search. Keep Phase 1 requests on a dedicated chat entry point. Before desktop tools are exposed, make dispatch explicit, reject unknown names, validate arguments and require backend policy on every invocation. |
| A3 | **P1 · Code inspection** · `config.py:13–22`, `tools.py:55–114` | Static traversal, sibling-path and symlink checks pass on Linux. Path validation and file open are separate operations, and recursive enumeration assumes checked directories stay stable. Treat this boundary as suitable for trusted CLI folders only. Require Windows filesystem validation and bounded traversal before enabling file tools through the desktop. |
| A4 | **P1 · Architecture gap** · Rev 2 §§13.8–13.9 | The repository has no backend listener, authenticated request path, health endpoint, or process owner. Even the first desktop slice needs loopback bind, a per-instance credential, origin rules, request bounds, and an explicit lifecycle. Handle port conflicts without attaching blindly to an unrelated process or terminating externally managed Ollama. |
| A5 | **P2 · Code inspection** · `memory.py:5–16,26–48`, `assistant.py:98–113` | Explicit memories currently persist under the project directory. The deletion confirmation checks ID plus text, but has no expiry or stable record version. One local interactive confirmation works in tests. Before exposing mutation to multiple clients, bind approval to the precise action and record identity/version, invalidate it after use or expiry, and record outcomes without memory contents. Add a tested migration to the Windows application-data directory with restart and retry coverage. |
| A6 | **P2 · Code inspection** · `assistant.py:63–96,115–122`, `llm.py:33–73`, `tools.py:75–106` | History is capped at ten messages, while individual prompts and Ollama response bodies have no explicit size budget. Socket timeouts are present, but there is no end-to-end cancellation or typed handling for every upstream transport failure. File search caps matches rather than scan effort, and file listing sorts the full directory before truncating. Add bounded inputs, responses and scan effort, structured outcome/timing logs, and a cancellation path before exposing concurrent calls. |
| A7 | **P2 · Code inspection plus user observation** · `tools.py:16–51`, `README.md:9–27` | App launch uses fixed arguments and requests a process start. Browser search hands an encoded URL to the default browser. Real Windows launch behavior is still unverified. Disk metrics cover the home drive only. The Windows session shown earlier in this conversation successfully ran system info and reported a missing chat model. Add a Windows smoke matrix for the built-in apps, default browser, Vietnamese paths and alternate Ollama ports. Add explicit drive selection only when the system tool receives a typed schema. |
| A8 | **P3 · Planned** · Rev 2 §§13.5–13.13 | Desktop settings persistence, full event resync, voice, avatar adapters, workflows, packaging and startup integration span later phases. A CLI shortcut is useful locally, while supported startup belongs to the opt-in packaging work. Keep the desktop foundation functional with avatar rendering disabled. |

Reviewed defaults include chat-only mode, fixed app aliases, no filesystem mutation tool, manual memory deletion confirmation, and no model-to-tool dispatch in the existing chat path. Log messages currently include tool name and some failure types, without a structured completion or approval record. Browser search deliberately sends its search terms to the search provider. Keep that explicit user action separate from local inference and tool data.

## Verification on the audited source

Environment was Linux, Python 3.12.16 and SQLite 3.55.0. I exercised the files from the GitHub archive. The focused process-level smoke used an existing Python environment with the runtime dependencies and a local HTTP stub.

| Check | Actual result |
| --- | --- |
| Fresh venv and `pip install -r requirements.txt` | Passed. Installed `python-dotenv==1.2.4` and `psutil==7.2.2`. |
| `python -m pip check` | Passed. No broken requirements. |
| `python -m compileall -q jarvis tests` | Passed. |
| `python -m unittest discover -s tests -v` | 17 discovered, 16 passed, 1 skipped. The skipped case requires native Windows `%USERPROFILE%` expansion. |
| Lint | Ruff 0.17.7 reported two findings. B018 at `jarvis/llm.py:29` flags the bare port property read, which currently triggers port validation and should remain semantically effective. SIM117 at `tests/test_mvp.py:194` suggests combining nested test context managers. |
| CLI and real loopback HTTP transport | Passed. Help, system info, listing and reading temporary UTF-8 files, and two chat turns through a local Ollama HTTP stub. The second request carried the prior turn. |
| Ollama error checks | Offline service produced a readable message and the CLI remained usable. Empty tags produced missing-model guidance. A generic POST 404 reproduced A1 after a positive tags response. |
| Existing file and SQLite tests | Passed for reads, search, traversal and static symlink checks, SQLite initialization, Unicode search, confirmation cancellation and confirmed deletion. Browser and app launch were mocked. |

Native Windows filesystem and process behavior, real Ollama inference, and the user's configured model store were outside this Linux run. The Windows evidence in the conversation confirms the CLI can start and execute system info on that machine. It does not establish successful live inference. No Tauri build is available in this baseline.

## Dependencies and Windows baseline

| Scope | Requirements and decisions |
| --- | --- |
| Current Python CLI | Python 3.11+ per README, stdlib HTTP, SQLite, and unittest. Required packages are `python-dotenv>=1.0.1` and `psutil>=6.0.0`. The tested versions above are observations. Add controlled development dependency versions when adding CI. |
| Live model service | Ollama with a user-selected installed local model and an agreed loopback endpoint. The current example is `qwen2.5:3b`. Ollama lists Windows 10 22H2 or later and hardware-specific driver requirements. Custom storage and the server's port remain user settings. [Ollama Windows requirements](https://docs.ollama.com/windows) |
| Phase 1 development | Tauri 2, Rust with the Windows MSVC toolchain, Microsoft C++ Build Tools with Desktop development with C++, Edge WebView2, and Node.js LTS for the TypeScript frontend. Choose a maintained Python HTTP stack for the narrow API in the first implementation PR and record its versions. [Tauri prerequisites](https://v2.tauri.app/start/prerequisites/) |
| Later phases | Choose local STT/TTS, VAD and optional wake-word components after profiling supported devices. Check licensing and redistribution for renderer and speech dependencies before packaging. |

## Implementation plan

Each row is intended as a reviewable PR. Phase 1 takes the chat path first and retains the CLI as a regression target. The roadmap can progress without relocating the entire package.

| PR | Scope and likely touch points | Acceptance gate |
| --- | --- | --- |
| 1.1 | Extract a callable chat path around `jarvis/assistant.py` and `jarvis/llm.py`. Add typed endpoint/model diagnostics and bounded errors. Update the Windows setup docs to explain both endpoint settings using a non-default-port example. Add Linux and Windows checks for the existing CLI. | Existing CLI commands and tests pass. Stub tests cover a working custom port, offline service, missing model, generic HTTP failures and a malformed response. Windows verifies the configured model on the selected instance with a short manual chat. |
| 1.2 | Add a thin Python entry point for loopback health and text chat. Establish validated request/response schemas, per-process credentials, origin handling, payload limits and separate backend and model status. Route to chat only. Preserve the current CLI entry point. | Unauthenticated or invalid requests fail before provider calls. Health distinguishes backend ready, Ollama offline and model unavailable. A failed bind reports the conflict. Concurrent requests cannot interleave one conversation's turns. |
| 1.3 | Add `apps/desktop` with a minimal Tauri shell and chat view. The shell starts one backend, tracks its identity and owns its shutdown. The app can open with backend offline and can retry. | Windows development build opens from its executable and sends a text message without a user-run terminal. Offline, wrong-model, unavailable port and backend restart cases present actionable status. Quit ends only the process the shell owns. |
| 1.4 | Add tray and overlay controls, persisted overlay/tray/hybrid preference and clear quit behavior. Use the Windows known-folder mechanism for new per-user desktop settings. | Tray restores the window, hiding the overlay preserves the current session, hybrid preference survives restart, and startup remains opt-in when later supported. |
| 2.1 | Add tool registry, input validation, policy checks and structured outcome logging in the Python core. Introduce per-action approval for mutation. Keep desktop tool access disabled until policy coverage is demonstrated. | Unknown tools are denied, chat-only mode applies through every entry point, and expired or previously consumed approval is rejected. Windows tests cover approved folders, denied paths, junctions, and safe executable resolution. |
| 2.2 | Add SQLite migration and independently managed conversations and memories. Add versioned events, correlation IDs, streaming, cancellation and reconnect/resync in the authenticated gateway. | Existing memories survive migration and reruns. Reconnect retrieves authoritative state, ordered chat deltas repaint correctly, and cancellation leaves a coherent conversation. |

Revision 2 then calls for Phase 3 local push-to-talk and interruptible speech, with wake word opt-in after push-to-talk is stable. Phase 4 adds optional and interchangeable 2D/VRM rendering. Phase 5 covers approval-gated workflows, and Phase 6 covers packaging, updates and startup integration.

**Phase 0 exit** — Repository and specification reviewed, baseline checks recorded, and issues linked to reviewable follow-up work. The first Phase 1 gate is a successful Windows chat against the intended Ollama endpoint and a desktop-facing chat path with explicit request boundaries.
