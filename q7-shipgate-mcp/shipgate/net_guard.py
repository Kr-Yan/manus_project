"""
Network safety guard, loopback SSRF defense (pinned-IP connect, all-address loopback check,
blocking IPv4-mapped IPv6 & redirects), bounded raw-socket HTTP sender, and evidence redactor.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

MAX_RECV_BYTES = 262144  # 256 KB hard response read cap
DEFAULT_TIMEOUT_SEC = 2.5

_SECRET_PATTERNS = [
    re.compile(r"(Bearer\s+)[A-Za-z0-9._\-~+/=]{4,}", re.IGNORECASE),
    re.compile(r"(sk-[A-Za-z0-9_\-]{8,})"),
    re.compile(r'("?(?:token|secret|password|api_key)"?\s*[:=]\s*"?)[^"\s,}]{4,}', re.IGNORECASE),
]


class TargetValidationError(ValueError):
    """Raised when a user-supplied target URL violates loopback/syntax boundaries."""


@dataclass(frozen=True)
class PinnedEndpoint:
    original_url: str
    scheme: str
    hostname: str
    pinned_ip: str
    family: int
    port: int
    path: str
    host_header: str


def _is_true_loopback(ip_str: str) -> bool:
    """Strictly verify loopback, explicitly unwrapping IPv4-mapped IPv6 addresses."""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        return addr.ipv4_mapped.is_loopback
    return addr.is_loopback


def validate_loopback_endpoint(raw_url: str, forbidden_ports: set[int] | None = None) -> PinnedEndpoint:
    """
    Strictly parse, validate, resolve, and pin a local loopback HTTP MCP endpoint.
    - Wraps urlsplit & port extraction in try/except (I2: zero 500 on malformed syntax).
    - Rejects credentials, query/fragments with ambiguity, non-http schemes, privileged ports (<1024),
      and ShipGate's own control-plane port.
    - Resolves ALL DNS addresses via getaddrinfo and requires EVERY address to be true loopback,
      defending against IPv4-mapped IPv6 metadata SSRF and multi-A-record DNS rebinding.
    """
    if not isinstance(raw_url, str) or not raw_url.strip() or len(raw_url) > 512:
        raise TargetValidationError("Endpoint URL must be a non-empty string (<= 512 chars).")
    if any(ch in raw_url for ch in ("\r", "\n", "\x00", " ", "\t")):
        raise TargetValidationError("Endpoint URL contains illegal whitespace or control characters.")

    try:
        parsed = urlsplit(raw_url.strip())
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise TargetValidationError(f"Malformed URL syntax: {exc}") from exc

    if parsed.scheme != "http":
        raise TargetValidationError("External local scan only supports plain http:// loopback endpoints.")
    if parsed.username or parsed.password:
        raise TargetValidationError("Credentials in URL authority are not allowed.")
    if not hostname:
        raise TargetValidationError("URL must contain a valid hostname.")
    if port is None:
        raise TargetValidationError("Explicit port (1024–65535) is required for local loopback endpoints.")
    if port < 1024 or port > 65535:
        raise TargetValidationError("Port must be an unprivileged port in range 1024–65535.")
    if forbidden_ports and port in forbidden_ports:
        raise TargetValidationError(f"Scanning ShipGate control-plane port ({port}) is prohibited.")

    path = parsed.path or "/mcp"
    if not path.startswith("/") or ".." in path or parsed.fragment:
        raise TargetValidationError("Invalid endpoint path.")
    if parsed.query:
        path = f"{path}?{parsed.query}"

    # Check literal IP first or resolve via getaddrinfo
    resolved: list[tuple[int, str]] = []
    try:
        addr_obj = ipaddress.ip_address(hostname)
        if not _is_true_loopback(str(addr_obj)):
            raise TargetValidationError(
                f"Non-loopback IP rejected ({hostname}); only local loopback addresses are permitted."
            )
        fam = socket.AF_INET6 if isinstance(addr_obj, ipaddress.IPv6Address) else socket.AF_INET
        resolved.append((fam, str(addr_obj)))
    except ValueError:
        # Must resolve via DNS and EVERY returned record must be loopback
        try:
            infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise TargetValidationError(f"Hostname resolution failed for {hostname}: {exc}") from exc
        if not infos:
            raise TargetValidationError(f"No address records returned for {hostname}.")
        for fam, _, _, _, sockaddr in infos:
            ip_s = sockaddr[0]
            if not _is_true_loopback(ip_s):
                raise TargetValidationError(
                    f"Hostname '{hostname}' resolves to non-loopback address ({ip_s}); blocked to prevent SSRF."
                )
            resolved.append((fam, ip_s))

    # Prefer IPv4 loopback if available, else first resolved loopback
    chosen_fam, chosen_ip = resolved[0]
    for fam, ip_s in resolved:
        if fam == socket.AF_INET:
            chosen_fam, chosen_ip = fam, ip_s
            break

    host_hdr = f"[{hostname}]:{port}" if ":" in hostname else f"{hostname}:{port}"
    return PinnedEndpoint(
        original_url=raw_url.strip(),
        scheme="http",
        hostname=hostname,
        pinned_ip=chosen_ip,
        family=chosen_fam,
        port=port,
        path=path,
        host_header=host_hdr,
    )


@dataclass
class RawHttpResult:
    ok: bool
    timed_out: bool
    status_code: int | None
    headers: dict[str, str]
    body_text: str
    error: str | None = None
    truncated: bool = False


def raw_http_request(
    endpoint: PinnedEndpoint,
    method: str = "POST",
    body: bytes = b"",
    extra_headers: dict[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    max_recv: int = MAX_RECV_BYTES,
    path_override: str | None = None,
) -> RawHttpResult:
    """
    Send a bounded raw HTTP/1.1 request directly to the pinned loopback IP.
    Never follows redirects; enforces strict send/recv caps and timeout.
    """
    target_path = path_override if path_override is not None else endpoint.path
    hdrs: dict[str, str] = {
        "Host": endpoint.host_header,
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
        "Connection": "close",
    }
    if extra_headers:
        for k, v in extra_headers.items():
            # Prevent CRLF injection in headers unless probe explicitly sends safe test values
            hdrs[k] = v.replace("\r", "").replace("\n", "")

    head_lines = [f"{method} {target_path} HTTP/1.1"]
    for k, v in hdrs.items():
        head_lines.append(f"{k}: {v}")
    head_bytes_out = ("\r\n".join(head_lines) + "\r\n\r\n").encode("utf-8")

    sock = socket.socket(endpoint.family, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((endpoint.pinned_ip, endpoint.port))
        sock.sendall(head_bytes_out)
        if body:
            try:
                for off in range(0, len(body), 16384):
                    sock.sendall(body[off : off + 16384])
            except (BrokenPipeError, ConnectionResetError):
                # Server may reject early (e.g., HTTP 413) before reading full oversized body;
                # still attempt to read the server's HTTP response below.
                pass

        chunks: list[bytes] = []
        total = 0
        truncated = False
        while True:
            remaining = max_recv - total
            if remaining <= 0:
                truncated = True
                break
            try:
                chunk = sock.recv(min(8192, remaining))
            except ConnectionResetError:
                if chunks:
                    break
                raise
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    except socket.timeout:
        return RawHttpResult(False, True, None, {}, "", error="Request timed out")
    except OSError as exc:
        return RawHttpResult(False, False, None, {}, "", error=f"Connection error: {exc}")
    finally:
        try:
            sock.close()
        except Exception:
            pass

    raw_resp = b"".join(chunks)
    if b"\r\n\r\n" not in raw_resp:
        return RawHttpResult(
            False,
            False,
            None,
            {},
            raw_resp.decode("utf-8", errors="replace")[:500],
            error="Malformed or empty HTTP response",
            truncated=truncated,
        )

    head_bytes, body_bytes = raw_resp.split(b"\r\n\r\n", 1)
    head_lines_resp = head_bytes.decode("latin-1", errors="replace").split("\r\n")
    status_parts = head_lines_resp[0].split(" ", 2)
    try:
        status_code = int(status_parts[1]) if len(status_parts) >= 2 else None
    except ValueError:
        status_code = None

    resp_headers: dict[str, str] = {}
    for line in head_lines_resp[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            resp_headers[k.strip().lower()] = v.strip()

    # Reject redirects explicitly (SSRF defense)
    if status_code in (301, 302, 303, 307, 308):
        return RawHttpResult(
            False,
            False,
            status_code,
            resp_headers,
            body_bytes.decode("utf-8", errors="replace")[:500],
            error=f"HTTP redirect ({status_code}) blocked by security policy",
            truncated=truncated,
        )

    te_hdr = resp_headers.get("transfer-encoding", "").lower()
    if "chunked" in te_hdr:
        decoded, chunk_err = _decode_chunked_body(body_bytes, max_recv)
        if chunk_err is not None:
            return RawHttpResult(
                False,
                False,
                status_code,
                resp_headers,
                body_bytes.decode("utf-8", errors="replace")[:500],
                error=f"Malformed chunked response: {chunk_err}",
                truncated=truncated,
            )
        body_bytes = decoded

    return RawHttpResult(
        ok=True,
        timed_out=False,
        status_code=status_code,
        headers=resp_headers,
        body_text=body_bytes.decode("utf-8", errors="replace"),
        truncated=truncated,
    )


def _decode_chunked_body(raw: bytes, max_bytes: int) -> tuple[bytes, str | None]:
    """Decode bounded HTTP/1.1 Transfer-Encoding: chunked payload with strict framing & trailer checks."""
    out = bytearray()
    pos = 0
    n = len(raw)
    hex_chars = set(b"0123456789abcdefABCDEF")
    while pos < n:
        crlf = raw.find(b"\r\n", pos)
        if crlf == -1:
            return b"", "missing chunk size CRLF"
        size_part = raw[pos:crlf].split(b";", 1)[0].strip()
        if not size_part or any(ch not in hex_chars for ch in size_part):
            return b"", "invalid hex chunk size"
        size = int(size_part, 16)
        if size < 0:
            return b"", "negative chunk size"
        pos = crlf + 2
        if size == 0:
            # Terminating chunk must be followed by either empty CRLF or valid trailer lines + CRLF
            rest = raw[pos:]
            if rest == b"\r\n":
                return bytes(out), None
            if rest.endswith(b"\r\n\r\n"):
                trailer_block = rest[:-4]
                for tline in trailer_block.split(b"\r\n"):
                    if b":" not in tline:
                        return b"", "malformed chunk trailer header"
                return bytes(out), None
            return b"", "missing terminating CRLF after 0-size chunk"
        if len(out) + size > max_bytes:
            return b"", f"chunked body exceeds {max_bytes} bytes"
        if pos + size + 2 > n:
            return b"", "truncated chunk payload"
        out.extend(raw[pos : pos + size])
        if raw[pos + size : pos + size + 2] != b"\r\n":
            return b"", "missing chunk trailing CRLF"
        pos += size + 2
    return b"", "missing terminating 0-size chunk"


def redact_secrets(text: str, extra_secrets: list[str] | None = None) -> str:
    """Redact bearer tokens, API keys, and known ephemeral target secrets before LLM/UI output."""
    if not text:
        return text
    out = text
    if extra_secrets:
        for sec in extra_secrets:
            if sec and len(sec) >= 4:
                out = out.replace(sec, "[REDACTED_SECRET]")
    out = _SECRET_PATTERNS[0].sub(r"\1[REDACTED]", out)
    out = _SECRET_PATTERNS[1].sub("[REDACTED_KEY]", out)
    out = _SECRET_PATTERNS[2].sub(r"\1[REDACTED]", out)
    return out
