"""Unit tests for BoundedRingBuffer, UTF-8 tail alignment, and ANSI/CR sanitizer."""

from __future__ import annotations

import pytest

from mcp_terminal.ring_buffer import BoundedRingBuffer, align_utf8_tail
from mcp_terminal.sanitizer import encode_special_key, sanitize_output


def test_monotonic_cursor_incremental_reads() -> None:
    buf = BoundedRingBuffer(capacity=4096)
    buf.append(b"hello ")
    buf.append(b"world\n")

    c1 = buf.read(0, 5)
    assert c1.data == b"hello"
    assert c1.start_cursor == 0
    assert c1.next_cursor == 5
    assert c1.has_more is True
    assert c1.truncated is False
    assert c1.dropped_bytes == 0

    c2 = buf.read(c1.next_cursor, 64)
    assert c2.data == b" world\n"
    assert c2.next_cursor == 12
    assert c2.has_more is False

    c3 = buf.read(c2.next_cursor, 64)
    assert c3.data == b""
    assert c3.next_cursor == 12


def test_ring_buffer_overflow_reports_truncation_and_dropped_bytes() -> None:
    buf = BoundedRingBuffer(capacity=1024)
    # Write 2500 bytes in chunks -> 1476 bytes evicted.
    for i in range(25):
        buf.append(bytes([65 + (i % 26)]) * 100)

    assert buf.end_offset == 2500
    assert buf.buffered_bytes == 1024
    assert buf.start_offset == 1476
    assert buf.has_evicted is True
    assert buf.total_evicted == 1476

    # Stale cursor=0 must explicitly report truncation and dropped bytes.
    chunk = buf.read(0, 2048)
    assert chunk.truncated is True
    assert chunk.dropped_bytes == 1476
    assert chunk.start_cursor == 1476
    assert chunk.next_cursor == 2500
    assert len(chunk.data) == 1024

    # Reading again from next_cursor is clean.
    chunk2 = buf.read(chunk.next_cursor, 1024)
    assert chunk2.truncated is False
    assert chunk2.dropped_bytes == 0
    assert chunk2.data == b""


def test_ring_buffer_single_chunk_exceeding_capacity() -> None:
    buf = BoundedRingBuffer(capacity=1024)
    buf.append(b"A" * 200)
    buf.append(b"B" * 3000)

    assert buf.buffered_bytes == 1024
    assert buf.end_offset == 3200
    assert buf.start_offset == 2176
    chunk = buf.read(0, 2048)
    assert chunk.truncated is True
    assert chunk.dropped_bytes == 2176
    assert chunk.data == b"B" * 1024


def test_utf8_multibyte_tail_holdback_and_completion() -> None:
    buf = BoundedRingBuffer(capacity=4096)
    encoded = "你好世界".encode("utf-8")  # 12 bytes (3 bytes per char)
    # Append first 4 bytes (complete '你' + 1st byte of '好')
    buf.append(encoded[:4])

    c1 = buf.read(0, 4, final=False)
    assert c1.data.decode("utf-8") == "你"
    assert c1.next_cursor == 3  # Held back 1 incomplete byte

    # Append remaining bytes
    buf.append(encoded[4:])
    c2 = buf.read(c1.next_cursor, 64, final=False)
    assert c2.data.decode("utf-8") == "好世界"
    assert c2.next_cursor == 12

    # When final=True, trailing incomplete bytes are NOT held back forever.
    aligned, held = align_utf8_tail(encoded[:4], final=True)
    assert aligned == encoded[:4]
    assert held == 0


def test_ansi_csi_osc_and_cr_progress_bar_collapse() -> None:
    raw = "\x1b]0;Window Title\x07\x1b[32mDownloading 10%\rDownloading 55%\rDownloading 100%\x1b[0m\r\nDone\r\n"
    cleaned = sanitize_output(raw, strip_ansi=True)
    assert cleaned == "Downloading 100%\nDone\n"
    assert sanitize_output(raw, strip_ansi=False) == raw


def test_special_key_encoding() -> None:
    assert encode_special_key("CTRL_C") == b"\x03"
    assert encode_special_key("ctrl-d") == b"\x04"
    assert encode_special_key("ENTER") == b"\r"
    assert encode_special_key("UP") == b"\x1b[A"
    assert encode_special_key("NON_EXISTENT_KEY") is None


def test_invalid_buffer_args() -> None:
    with pytest.raises(ValueError):
        BoundedRingBuffer(capacity=100)
    buf = BoundedRingBuffer(capacity=1024)
    with pytest.raises(ValueError):
        buf.read(-1, 10)
    with pytest.raises(ValueError):
        buf.read(0, 0)
