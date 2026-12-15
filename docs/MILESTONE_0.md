# Milestone 0 audit

## Findings and fixes

| Finding in the starter | Change |
| --- | --- |
| Literal newline escapes in requirements, dotenv and ignore files | Repaired all three; prevented local env files and SQLite artifacts from being tracked. |
| Chat required an extra third-party HTTP library, gave generic failures for unavailable models, and kept failed prompts | Used the Python HTTP client with loopback-only requests, no proxy or redirects, model availability checks, explicit timeouts, and a bounded history of complete successful turns. |
| Capitalized Vietnamese find commands could crash while splitting the input | Added case-insensitive parsing, English equivalents, and usage feedback for missing arguments. |
| File enumeration could list links to external paths and there was no simple read tool | Resolve and check explicit paths against authorized roots, skip links and Windows reparse points during enumeration, and limit UTF-8 reads to 64 KiB. |
| App launching depended on executable lookup and browser launch feedback was unconditional | Resolve the built-in Windows executables from System32, keep arguments fixed and use the browser return value for feedback. |
| SQLite connections relied on object disposal, memory search had wildcard side effects, and there was no recall list or removal flow | Close connections explicitly, search literal text with Unicode case folding, and require confirmation to delete a specific memory. The existing table schema is supported. |
| The CLI did not track tool invocations or support chat-only mode | Log tool names and failure types; use a configuration toggle to block tools, including memory. |

## Verification checklist

- [x] Reproduced the broken starter dependency manifest and repaired installation in a fresh Python 3.12 Linux venv. `pip check` found no broken requirements.
- [x] Compiled the source and tests and ran 17 tests. Sixteen passed and the Windows-only environment/path test was skipped.
- [x] Exercised the actual CLI with help, listing and reading files, chat over HTTP against a local Ollama test server, and error handling after the server stopped.
- [ ] On Windows, use the README to install, verify the test suite, launch the three system apps and the default browser, and chat with the downloaded Ollama model. The Linux session exercised launch/browser calls with mocks and had no Ollama model.
- [ ] On Windows, verify user profile expansion and check directory junction handling with the target filesystem.

The file policy is for user-selected local folders. Keep roots narrow and avoid folders writable by untrusted processes. Paths are checked before opening, so concurrent local changes to those folders are outside this boundary.

## Next milestone

After the Windows smoke checks, extract the tool registry and permission policy, standardize tool input and output, and extend coverage for runtime failures. Model-driven tool calls follow in Milestone 2.
