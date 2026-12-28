from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple


def read_proc_stat_fields(pid: int) -> Optional[Tuple[str, int, int, int, int]]:
    """Read Linux /proc/<pid>/stat: returns (state, ppid, pgrp, session, starttime)."""
    try:
        with open(f"/proc/{pid}/stat", "r", encoding="utf-8") as fh:
            data = fh.read()
        # Field 2 (comm) may contain spaces or parentheses; split after last ')'
        rparen = data.rfind(")")
        if rparen == -1:
            return None
        rest = data[rparen + 2 :].split()
        # Field 3 (state)=0, 4 (ppid)=1, 5 (pgrp)=2, 6 (session)=3, 22 (starttime)=19
        if len(rest) <= 19:
            return None
        return (rest[0], int(rest[1]), int(rest[2]), int(rest[3]), int(rest[19]))
    except (OSError, ValueError):
        return None


def read_proc_starttime(pid: int) -> Optional[int]:
    """Read Linux /proc/<pid>/stat field 22 (starttime in clock ticks) to prevent PID reuse kills."""
    fields = read_proc_stat_fields(pid)
    return fields[4] if fields is not None else None


def read_proc_pgid(pid: int) -> Optional[int]:
    try:
        return os.getpgid(pid)
    except OSError:
        return None


def is_same_process(pid: int, expected_starttime: Optional[int]) -> bool:
    if pid <= 1:
        return False
    fields = read_proc_stat_fields(pid)
    if fields is None or fields[0] == "Z":
        return False
    current = fields[4]
    if expected_starttime is None:
        return True
    return current == expected_starttime


def list_owned_group_members(pgid: int, leader_starttime: Optional[int]) -> List[Tuple[int, int]]:
    """Scan /proc for all live (non-zombie) processes in owned PGID/SID spawned at or after leader_starttime.

    Verifying (pgrp == pgid or session == pgid) AND starttime >= leader_starttime prevents both:
    1) Leaking orphaned descendants when the group leader exits early;
    2) False kills if the OS later recycles a PID/PGID outside our session lineage.
    """
    if pgid <= 1:
        return []
    self_pid = os.getpid()
    min_start = max(0, leader_starttime - 1) if leader_starttime is not None else 0
    members: List[Tuple[int, int]] = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return []
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        if pid <= 1 or pid == self_pid:
            continue
        fields = read_proc_stat_fields(pid)
        if fields is None:
            continue
        state, _ppid, pgrp, sid, st = fields
        if state == "Z":
            continue
        if (pgrp == pgid or sid == pgid) and (leader_starttime is None or st >= min_start):
            members.append((pid, st))
    return members


def _signal_verified_members(members: Sequence[Tuple[int, int]], sig: int) -> None:
    """Re-verify starttime immediately before signaling each individual PID to prevent PID-reuse races."""
    for pid, expected_st in members:
        if is_same_process(pid, expected_st):
            try:
                os.kill(pid, sig)
            except (ProcessLookupError, PermissionError, OSError):
                pass


@dataclass
class TrackedProcess:
    pid: int
    pgid: int
    starttime: Optional[int]
    role: str
    popen: subprocess.Popen
    created_at: float


class ProcessRegistry:
    """Tracks every child process group spawned by VoxType and guarantees zero orphan leaks (I4)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: Dict[int, TrackedProcess] = {}

    def spawn(
        self,
        cmd: Sequence[str],
        *,
        role: str,
        env: Optional[Dict[str, str]] = None,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd: Optional[str] = None,
    ) -> TrackedProcess:
        proc = subprocess.Popen(
            list(cmd),
            env=env,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            cwd=cwd,
            start_new_session=True,
        )
        pgid = read_proc_pgid(proc.pid) or proc.pid
        starttime = read_proc_starttime(proc.pid)
        tracked = TrackedProcess(
            pid=proc.pid,
            pgid=pgid,
            starttime=starttime,
            role=role,
            popen=proc,
            created_at=time.monotonic(),
        )
        with self._lock:
            self._items[proc.pid] = tracked
        return tracked

    def unregister(self, pid: int) -> None:
        with self._lock:
            self._items.pop(pid, None)

    def terminate(self, tracked: TrackedProcess, grace_sec: float = 0.6) -> None:
        """Terminate an entire child process group & session cleanly, even if the leader exited early (I4)."""
        try:
            leader_alive = tracked.popen.poll() is None and is_same_process(tracked.pid, tracked.starttime)
            members = list_owned_group_members(tracked.pgid, tracked.starttime)
            if leader_alive or members:
                # Signal individually verified (pid, starttime) members plus leader if alive
                if leader_alive:
                    if not any(pid == tracked.pid for pid, _ in members):
                        members.append((tracked.pid, tracked.starttime or 0))
                _signal_verified_members(members, signal.SIGTERM)

                deadline = time.monotonic() + grace_sec
                while time.monotonic() < deadline:
                    leader_alive = tracked.popen.poll() is None and is_same_process(tracked.pid, tracked.starttime)
                    members = list_owned_group_members(tracked.pgid, tracked.starttime)
                    if not leader_alive and not members:
                        break
                    time.sleep(0.03)

                leader_alive = tracked.popen.poll() is None and is_same_process(tracked.pid, tracked.starttime)
                members = list_owned_group_members(tracked.pgid, tracked.starttime)
                if leader_alive or members:
                    if leader_alive and not any(pid == tracked.pid for pid, _ in members):
                        members.append((tracked.pid, tracked.starttime or 0))
                    _signal_verified_members(members, signal.SIGKILL)
                    kill_deadline = time.monotonic() + 1.0
                    while time.monotonic() < kill_deadline:
                        if tracked.popen.poll() is not None and not list_owned_group_members(tracked.pgid, tracked.starttime):
                            break
                        time.sleep(0.02)
                if tracked.popen.poll() is None:
                    try:
                        tracked.popen.wait(timeout=0.5)
                    except subprocess.TimeoutExpired:
                        pass
        finally:
            for stream in (tracked.popen.stdin, tracked.popen.stdout, tracked.popen.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            self.unregister(tracked.pid)

    def terminate_role(self, role: str) -> None:
        with self._lock:
            targets = [t for t in self._items.values() if t.role == role]
        for t in targets:
            self.terminate(t)

    def terminate_all(self) -> None:
        with self._lock:
            targets = list(self._items.values())
        for t in targets:
            self.terminate(t)

    def active_summary(self) -> List[Dict[str, object]]:
        with self._lock:
            result = []
            for t in list(self._items.values()):
                members = list_owned_group_members(t.pgid, t.starttime)
                if t.popen.poll() is not None and not members:
                    self._items.pop(t.pid, None)
                    continue
                result.append({"pid": t.pid, "pgid": t.pgid, "role": t.role, "live_members": len(members)})
            return result
