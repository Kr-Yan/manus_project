"""ASGI security middleware for Streamable HTTP: Bearer auth, Origin validation, and /health."""

from __future__ import annotations

import hmac
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Receive, Scope, Send


def _extract_header(scope: Scope, name: bytes) -> str | None:
    target = name.lower()
    for key, value in scope.get("headers", ()):
        if key.lower() == target:
            return value.decode("latin-1")
    return None


def _parse_origin_strict(origin: str) -> tuple[str, str, int] | None:
    """Parse a strict browser Origin header into (scheme, hostname, port).

    Rejects userinfo, paths, query/fragment, whitespace/control chars, non-http(s) schemes,
    empty ports/delimiters, and malformed IPv6/host/port syntax without ever raising.
    """
    if not origin or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in origin):
        return None
    # Reject bare '?' or '#' delimiters that urlsplit normalizes to empty query/fragment.
    if "?" in origin or "#" in origin:
        return None
    try:
        parsed = urlsplit(origin)
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        return None
    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        return None
    if parsed.path or parsed.query or parsed.fragment:
        return None
    if not parsed.netloc or parsed.netloc.endswith(":"):
        return None
    if not parsed.hostname:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    if port is not None and not (1 <= port <= 65535):
        return None
    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    return scheme, parsed.hostname.lower(), effective_port


def _parse_allowed_origin_rule(rule: str) -> tuple[str, str, int | None] | None:
    """Parse an allowed origin rule ('scheme://host', 'scheme://host:port', or 'scheme://host:*')."""
    rule = rule.strip()
    if rule.endswith(":*"):
        base = _parse_origin_strict(rule[:-2])
        if base is None:
            return None
        return base[0], base[1], None  # None means any valid numeric port
    parsed = _parse_origin_strict(rule)
    if parsed is None:
        return None
    return parsed


async def _send_json(
    send: Send,
    status: int,
    payload: dict[str, Any],
    *,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
        (b"cache-control", b"no-store"),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class StreamableHttpAuthMiddleware:
    """Protects MCP Streamable HTTP endpoints with constant-time Bearer auth and Origin guard.

    - Passes ASGI `lifespan` events straight through to the inner Starlette app.
    - Exposes minimal unauthenticated `GET /health` probe.
    - Rejects missing/invalid Bearer tokens with `401 Unauthorized`.
    - Rejects disallowed browser `Origin` headers with `403 Forbidden` (DNS rebinding protection);
      non-browser MCP clients that omit `Origin` are permitted.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        auth_token: str,
        allowed_origins: set[str] | None = None,
        health_stats_fn: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        if not auth_token or len(auth_token) < 8:
            raise ValueError("auth_token must be at least 8 characters.")
        self._app = app
        self._auth_token_bytes = auth_token.encode("utf-8")
        raw_origins = allowed_origins or {
            "http://127.0.0.1",
            "http://localhost",
            "https://127.0.0.1",
            "https://localhost",
        }
        self._allow_any_origin = "*" in raw_origins
        self._allowed_origin_rules: set[tuple[str, str, int | None]] = set()
        for entry in raw_origins:
            if entry == "*":
                continue
            parsed_rule = _parse_allowed_origin_rule(entry)
            if parsed_rule is not None:
                self._allowed_origin_rules.add(parsed_rule)
        self._health_stats_fn = health_stats_fn

    def _origin_allowed(self, origin: str) -> bool:
        parsed = _parse_origin_strict(origin)
        if parsed is None:
            return False
        if self._allow_any_origin:
            return True
        scheme, host, port = parsed
        if (scheme, host, port) in self._allowed_origin_rules:
            return True
        if (scheme, host, None) in self._allowed_origin_rules:
            return True
        return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = scope.get("method", "GET").upper()

        if path == "/health" and method == "GET":
            stats = self._health_stats_fn() if self._health_stats_fn else {}
            await _send_json(
                send,
                200,
                {
                    "status": "ok",
                    "service": "mcp-terminal-controller",
                    **stats,
                },
            )
            return

        origin = _extract_header(scope, b"origin")
        if origin is not None and not self._origin_allowed(origin):
            await _send_json(
                send,
                403,
                {
                    "ok": False,
                    "error_code": "ORIGIN_FORBIDDEN",
                    "message": "Request Origin is not allowed.",
                },
            )
            return

        auth_header = _extract_header(scope, b"authorization")
        if not auth_header or not auth_header.startswith("Bearer "):
            await _send_json(
                send,
                401,
                {
                    "ok": False,
                    "error_code": "UNAUTHORIZED",
                    "message": "Missing or malformed Authorization: Bearer <token> header.",
                },
                extra_headers=[(b"www-authenticate", b'Bearer realm="mcp-terminal-controller"')],
            )
            return

        provided = auth_header[7:].strip()
        try:
            provided_bytes = provided.encode("utf-8")
        except UnicodeEncodeError:
            provided_bytes = b""
        if not hmac.compare_digest(provided_bytes, self._auth_token_bytes):
            await _send_json(
                send,
                401,
                {
                    "ok": False,
                    "error_code": "UNAUTHORIZED",
                    "message": "Invalid Bearer token.",
                },
                extra_headers=[(b"www-authenticate", b'Bearer realm="mcp-terminal-controller"')],
            )
            return

        await self._app(scope, receive, send)
