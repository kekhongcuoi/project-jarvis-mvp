# Revision 3 Computer Use audit

Audited GitHub main at `0799e9a` (JARVIS Desktop 0.2.2) against the V3 addendum. The baseline Python suite ran 38 tests with 37 passing and the Windows-only test skipped on Linux.

| Existing component | Source | Revision 3 integration |
| --- | --- | --- |
| Assistant Core and local model provider | `jarvis/assistant.py`, `jarvis/llm.py`, `DesktopCore.chat` and `streaming_chat` | Keep existing chat intact. Observation is an explicit desktop tool. A later workflow may present validated results to Core after applying the action policy. |
| Agent Orchestrator | `DesktopCore.plan_task`, `start_steps`, `execute_task`, and `stop_task` | Extend the existing runner for typed steps and verification in later phases. Its model-planned registry currently contains diagnostic operations only. |
| Tool Registry | `DesktopCore.run_tool` and `WORKFLOW_TOOLS` | Register observation in the existing explicit desktop registry. Future Computer Use steps need their own per-step schema and must remain outside the diagnostic model plan until guarded. |
| Permission Layer | `jarvis/config.py`, `require_tools`, `approval_lock`, one-use approval tokens | Reuse chat-only enforcement. Add an independent, opt-in scope for observation. Future actions should reuse the existing approval mechanics with immutable action, target, expiry and verification bindings. |
| Desktop UI and native shell | `apps/desktop/index.html`, `src/main.ts`, `src-tauri/src/main.rs` | Add a read-only observation panel to the main window. Reuse the native `/tools` bridge. Preserve startup, tray, overlay, settings and avatar lifecycle. |
| Memory | `jarvis/memory.py`, SQLite desktop settings/memories | Save only settings for enabling or excluding observation. Keep the image and tree transient. Do not write them to tasks, memories or chat history. |
| Logging | `jarvis.desktop.LOGGER`, native backend log | Reuse tool outcome logging. Log operation names and outcomes without screen, control text or window titles. |
| Local API and events | `DesktopServer`, `Handler.authenticate`, Tauri bridge, versioned chat NDJSON | Keep existing token, loopback, no-store and connection bounds. Use the authenticated request/result path for one-shot observation. Later workflow events should extend the existing transport contract. |

## Sequence and file impact

1. **Desktop and Ollama.** Current Rust/Tauri shell and configured loopback Ollama provider are the baseline. Existing tests cover service startup, authenticated health, model readiness, and local endpoint validation.
2. **Chat and voice.** Current streaming text, cancellation, push-to-talk, offline transcription and voice playback are the baseline. Reuse their tests and leave the code paths intact. Live audio and a running Ollama instance require Windows acceptance.
3. **Observation.** Add a Windows-only observer in `jarvis/computer_use.py` and register it in `jarvis/desktop.py`. Add scope settings and an explicit capture panel under `apps/desktop`. Extend the current Windows requirements and build to make the backend adapter available, and test permissions, focus changes and target selection.
4. **Supervised input.** Add typed actions and target revalidation to the observer contract. Start with accessibility-backed operations in known safe controls. Bind approvals to one action and scope. Verify an explicit postcondition after execution and use the existing cancellation path; test focus loss, stale controls and stopping.
5. **Multi-step workflow.** Extend the existing task runner with typed checkpoints, verification, bounded recovery, and confirmed scope. Test File Explorer first and a managed browser profile separately. Add workflow events without changing chat event semantics.
6. **Avatar.** The existing `src/avatar.ts` supports local image and VRM rendering. Test with actual 2D/3D assets and connect any necessary visual state transitions through the existing renderer. Final artwork is a separate input.
7. **Scoped autonomy.** Build on the verified supervised workflow path. Enforce app, goal, duration and action bounds on the backend; pause for out-of-scope or consequential actions. Validate a real adapter workflow (including QGIS export with output verification) before calling it complete.

No breaking change is required for observation. Windows UIA providers vary by application and integrity level. The UI must report a partial observation when UIA is unavailable. An image preview is a window capture and is deliberately not exposed to the model or used to infer input coordinates. Monitor metadata and previews must distinguish display resolution from image size. Real Windows testing should include a secondary display with different DPI, a focus change during capture, a denied executable, and a window with sensitive controls.
