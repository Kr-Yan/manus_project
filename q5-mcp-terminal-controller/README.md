# MCP Terminal Controller (`mcp-terminal-controller`)

A production-oriented Model Context Protocol (MCP) server that gives AI Agents and MCP clients persistent, interactive local POSIX PTY terminal sessions over both **`stdio`** and authenticated **`Streamable HTTP`** (MCP 2025-03-26).

Unlike naive one-shot `subprocess.run` wrappers, `mcp-terminal-controller` manages real pseudo-terminals (`pty.openpty` + `setsid` POSIX sessions), monotonic byte-offset incremental output cursors, memory-bounded ring buffers (`1 MiB` default) with explicit truncation reporting, UTF-8 multibyte tail alignment, ANSI/OSC/`\r` progress-bar sanitization, control-key injection (`CTRL_C`, `CTRL_D`, `ENTER`, arrows), and POSIX session (`SID` + `tcgetpgrp`) process-tree teardown.

## Quick Start

```bash
cd /home/ubuntu/mcp-terminal-controller
uv venv .venv
uv pip install --python .venv/bin/python -e ".[dev]"

# Run the complete reproducible verification suite (unit + security + dual-transport E2E)
bash verify.sh
```

## Running the MCP Server

### 1. Local `stdio` transport (Claude Desktop, Cursor, VS Code, local Agents)
```bash
.venv/bin/mcp-terminal-server \
  --transport stdio \
  --workspace-root /path/to/your/workspace
```

### 2. Authenticated `Streamable HTTP` transport (Manus Custom MCP / remote clients)
```bash
.venv/bin/mcp-terminal-server \
  --transport streamable-http \
  --host 127.0.0.1 \
  --port 8765 \
  --workspace-root /path/to/your/workspace \
  --auth-token "replace-with-high-entropy-secret"
```
* Health check (no auth): `GET http://127.0.0.1:8765/health`
* MCP endpoint (Bearer required): `POST/GET/DELETE http://127.0.0.1:8765/mcp` with `Authorization: Bearer <token>`
* When exposing behind a reverse proxy (e.g., sandbox ephemeral HTTPS forwarding), bind `--host 0.0.0.0` and pass the exact forwarded hostname in `--allowed-hosts "127.0.0.1:*,localhost:*,<forwarded-host>"` (or `*` to disable Host allowlisting when relying solely on Bearer auth).

## Connecting Real MCP Clients

### Manus Custom MCP Connector (Streamable HTTP)
* **Transport**: Streamable HTTP
* **Server URL**: `https://<forwarded-host>/mcp` (or local tunnel URL)
* **Custom Header**: `Authorization: Bearer <your-auth-token>`

### Claude Desktop / Cursor (`stdio`)
```json
{
  "mcpServers": {
    "terminal-controller": {
      "command": "/home/ubuntu/mcp-terminal-controller/.venv/bin/mcp-terminal-server",
      "args": [
        "--transport", "stdio",
        "--workspace-root", "/home/ubuntu/mcp-terminal-controller"
      ]
    }
  }
}
```

## Exposed MCP Surface

### Tools
1. `terminal_create_session` — Create an interactive shell PTY or direct `command` PTY session confined to `--workspace-root`.
2. `terminal_run_command` — Send a command line (CR `\r`) and wait up to `wait_ms` for output to settle (`settle_ms` quiet window) or exit.
3. `terminal_write` — Write interactive input (REPL, `y/n` prompts) and/or control keys (`CTRL_C`, `CTRL_D`, `CTRL_Z`, `ENTER`, `TAB`, `ESC`, arrows); supports `sensitive=true` for audit redaction.
4. `terminal_read` — Incremental monotonic-cursor reading with bounded long-poll (`wait_ms` up to 10s), explicit `truncated`/`dropped_bytes`, UTF-8 alignment, and optional `strip_ansi`.
5. `terminal_get_status` — Inspect lifecycle state, PID/PGID, `exit_code`, uptime, idle time, byte counters, and truncation state.
6. `terminal_list_sessions` — List active and retained closed sessions plus concurrency quota usage.
7. `terminal_terminate_session` — Escalating process-group teardown (`SIGINT -> SIGTERM -> SIGKILL` via `killpg`), `waitpid` reaping, fd cleanup, optional immediate buffer purge (`remove=true`).
8. `terminal_resize` — Update PTY `TIOCSWINSZ` (`cols`/`rows`) and dispatch `SIGWINCH`.

### Resource
* `terminal://sessions` — Read-only JSON overview of active and retained sessions.

## Security & Honest Product Boundaries
* **Enforced**: Spawn-time `--workspace-root` `realpath` confinement (blocks `../` and external symlinks), host secret env scrubbing (`OPENAI_*`, `AWS_*`, `*_KEY`, `*_SECRET`, `*_TOKEN`, etc.), concurrency/buffer/timeout quotas, UTF-8 bytes constant-time Bearer token auth + strict `urlsplit` `Origin` DNS-rebinding defense on Streamable HTTP, pre-write parameter validation (zero side effects on `INVALID_ARGUMENT`), POSIX session (`SID` + `tcgetpgrp`) termination, and `sensitive=true` audit log redaction.
* **Honest Boundary & Known Limitations**:
  * **OS Isolation**: Application-layer boundaries only (not a kernel container). Commands inside an active shell run under the current OS user's permissions, and processes that explicitly call `setsid()` to daemonize out of the session require cgroup/PID-namespace container isolation.
  * **Single-Chunk Sanitizer**: ANSI/OSC/CR cleaning is best-effort per read chunk (split OSC sequences across chunks are not tracked statefully); Agents should still treat terminal output as untrusted data.
  * **HTTP Session Ownership**: Streamable HTTP sessions persist across client reconnects for single-user workflows until terminated or reaped by idle/max-lifetime watchdogs (not multi-tenant isolated).
  * **Path TOCTOU & Explicit Env**: `cwd` confinement uses `realpath` + `commonpath` at spawn time without `dirfd` pinning; explicit caller-supplied `env` overrides are permitted in the single-user model; full-screen ncurses TUIs (`vim`, `htop`) and lossless binary output are out of scope.

## Documentation & Evidence Pack
* `docs/DESIGN_AND_DECISIONS.md` — Scope, architecture, ADRs, boundaries, and human review log.
* `docs/TEST_AND_DEBUG.md` — Reproducible test matrix and real debugging log.
* `docs/ASSESSMENT_REPORT.md` — Fresh-context independent interviewer assessment and polish log.
