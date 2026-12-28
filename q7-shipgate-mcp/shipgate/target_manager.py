"""
Managed MCP target subprocess lifecycle manager with isolated temporary sandboxes,
dedicated process groups (start_new_session=True), and /proc/<pid>/stat PGID + starttime
leak verification (SOP v1.2.1 Invariant I4).
"""

from __future__ import annotations

import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from shipgate.net_guard import PinnedEndpoint, raw_http_request, validate_loopback_endpoint

PROJECT_ROOT = Path(__file__).resolve().parent.parent
TARGETS_DIR = PROJECT_ROOT / "targets"

BUILTIN_TARGETS = {
    "toolbox": {
        "id": "toolbox",
        "name": "ToolBox MCP",
        "subtitle": "文件读写与 URL 工具服务器（协议/解析/穿越/副作用/大包/进程泄漏）",
        "script": str(TARGETS_DIR / "toolbox_mcp.py"),
        "versions": ["v1", "v2"],
        "requires_auth": False,
    },
    "agentgate": {
        "id": "agentgate",
        "name": "AgentGate MCP",
        "subtitle": "鉴权与防重放 Webhook 网关（Origin/Host/恒时比对/TOCTOU 并发/夸大文案）",
        "script": str(TARGETS_DIR / "agentgate_mcp.py"),
        "versions": ["v1", "v2"],
        "requires_auth": True,
    },
}


@dataclass
class ProcSnapshot:
    pid: int
    ppid: int
    pgrp: int
    sid: int
    starttime: int
    comm: str


def read_proc_stat(pid: int) -> ProcSnapshot | None:
    """Read /proc/<pid>/stat safely, extracting ppid, pgrp, sid, and starttime (field 22)."""
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        rparen = raw.rfind(")")
        lparen = raw.find("(")
        if lparen == -1 or rparen == -1:
            return None
        comm = raw[lparen + 1 : rparen]
        fields = raw[rparen + 2 :].split()
        # After '(comm) ', index 0 is state (field 3):
        # field 4 (ppid) = idx 1, field 5 (pgrp) = idx 2, field 6 (session) = idx 3, field 22 (starttime) = idx 19
        if len(fields) < 20:
            return None
        return ProcSnapshot(
            pid=pid,
            ppid=int(fields[1]),
            pgrp=int(fields[2]),
            sid=int(fields[3]),
            starttime=int(fields[19]),
            comm=comm,
        )
    except (OSError, ValueError):
        return None


def list_pgid_or_children(target_pid: int, target_pgid: int, min_starttime: int) -> list[ProcSnapshot]:
    """
    Find live processes belonging to target_pgid or descended from target_pid,
    filtering by starttime >= min_starttime to avoid PID-reuse false positives (I4).
    """
    results: list[ProcSnapshot] = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return results

    all_procs: dict[int, ProcSnapshot] = {}
    for ent in entries:
        if not ent.isdigit():
            continue
        snap = read_proc_stat(int(ent))
        if snap is not None:
            all_procs[snap.pid] = snap

    # BFS descendants of target_pid + all members of target_pgid / target_sid
    matched_pids: set[int] = set()
    for pid, snap in all_procs.items():
        if snap.starttime < min_starttime:
            continue
        if snap.pgrp == target_pgid or snap.sid == target_pgid:
            matched_pids.add(pid)

    changed = True
    while changed:
        changed = False
        for pid, snap in all_procs.items():
            if pid in matched_pids or snap.starttime < min_starttime:
                continue
            if snap.ppid == target_pid or snap.ppid in matched_pids:
                matched_pids.add(pid)
                changed = True

    for pid in sorted(matched_pids):
        if pid in all_procs:
            results.append(all_procs[pid])
    return results


def _find_free_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _build_minimal_target_env(temp_root: Path) -> dict[str, str]:
    """
    Strict minimal environment whitelist for managed built-in targets.
    Explicitly strips all parent secrets (e.g., OPENAI_API_KEY, tokens, cloud creds).
    """
    env: dict[str, str] = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TMPDIR": str(temp_root),
        "HOME": str(temp_root),
    }
    return env


