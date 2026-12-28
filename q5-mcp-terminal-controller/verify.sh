#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

PYTHON="${ROOT_DIR}/.venv/bin/python"
if [[ ! -x "$PYTHON" ]]; then
  echo "[verify] Missing .venv; bootstrapping with uv..."
  uv venv .venv
  uv pip install --python .venv/bin/python -e ".[dev]"
fi

# Run verification under a Linux PR_SET_CHILD_SUBREAPER supervisor that attributes
# EVERY surviving child, adopted orphan, or zombie strictly by process tree / PGID / SID / starttime
# (zero hardcoded command-name keyword filters) and exits non-zero on any leak.
exec "$PYTHON" - "$ROOT_DIR" <<'PY'
import ctypes
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

PR_SET_CHILD_SUBREAPER = 36


def read_proc_stat(pid: int) -> tuple[str, int, int, int, int] | None:
    """Return (state, ppid, pgrp, sid, starttime) from /proc/<pid>/stat."""
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
        rparen = text.rfind(")")
        if rparen == -1:
            return None
        f = text[rparen + 2 :].split()
        if len(f) <= 19:
            return None
        return f[0], int(f[1]), int(f[2]), int(f[3]), int(f[19])
    except (OSError, ValueError):
        return None


def read_cmdline(pid: int) -> str:
    try:
        return (
            Path(f"/proc/{pid}/cmdline")
            .read_bytes()
            .replace(b"\x00", b" ")
            .decode("utf-8", errors="ignore")
            .strip()
        )
    except OSError:
        return "<exited>"


def find_leaked_processes(
    supervisor_pid: int,
    supervisor_start: int,
    tracked_pgids: set[int],
    tracked_sids: set[int],
) -> list[dict]:
    """Identify ANY surviving process (live OR zombie) attributed to this verification run."""
    snapshot: dict[int, tuple[str, int, int, int, int]] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == supervisor_pid:
            continue
        st = read_proc_stat(pid)
        if st is not None:
            snapshot[pid] = st

    # Build descendant closure rooted at supervisor_pid (covers direct children AND subreaper-adopted orphans).
    attributed: set[int] = set()
    changed = True
    while changed:
        changed = False
        for pid, (state, ppid, pgrp, sid, start) in snapshot.items():
            if pid in attributed:
                continue
            if ppid == supervisor_pid or ppid in attributed:
                attributed.add(pid)
                changed = True
            elif start >= supervisor_start and (pgrp in tracked_pgids or sid in tracked_sids):
                attributed.add(pid)
                changed = True

    leaks = []
    for pid in sorted(attributed):
        state, ppid, pgrp, sid, start = snapshot[pid]
        leaks.append(
            {
                "pid": pid,
                "ppid": ppid,
                "pgid": pgrp,
                "sid": sid,
                "starttime": start,
                "state": state,
                "cmd": read_cmdline(pid),
            }
        )
    return leaks


def run_step(title: str, cmd: list[str], cwd: Path, tracked_pgids: set[int], tracked_sids: set[int]) -> int:
    print(f"\n=== {title} ===", flush=True)
    proc = subprocess.Popen(cmd, cwd=str(cwd), start_new_session=True)
    tracked_pgids.add(proc.pid)
    tracked_sids.add(proc.pid)
    exit_code: int | None = None
    while exit_code is None:
        try:
            wpid, status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            break
        if wpid == 0:
            time.sleep(0.02)
            continue
        if wpid == proc.pid:
            exit_code = os.waitstatus_to_exitcode(status)
            # Synchronize subprocess.Popen internal returncode without double-wait.
            proc.returncode = exit_code
            break
        # wpid != proc.pid: already-terminated grandchild reparented to our subreaper (reaped just like PID 1).
        # Live orphans are never returned by waitpid(WNOHANG) and remain caught by find_leaked_processes().
    return 0 if exit_code is None else exit_code


def main() -> int:
    root = Path(sys.argv[1])
    python_bin = str(root / ".venv" / "bin" / "python")

    # Enable Linux child subreaper so ANY orphaned grandchild spawned by tests is reparented to us.
    rc_prctl = ctypes.CDLL(None).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0)
    if rc_prctl != 0:
        print("[FAIL] Unable to enable PR_SET_CHILD_SUBREAPER for strict process-tree attribution.", flush=True)
        return 1

    sup_pid = os.getpid()
    sup_stat = read_proc_stat(sup_pid)
    assert sup_stat is not None
    sup_start = sup_stat[4]
    tracked_pgids: set[int] = set()
    tracked_sids: set[int] = set()

    rc1 = run_step(
        "[1/3] Running pytest unit, security, chaos, dual-transport E2E & adversarial regression suite",
        [python_bin, "-m", "pytest", "-v"],
        root,
        tracked_pgids,
        tracked_sids,
    )
    if rc1 != 0:
        return rc1

    rc2 = run_step(
        "[2/3] Running real official MCP Client walkthrough demo (stdio)",
        [python_bin, "examples/demo_e2e_client.py"],
        root,
        tracked_pgids,
        tracked_sids,
    )
    if rc2 != 0:
        return rc2

    print("\n=== [3/3] Checking process-tree / PGID / SID / starttime attribution for ANY leaked zombie or live orphan ===", flush=True)
    # Give the kernel a brief tick to finish reaping just-exited step children, without reaping orphans silently.
    time.sleep(0.1)
    leaks = find_leaked_processes(sup_pid, sup_start, tracked_pgids, tracked_sids)
    if leaks:
        print("[FAIL] Leaked process(es) attributed to verification run (strict non-zero exit):", flush=True)
        for item in leaks:
            print(
                f"  PID={item['pid']} PPID={item['ppid']} PGID={item['pgid']} SID={item['sid']} "
                f"START={item['starttime']} STATE={item['state']} CMD={item['cmd']}",
                flush=True,
            )
            # Best-effort cleanup of leaked process after recording failure so container stays clean.
            cur = read_proc_stat(item["pid"])
            if cur is not None and cur[4] == item["starttime"] and cur[0] != "Z":
                try:
                    os.kill(item["pid"], signal.SIGKILL)
                except OSError:
                    pass
        return 1

    print("[OK] Zero leaked zombie or live orphan processes attributed to verification run.", flush=True)
    print("\n=== ALL VERIFICATION CHECKS PASSED ===", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
PY
