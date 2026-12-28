# Design & Key Decisions — MCP Terminal Controller (`mcp-terminal-controller`)

## 1. Goal & Scope Control
- **Core User Loop**: Enable any MCP client or AI Agent to create, control, stream incremental output from, interact with (REPL / prompts / control keys), monitor, and cleanly terminate persistent local POSIX PTY terminal sessions over both `stdio` and authenticated `Streamable HTTP`.
- **Timebox**: 55 minutes total (Gate 1 alignment & critique -> Gate 2 vertical slice quick check -> Gate 3 reproducible tests, independent interviewer QA, bounded polish).
- **P0 (Must Ship)**:
  - POSIX PTY persistent session engine (`pty.openpty` + `os.setsid` process groups + non-blocking `asyncio` reader).
  - Bounded Ring Buffer (`1 MiB`/session default) with monotonic byte-offset `cursor`, explicit `truncated`/`dropped_bytes` reporting, UTF-8 boundary alignment, and ANSI/OSC/`\r` progress-bar sanitization.
  - 7 orthogonal structured MCP Tools (`terminal_create_session`, `terminal_run_command`, `terminal_write`, `terminal_read`, `terminal_get_status`, `terminal_list_sessions`, `terminal_terminate_session`) + 1 read-only MCP Resource (`terminal://sessions`).
  - Dual transport: `stdio` + `Streamable HTTP` (MCP 2025-03-26) with constant-time Bearer Token authentication, `Origin` validation (DNS rebinding protection), default `127.0.0.1` binding, and `/health` probe.
  - Application-layer security & stability controls: `--workspace-root` `realpath` confinement (blocks `../` & external symlinks), host secret env scrubbing, active-vs-retained session quotas, idle/max-lifetime watchdog, graceful `SIGINT -> SIGTERM -> SIGKILL` `SID`/`tcgetpgrp` teardown with `/proc/<pid>/stat` `starttime` identity verification + `waitpid` reaping, structured audit log with `sensitive=true` redaction.
  - Reproducible `verify.sh` covering unit, integration, security/chaos, and real official MCP Client E2E over both `stdio` and `Streamable HTTP` (including live remote forwarding handshake), plus ready-to-use client integration configs (Manus Custom MCP / Claude Desktop / Cursor).
- **P1 (Stretch)**:
  - `terminal_resize` tool (`TIOCSWINSZ` + `SIGWINCH`).
  - Live remote Streamable HTTP handshake via sandbox ephemeral HTTPS forwarding URL + Bearer Token.
- **Non-Goals (Explicitly Excluded & Why)**:
  - **OS kernel-level container/VM isolation**: Cloud sandbox lacks Docker daemon / root namespaces; documented honestly as an application-layer boundary (strong isolation requires wrapping the server inside Docker/Bubblewrap/unprivileged OS user).
  - **Regex-based shell command blacklists**: Trivially bypassable (base64/indirection) and creates false security; rejected in favor of hard spawn-time boundaries + auditability.
  - **Full graphical web terminal UI (xterm.js) / multi-tenant auth**: Out of scope for core MCP protocol and Agent reliability focus.
  - **Windows ConPTY & cross-restart session persistence**: Scoped to POSIX PTY; PTY fds are bound to OS kernel process lifetime.

## 2. Architecture Overview
```text
MCP Clients (Manus Custom MCP / Claude Desktop / Cursor / Official MCP Client SDK)
       | stdio (JSON-RPC)                         | Streamable HTTP (Bearer + Origin + /health)
       v                                          v
+---------------------------------------------------------------------------------+
| MCP Protocol & Auth Layer (src/mcp_terminal/server.py, http_auth.py)            |
|  - 8 Tools + terminal://sessions Resource + Structured Error Envelope           |
|  - Bearer token middleware (UTF-8 bytes hmac.compare_digest) + strict Origin guard + /health |
+----------------------------------------+----------------------------------------+
                                         v
+---------------------------------------------------------------------------------+
| SessionManager & Watchdog (src/mcp_terminal/manager.py, security.py)            |
|  - workspace_root realpath guard     - env secret scrubber                      |
|  - 3 decoupled containers: _active_sessions / _retained_outputs / _pending_cleanups |
|  - idle/max-TTL reaper + atexit shutdown without conflating buffer & OS handles |
+----------------------------------------+----------------------------------------+
                                         | 1 : N
                                         v
+---------------------------------------------------------------------------------+
| PtySession + SessionProcessTracker + RetainedSessionOutput                      |
|  - pty_session.py: POSIX PTY master/slave + setsid + TIOCSWINSZ                 |
|  - process_tracker.py: Linux pidfd_open/pidfd_send_signal + SID/starttime guard |
|  - retained_output.py: pure read-only post-exit replay (zero OS fds/handles)    |
|  - asyncio non-blocking reader -> Bounded RingBuffer (1 MiB) + Monotonic Cursor |
|  - UTF-8 incomplete-tail holdback + ANSI/OSC/CR sanitizer + CR (\r) key codec   |
+---------------------------------------------------------------------------------+
```

