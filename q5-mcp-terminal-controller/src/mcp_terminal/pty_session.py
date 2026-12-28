"""POSIX PTY persistent terminal session implementation."""

from __future__ import annotations

import asyncio
import errno
import fcntl
import os
import pty
import signal
import struct
import subprocess
import termios
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import InvalidArgumentError, SessionNotRunningError, SpawnFailedError, WriteFailedError
from .process_tracker import SessionProcessTracker
from .retained_output import ReadCursorState, RetainedSessionOutput
from .ring_buffer import BoundedRingBuffer
from .sanitizer import SPECIAL_KEYS, encode_special_key, sanitize_output

TERMINAL_STATUSES = frozenset({"exited", "terminated", "timed_out", "failed"})


def _set_pty_winsize(fd: int, rows: int, cols: int) -> None:
    winsize = struct.pack("HHHH", rows, cols, 0, 0)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)


def _attach_controlling_tty() -> None:
    """Attach fd 0 (PTY slave) as controlling terminal in child after setsid()."""
    try:
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    except OSError:
        pass


@dataclass(slots=True)
class SessionConfig:
    session_id: str
    cwd: Path
    shell: str
    env: dict[str, str]
    cols: int = 120
    rows: int = 36
    command: str | None = None
    label: str | None = None
    idle_timeout_sec: float = 600.0
    max_lifetime_sec: float = 3600.0
    ring_buffer_bytes: int = 1024 * 1024
    max_read_bytes: int = 65536
    max_write_bytes: int = 65536
    max_wait_ms: int = 10000


