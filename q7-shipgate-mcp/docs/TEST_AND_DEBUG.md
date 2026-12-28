# Test Plan, Verification & Debug Log — ShipGate MCP

## 1. Reproducible Verification Command
```bash
bash /home/ubuntu/shipgate-mcp/verify.sh
```
The script launches an isolated ShipGate MCP instance on port `18080`, runs end-to-end deterministic probe suites, `gpt-6-luna` dual-lens review, malformed/SSRF/Origin/Host/413 control-plane checks, abrupt SSE disconnect teardown verification, and static-scan non-execution verification. It exits non-zero on any failure or process leak.

## 2. Test Matrix & Observed Results
| ID | Category | Scenario | Expected | Actual Status |
| :--- | :--- | :--- | :--- | :--- |
| T1a | Happy / Security | `ToolBox MCP v1` live run (12 probes) | `BLOCKED`, >=8 FAIL (500s, traversal, side-effect write, leak, copy), 0 teardown leaks | PASS |
| T1b | Happy / AI | Real `gpt-6-luna` Dual-Lens review on `ToolBox v1` | Strict JSON Schema output (Lens A + Lens B + Fix Pack), probe verdict unaltered | PASS |
| T1c | Happy / Delta | `ToolBox MCP v2` Delta Re-Verify (`compare_to=v1`) | `SHIP_READY 5.00/5.0`, 9 probes `FAIL → PASS`, 0 teardown leaks | PASS |
| T1d | Happy | Export Markdown audit report (`report.md`) | Includes Delta Re-Verify table & Honest Capability Boundary disclaimer | PASS |
| T2 | Concurrency / Auth | `AgentGate MCP v1 → v2` live run | `v1` exposes Origin bypass, `X-Forwarded-Host`, 5x TOCTOU replay race; `v2` flips 8 probes green | PASS |
| T3 | Edge / Security | Malformed JSON scalar, bad UTF-8, `http://[localhost`, metadata SSRF, `::ffff:169.254.169.254`, self-port, >256KB, evil Origin/Host | Strict 400 / 403 / 413 JSON responses, zero HTTP 500 | PASS |
| T4 | Failure / Hygiene | Abrupt TCP socket close mid-SSE stream | Managed target PGID & child helper destroyed within 1.5s, 0 lingering processes in `/proc` | PASS |
| T5 | Security Boundary | Static pre-check with `os.system("touch ...")` snippet | `executed=false`, `BLOCKED`, canary file absent on disk | PASS |
| T6 | Adversarial Suite (19 checks) | Integrated `tests/adversarial_probe.py` covering concurrency cap, early SSE cancel lease recovery, external low-coverage verdict, HTTP/1.1 chunked external responses, malformed `tools/list` isolation, report 409/400 contracts, NUL static guard, SSRF/redirects/Origin/Host | `19 PASS / 0 FAIL`, exit code `0`, `active_runs=0`, `0 leaks` | PASS |
| T7 | Tier A Hardening (5 checks) | Integrated `tests/tier_a_regressions.py` verifying `/proc/<pid>/environ` secret stripping (R1), explicit `capability_profile` + coverage-constrained `PARTIAL_PASS` score `3.26` vs `executed_score=5.0` (R2), queued cap `4 -> 429` & drain (R3), real `gpt-6-luna` Singleflight coalescing `2 req -> 1 call` (R4), strict chunked trailers/malformed framing & static `PARSE_ERROR` vs JS/TS clean (R5) | `5 PASS / 0 FAIL`, exit code `0`, `0 leaks` | PASS |
| T8 | Headless Chromium Visual E2E | Integrated `tests/ui_visual_check.py` across Desktop (`1440x900`) and Mobile (`390x844`): real SSE `v1 BLOCKED -> v2 Delta SHIP_READY`, `#coverage-line` profile visibility, static `PARSE_ERROR`, zero horizontal overflow, zero `console.error`/`pageerror` | Desktop + Mobile PASS, screenshots in `docs/audit_evidence/` | PASS |

## 3. Real Debugging Log
1. **Issue**: `POST /api/runs/{id}/review` returned `HTTP 502` with `Unterminated string starting at: line 73 column 7 (char 3246)`.
   - **Root Cause**: With 9 detailed failed probes on `ToolBox v1`, `gpt-6-luna` hit `max_completion_tokens=1600` mid-JSON string, producing truncated output.
   - **Fix & Regression Check**: Raised `max_completion_tokens` to `3200` (within the 4096 proxy limit) and tightened prompt density rules (`<=6` findings, `<=45` chars each, fix pack `<=280` chars). Verified 200 OK with valid schema in ~11.1s.
2. **Issue**: `ToolBox MCP v2` failed `P05_OVERSIZED_PAYLOAD` with `ConnectionResetError: [Errno 104] Connection reset by peer`.
   - **Root Cause**: When `v2` rejected `Content-Length > 128KB` with `HTTP 413` and immediately closed the socket while the probe client was still calling `sock.sendall()` on the 160KB body, unread bytes in the kernel receive buffer triggered a Linux TCP `RST`, discarding the `413` response before `recv()`.
   - **Fix & Regression Check**: Updated `shipgate/net_guard.py` to send body in 16KB chunks, catch `BrokenPipeError`/`ConnectionResetError`, and still read any buffered HTTP response; added `writer.write_eof()` + brief drain pause before closing on `413` in both `v2` targets. Verified `HTTP 413` cleanly received (`P05` PASS).