**State Lifecycle**: `starting -> running -> (exited | terminated | timed_out) -> purged` (with `failed` if spawn fails). Once a session enters a terminal state, OS child processes are reaped (`waitpid`) and PTY fds are closed immediately, while the Ring Buffer remains readable during the retention window so Agents never lose final crash/error output.

## 3. Key Decisions & Trade-offs (ADR)
| Decision | Chosen Option | Rejected Alternative | Rationale & Trade-off | Human Override / Note |
| :--- | :--- | :--- | :--- | :--- |
| D1. Transport & Client Verification | Dual `stdio` + `Streamable HTTP` + Official SDK E2E + Remote HTTPS handshake | `stdio`-only or HTTP-only | Covers both local desktop MCP clients and remote/cloud MCP clients (e.g. Manus Custom MCP). | Confirmed Option A (`all a`) |
| D2. PTY & Output Buffering | POSIX PTY + `setsid` + `1 MiB` Ring Buffer + monotonic byte cursor + UTF-8 alignment & ANSI/CR cleaning | `subprocess(PIPE)` or unbounded log list | Genuine `isatty()`, REPL/`Ctrl+C`/password `ECHO` semantics; prevents OOM and surfaces `truncated`/`dropped_bytes` explicitly. | Confirmed Option A + 4 pre-code refinements |
| D3. MCP Tool Contract & Completion Detection | 8 orthogonal Tools (7 P0 + `terminal_resize`) + `wait_ms`/`settle_ms` quiescence detection + optional direct `command` mode on `create_session` | 4 minimal tools or fragile shell sentinel markers | Quiescence window works for both fast commands and interactive prompts without sentinel pollution; direct `command` mode gives exact `exit_code`. | Added during human-requested pre-code assessment; confirmed Option A |
| D4. Security & Command Policy | Spawn-time boundaries (`workspace_root`, env scrubbing, quotas, UTF-8 bytes Bearer + strict `urlsplit` Origin guard, `sensitive=true` audit redaction) without regex command blacklists | Bypassable regex command blocklist or Docker-per-session | Honest application-layer boundary (avoids false security of regex blacklists); documents OS-level containerization requirement clearly. | Confirmed Option A (`all a`); hardened Origin/Bearer/SID teardown in Gate 3 polish |
| D5. Gate 2 Review Format | Real MCP Client E2E demo trace (REPL + `y/n` + streaming + `Ctrl+C` + teardown) | Extra web dashboard UI | Keeps 100% focus within 55-min timebox on MCP Server reliability and verification depth. | Confirmed Option A (`all a`) |

## 4. Edge Cases, Security, Privacy & Product Boundaries
- **Edge & Failure Modes**:
  - Output flood (>1 MiB): Ring buffer drops oldest bytes without blocking PTY writer; `terminal_read` reports `truncated=true`, `dropped_bytes`, and adjusted `next_cursor`.
  - UTF-8 split across buffer/chunk boundaries: Incomplete trailing UTF-8 bytes (1–3 bytes) are held back until next read unless the session has exited.
  - Process crash/exit before final read: Closed sessions move to a read-only retention buffer (default 5 min / max 20 sessions) while freeing active session slots and closing PTY fds immediately.
  - Invalid session ID, write to exited session, invalid key/dimensions/wait bounds: Returns a unified structured error payload (`is_error=true`, `ok: false`, `error_code`, `message`, `hint`) without propagating uncaught tool exceptions to the client.
- **Security & Privacy Controls**:
  - Path traversal (`../`) and symlink escape outside `--workspace-root` blocked via `os.path.realpath` + `os.path.commonpath`.
  - Sensitive host environment variables (`*_KEY`, `*_SECRET`, `*_TOKEN`, `*_PASSWORD`, `OPENAI_*`, `AWS_*`, etc.) stripped before spawning children; safe baseline inherited (`PATH`, `HOME`, `LANG`, `LC_*`, `TERM`, `USER`).
  - Streamable HTTP enforces constant-time Bearer Token verification (`401` on missing/wrong token), rejects non-allowed browser `Origin` headers (DNS rebinding defense), and binds `127.0.0.1` by default.
  - Audit logs (`stderr` / optional JSONL) never log Bearer tokens and redact `terminal_write` payloads (always redacted when `sensitive=true`, and payload text omitted by default in favor of byte length).
- **Honest Product Boundaries**:
  - Once inside an interactive shell, commands run with the current OS user's permissions; `workspace_root` restricts session creation `cwd` rather than kernel filesystem syscalls. Production untrusted-agent deployments must run this server inside a container or sandboxed OS user.
  - Process termination covers the PTY foreground process group (`tcgetpgrp`) and all process groups sharing the session's POSIX SID (`SID == leader_pid`); processes that deliberately call `setsid()` to daemonize out of the session require Linux cgroups or PID-namespace container isolation.
  - Output sanitization (ANSI/OSC/CR) is single-chunk best-effort; cross-chunk stateful OSC parsing, HTTP multi-tenant session ownership, dirfd-pinned `cwd` against TOCTOU symlink races, and raw binary output fidelity are explicitly deferred to Known Limitations.
  - Optimized for line-oriented REPLs, builds, tests, long-running servers, and prompts; full-screen ncurses TUIs (`vim`, `htop`) are not primary targets.

