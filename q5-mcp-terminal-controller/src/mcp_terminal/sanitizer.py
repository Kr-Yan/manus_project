"""Terminal output sanitization (ANSI/OSC/CR collapse) and special key encoding."""

from __future__ import annotations

import re

# OSC sequences: ESC ] ... (BEL | ESC \)
_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
# CSI sequences: ESC [ ... final byte (0x40-0x7E)
_CSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
# Single-char / two-char ESC sequences (charset selection, keypad modes, etc.)
_ESC_OTHER_RE = re.compile(r"\x1b[@-Z\\-_]|\x1b[()#][0-9A-Za-z]")
# Remaining non-printable control chars except \n, \r, \t
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

SPECIAL_KEYS: dict[str, bytes] = {
    "CTRL_C": b"\x03",
    "CTRL_D": b"\x04",
    "CTRL_Z": b"\x1a",
    "CTRL_L": b"\x0c",
    "CTRL_A": b"\x01",
    "CTRL_E": b"\x05",
    "CTRL_U": b"\x15",
    "ENTER": b"\r",
    "TAB": b"\t",
    "ESC": b"\x1b",
    "BACKSPACE": b"\x7f",
    "SPACE": b" ",
    "UP": b"\x1b[A",
    "DOWN": b"\x1b[B",
    "RIGHT": b"\x1b[C",
    "LEFT": b"\x1b[D",
    "HOME": b"\x1b[H",
    "END": b"\x1b[F",
}


def encode_special_key(key_name: str) -> bytes | None:
    """Resolve a canonical special key name (case-insensitive) to PTY bytes."""
    normalized = key_name.strip().upper().replace("-", "_")
    return SPECIAL_KEYS.get(normalized)


def _collapse_carriage_returns(text: str) -> str:
    """Simulate terminal carriage-return overwrite on single lines (e.g., progress bars).

    Normalizes CRLF (`\\r\\n`) to LF (`\\n`) first, then for any line containing
    standalone `\\r`, keeps the final overwritten segment so `10%\\r50%\\r100%`
    becomes `100%` instead of flooding the Agent context.
    """
    text = text.replace("\r\n", "\n")
    if "\r" not in text:
        return text

    lines = text.split("\n")
    cleaned_lines: list[str] = []
    for line in lines:
        if "\r" not in line:
            cleaned_lines.append(line)
            continue
        segments = line.split("\r")
        # Keep the last non-empty segment if trailing \r exists, otherwise last segment.
        result = ""
        for seg in segments:
            if seg:
                result = seg
        cleaned_lines.append(result)
    return "\n".join(cleaned_lines)


def sanitize_output(text: str, *, strip_ansi: bool = True) -> str:
    """Clean PTY output for Agent consumption."""
    if not strip_ansi:
        return text
    text = _OSC_RE.sub("", text)
    text = _CSI_RE.sub("", text)
    text = _ESC_OTHER_RE.sub("", text)
    text = _collapse_carriage_returns(text)
    text = _CTRL_RE.sub("", text)
    return text
