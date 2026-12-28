# LoomHarness — Self-Built Local AI Agent Harness with Hot-Swappable Isolated Plugins

LoomHarness is a local-first AI Agent Harness built from scratch (no LangChain, Claude Code, or OpenCode wrapper) featuring a finite-state Agent Loop, SQLite WAL step-level checkpointing, mid-task plugin hot-swapping without state loss, and independent subprocess plugin sandboxing.

## Key Capabilities
- **Self-Built Agent Loop FSM**: `IDLE → RUNNING → AWAITING_APPROVAL / PAUSED → COMPLETED / FAILED`, supporting continuous execution, Step-by-Step (`+1`) stepping, live `Pause/Resume`, and host-restart crash recovery (`RUNNING → PAUSED`).
- **Mid-Task Hot-Swapping without State Loss**: Install, inspect, hot-configure, enable/disable, restart, and uninstall plugins while a multi-step task is active. Changes commit to SQLite, record `PLUGIN_MUTATED` checkpoint diffs, refresh active tools/hooks at the next step boundary, and inject a compact `Runtime Plugin/Policy Update` note into the LLM context.
- **Three Real Plugins (`plugin_catalog/`)**:
  1. `workspace-ops` *(pre-installed, capability)*: Real local workspace tools (`fs_list`, `fs_read` with UTF-8 byte-boundary safety, `fs_search`, `fs_write_file`) strictly bounded to `sample_workspace/`.
  2. `policy-guard` *(pre-installed, interceptor, `fail_closed`)*: Lifecycle hooks (`before_tool_call`, `after_tool_result`) for human-in-the-loop approval gates, real-time secret/PII redaction before persistence/LLM ingestion, and session tool-call quotas.
  3. `rogue-probe` *(in catalog for install/uninstall drill, probe)*: Adversarial plugin testing unauthorized file reads (`/etc/passwd`, `.env`, `loom.db`), host secret env exfiltration (`OPENAI_API_KEY`), infinite hangs, and hard crashes / malformed RPC frames.
- **OS Kernel + Application Defense-in-Depth Subprocess Sandbox**: Independent POSIX process group (`start_new_session=True`), unprivileged Linux **Landlock LSM** (ABI v1–v7 auto-clamped filesystem + TCP + ABI v6+ `LANDLOCK_SCOPE_SIGNAL` & `LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET` IPC/signal scoping), `PR_SET_NO_NEW_PRIVS`, unprivileged Linux **User + Network Namespace** (`unshare(CLONE_NEWUSER | CLONE_NEWNET)` when `allow_network=false`), strictly whitelisted clean environment (zero host secrets), `rlimit` caps, 1 MiB NDJSON frame cap, hard timeout `os.killpg(SIGKILL)` + `wait()`, separated RPC FD (`sys.stdout → sys.stderr`), and Python PEP 578 `sys.addaudithook`.

## Quick Start
```bash
# 1. Start the local Web Console + API server (single port 8787)
python3 loom.py serve --port 8787

# 2. Manage plugins via the同源 CLI
python3 loom.py plugins list
python3 loom.py plugins install rogue-probe
python3 loom.py plugins toggle policy-guard off
python3 loom.py plugins uninstall rogue-probe

# 3. Run a multi-step task from CLI
python3 loom.py run "Audit src/config.ini and write reports/audit_report.md" --mode scripted --auto-approve

# 4. Run reproducible verification suite
bash verify.sh
```

## Honest Sandbox Boundaries
LoomHarness combines **unprivileged Linux kernel isolation** with **application-layer defense-in-depth** inside every plugin subprocess:
1. **OS Kernel Layer (Linux 5.13+ / verified on Linux 6.18 Landlock ABI v7)**: `unshare(CLONE_NEWUSER | CLONE_NEWNET)` (when `allow_network=false`, blocking raw native TCP/UDP syscalls with `ENETUNREACH`), `prctl(PR_SET_NO_NEW_PRIVS, 1)`, and **Linux Landlock LSM** restricting filesystem reads/writes/links/truncates (`EACCES`/`EXDEV`), TCP bind/connect (`EACCES`), and ABI v6+ cross-domain signals (`LANDLOCK_SCOPE_SIGNAL` -> `EPERM` on `libc.kill(host_pid, 0)`) & abstract Unix sockets (`LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET`), verified without Python hooks (`T15`).
2. **Process & Application Defense-in-Depth**: Independent POSIX process group with `os.killpg(SIGKILL)` timeout enforcement, stripped environment (zero host secrets), POSIX `rlimit` caps, separated RPC FD, and PEP 578 `sys.addaudithook` + guarded `os.readlink` (for finer-grained basename checks like `.env`/`.secrets` inside allowed workspaces and graceful fallback on non-Linux/older kernels). Live worker isolation status is surfaced dynamically via `/api/health`, `/api/plugins`, and the Web Console UI badge.

**Important Scope & Threat Model Boundary**:
- While Linux Landlock LSM + NetNS now enforce real kernel-level filesystem and network boundaries without root or Docker, LoomHarness is **still not a full multi-tenant container/VM** (it does not add PID namespaces, seccomp-bpf syscall filtering for exotic syscalls, or cgroup v2 multi-process memory accounting; and on non-Linux or older kernels without Landlock it honestly falls back to `App-Layer Guard` and reports that state in the UI/API). Hostile multi-tenant untrusted workloads should still add seccomp-bpf / Docker / Firecracker.
- Regex-based secret/PII redaction in `policy-guard` applies to standard `AgentLoop` tool results while `policy-guard` is enabled; it does not redact user prompts, raw LLM arguments, or guarantee detection of unknown secret formats.
- `/api/probes/run` is restricted to `kind="probe"` diagnostic plugins (`HTTP 403` for capability/interceptor plugins).

## Documentation
- [Architecture & Key Decisions](docs/DESIGN_AND_DECISIONS.md)
- [Verification & Debugging Log](docs/TEST_AND_DEBUG.md)
- [Independent Assessment Report](docs/ASSESSMENT_REPORT.md)
