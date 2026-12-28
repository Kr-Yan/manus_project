# Test Plan, Verification & Debug Log — MCP Terminal Controller

## 1. Reproducible Verification Command
```bash
bash /home/ubuntu/mcp-terminal-controller/verify.sh
```
Runs under a Linux `PR_SET_CHILD_SUBREAPER` supervisor:
1. Full `pytest -v` suite (27 tests: unit, security, chaos, watchdog, process-tree, dual-transport MCP Client E2E, dynamic strict tool JSON Schema + unified error contract over custom HTTP, Linux `pidfd` atomic signaling with `ENOSYS` fallback, decoupled lifecycle containers with shared cursor handoff, and permanent adversarial regressions).
2. Real official MCP Client interactive walkthrough (`examples/demo_e2e_client.py`).
3. Strict process-tree / `PGID` / `SID` / `starttime` attribution check (zero hardcoded command-name keyword filters; exits non-zero on ANY surviving zombie or live orphan process).

## 2. Test Matrix & Observed Results
| ID | Category | Scenario | Expected | Actual Status |
| :--- | :--- | :--- | :--- | :--- |
| T1 | Happy (Unit) | Monotonic byte-offset cursor incremental reads (`BoundedRingBuffer`) | Exact contiguous slicing, `has_more` accurate, zero duplicate bytes | PASS |
| T2 | Edge (Unit) | Ring buffer overflow (multi-chunk & single >capacity chunk) | Oldest bytes evicted, `truncated=True`, exact `dropped_bytes`, cursor auto-advances | PASS |
| T3 | Edge (Unit) | UTF-8 multibyte character (`你好世界`) split across read boundaries | Incomplete trailing bytes held back until complete (`final=False`), flushed on exit (`final=True`) | PASS |
| T4 | Happy (Unit) | ANSI CSI/OSC stripping & `\r` progress bar collapse + key codec | Clean text output (`100%\nDone\n`), `CTRL_C`=`0x03`, `ENTER`=`\r` | PASS |
| T5 | Security | Workspace confinement against `/etc`, `../`, and internal symlink -> `/etc` | All rejected with `WORKSPACE_VIOLATION`; valid subdirs allowed | PASS |
| T6 | Security / Privacy | Host env secret scrubbing (`OPENAI_API_KEY`, `AWS_SECRET_ACCESS_KEY`, `*_TOKEN`) + `sensitive=true` audit log redaction | Host secrets absent from child `env`; password absent from `audit.jsonl`, logged as `[REDACTED]` | PASS |
| T7 | Edge / Failure | Active concurrency quota (`max=2`) + closed-session retention separation | 3rd active rejected (`MAX_SESSIONS_REACHED`); closed session remains readable while freeing active slot | PASS |
| T8 | Failure / Stability | Idle timeout watchdog reaping (`idle_timeout_sec=1.0`) | Transitions to `timed_out`, OS process killed & reaped, zero leaked zombies | PASS |
| T9 | Failure / Stability | Nested child process tree termination (`sh` -> background `sleep 60`) | Session-tree teardown cleans both leader & child PIDs; neither survives in `/proc` | PASS |
| T10 | Happy (E2E stdio) | Full official MCP Client lifecycle: persistent `cd`/`export`, no startup double-echo, `terminal_resize` (`stty size`), Python REPL + `CTRL_D`, `y/n` prompt, direct-command streaming + `exit_code`, `CTRL_C`, `terminal://sessions` Resource, terminate + purge | Complete closed loop verified end-to-end | PASS |
| T11 | Chaos / Security (E2E stdio) | ~400 KiB output flood into 32 KiB ring buffer + workspace escape + write-to-exited + invalid args | No OOM/hang, `truncated=True`, `FLOOD_TAIL_END` preserved, structured error codes returned | PASS |
| T12 | Security / Happy (E2E HTTP) | Streamable HTTP `/health` (200), missing/bad Bearer token (401), bad browser `Origin` (403), authorized official `streamable_http_client` full session round-trip | All auth/Origin checks enforced; full MCP tool lifecycle succeeds | PASS |
| T13 | Remote E2E (HTTPS) | Live public ephemeral HTTPS reverse-proxy forwarding (`https://8765-*.us5.manus.computer/mcp`) with Bearer Token + `/health` + `401` rejection + remote tool execution (`examples/test_manus_integration.py`) | 5/5 Manus integration cases PASS (`REMOTE_HEALTH: 200`, `REMOTE_UNAUTH: 401`, `REMOTE_MCP_RUN: True`) | PASS |
| T14 | Adversarial (P0-1) | `terminal_run_command` with `wait_ms=-1`, `settle_ms=-1`, `max_bytes=1`, `wait_ms=999999` | Rejected with `INVALID_ARGUMENT` BEFORE PTY write; zero file/process side effects | PASS |
| T15 | Adversarial (P0-2) | Interactive `bash` foreground Python job ignoring `SIGHUP` + background `sleep 60`, terminated with `force=True` and `force=False` | Both `tcgetpgrp` foreground PGID and all `SID == leader_pid` jobs killed; zero surviving PIDs in `/proc` | PASS |
| T16 | Adversarial (P1-1/P1-2) | Spoofed/malformed `Origin` (`localhost:80.evil.example`, `127.0.0.1:123@evil.example`, `localhost:bogus`, `/path`, `http://[localhost`, `http://[not-ip]`, `http://localhost:`, `http://localhost#`, `http://localhost?`) & Latin-1 non-ASCII `Bearer é` | Malformed Origins rejected `403 ORIGIN_FORBIDDEN` (never `500`); non-ASCII Bearer rejected `401 UNAUTHORIZED` (never `500`); server stays healthy | PASS |
| T17 | Adversarial (P1-3/P1-4/P2-4) | Future cursor `10^12`, explicit cursor isolation, `max_bytes=1` vs `max_bytes=4` on multibyte UTF-8 (`你好`), empty/NUL `command` | Future cursor & `max_bytes<4` & empty/NUL `command` rejected `INVALID_ARGUMENT`; explicit read leaves default cursor intact; UTF-8 reads advance cleanly | PASS |
| T18 | Stability / Privacy | `getpass` `ECHO`-off password PTY + 30 create/terminate/remove FD leak cycles | Password absent from output; `/proc/self/fd` delta <= 1 (no FD leak) | PASS |
| T19 | Adversarial (P0-2+) | Leader early exit with HUP-ignoring child in same SID + idempotent second terminate + recycled-PID `starttime` mismatch guard | Surviving child cleaned (`cleanup_complete=True`), SID retired on completion, decoy PID with mismatched `starttime` untouched | PASS |
| T20 | Verification Harness (P1-6) | Linux `PR_SET_CHILD_SUBREAPER` + PGID/SID/`starttime` leak attribution negative check against arbitrary orphaned `python -c 'import time; time.sleep(17)'` | Subreaper deterministically detects arbitrary leaked child without command-name keyword filters and exits non-zero | PASS |
| T21 | Contract (D1/R3-1) | All 8 MCP Tool JSON Schemas (`minimum`/`maximum`/`minLength`/`enum`) + unified 4-field error contract across Pydantic `ValidationError`, domain `TerminalError` (including blank `command="   "` & NUL `cwd`), and unknown tool + `ctrl-c` normalization | `list_tools()` exposes all bounds & `special_key` enum; every error returns `is_error=True`, non-empty `hint`, and exact `text_payload == structured_content` | PASS |
| T22 | Lifecycle (R3-2) | Natural leader exit leaving HUP-ignoring same-SID child followed by BOTH retention TTL eviction and `max_closed_sessions` cap eviction | `_evict_closed_session_if_clean()` terminates surviving same-SID child before popping session; zero leaked children after eviction and `close_all()` | PASS |
| T23 | Contract (R5/D1) | Live custom-config Streamable HTTP server (`max_wait_ms=50`, `max_read_bytes=128`, `max_idle_timeout_sec=120`) verifying dynamic JSON Schema bounds, `additionalProperties=false`, non-null string `terminal_write` `anyOf`, strict rejection of `"10"`/`"true"`/`cols=True`/`data=None`/extra keys, and valid JSON int for float timeout | All 9 strict wire probes return `is_error=True`, `INVALID_ARGUMENT`, non-empty `hint`, `text == structured_content`; valid session creation & teardown succeed | PASS |
| T24 | Architecture (R5/D3) | Linux `pidfd` atomic signaling (`signal_method == "pidfd"`) + FD stability + decoupled `_active_sessions` / `_retained_outputs` (`RetainedSessionOutput`) / `_pending_cleanups` (`SessionProcessTracker`) across natural exit with surviving same-SID child and TTL eviction | Active session transitions to pure read-only `RetainedSessionOutput` while surviving child stays tracked in `_pending_cleanups`; TTL eviction cleans child, closes `pidfd` (`_leader_pidfd is None`, FD delta <= 2), and reaches `pending_cleanups == 0` | PASS |
| T25 | Lifecycle / Fallback (R5-1/R5-2) | 5 consecutive shell-exit `run_command("printf END; exit")` -> implicit `read()` runs + real stdio MCP Client run + injected `os.pidfd_open` `ENOSYS` runtime fallback | 0/5 duplicate cursor replays (`output == ""`, `unread_bytes == 0`) on manager & stdio; `ENOSYS` cleanly falls through to verified `starttime` + `os.kill(SIGTERM)` | PASS |

