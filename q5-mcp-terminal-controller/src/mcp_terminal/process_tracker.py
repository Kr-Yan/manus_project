"""Decoupled OS process-tree identity, Linux pidfd atomic signaling, and session retirement tracker."""

from __future__ import annotations

import asyncio
import errno
import os
import signal
import subprocess
from collections.abc import Awaitable, Callable
from pathlib import Path

HAS_PIDFD = hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal")
_PIDFD_NONBLOCK = getattr(os, "PIDFD_NONBLOCK", 0)


def read_proc_stat(pid: int) -> tuple[str, int, int, int, int] | None:
    """Read (state, ppid, pgrp, sid, starttime_ticks) from Linux /proc/<pid>/stat."""
    try:
        stat_text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
        rparen = stat_text.rfind(")")
        if rparen == -1:
            return None
        fields = stat_text[rparen + 2 :].split()
        if len(fields) <= 19:
            return None
        return (
            fields[0],
            int(fields[1]),
            int(fields[2]),
            int(fields[3]),
            int(fields[19]),
        )
    except (OSError, ValueError):
        return None


_UNSUPPORTED_ERRNOS = frozenset(
    e for e in (getattr(errno, "ENOSYS", None), getattr(errno, "EOPNOTSUPP", None)) if e is not None
)


def _try_open_pidfd_status(pid: int) -> tuple[int | None, bool]:
    """Open a non-blocking Linux pidfd, returning `(fd, syscall_unsupported)`."""
    if not HAS_PIDFD:
        return None, True
    if pid <= 0:
        return None, False
    try:
        return os.pidfd_open(pid, _PIDFD_NONBLOCK), False
    except OSError as exc:
        if exc.errno in _UNSUPPORTED_ERRNOS:
            return None, True
        return None, False


def _try_open_pidfd(pid: int) -> int | None:
    """Open a non-blocking Linux pidfd for `pid`, returning None if unsupported or already exited."""
    fd, _ = _try_open_pidfd_status(pid)
    return fd