3. **Issue**: `AgentGate MCP` run errored on `P09_ORIGIN_HOST_AUTH` with `'latin-1' codec can't encode characters in position 148-151`.
   - **Root Cause**: `P09` intentionally transmits a non-ASCII UTF-8 Bearer token (`wrong_token_中文测试`) to test UTF-8 bytes constant-time comparison, while `raw_http_request` encoded outgoing HTTP headers as `latin-1`.
   - **Fix & Regression Check**: Switched outgoing header encoding in `shipgate/net_guard.py` and header decoding in `targets/agentgate_mcp.py` to UTF-8 (`errors="replace"`). Verified `AgentGate v1 → v2` full green transition (`1.33 → 5.00`, 8 flipped).
4. **Issue**: Manus ephemeral preview URL returned `502 SESSION_CONNECT_FAILED` when Uvicorn bound `127.0.0.1:8080`, and `SHIP_READY 5.00 / 5.0` wrapped onto two lines on desktop viewport.
   - **Root Cause**: Sandbox preview proxy routes via the container network interface (`0.0.0.0`), while `.score-num` lacked `white-space: nowrap`.
   - **Fix & Regression Check**: Bound control plane to `0.0.0.0:8080` while keeping managed targets strictly on `127.0.0.1` and preserving strict `Host`/`Origin` middleware validation; set `.score-num` to `20px; white-space: nowrap`. Verified preview `/healthz` returns `200 OK`.
5. **Issue (Gate 3 QA D01 & D02)**: 3 queued runs opening SSE concurrently bypassed `MAX_CONCURRENT_RUNS=2` (`active_runs=3`), and abrupt client disconnect right after SSE headers permanently leaked `active_runs=1`.
   - **Root Cause**: `create_run` checked `_ACTIVE_RUNS` without reserving a slot, while SSE `event_generator` owned both slot release and cancellable `await` teardown inside the request's cancel scope.
   - **Fix & Regression Check**: Replaced loose integer counter with atomic `_EXEC_SEM = asyncio.Semaphore(MAX_CONCURRENT_RUNS)` + `_ACTIVE_RUN_IDS: set[str]` owned exclusively by a request-decoupled `_supervised_worker()` task (`asyncio.shield` teardown, single-owner `finally` release). SSE merely subscribes and signals `cancel_event` on client disconnect. Verified `max active=2`, `429→201` recovery, and early-disconnect `active_runs=0`.
6. **Issue (Gate 3 QA D03)**: External zero-tool MCP server with only 5/12 probes executed (7 `UNTESTED`) received `SHIP_READY 5.0/5.0`.
   - **Root Cause**: `compute_scores()` excluded `UNTESTED` from the denominator without gating verdict certification on coverage ratio or mode.
   - **Fix & Regression Check**: Added explicit `PARTIAL_PASS` verdict + `coverage_ratio` when `mode == "external"` has untested classes or `<8` executed probes / `<5` covered dimensions. Verified external zero-tool target now reports `PARTIAL_PASS` (`coverage_ratio=0.42`) instead of `SHIP_READY`.
7. **Issue (Gate 3 QA D04 & D05)**: Valid HTTP/1.1 `Transfer-Encoding: chunked` external responses failed `P01`, and `tools/list` returning `"result": []` crashed the entire probe run with `AttributeError`.
   - **Root Cause**: `raw_http_request()` did not decode chunked framing before JSON parsing, and `run_all_probes()` called `.get("tools")` on non-dict `result`.
   - **Fix & Regression Check**: Implemented bounded chunked response decoder in `shipgate/net_guard.py` and strict `isinstance(..., dict)` / `isinstance(..., list)` guards in `shipgate/probes.py` so malformed responses isolate cleanly as `P01 FAIL` while independent probes continue. Verified both checks PASS.
8. **Issue (Gate 3 QA D06, D07, D08, D09)**: Unknown `compare_to` on `/report.md` silently returned 200 without Delta; queued `/report.md` threw internal `AttributeError` swallowed as generic 400; `code: "\x00"` returned `CLEAN_STATIC`; docs/docstrings still cited `1600` tokens / parallel LLM call.
   - **Fix & Regression Check**: Enforced explicit `409` on incomplete report export, `400` on unknown/evicted `compare_to`, explicit `400` rejection of NUL bytes in `static_scanner.py`, and synced `max_completion_tokens=3200` + single-call dual-lens + directory/PGID isolation wording across code, UI, and `docs/DESIGN_AND_DECISIONS.md`. Re-ran `bash verify.sh` (`19 PASS / 0 FAIL`, `0 LEAKS`).
9. **Issue (Tier A Polish — Headless Chromium Console Error)**: `tests/ui_visual_check.py` failed on its first run with `Desktop console errors: ['Failed to load resource: the server responded with a status of 404 (Not Found)']` caused by missing `/favicon.ico`.
   - **Root Cause**: `static/index.html` declared no icon link, causing Chromium to request `/favicon.ico` and log a 404 console error.
   - **Fix & Regression Check**: Added an inline SVG `<link rel="icon" ...>` data URI matching the `SG` brand mark in `static/index.html`. Re-ran `tests/ui_visual_check.py`: Desktop (`1440x900`) and Mobile (`390x844`) both passed with `0 console errors`, `0 pageerrors`, and `0 horizontal overflow`.
10. **Issue (Tier A Polish — Tracked `.pyc` Artifacts & Fixture Validation)**: `git ls-files '*.pyc'` revealed 8 previously tracked bytecode files under `shipgate/__pycache__/`, and the initial `ChunkFixtureHandler` in `tests/tier_a_regressions.py` lacked JSON-RPC scalar/bool-id/size validation (caught immediately by ShipGate's own P02/P03/P05 probes!).
    - **Fix & Regression Check**: Ran `git rm --cached shipgate/__pycache__/*.pyc` and hardened the `valid_trailer` test fixture to conform to MCP JSON-RPC 2.0 protocol checks. Full `bash verify.sh` (T1–T8) passed with exit `0` and `0 leaks`.