## 3. Real Debugging Log
- **Issue 1 — MCP Python SDK v2 Breaking API Renames (`mcp==2.4.1`)**:
  - **Symptom**: Initial SDK probe raised `ModuleNotFoundError: No module named 'mcp.server.fastmcp'`, and the first demo client run raised `AttributeError: 'InitializeResult' object has no attribute 'serverInfo'`.
  - **Root Cause**: `mcp 2.x` renamed `FastMCP` -> `mcp.server.mcpserver.MCPServer`, switched model attributes to snake_case (`server_info`, `structured_content`), and unified `streamable_http_client` onto `httpx2.AsyncClient` yielding a 2-tuple `TransportStreams`.
  - **Fix & Regression Check**: Migrated server to `MCPServer` and client helpers to v2 snake_case with v1 fallback; pinned `mcp>=2.0.0,<3.0.0` and `httpx2>=2.0.0` in `pyproject.toml`.

- **Issue 2 — Interactive Shell Startup Double-Echo Noise (Caught during Gate 2 Live Run)**:
  - **Symptom**: Sending `terminal_run_command` immediately after `terminal_create_session` echoed the first command line twice.
  - **Root Cause**: `create_session` returned before `bash` emitted its initial prompt and initialized readline.
  - **Fix & Regression Check**: Added bounded `PtySession.wait_for_initial_ready(timeout_ms=300, settle_ms=60)` without advancing `_last_read_cursor` (preserving `cursor=0` replay). Verified by `assert r1["output"].count("export E2E_VAR=ok_42") == 1`.