class SessionProcessTracker:
    """Owns POSIX session process-tree identity, atomic signaling, and cleanup retirement.

    Separated from read-only output replay objects so process-tree cleanup responsibility is
    tracked in its own container (`_pending_cleanups`) and cannot be dropped silently on exit.
    Note: group-level `os.killpg` remains non-atomic; per-PID signaling uses Linux `pidfd`
    when supported at runtime and falls back to `/proc/<pid>/stat` `starttime` + `os.kill`.
    """

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.pid: int | None = None
        self.pgid: int | None = None
        self.sid: int | None = None
        self.leader_starttime: int | None = None
        self._leader_pidfd: int | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._sid_retired: bool = False
        self.cleanup_complete: bool | None = None
        self.signal_method: str = "proc_starttime_fallback"

    def attach(self, proc: subprocess.Popen[bytes]) -> None:
        """Bind tracker to a newly spawned PTY session leader immediately after Popen()."""
        self._proc = proc
        self.pid = proc.pid
        try:
            self.pgid = os.getpgid(self.pid)
        except OSError:
            self.pgid = self.pid
        try:
            self.sid = os.getsid(self.pid)
        except OSError:
            self.sid = self.pid
        leader_stat = read_proc_stat(self.pid)
        self.leader_starttime = leader_stat[4] if leader_stat is not None else None
        self._leader_pidfd = _try_open_pidfd(self.pid)
        self.signal_method = "pidfd" if self._leader_pidfd is not None else "proc_starttime_fallback"

    def close_handles(self) -> None:
        """Idempotently close any open pidfd handle to prevent file-descriptor leaks."""
        pfd = self._leader_pidfd
        self._leader_pidfd = None
        if pfd is not None:
            try:
                os.close(pfd)
            except OSError:
                pass

    def leader_exited(self) -> bool:
        return self._proc is None or self._proc.poll() is not None

    def mark_retired_if_clean(self) -> bool:
        """Retire SID and close leader pidfd once leader is reaped and zero same-SID members live."""
        if self.leader_exited() and not self.has_live_members():
            self.cleanup_complete = True
            self._sid_retired = True
            self.close_handles()
            return True
        return False

    def discover_targets(self, *, master_fd: int | None = None) -> tuple[set[int], dict[int, int]]:
        """Discover verified PGIDs and {pid: starttime} belonging to this POSIX session."""
        pgids: set[int] = set()
        pids: dict[int, int] = {}
        if self._sid_retired:
            return pgids, pids

        my_pid = os.getpid()
        my_pgid = os.getpgrp()
        my_sid = os.getsid(0)

        # While master_fd is open, tcgetpgrp reflects the PTY foreground PGID at the moment of the call.
        if master_fd is not None:
            try:
                fg_pgid = os.tcgetpgrp(master_fd)
                if fg_pgid > 0 and fg_pgid != my_pgid:
                    pgids.add(fg_pgid)
            except OSError:
                pass

        # Include leader only if its /proc starttime still matches spawn-time identity.
        if self.pid is not None and self.pid > 0 and self.pid != my_pid:
            leader_stat = read_proc_stat(self.pid)
            if leader_stat is not None:
                l_state, _, l_pgrp, _, l_start = leader_stat
                if l_state != "Z" and (self.leader_starttime is None or l_start == self.leader_starttime):
                    pids[self.pid] = l_start
                    if l_pgrp > 0 and l_pgrp != my_pgid:
                        pgids.add(l_pgrp)

        if self.sid is not None and self.sid > 0 and self.sid != my_sid and os.path.isdir("/proc"):
            try:
                entries = os.listdir("/proc")
            except OSError:
                entries = []
            for entry in entries:
                if not entry.isdigit():
                    continue
                cand_pid = int(entry)
                if cand_pid == my_pid:
                    continue
                st = read_proc_stat(cand_pid)
                if st is None:
                    continue
                state, _, cand_pgrp, cand_sid, cand_start = st
                if (
                    cand_sid == self.sid
                    and state != "Z"
                    and (self.leader_starttime is None or cand_start >= self.leader_starttime)
                ):
                    pids[cand_pid] = cand_start
                    if cand_pgrp > 0 and cand_pgrp != my_pgid:
                        pgids.add(cand_pgrp)

        return pgids, pids

    def has_live_members(self) -> bool:
        """Return True if any non-zombie process belonging to this session SID is still alive."""
        if self._sid_retired or self.sid is None or not os.path.isdir("/proc"):
            return False
        my_pid = os.getpid()
        my_sid = os.getsid(0)
        if self.sid == my_sid:
            return False
        try:
            entries = os.listdir("/proc")
        except OSError:
            return False
        for entry in entries:
            if not entry.isdigit():
                continue
            cand_pid = int(entry)
            if cand_pid == my_pid:
                continue
            st = read_proc_stat(cand_pid)
            if st is None:
                continue
            state, _, _, cand_sid, cand_start = st
            if (
                cand_sid == self.sid
                and state != "Z"
                and (self.leader_starttime is None or cand_start >= self.leader_starttime)
            ):
                return True
        return False

    def _signal_pid_atomic(self, pid: int, expected_start: int, sig: int) -> None:
        """Signal one verified PID using kernel-atomic pidfd_send_signal when available.

        For the leader process, uses the spawn-time leader pidfd directly (zero PID-reuse race).
        For discovered same-SID descendants on Linux 5.3+, opens a pidfd first, re-verifies
        /proc/<pid>/stat starttime & SID while the pidfd pins the kernel task reference,
        then calls signal.pidfd_send_signal(pidfd, sig) and closes the fd immediately.
        """
        if pid == self.pid and self._leader_pidfd is not None:
            try:
                signal.pidfd_send_signal(self._leader_pidfd, sig)
                return
            except OSError as exc:
                if exc.errno not in _UNSUPPORTED_ERRNOS:
                    return

        if HAS_PIDFD:
            pfd, unsupported = _try_open_pidfd_status(pid)
            if pfd is not None:
                fall_through = False
                try:
                    cur = read_proc_stat(pid)
                    if cur is None or cur[0] == "Z" or cur[4] != expected_start:
                        return
                    if self.sid is not None and cur[3] != self.sid and pid != self.pid:
                        return
                    signal.pidfd_send_signal(pfd, sig)
                    return
                except OSError as exc:
                    if exc.errno in _UNSUPPORTED_ERRNOS:
                        fall_through = True
                    else:
                        return
                finally:
                    try:
                        os.close(pfd)
                    except OSError:
                        pass
                if not fall_through:
                    return
            elif not unsupported:
                return

        # Runtime fallback for kernels/sandboxes where pidfd syscalls are unavailable (e.g., ENOSYS).
        cur = read_proc_stat(pid)
        if cur is None or cur[0] == "Z" or cur[4] != expected_start:
            return
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError, OSError):
            pass

    def signal_tree(self, sig: int | signal.Signals, *, master_fd: int | None = None) -> None:
        """Send signal to all verified foreground/session process groups and verified PIDs."""
        sig_num = int(sig)
        pgids, pids = self.discover_targets(master_fd=master_fd)
        for pgid in pgids:
            try:
                os.killpg(pgid, sig_num)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        for pid, expected_start in pids.items():
            self._signal_pid_atomic(pid, expected_start, sig_num)

    async def terminate_tree(
        self,
        *,
        force: bool = False,
        wait_exit_fn: Callable[[float], Awaitable[bool]] | None = None,
        master_fd: int | None = None,
    ) -> bool:
        """Escalate SIGINT -> SIGTERM -> SIGKILL (or immediate SIGKILL) and retire if clean."""
        async def _wait(timeout: float) -> bool:
            if wait_exit_fn is not None:
                return await wait_exit_fn(timeout)
            deadline = asyncio.get_running_loop().time() + timeout
            while asyncio.get_running_loop().time() < deadline:
                if self.leader_exited() and not self.has_live_members():
                    return True
                await asyncio.sleep(0.03)
            return self.leader_exited() and not self.has_live_members()

        if force:
            self.signal_tree(signal.SIGKILL, master_fd=master_fd)
            await _wait(1.0)
        else:
            self.signal_tree(signal.SIGINT, master_fd=master_fd)
            if not (await _wait(0.25) and not self.has_live_members()):
                self.signal_tree(signal.SIGTERM, master_fd=master_fd)
                if not (await _wait(0.8) and not self.has_live_members()):
                    self.signal_tree(signal.SIGKILL, master_fd=master_fd)
                    await _wait(1.0)

        for _ in range(15):
            if not self.has_live_members():
                break
            self.signal_tree(signal.SIGKILL, master_fd=master_fd)
            await asyncio.sleep(0.05)

        remaining = self.has_live_members()
        self.cleanup_complete = not remaining
        if self.cleanup_complete and self.leader_exited():
            self._sid_retired = True
            self.close_handles()
        return self.cleanup_complete

    def force_kill_sync(self, *, master_fd: int | None = None) -> None:
        """Best-effort synchronous SIGKILL sweep for atexit shutdown hooks."""
        if not self.leader_exited() or self.has_live_members():
            self.signal_tree(signal.SIGKILL, master_fd=master_fd)
            if self._proc is not None and self._proc.poll() is None:
                try:
                    self._proc.wait(timeout=0.5)
                except Exception:
                    pass
        self.close_handles()