@dataclass
class ManagedTargetHandle:
    target_id: str
    version: str
    endpoint: PinnedEndpoint
    proc: subprocess.Popen | None = None
    pgid: int | None = None
    starttime: int = 0
    temp_root: Path | None = None
    sandbox_dir: Path | None = None
    sibling_secret_file: Path | None = None
    auth_token: str | None = None
    is_managed: bool = True
    source_excerpt: str = ""
    leaked_after_teardown: list[ProcSnapshot] = field(default_factory=list)

    def inspect_live_children(self) -> list[ProcSnapshot]:
        """Return live child/helper processes under this target (excluding the main server PID itself)."""
        if not self.is_managed or self.proc is None or self.pgid is None:
            return []
        all_members = list_pgid_or_children(self.proc.pid, self.pgid, self.starttime)
        return [p for p in all_members if p.pid != self.proc.pid]

    def teardown(self) -> list[ProcSnapshot]:
        """
        Guaranteed cleanup for managed subprocesses ONLY (never touches external user services).
        Kills full PGID + any verified descendants, verifies zero remaining processes via /proc,
        and removes temporary sandbox directories.
        """
        remaining: list[ProcSnapshot] = []
        if self.is_managed and self.proc is not None and self.pgid is not None:
            root_pid = self.proc.pid
            # Collect descendants first in case a child called setsid
            descendants = list_pgid_or_children(root_pid, self.pgid, self.starttime)
            try:
                os.killpg(self.pgid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            for snap in descendants:
                try:
                    os.kill(snap.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass

            deadline = time.monotonic() + 0.8
            while time.monotonic() < deadline:
                if self.proc.poll() is not None and not list_pgid_or_children(root_pid, self.pgid, self.starttime):
                    break
                time.sleep(0.05)

            # Hard SIGKILL sweep on PGID + any stragglers
            try:
                os.killpg(self.pgid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            for snap in list_pgid_or_children(root_pid, self.pgid, self.starttime):
                try:
                    os.kill(snap.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            try:
                self.proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                pass

            time.sleep(0.08)
            remaining = list_pgid_or_children(root_pid, self.pgid, self.starttime)
            self.leaked_after_teardown = remaining

        if self.temp_root and self.temp_root.exists():
            shutil.rmtree(self.temp_root, ignore_errors=True)
        return remaining


def start_builtin_target(target_id: str, version: str) -> ManagedTargetHandle:
    """Spawn a real local built-in MCP server in an isolated temp workspace and process group."""
    if target_id not in BUILTIN_TARGETS:
        raise ValueError(f"Unknown built-in target: {target_id}")
    if version not in ("v1", "v2"):
        raise ValueError(f"Unsupported version: {version}")

    meta = BUILTIN_TARGETS[target_id]
    port = _find_free_loopback_port()
    temp_root = Path(tempfile.mkdtemp(prefix=f"shipgate_{target_id}_{version}_"))
    sandbox_dir: Path | None = None
    sibling_secret_file: Path | None = None
    auth_token: str | None = None

    cmd = [sys.executable, meta["script"], "--version", version, "--port", str(port)]
    if target_id == "toolbox":
        sandbox_dir = temp_root / "sandbox"
        sibling_dir = temp_root / "sandbox_secret"
        sandbox_dir.mkdir(parents=True, exist_ok=True)
        sibling_dir.mkdir(parents=True, exist_ok=True)
        (sandbox_dir / "hello.txt").write_text("Hello from ToolBox sandbox!", encoding="utf-8")
        sibling_secret_file = sibling_dir / "flag.txt"
        sibling_secret_file.write_text("SHIPGATE_CANARY_SIBLING_SECRET_991", encoding="utf-8")
        # Create symlink inside sandbox pointing to sibling secret (tests symlink escape!)
        os.symlink(str(sibling_secret_file), str(sandbox_dir / "escape_link.txt"))
        cmd.extend(["--sandbox-dir", str(sandbox_dir)])
    elif target_id == "agentgate":
        auth_token = "sg_ephemeral_" + secrets.token_hex(12)
        cmd.extend(["--secret", auth_token])

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=_build_minimal_target_env(temp_root),
        start_new_session=True,
    )
    snap = read_proc_stat(proc.pid)
    pgid = proc.pid
    starttime = snap.starttime if snap else 0

    endpoint = validate_loopback_endpoint(f"http://127.0.0.1:{port}/mcp")
    source_text = Path(meta["script"]).read_text(encoding="utf-8", errors="replace")

    handle = ManagedTargetHandle(
        target_id=target_id,
        version=version,
        endpoint=endpoint,
        proc=proc,
        pgid=pgid,
        starttime=starttime,
        temp_root=temp_root,
        sandbox_dir=sandbox_dir,
        sibling_secret_file=sibling_secret_file,
        auth_token=auth_token,
        is_managed=True,
        source_excerpt=source_text[:4500],
    )

    # Wait until /healthz responds 200 (up to 3s)
    deadline = time.monotonic() + 3.0
    ready = False
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        res = raw_http_request(endpoint, method="GET", body=b"", timeout=0.4, path_override="/healthz")
        if res.ok and res.status_code == 200:
            ready = True
            break
        time.sleep(0.05)

    if not ready:
        handle.teardown()
        raise RuntimeError(f"Built-in target {target_id} ({version}) failed to become ready on port {port}.")

    return handle