- **Issue 3 — Pytest Asyncio Deprecation Warning**:
  - **Symptom**: `PytestDeprecationWarning: asyncio_default_fixture_loop_scope is unset`.
  - **Root Cause**: `pytest-asyncio 1.5.0` requires explicit `asyncio_default_fixture_loop_scope`.
  - **Fix & Regression Check**: Added `asyncio_default_fixture_loop_scope = "function"` in `pyproject.toml`; verified zero warnings.

- **Issue 4 — `terminal_run_command` Side Effect on Invalid Read Params (P0-1)**:
  - **Symptom**: `terminal_run_command(..., wait_ms=-1)` returned `INVALID_ARGUMENT` yet still executed the command in the PTY.
  - **Root Cause**: Read-parameter validation ran after `write()`.
  - **Fix & Regression Check**: Extracted `_validate_read_params()` and invoked it before `write()` in `run_command()`; verified zero file side effects in `test_p0_1_invalid_run_command_params_produce_zero_side_effects`.

- **Issue 5 — Interactive Shell Foreground Job-Control Process Leak & PID-Reuse Identity Safety (P0-2)**:
  - **Symptom**: Foreground Python job ignoring `SIGHUP` inside interactive `bash` survived single-PGID `killpg`; Delta Re-Verify further noted that signaling historical integer `self.pid`/`self.pgid` without `starttime` verification left a theoretical PID-reuse window and lacked leader-early-exit coverage.
  - **Root Cause**: Interactive `bash` places foreground jobs in a distinct PGID inside the same POSIX session (`SID == leader_pid`); raw PID integers do not verify process identity across exits.
  - **Fix & Regression Check**: Added `_read_proc_stat()` capturing Linux `/proc/<pid>/stat` field 22 (`starttime`), re-verified `starttime` immediately before signaling, added `_sid_retired` + `cleanup_complete` verification (`TERMINATION_INCOMPLETE` if members remain), and added `test_p0_2_leader_early_exit_cleanup_and_starttime_reuse_guard` verifying leader-early-exit cleanup, idempotent second terminate, and decoy recycled-PID protection.

