# Design & Key Decisions — ShipGate MCP

## 1. Goal & Scope Control
- **Core User Loop**: Select a built-in real MCP target (`ToolBox MCP` or `AgentGate MCP`, `v1` flawed vs `v2` hardened) or a local loopback HTTP MCP endpoint → run 12 real deterministic adversarial probes with live SSE raw evidence → obtain `gpt-6-luna` Dual-Lens diagnosis & actionable fix-instruction pack → switch to `v2` (or re-test fixed endpoint) for **Delta Re-Verify** with Before → After 6-dimension comparison and downloadable Markdown report.
- **Timebox**: 40 min total sprint (Gate 1: 3 min, Gate 2 vertical slice: 15 min, LLM & Delta polish: 10 min, Gate 3 independent QA + red-to-green loop: 12 min).
- **P0 (Must Ship)**:
  - 2 real runnable HTTP JSON-RPC 2.0 MCP targets (`targets/toolbox_mcp.py`, `targets/agentgate_mcp.py`), each supporting `--version v1|v2` in isolated temporary sandboxes and dedicated process groups.
  - 12 deterministic probes (`PASS | FAIL | TIMEOUT | UNTESTED` — never counting untested/timeout as PASS) covering JSON-RPC malformed frames, `urlsplit` 500, path `startswith`/symlink traversal, validation-before-side-effects, oversized payloads, empty/negative/1-byte UTF-8 inputs, Origin/Host/constant-time auth, async anti-replay TOCTOU race, child process-tree leak detection, and exaggerated security copy detection.
  - Live SSE evidence stream with bounded queue, explicit disconnect state, and guaranteed `try/finally` process-group teardown verified via `/proc` (`PGID + starttime`).
  - Real `gpt-6-luna` Dual-Lens review (Lens A: System & Security Primitives; Lens B: Tool Contract & DX) with secret redaction, untrusted-data fencing, strict JSON schema, and deterministic verdict authority (LLM never overrides probe PASS/FAIL).
  - Delta Re-Verify (`Before run_a → After run_b`) per-probe diff, compact SVG 6-dimension radar comparison, copyable Fix Instruction Pack, and Markdown audit report export.
  - Static code-snippet pre-check endpoint (`POST /api/static-scan`) using pure AST/pattern analysis with **zero `exec`/`eval`**.
- **P1 (Stretch)**: Custom Bearer token header for external loopback MCP endpoints; `FAIL-only` probe filter toggle.
- **Non-Goals (Explicitly Excluded & Why)**:
  - No `exec`/`eval` of user-pasted code (prevents RCE; static analysis boundary disclosed honestly).
  - No scanning of non-loopback public/private/metadata IPs (prevents SSRF).
  - No arbitrary external `stdio` command execution (prevents command injection).
  - No auth/multi-tenant database scaffolding (minimizes attack surface per SOP I5).

## 2. Architecture Overview
```text
[Dark Precision Dashboard (static/index.html + style.css + app.js + SVG Radar)]
   │  POST /api/runs  |  GET /api/runs/{run_id}/stream (SSE)
   │  POST /api/runs/{run_id}/review (gpt-6-luna)  |  GET /api/runs/{run_id}/report.md
   │  POST /api/static-scan (pure AST/regex static pre-check)
   ▼
[ShipGate FastAPI Control Plane (shipgate/app.py)]
   │  Loopback-safe Origin/Host validation (no startswith, no blind X-Forwarded-Host)
   │  256KB body cap (Content-Length + streaming chunk cap) | Single-owner _EXEC_SEM + queued cap/TTL
   ├── TargetManager (shipgate/target_manager.py)
   │      ├── Managed Targets: minimal env whitelist (zero parent secrets), start_new_session=True, PGID kill + /proc starttime
   │      └── External Loopback Target: urlsplit + getaddrinfo ALL-loopback check + pinned IP connect
   ├── ProbeEngine (shipgate/probes.py + shipgate/net_guard.py)
   │      └── 12 probes + explicit capability_profile & coverage-constrained scoring; strict chunked framing
   ├── DualLensReviewer (shipgate/llm_reviewer.py)
   │      └── gpt-6-luna (singleflight in-flight coalescing per run_id + _LLM_SEM, max_completion_tokens=3200, strict JSON schema)
   └── Delta & Report Engine (shipgate/report.py)
          └── Per-probe Before→After diff, 6-dim scoring, Fix Pack, Markdown export
```

## 3. Key Decisions & Trade-offs (ADR)
| Decision | Chosen Option | Rejected Alternative | Rationale & Trade-off | Human Override / Note |
| :--- | :--- | :--- | :--- | :--- |
| **D1. Stack** | Python 3.12 + FastAPI + Uvicorn single-source + Vanilla JS/SVG dashboard; pure `asyncio` stdlib targets + raw `socket` probes | Node + Vite/React SPA + separate API | Zero build chain, <1s startup, minimal routes, and raw sockets transmit malformed HTTP/URL frames unmodified | Approved (Default A) |
| **D2. Built-in Targets** | 2 real local HTTP MCP targets (`ToolBox MCP`, `AgentGate MCP`), each `v1` flawed + `v2` hardened (~140 LoC each) | Single `ToolBox MCP` target | Covers protocol, filesystem, process hygiene, auth/Origin, and async TOCTOU concurrency within 40-min budget | Approved (Default A) |
| **D3. Target Security Boundary** | Built-in isolated subprocesses + external **loopback-only pinned-IP** HTTP endpoints + non-executing static snippet scan | Arbitrary URL scanning or `exec` user code | Eliminates SSRF (including IPv4-mapped IPv6 & DNS rebinding) and RCE while preserving real custom-target utility | Approved (Default A) |

