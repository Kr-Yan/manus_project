"""Read-only post-exit retained terminal output, shared cursor handoff, and status snapshot.

Decoupled from OS PTY file descriptors and process-tree cleanup trackers; shares a single
monotonic `ReadCursorState` with the originating `PtySession` so in-flight reads completing
across active-to-retained archiving never lose cursor advances.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .errors import InvalidArgumentError
from .ring_buffer import BoundedRingBuffer
from .sanitizer import sanitize_output


@dataclass(slots=True)
class ReadCursorState:
    """Shared monotonic default read cursor handed off cleanly from PtySession to RetainedSessionOutput."""

    last_read_cursor: int = 0

    def advance(self, next_cursor: int) -> None:
        if next_cursor > self.last_read_cursor:
            self.last_read_cursor = next_cursor


@dataclass
class RetainedSessionOutput:
    """Immutable metadata + bounded ring buffer for post-exit incremental reads."""

    session_id: str
    label: str | None
    status: str
    mode: str
    shell: str
    command: str | None
    cwd: str
    pid: int | None
    pgid: int | None
    sid: int | None
    exit_code: int | None
    cols: int
    rows: int
    created_at: float
    ended_at: float
    idle_timeout_sec: float
    max_lifetime_sec: float
    termination_reason: str | None
    signal_method: str
    buffer: BoundedRingBuffer
    cursor_state: ReadCursorState
    max_read_bytes: int
    max_wait_ms: int
    cleanup_complete: bool | None = True

    @property
    def is_active(self) -> bool:
        return False

    @property
    def last_read_cursor(self) -> int:
        return self.cursor_state.last_read_cursor

    def read(
        self,
        *,
        cursor: int | None = None,
        wait_ms: int = 0,
        settle_ms: int = 0,
        max_bytes: int = 16384,
        strip_ansi: bool = True,
    ) -> dict[str, Any]:
        if wait_ms < 0 or wait_ms > self.max_wait_ms:
            raise InvalidArgumentError(f"wait_ms must be between 0 and {self.max_wait_ms}.")
        if settle_ms < 0 or settle_ms > self.max_wait_ms:
            raise InvalidArgumentError(f"settle_ms must be between 0 and {self.max_wait_ms}.")
        if max_bytes < 4 or max_bytes > self.max_read_bytes:
            raise InvalidArgumentError(
                f"max_bytes must be between 4 and {self.max_read_bytes} "
                "(minimum 4 bytes to fit any complete UTF-8 codepoint)."
            )

        effective_cursor = self.last_read_cursor if cursor is None else cursor
        if effective_cursor < 0:
            raise InvalidArgumentError("cursor must be >= 0.")
        if cursor is not None and cursor > self.buffer.end_offset:
            raise InvalidArgumentError(
                f"cursor ({cursor}) exceeds current total_bytes ({self.buffer.end_offset}).",
                hint="Pass cursor <= total_bytes, or omit cursor to continue from the default read cursor.",
                details={"cursor": cursor, "total_bytes": self.buffer.end_offset},
            )

        chunk = self.buffer.read(effective_cursor, max_bytes, final=True)
        if cursor is None:
            self.cursor_state.advance(chunk.next_cursor)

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
            "settled": True,
        }

    def get_status(self, *, cleanup_complete_override: bool | None = None) -> dict[str, Any]:
        cleanup_val = (
            self.cleanup_complete
            if cleanup_complete_override is None
            else cleanup_complete_override
        )
        return {
            "ok": True,
            "session_id": self.session_id,
            "label": self.label,
            "status": self.status,
            "mode": self.mode,
            "shell": self.shell,
            "command": self.command,
            "cwd": self.cwd,
            "pid": self.pid,
            "pgid": self.pgid,
            "sid": self.sid,
            "signal_method": self.signal_method,
            "cleanup_complete": cleanup_val,
            "exit_code": self.exit_code,
            "cols": self.cols,
            "rows": self.rows,
            "created_at": round(self.created_at, 3),
            "ended_at": round(self.ended_at, 3),
            "uptime_sec": round(max(0.0, self.ended_at - self.created_at), 3),
            "idle_sec": 0.0,
            "idle_timeout_sec": self.idle_timeout_sec,
            "max_lifetime_sec": self.max_lifetime_sec,
            "total_bytes": self.buffer.end_offset,
            "buffered_bytes": self.buffer.buffered_bytes,
            "buffer_capacity_bytes": self.buffer.capacity,
            "last_read_cursor": self.last_read_cursor,
            "unread_bytes": max(0, self.buffer.end_offset - self.last_read_cursor),
            "truncated_ever": self.buffer.has_evicted,
            "total_evicted_bytes": self.buffer.total_evicted,
            "termination_reason": self.termination_reason,
        }