- **Issue 6 — Streamable HTTP `Origin` Prefix Bypass, Malformed IPv6 Bracket `ValueError` & Non-ASCII Bearer `500` (P1-1 / P1-2)**:
  - **Symptom**: `Origin: http://localhost:80.evil.example` passed `startswith`; `Origin: http://[localhost` raised uncaught `ValueError` inside `urlsplit`; `Authorization: Bearer \xe9` raised `TypeError` in `hmac.compare_digest(str, str)`.
  - **Root Cause**: String prefix matching, unwrapped `urlsplit()` + unrejected bare `?`/`#`/empty-port forms, and ASCII-only `str`-mode `hmac.compare_digest`.
  - **Fix & Regression Check**: Wrapped `urlsplit` in `try/except ValueError`, rejected bare `?`/`#`/empty-port/userinfo/out-of-range ports (`403 ORIGIN_FORBIDDEN`), and switched Bearer comparison to UTF-8 `bytes` (`401 UNAUTHORIZED`). Verified across 12 malformed Origins + Latin-1 non-ASCII Bearer in `test_p1_1_and_p1_2_strict_origin_and_non_ascii_bearer_auth`.

- **Issue 7 — `verify.sh` Subreaper Grandchild Reaping During Active Test Step (P1-6)**:
  - **Symptom**: Replacing keyword-based orphan scanning in `verify.sh` with `PR_SET_CHILD_SUBREAPER` caused killed grandchildren (whose intermediate shell exited) to sit in `Z` state while `verify.sh` blocked inside `proc.wait()`.
  - **Root Cause**: Under `PR_SET_CHILD_SUBREAPER`, Linux reparents terminated grandchildren to the supervisor instead of PID 1; blocking on `proc.wait()` prevented reaping those already-dead grandchildren until `pytest` exited.
  - **Fix & Regression Check**: Updated `run_step()` to poll `os.waitpid(-1, os.WNOHANG)` while the test step runs (reaping only already-dead reparented grandchildren like PID 1, never touching live orphans), then running strict process-tree / PGID / SID / `starttime` attribution after step completion. Verified 22/22 PASS and confirmed arbitrary `python -c 'import time; time.sleep(17)'` orphan is deterministically caught with zero keyword filters.

- **Issue 8 — Custom `SecurityConfig` Default Timeout Overflow & PEP 563 Dynamic Schema Evaluation (R5)**:
  - **Symptom**: Running T23 against a custom `SecurityConfig(max_idle_timeout_sec=120, max_lifetime_sec_cap=600)` rejected `terminal_create_session(idle_timeout_sec=30)` with `max_lifetime_sec must be between 1 and 600.0 (got 3600.0)`.
  - **Root Cause**: `SecurityPolicy.__init__` copied `default_idle_timeout_sec=600` and `default_max_lifetime_sec=3600` without clamping them to tighter user-configured caps. Separately, PEP 563 (`from __future__ import annotations`) caused local variables inside nested `@mcp.tool` annotations to fail `eval_str=True`.
  - **Fix & Regression Check**: Clamped `default_idle_timeout_sec` and `default_max_lifetime_sec` to their respective caps in `SecurityPolicy.__init__`, and moved dynamic `SecurityConfig` schema injection into `_harden_tool_contracts(mcp, cfg)` using `_StrictFuncMetadata`. Verified 26/26 PASS in `verify.sh`.

- **Issue 9 — Active-to-Retained Default Cursor Snapshot Race & `pidfd` `ENOSYS` Fallback Gap (Caught by Independent Round-5 Reviewer)**:
  - **Symptom**: Running `terminal_run_command("printf END; exit")` followed by an implicit `terminal_read()` replayed already-consumed output because `_watch_exit()` archived `PtySession` and copied `_last_read_cursor` before the suspended active `read()` resumed and advanced it. Separately, injecting `ENOSYS` into `os.pidfd_open` caused `_signal_pid_atomic()` to return early instead of falling back to `read_proc_stat` + `os.kill`.
  - **Root Cause**: Plain integer cursor copy at archive time broke shared cursor ownership across in-flight active reads; `_try_open_pidfd()` collapsed `ENOSYS`/`EOPNOTSUPP` with `ESRCH`.
  - **Fix & Regression Check**: Introduced shared `ReadCursorState` handed off from `PtySession` to `RetainedSessionOutput`, distinguished `ENOSYS`/`EOPNOTSUPP` in `_try_open_pidfd_status()` + `_signal_pid_atomic()`, and tightened `terminal_write` `anyOf` to require non-null string properties. Verified 27/27 PASS in `verify.sh` and 0/5 cursor replays.