## 4. Dual-Lens Plan Critic Adjustments & SOP v1.2.1 Invariants (I1–I6)
- **Lens A (System & Security Primitives)**:
  - Unified `urlsplit` parsing with `try/except`, redirect rejection, `getaddrinfo` checking **every** resolved IP via `ip_address.is_loopback` (blocking `::ffff:169.254.169.254` and DNS rebinding), direct connection to pinned IP, and blocking scans against ShipGate's own bound port.
  - Hard limits on send/recv bytes (256KB), per-probe timeouts (2.5s), active run concurrency, and SSE queue bounds; blocking sockets offloaded via `asyncio.to_thread`; guaranteed `try/finally` PGID cleanup for managed targets only (never terminating user-owned services).
  - Secret/token redaction + untrusted-data fencing before `gpt-6-luna` review; deterministic probe status always authoritative over LLM commentary.
- **Lens B (Product Aesthetics & Interaction)**:
  - Default first screen focused on `ToolBox MCP (v1)` single primary loop (`Run Gate → Inspect Raw Evidence & Dual-Lens → Switch v2 Delta Re-Verify`); secondary modes (`External Loopback Endpoint`, `Code Snippet Pre-Check`) cleanly tucked into tabs; compact SVG radar beside verdict badge.
  - Fresh `run_id` per execution (no stale evidence reuse on `v2` switch); explicit Empty / Running / Error / Disconnected UI states; `TIMEOUT` and `UNTESTED` displayed distinctly and never counted as PASS.
- **SOP v1.2.1 Invariants Mapping**:
  - **(I1)** All input/URL/concurrency validations complete before temp-dir creation, subprocess spawn, or run state mutation; `ToolBox v2` validates before file write.
  - **(I2)** Outer `try/except` on `urlsplit`/`json.loads`/UTF-8/headers → structured 4xx (zero HTTP 500); exact parsed Origin/Path checks (no `startswith`); ignore `X-Forwarded-Host`; `hmac.compare_digest` on UTF-8 bytes.
  - **(I3)** Explicit probes for `""`, negative numbers, 1-byte/invalid UTF-8, bidirectional payload caps, and `asyncio.Lock` serialization for anti-replay nonces.
  - **(I4)** `start_new_session=True` + `os.killpg` + `/proc/<pid>/stat` (`pgrp`/`starttime`) verification; `verify.sh` exits non-zero on any leak or failure.
  - **(I5)** Minimal route surface; honest capability boundary text everywhere (zero `"non-bypassable"` / `"100% secure"` claims).
  - **(I6)** Zero-Mock real execution of targets, probes, and `gpt-6-luna`; neutral quality/boundary QA prompt in Gate 3.

## 5. Honest Product Boundaries
- ShipGate MCP verifies a concrete, extensible set of 12 protocol, parsing, filesystem, auth, concurrency, and process-hygiene probes. Passing all probes (`12/12 PASS`) demonstrates resilience against these tested classes and **does not** certify absence of zero-day or business-logic vulnerabilities.
- Managed built-in target isolation uses isolated temporary working directories, loopback-only binding, and dedicated process groups (`start_new_session=True` + `killpg`), NOT an OS/container sandbox; ShipGate never executes untrusted user code or arbitrary `stdio` commands.
- Static code pre-check inspects source text without execution and cannot observe runtime side effects or dynamic dependencies.

## 6. AI Workflow & Human Judgment Notes
- Owner explicitly verified that SOP v1.2.1 lessons learned across parallel builds (I1–I6) plus Gate 1 Dual-Lens Critic discoveries (loopback IPv4-mapped IPv6 SSRF defense, zero-fake-green SSE disconnect handling, deterministic-over-LLM verdict separation) are directly embedded into both the built-in targets/probes and ShipGate's own control plane.
- Gate 1 approved with all defaults (`D1=A, D2=A, D3=A`) before writing production code.
- **Gate 2 Human Verification**: Owner explicitly inspected `docs/TEST_AND_DEBUG.md` and the dual-lens review logic, and verified a custom Vibe-Coded MCP Server code snippet in the `代码预检` tab (`BLOCKED`, `P0=2, P1=3, executed=false`) before authorizing Gate 3.
- **Gate 3 & High-ROI Triage**: After Round-1 Delta Re-Verify (`3.33 -> 4.00 / 5.00`), owner reviewed the 3-tier ROI deduction triage and explicitly approved all 6 Tier A upgrades (`Q1=A` capability profile + coverage-constrained scoring, `Q2=A` full Tier A hardening + fresh-context Round-2 re-audit, `Q3=A` interview talk track + drift check) while keeping OS sandboxing, multi-tenant auth, and MCP SSE transport cleanly deferred as Non-Goals.