class PtySession:
    """Manages one active POSIX PTY, non-blocking async reader, ring buffer, and process tracker."""

    def __init__(
        self,
        config: SessionConfig,
        loop: asyncio.AbstractEventLoop,
        *,
        on_exit: Callable[[PtySession], None] | None = None,
    ) -> None:
        self.config = config
        self.session_id = config.session_id
        self.cwd = config.cwd
        self.shell = config.shell
        self.command = config.command
        self.label = config.label
        self.cols = config.cols
        self.rows = config.rows
        self.idle_timeout_sec = config.idle_timeout_sec
        self.max_lifetime_sec = config.max_lifetime_sec

        self._loop = loop
        self._on_exit = on_exit
        self.buffer = BoundedRingBuffer(capacity=config.ring_buffer_bytes)
        self._cursor_state = ReadCursorState(0)
        self.tracker = SessionProcessTracker(self.session_id)

        self.status: str = "starting"
        self.exit_code: int | None = None
        self.created_at: float = time.time()
        self.last_activity_at: float = self.created_at
        self.ended_at: float | None = None
        self.termination_reason: str | None = None

        self._master_fd: int | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._reader_registered = False
        self._eof = False
        self._closed_fd = False
        self._data_event = asyncio.Event()
        self._exit_event = asyncio.Event()
        self._watch_task: asyncio.Task[None] | None = None
        self._terminate_lock = asyncio.Lock()

    @property
    def _last_read_cursor(self) -> int:
        return self._cursor_state.last_read_cursor

    @_last_read_cursor.setter
    def _last_read_cursor(self, value: int) -> None:
        self._cursor_state.last_read_cursor = value

    # Thin delegation properties to SessionProcessTracker
    @property
    def pid(self) -> int | None:
        return self.tracker.pid

    @pid.setter
    def pid(self, value: int | None) -> None:
        self.tracker.pid = value

    @property
    def pgid(self) -> int | None:
        return self.tracker.pgid

    @pgid.setter
    def pgid(self, value: int | None) -> None:
        self.tracker.pgid = value

    @property
    def sid(self) -> int | None:
        return self.tracker.sid

    @sid.setter
    def sid(self, value: int | None) -> None:
        self.tracker.sid = value

    @property
    def leader_starttime(self) -> int | None:
        return self.tracker.leader_starttime

    @leader_starttime.setter
    def leader_starttime(self, value: int | None) -> None:
        self.tracker.leader_starttime = value

    @property
    def _sid_retired(self) -> bool:
        return self.tracker._sid_retired

    @_sid_retired.setter
    def _sid_retired(self, value: bool) -> None:
        self.tracker._sid_retired = value

    @property
    def cleanup_complete(self) -> bool | None:
        return self.tracker.cleanup_complete

    @cleanup_complete.setter
    def cleanup_complete(self, value: bool | None) -> None:
        self.tracker.cleanup_complete = value

    @property
    def is_active(self) -> bool:
        return self.status in ("starting", "running")

    def start(self) -> None:
        master_fd: int | None = None
        slave_fd: int | None = None
        try:
            master_fd, slave_fd = pty.openpty()
            _set_pty_winsize(slave_fd, self.rows, self.cols)

            argv = [self.shell, "-c", self.command] if self.command else [self.shell]

            self._proc = subprocess.Popen(
                argv,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                cwd=str(self.cwd),
                env=self.config.env,
                start_new_session=True,
                preexec_fn=_attach_controlling_tty,
                close_fds=True,
            )
            os.close(slave_fd)
            slave_fd = None

            flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
            fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)

            self._master_fd = master_fd
            self.tracker.attach(self._proc)

            self.status = "running"
            self.last_activity_at = time.time()

            self._loop.add_reader(master_fd, self._on_master_readable)
            self._reader_registered = True
            self._watch_task = self._loop.create_task(self._watch_exit(), name=f"pty-watch-{self.session_id}")
        except Exception as exc:
            self.status = "failed"
            self.ended_at = time.time()
            self.tracker.close_handles()
            self._exit_event.set()
            if slave_fd is not None:
                try:
                    os.close(slave_fd)
                except OSError:
                    pass
            if master_fd is not None:
                try:
                    os.close(master_fd)
                except OSError:
                    pass
            raise SpawnFailedError(f"Failed to start PTY session: {exc}") from exc

    def _on_master_readable(self) -> None:
        fd = self._master_fd
        if fd is None or self._closed_fd:
            return

        drained = 0
        max_per_tick = 256 * 1024
        got_data = False
        while drained < max_per_tick:
            try:
                chunk = os.read(fd, 16384)
            except BlockingIOError:
                break
            except OSError as exc:
                if exc.errno in (errno.EIO, errno.EBADF):
                    self._handle_eof()
                    return
                self._handle_eof()
                return

            if not chunk:
                self._handle_eof()
                return

            self.buffer.append(chunk)
            drained += len(chunk)
            got_data = True

        if got_data:
            self.last_activity_at = time.time()
            self._notify_waiters()

    def _drain_sync_best_effort(self) -> None:
        fd = self._master_fd
        if fd is None or self._closed_fd:
            return
        for _ in range(32):
            try:
                chunk = os.read(fd, 16384)
            except (BlockingIOError, OSError):
                break
            if not chunk:
                break
            self.buffer.append(chunk)
            self.last_activity_at = time.time()
            self._notify_waiters()

    def _handle_eof(self) -> None:
        self._eof = True
        self._close_master_fd()
        self._notify_waiters()

    def _close_master_fd(self) -> None:
        if self._closed_fd:
            return
        self._closed_fd = True
        fd = self._master_fd
        self._master_fd = None
        if fd is None:
            return
        if self._reader_registered:
            try:
                self._loop.remove_reader(fd)
            except Exception:
                pass
            self._reader_registered = False
        try:
            os.close(fd)
        except OSError:
            pass

    def _notify_waiters(self) -> None:
        self._data_event.set()
        self._data_event = asyncio.Event()

    async def _watch_exit(self) -> None:
        proc = self._proc
        if proc is None:
            return
        try:
            rc = await self._loop.run_in_executor(None, proc.wait)
            self.exit_code = rc
        except Exception:
            self.exit_code = -1

        if not self._eof:
            await asyncio.sleep(0.03)
            self._drain_sync_best_effort()
        self._close_master_fd()

        if self.status == "running":
            self.status = "exited"
        if self.ended_at is None:
            self.ended_at = time.time()
        self.tracker.mark_retired_if_clean()
        self._exit_event.set()
        self._notify_waiters()
        if self._on_exit is not None:
            self._on_exit(self)

    def to_retained_output(self) -> RetainedSessionOutput:
        """Create a pure read-only RetainedSessionOutput detached from OS PTY/process handles."""
        return RetainedSessionOutput(
            session_id=self.session_id,
            label=self.label,
            status=self.status,
            mode="command" if self.command else "shell",
            shell=self.shell,
            command=self.command,
            cwd=str(self.cwd),
            pid=self.tracker.pid,
            pgid=self.tracker.pgid,
            sid=self.tracker.sid,
            exit_code=self.exit_code,
            cols=self.cols,
            rows=self.rows,
            created_at=self.created_at,
            ended_at=self.ended_at if self.ended_at is not None else time.time(),
            idle_timeout_sec=self.idle_timeout_sec,
            max_lifetime_sec=self.max_lifetime_sec,
            termination_reason=self.termination_reason,
            signal_method=self.tracker.signal_method,
            buffer=self.buffer,
            cursor_state=self._cursor_state,
            max_read_bytes=self.config.max_read_bytes,
            max_wait_ms=self.config.max_wait_ms,
            cleanup_complete=self.tracker.cleanup_complete,
        )

    async def wait_for_initial_ready(self, *, timeout_ms: int = 300, settle_ms: int = 60) -> None:
        if not self.is_active or self.command is not None:
            return
        deadline = time.monotonic() + (timeout_ms / 1000.0)
        while self.is_active and self.buffer.end_offset == 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            ev = self._data_event
            try:
                await asyncio.wait_for(ev.wait(), timeout=remaining)
            except asyncio.TimeoutError:
                return
        while self.is_active:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            quiet = min(remaining, settle_ms / 1000.0)
            ev = self._data_event
            try:
                await asyncio.wait_for(ev.wait(), timeout=quiet)
            except asyncio.TimeoutError:
                return

    async def write(
        self,
        *,
        data: str | None = None,
        special_key: str | None = None,
        append_newline: bool = False,
    ) -> int:
        if not self.is_active or self._master_fd is None or self._closed_fd:
            raise SessionNotRunningError(self.session_id, self.status)

        if data is None and special_key is None:
            raise InvalidArgumentError(
                "Either 'data' or 'special_key' must be provided.",
                hint=f"Valid special keys: {', '.join(sorted(SPECIAL_KEYS))}",
            )

        payload = bytearray()
        if data is not None:
            encoded = data.encode("utf-8")
            if len(encoded) > self.config.max_write_bytes:
                raise InvalidArgumentError(
                    f"Write payload exceeds max_write_bytes ({self.config.max_write_bytes})."
                )
            payload.extend(encoded)
            if append_newline:
                payload.extend(b"\r")

        if special_key is not None:
            key_bytes = encode_special_key(special_key)
            if key_bytes is None:
                raise InvalidArgumentError(
                    f"Unsupported special_key: '{special_key}'.",
                    hint=f"Supported special keys: {', '.join(sorted(SPECIAL_KEYS))}",
                )
            payload.extend(key_bytes)

        if not payload:
            return 0

        await self._write_bytes(bytes(payload))
        self.last_activity_at = time.time()
        return len(payload)

    async def _write_bytes(self, raw: bytes) -> None:
        view = memoryview(raw)
        written = 0
        deadline = time.monotonic() + 2.0
        while written < len(raw):
            fd = self._master_fd
            if fd is None or self._closed_fd or not self.is_active:
                raise WriteFailedError(self.session_id, "PTY master fd closed while writing.")
            try:
                n = os.write(fd, view[written:])
                if n <= 0:
                    raise WriteFailedError(self.session_id, "Zero bytes written to PTY.")
                written += n
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise WriteFailedError(self.session_id, "Timed out waiting for PTY write buffer.")
                await asyncio.sleep(0.005)
            except OSError as exc:
                raise WriteFailedError(self.session_id, str(exc)) from exc

    async def read(
        self,
        *,
        cursor: int | None = None,
        wait_ms: int = 0,
        settle_ms: int = 0,
        max_bytes: int = 16384,
        strip_ansi: bool = True,
        _advance_default_cursor: bool = False,
    ) -> dict[str, Any]:
        effective_cursor = self._validate_read_params(
            cursor=cursor,
            wait_ms=wait_ms,
            settle_ms=settle_ms,
            max_bytes=max_bytes,
        )

        settled = False
        if wait_ms > 0 and self.is_active:
            deadline = time.monotonic() + (wait_ms / 1000.0)
            if settle_ms > 0:
                while self.is_active and self.buffer.end_offset <= effective_cursor:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    ev = self._data_event
                    try:
                        await asyncio.wait_for(ev.wait(), timeout=remaining)
                    except asyncio.TimeoutError:
                        break

                if self.is_active and self.buffer.end_offset > effective_cursor:
                    while self.is_active:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        quiet_wait = min(remaining, settle_ms / 1000.0)
                        ev = self._data_event
                        try:
                            await asyncio.wait_for(ev.wait(), timeout=quiet_wait)
                        except asyncio.TimeoutError:
                            settled = True
                            break
            else:
                while self.is_active and self.buffer.end_offset <= effective_cursor:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    ev = self._data_event
                    try:
                        await asyncio.wait_for(ev.wait(), timeout=remaining)
                    except asyncio.TimeoutError:
                        break

        if not self.is_active:
            settled = True

        chunk = self.buffer.read(effective_cursor, max_bytes, final=not self.is_active)
        if cursor is None or _advance_default_cursor:
            self._cursor_state.advance(chunk.next_cursor)

        decoded = chunk.data.decode("utf-8", errors="replace")
        output_text = sanitize_output(decoded, strip_ansi=strip_ansi)

        return {
            "ok": True,
            "session_id": self.session_id,
            "status": self.status,
            "exit_code": self.exit_code,
            "output": output_text,
            "raw_bytes_read": len(chunk.data),
            "start_cursor": chunk.start_cursor,
            "next_cursor": chunk.next_cursor,
            "total_bytes": self.buffer.end_offset,
            "unread_bytes": max(0, self.buffer.end_offset - chunk.next_cursor),
            "has_more": chunk.has_more,
            "truncated": chunk.truncated,
            "dropped_bytes": chunk.dropped_bytes,
            "settled": settled,
        }

    def _validate_read_params(
        self,
        *,
        cursor: int | None,
        wait_ms: int,
        settle_ms: int,
        max_bytes: int,
    ) -> int:
        if wait_ms < 0 or wait_ms > self.config.max_wait_ms:
            raise InvalidArgumentError(f"wait_ms must be between 0 and {self.config.max_wait_ms}.")
        if settle_ms < 0 or settle_ms > self.config.max_wait_ms:
            raise InvalidArgumentError(f"settle_ms must be between 0 and {self.config.max_wait_ms}.")
        if max_bytes < 4 or max_bytes > self.config.max_read_bytes:
            raise InvalidArgumentError(
                f"max_bytes must be between 4 and {self.config.max_read_bytes} "
                "(minimum 4 bytes to fit any complete UTF-8 codepoint)."
            )

        effective_cursor = self._last_read_cursor if cursor is None else cursor
        if effective_cursor < 0:
            raise InvalidArgumentError("cursor must be >= 0.")
        if cursor is not None and cursor > self.buffer.end_offset:
            raise InvalidArgumentError(
                f"cursor ({cursor}) exceeds current total_bytes ({self.buffer.end_offset}).",
                hint="Pass cursor <= total_bytes, or omit cursor to continue from the default read cursor.",
                details={"cursor": cursor, "total_bytes": self.buffer.end_offset},
            )
        return effective_cursor

    async def run_command(
        self,
        command: str,
        *,
        wait_ms: int = 2000,
        settle_ms: int = 200,
        max_bytes: int = 16384,
        strip_ansi: bool = True,
    ) -> dict[str, Any]:
        # Validate all input parameters before writing any bytes to the PTY (no write side effects on validation errors).
        if not command or "\x00" in command:
            raise InvalidArgumentError("command must be a non-empty string without NUL bytes.")
        if not self.is_active:
            raise SessionNotRunningError(self.session_id, self.status)
        self._validate_read_params(
            cursor=None,
            wait_ms=wait_ms,
            settle_ms=settle_ms,
            max_bytes=max_bytes,
        )
        if len(command.encode("utf-8")) > self.config.max_write_bytes:
            raise InvalidArgumentError(
                f"Command exceeds max_write_bytes ({self.config.max_write_bytes})."
            )

        before_cursor = self.buffer.end_offset
        await self.write(data=command, append_newline=True)
        result = await self.read(
            cursor=before_cursor,
            wait_ms=wait_ms,
            settle_ms=settle_ms,
            max_bytes=max_bytes,
            strip_ansi=strip_ansi,
            _advance_default_cursor=True,
        )
        result["command"] = command
        return result

    def resize(self, cols: int, rows: int) -> None:
        if not self.is_active or self._master_fd is None or self._closed_fd:
            raise SessionNotRunningError(self.session_id, self.status)
        _set_pty_winsize(self._master_fd, rows, cols)
        self.cols = cols
        self.rows = rows
        if self.pgid is not None:
            try:
                os.killpg(self.pgid, signal.SIGWINCH)
            except OSError:
                pass
        self.last_activity_at = time.time()

    def _discover_session_targets(self) -> tuple[set[int], dict[int, int]]:
        fd = self._master_fd if not self._closed_fd else None
        return self.tracker.discover_targets(master_fd=fd)

    def has_live_session_members(self) -> bool:
        return self.tracker.has_live_members()

    def _signal_session_tree(self, sig: int | signal.Signals) -> None:
        fd = self._master_fd if not self._closed_fd else None
        self.tracker.signal_tree(sig, master_fd=fd)

    async def terminate(self, *, force: bool = False, reason: str = "terminated") -> dict[str, Any]:
        async with self._terminate_lock:
            target_status = "timed_out" if reason == "timed_out" else "terminated"
            if self.is_active or self.tracker.has_live_members():
                self.termination_reason = reason
                fd = self._master_fd if not self._closed_fd else None
                await self.tracker.terminate_tree(
                    force=force,
                    wait_exit_fn=self._wait_exit_bounded,
                    master_fd=fd,
                )
                self._drain_sync_best_effort()
                self._close_master_fd()
                self.status = target_status
                if self.ended_at is None:
                    self.ended_at = time.time()
                self._exit_event.set()
                self._notify_waiters()

            if self._watch_task is not None and not self._watch_task.done():
                try:
                    await asyncio.wait_for(self._watch_task, timeout=1.0)
                except asyncio.TimeoutError:
                    self._watch_task.cancel()

            self.tracker.mark_retired_if_clean()
            if self.tracker.cleanup_complete is None:
                self.tracker.cleanup_complete = not self.tracker.has_live_members()

            result = self.get_status()
            if not self.tracker.cleanup_complete:
                result["ok"] = False
                result["error_code"] = "TERMINATION_INCOMPLETE"
                result["message"] = "One or more session processes remained alive after bounded SIGKILL sweep."
                result["hint"] = (
                    "Retry terminal_terminate_session with force=true or inspect remaining OS processes in the session."
                )
            return result

    def force_kill_sync(self) -> None:
        fd = self._master_fd if not self._closed_fd else None
        self.tracker.force_kill_sync(master_fd=fd)
        self._close_master_fd()
        if self.is_active:
            self.status = "terminated"
            self.ended_at = time.time()

    async def _wait_exit_bounded(self, timeout: float) -> bool:
        if self._exit_event.is_set():
            return True
        if self._proc is not None and self._proc.poll() is not None:
            try:
                await asyncio.wait_for(self._exit_event.wait(), timeout=0.15)
            except asyncio.TimeoutError:
                pass
            return True
        try:
            await asyncio.wait_for(self._exit_event.wait(), timeout=timeout)
            return True
        except asyncio.TimeoutError:
            return False

    def get_status(self) -> dict[str, Any]:
        now = time.time()
        ref_time = self.ended_at if self.ended_at is not None else now
        return {
            "ok": True,
            "session_id": self.session_id,
            "label": self.label,
            "status": self.status,
            "mode": "command" if self.command else "shell",
            "shell": self.shell,
            "command": self.command,
            "cwd": str(self.cwd),
            "pid": self.tracker.pid,
            "pgid": self.tracker.pgid,
            "sid": self.tracker.sid,
            "signal_method": self.tracker.signal_method,
            "cleanup_complete": self.tracker.cleanup_complete,
            "exit_code": self.exit_code,
            "cols": self.cols,
            "rows": self.rows,
            "created_at": round(self.created_at, 3),
            "ended_at": round(self.ended_at, 3) if self.ended_at is not None else None,
            "uptime_sec": round(max(0.0, ref_time - self.created_at), 3),
            "idle_sec": round(max(0.0, now - self.last_activity_at), 3) if self.is_active else 0.0,
            "idle_timeout_sec": self.idle_timeout_sec,
            "max_lifetime_sec": self.max_lifetime_sec,
            "total_bytes": self.buffer.end_offset,
            "buffered_bytes": self.buffer.buffered_bytes,
            "buffer_capacity_bytes": self.buffer.capacity,
            "last_read_cursor": self._last_read_cursor,
            "unread_bytes": max(0, self.buffer.end_offset - self._last_read_cursor),
            "truncated_ever": self.buffer.has_evicted,
            "total_evicted_bytes": self.buffer.total_evicted,
            "termination_reason": self.termination_reason,
        }