## 5. AI Workflow & Human Judgment Notes
- **Gate 1 — Pre-Code Critical Blind-Spot Review (Human Pause & Override)**:
  - Instead of rubber-stamping the initial Gate 1 packet, the user explicitly paused before coding to request a blind-spot assessment covering security trade-offs and low-level PTY pitfalls.
  - This intervention produced 4 pre-code upgrades adopted before line 1 of implementation: (1) `wait_ms` + `settle_ms` quiescence detection and dual shell/direct-command session modes, (2) `\r` CR Enter semantics + UTF-8 tail alignment + `\r` progress-bar collapse, (3) active quota vs closed-session retention separation for post-crash output inspection, and (4) Streamable HTTP `Origin` validation + `sensitive=true` audit redaction.
  - The user confirmed all Option A trade-offs (`all a`), explicitly rejecting bypassable regex command blacklists and unnecessary web UI sprawl in favor of honest application-layer boundaries and protocol-level E2E verification.
- **Gate 2 — Interactive Vertical-Slice Critique (`1.优化，2.通过`)**:
  - After inspecting live dual-transport official MCP Client traces, the user approved the 8-tool contract and defaults while directing an immediate fix for interactive-shell startup double-echo (`wait_for_initial_ready()`), explicitly preserving `cursor=0` replayability.
- **Gate 3 — Independent Audit Triage, Remote Manus Integration & Bounded Round-2 Scope Ruling**:
  - Following the first fresh-context interviewer audit (`3.17 / 5.0`), the user triaged findings into a single bounded fix round (closing all `2 P0 + 6 P1` items while intentionally deferring `P2` items to Known Limitations) and required permanent regression tests inside `verify.sh`.
  - The user then requested a deep-dive analysis of high-concurrency interactive session bottlenecks and a runnable Manus Custom MCP client configuration + live public HTTPS integration test (`examples/client_configs/manus_connector_draft.json`, `examples/test_manus_integration.py` — 5/5 passed).
  - After Round-1 Delta Re-Verify (`3.67 / 5.0`) left 3 residual items (`P0-2`, `P1-1`, `P1-6`), the user authorized a strictly timeboxed (<=6 min) surgical polish round restricted to **only** those 3 boundaries (`urlsplit` `ValueError` guard, `/proc/<pid>/stat` `starttime` re-verification, and `PR_SET_CHILD_SUBREAPER` process-tree attribution), prohibiting scope expansion; Round-2 independent verification closed `8/8` P0+P1 items (`4.17 / 5.0`).
- **Post-Acceptance Deduction Drill-Down & SOP Feedback Loop**:
  - The user audited the exact per-dimension deductions behind `4.17 / 5.0` and directed three targeted follow-throughs: (1) expose numeric bounds and `Literal` enums directly in MCP Tool JSON Schemas and unify Pydantic validation errors with domain errors into one `is_error=True` + `{ok: false, error_code, message, hint}` contract (`TerminalMCPServer`), (2) remove overclaiming phrasing from inline source comments as well as docs, and (3) codify all 4 engineering lessons back into the reusable `interview-delivery-sop` skill template.
- **Round-5 High-ROI Structural Polish (`高 ROI 然后重审`)**:
  - After inspecting the exact `4.42 → 5.0` gap breakdown, the user authorized one final high-ROI polish targeting only the two highest-leverage remaining gaps while explicitly keeping containerization/multi-tenancy/soak tests out of scope:
    1. **D3 Decoupling & Linux `pidfd`**: Split process-tree identity/cleanup into `SessionProcessTracker` (using `os.pidfd_open` + `signal.pidfd_send_signal` for kernel-atomic per-PID signaling with `starttime` fallback) and post-exit replay into pure read-only `RetainedSessionOutput`, tracked across three distinct `SessionManager` containers (`_active_sessions`, `_retained_outputs`, `_pending_cleanups`).
    2. **D1 Strict Dynamic Tool Schemas + Custom HTTP Wire Test**: Rebuilt tool argument validators via `_StrictFuncMetadata` (`extra="forbid"`, `strict=True`, bypassing string pre-parse coercion, `additionalProperties: false`, `terminal_write` `anyOf` requirement, and dynamic `SecurityConfig` upper bounds), plus live custom-config Streamable HTTP wire regression (which also caught and fixed un-clamped default timeouts in `SecurityPolicy.__init__`).
    3. **D4 Verifiable Git Diff**: Initialized canonical Git history with the Round-4 frozen baseline commit so Round-5 independent verification inspects real `git diff`.
