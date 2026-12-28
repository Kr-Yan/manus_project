"""Bounded byte ring buffer with monotonic offset cursors and UTF-8 tail alignment."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReadChunk:
    data: bytes
    start_cursor: int
    next_cursor: int
    truncated: bool
    dropped_bytes: int
    has_more: bool


def align_utf8_tail(data: bytes, *, final: bool) -> tuple[bytes, int]:
    """Trim an incomplete trailing UTF-8 multibyte sequence unless `final` is True.

    Returns (aligned_bytes, held_back_byte_count).
    """
    if final or not data:
        return data, 0

    # Inspect at most the last 3 bytes for an incomplete UTF-8 lead/continuation sequence.
    n = len(data)
    # Find the start of the last UTF-8 character within the last 4 bytes.
    idx = n - 1
    while idx >= max(0, n - 4) and (data[idx] & 0xC0) == 0x80:
        idx -= 1

    if idx < 0:
        return data, 0

    lead = data[idx]
    if lead < 0x80:
        return data, 0
    if (lead & 0xE0) == 0xC0:
        expected = 2
    elif (lead & 0xF0) == 0xE0:
        expected = 3
    elif (lead & 0xF8) == 0xF0:
        expected = 4
    else:
        # Invalid lead byte; do not hold back indefinitely.
        return data, 0

    actual = n - idx
    if actual < expected:
        return data[:idx], actual
    return data, 0


class BoundedRingBuffer:
    """Memory-bounded byte buffer indexed by a monotonically increasing global byte offset.

    All reads specify a global byte `cursor`. If output volume exceeds `capacity`,
    the oldest bytes are evicted and `start_offset` advances accordingly. Reads with
    a stale `cursor < start_offset` explicitly report `truncated=True` and
    `dropped_bytes = start_offset - cursor`.
    """

    def __init__(self, capacity: int = 1024 * 1024) -> None:
        if capacity < 1024:
            raise ValueError("capacity must be at least 1024 bytes")
        self._capacity = capacity
        self._chunks: deque[bytes] = deque()
        self._buffered_bytes = 0
        self._start_offset = 0
        self._end_offset = 0
        self._total_evicted = 0

    @property
    def capacity(self) -> int:
        return self._capacity

    @property
    def start_offset(self) -> int:
        return self._start_offset

    @property
    def end_offset(self) -> int:
        return self._end_offset

    @property
    def buffered_bytes(self) -> int:
        return self._buffered_bytes

    @property
    def total_evicted(self) -> int:
        return self._total_evicted

    @property
    def has_evicted(self) -> bool:
        return self._total_evicted > 0

    def append(self, data: bytes) -> None:
        if not data:
            return
        self._end_offset += len(data)

        if len(data) >= self._capacity:
            # Incoming chunk alone fills or exceeds the entire buffer.
            dropped = self._buffered_bytes + (len(data) - self._capacity)
            self._chunks.clear()
            tail = data[-self._capacity :]
            self._chunks.append(tail)
            self._buffered_bytes = len(tail)
            self._start_offset = self._end_offset - self._buffered_bytes
            self._total_evicted += dropped
            return

        self._chunks.append(data)
        self._buffered_bytes += len(data)

        overflow = self._buffered_bytes - self._capacity
        if overflow > 0:
            self._evict(overflow)

    def _evict(self, nbytes: int) -> None:
        remaining = nbytes
        while remaining > 0 and self._chunks:
            head = self._chunks[0]
            if len(head) <= remaining:
                self._chunks.popleft()
                remaining -= len(head)
                self._buffered_bytes -= len(head)
                self._start_offset += len(head)
                self._total_evicted += len(head)
            else:
                self._chunks[0] = head[remaining:]
                self._buffered_bytes -= remaining
                self._start_offset += remaining
                self._total_evicted += remaining
                remaining = 0

    def read(self, cursor: int, max_bytes: int, *, final: bool = False) -> ReadChunk:
        if cursor < 0:
            raise ValueError("cursor must be >= 0")
        if max_bytes < 1:
            raise ValueError("max_bytes must be >= 1")

        truncated = False
        dropped_bytes = 0
        effective_cursor = cursor

        if effective_cursor < self._start_offset:
            truncated = True
            dropped_bytes = self._start_offset - effective_cursor
            effective_cursor = self._start_offset

        if effective_cursor >= self._end_offset:
            return ReadChunk(
                data=b"",
                start_cursor=effective_cursor,
                next_cursor=effective_cursor,
                truncated=truncated,
                dropped_bytes=dropped_bytes,
                has_more=False,
            )

        skip = effective_cursor - self._start_offset
        to_read = min(max_bytes, self._end_offset - effective_cursor)
        collected = bytearray()

        for chunk in self._chunks:
            if skip >= len(chunk):
                skip -= len(chunk)
                continue
            start_in_chunk = skip
            skip = 0
            needed = to_read - len(collected)
            if needed <= 0:
                break
            collected.extend(chunk[start_in_chunk : start_in_chunk + needed])
            if len(collected) >= to_read:
                break

        raw = bytes(collected)
        at_buffer_tip = (effective_cursor + len(raw)) >= self._end_offset
        if at_buffer_tip:
            # At the live tip of the buffer: hold back an incomplete trailing UTF-8 sequence
            # waiting for the remaining bytes from the PTY (unless session is final).
            aligned, held_back = align_utf8_tail(raw, final=final)
        else:
            # More bytes are already available in the buffer; trim only if at least 1 byte
            # remains so small max_bytes reads can never stall with next_cursor == start_cursor.
            candidate, held_back = align_utf8_tail(raw, final=False)
            if candidate:
                aligned = candidate
            else:
                aligned = raw
                held_back = 0

        next_cursor = effective_cursor + len(aligned)
        has_more = next_cursor < self._end_offset and (not at_buffer_tip or len(aligned) > 0 or held_back == 0)

        return ReadChunk(
            data=aligned,
            start_cursor=effective_cursor,
            next_cursor=next_cursor,
            truncated=truncated,
            dropped_bytes=dropped_bytes,
            has_more=has_more,
        )
