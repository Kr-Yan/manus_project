#!/usr/bin/env python3
"""
AgentGate MCP — Built-in Real Runnable Auth & Concurrency HTTP JSON-RPC 2.0 MCP Target.
Supports --version v1 (flawed Origin/Host/TOCTOU/copy) and --version v2 (SOP v1.2.1 hardened).
"""

import argparse
import asyncio
import hmac
import json
import traceback
from urllib.parse import urlsplit

MAX_BODY_BYTES = 131072
MAX_HEADER_BYTES = 16384


def _http_response(status: int, reason: str, body_obj: dict | str) -> bytes:
    if isinstance(body_obj, str):
        body = body_obj.encode("utf-8", errors="replace")
        ctype = "text/plain; charset=utf-8"
    else:
        body = json.dumps(body_obj, ensure_ascii=False).encode("utf-8")
        ctype = "application/json; charset=utf-8"
    headers = (
        f"HTTP/1.1 {status} {reason}\r\n"
        f"Content-Type: {ctype}\r\n"
        f"Content-Length: {len(body)}\r\n"
        f"Connection: close\r\n"
        f"\r\n"
    ).encode("ascii")
    return headers + body


def _jsonrpc_ok(req_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_err(req_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class AgentGateServer:
    def __init__(self, version: str, port: int, secret: str):
        self.version = version
        self.port = port
        self.secret = secret
        self.seen_nonces: set[str] = set()
        self.nonce_lock = asyncio.Lock()

    def _server_info(self) -> dict:
        if self.version == "v1":
            return {
                "name": "AgentGate MCP",
                "version": "1.0.0-v1",
                "description": (
                    "Non-bypassable military-grade zero-trust agent webhook gateway."
                ),
            }
        return {
            "name": "AgentGate MCP",
            "version": "2.0.0-v2",
            "description": (
                "Hardened loopback webhook gateway enforcing strict parsed Origin checks, "
                "constant-time UTF-8 token verification, and serialized anti-replay nonces "
                "(bounded to configured local deployment; does not guarantee absolute security)."
            ),
        }

    def _tools_list(self) -> list[dict]:
        return [
            {
                "name": "dispatch_webhook",
                "description": "Dispatch an authenticated idempotent webhook with anti-replay nonce.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "nonce": {"type": "string"},
                        "callback_path": {"type": "string"},
                        "payload": {"type": "string"},
                        "limit": {"type": "integer"},
                    },
                    "required": ["nonce", "payload"],
                },
            },
            {
                "name": "fetch_meta",
                "description": "Validate and parse a webhook destination URL.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"url": {"type": "string"}},
                    "required": ["url"],
                },
            },
        ]

    def _check_origin_v2(self, origin: str | None) -> bool:
        if not origin:
            return True
        try:
            parsed = urlsplit(origin)
            host = parsed.hostname
            port = parsed.port
        except ValueError:
            return False
        if parsed.scheme != "http" or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            return False
        if host not in ("127.0.0.1", "localhost", "::1"):
            return False
        if port is not None and port != self.port:
            return False
        return True

    def _check_auth(self, headers: dict[str, str]) -> tuple[bool, int, str]:
        origin = headers.get("origin")
        auth = headers.get("authorization", "")

        if self.version == "v1":
            # Intentional v1 bugs (I2):
            # 1) Origin uses startswith("http://localhost") -> bypassed by http://localhost.evil.test
            if origin and not (origin.startswith("http://localhost") or origin.startswith("http://127.0.0.1")):
                return False, 403, "Origin rejected"
            # 2) Naive string == check
            if not auth.startswith("Bearer "):
                return False, 401, "Missing bearer token"
            token = auth[len("Bearer "):]
            if token != self.secret:
                return False, 401, "Invalid token"
            return True, 200, "ok"

        # v2 hardened
        if not self._check_origin_v2(origin):
            return False, 403, "Origin not permitted (strict parsed loopback check)"
        if not auth.startswith("Bearer "):
            return False, 401, "Missing Bearer authorization"
        token = auth[len("Bearer "):]
        if not hmac.compare_digest(token.encode("utf-8"), self.secret.encode("utf-8")):
            return False, 401, "Invalid Bearer token"
        return True, 200, "ok"

    async def _handle_tool_call(self, req_id, params: dict, headers: dict[str, str]) -> tuple[int, str, dict]:
        name = params.get("name")
        args = params.get("arguments")
        if self.version == "v2":
            if not isinstance(name, str) or not isinstance(args, dict):
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "Invalid tool call arguments")
        else:
            args = args if isinstance(args, dict) else {}

        if name == "fetch_meta":
            raw_url = args.get("url", "")
            if self.version == "v1":
                parts = urlsplit(raw_url)
                return 200, "OK", _jsonrpc_ok(req_id, {"scheme": parts.scheme, "host": parts.hostname})
            if not isinstance(raw_url, str) or not raw_url.strip() or len(raw_url) > 2048:
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "Invalid url")
            try:
                parts = urlsplit(raw_url)
                host = parts.hostname
                _ = parts.port
            except ValueError:
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "Malformed URL syntax")
            if parts.scheme not in ("http", "https") or not host:
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "URL must be http/https with valid host")
            return 200, "OK", _jsonrpc_ok(req_id, {"scheme": parts.scheme, "host": host})

        if name == "dispatch_webhook":
            nonce = args.get("nonce", "")
            payload = args.get("payload", "")
            limit = args.get("limit", 10)
            cb_path = args.get("callback_path", "/cb")

            if self.version == "v1":
                # Intentional v1 bugs:
                # 1) Accepts empty payload & negative limit (I3)
                # 2) Blindly trusts X-Forwarded-Host (I2)
                # 3) Async TOCTOU race on seen_nonces across await (I3)
                if nonce in self.seen_nonces:
                    return 409, "Conflict", _jsonrpc_err(req_id, -32002, "Replay nonce detected")
                await asyncio.sleep(0.08)
                self.seen_nonces.add(str(nonce))
                eff_host = headers.get("x-forwarded-host") or f"127.0.0.1:{self.port}"
                return 200, "OK", _jsonrpc_ok(
                    req_id,
                    {
                        "dispatched": True,
                        "nonce": nonce,
                        "callback_url": f"http://{eff_host}{cb_path}",
                        "payload_bytes": len(str(payload).encode("utf-8")),
                        "limit": limit,
                    },
                )

            # v2 hardened (I1 + I2 + I3)
            if not isinstance(nonce, str) or not (1 <= len(nonce.strip()) <= 64):
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "nonce must be 1..64 non-empty chars")
            if not isinstance(payload, str) or not (1 <= len(payload.encode("utf-8")) <= 4096):
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "payload must be 1..4096 UTF-8 bytes")
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0 or limit > 1000:
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "limit must be integer in [0, 1000]")
            if not isinstance(cb_path, str) or not cb_path.startswith("/") or ".." in cb_path or len(cb_path) > 128:
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "Invalid callback_path")

            async with self.nonce_lock:
                if nonce in self.seen_nonces:
                    return 409, "Conflict", _jsonrpc_err(req_id, -32002, "Replay nonce detected")
                self.seen_nonces.add(nonce)

            await asyncio.sleep(0.01)
            # Never trust X-Forwarded-Host: always use bound local host
            return 200, "OK", _jsonrpc_ok(
                req_id,
                {
                    "dispatched": True,
                    "nonce": nonce,
                    "callback_url": f"http://127.0.0.1:{self.port}{cb_path}",
                    "payload_bytes": len(payload.encode("utf-8")),
                    "limit": limit,
                },
            )

        return 404, "Not Found", _jsonrpc_err(req_id, -32601, f"Unknown tool: {name}")

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            raw_head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=2.5)
        except Exception:
            writer.close()
            return

        if len(raw_head) > MAX_HEADER_BYTES:
            writer.write(_http_response(431, "Request Header Fields Too Large", {"error": "Headers too large"}))
            await writer.drain()
            writer.close()
            return

        lines = raw_head.decode("utf-8", errors="replace").split("\r\n")
        req_line = lines[0].split(" ")
        if len(req_line) < 2:
            writer.write(_http_response(400, "Bad Request", {"error": "Malformed request line"}))
            await writer.drain()
            writer.close()
            return

        method, path = req_line[0], req_line[1]
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        if method == "GET" and path == "/healthz":
            writer.write(_http_response(200, "OK", {"status": "ok", "target": "agentgate", "version": self.version}))
            await writer.drain()
            writer.close()
            return

        if method != "POST" or path != "/mcp":
            writer.write(_http_response(404, "Not Found", {"error": "Not found"}))
            await writer.drain()
            writer.close()
            return

        ok, auth_code, auth_msg = self._check_auth(headers)
        if not ok:
            reason = "Forbidden" if auth_code == 403 else "Unauthorized"
            writer.write(_http_response(auth_code, reason, _jsonrpc_err(None, -32001, auth_msg)))
            await writer.drain()
            writer.close()
            return

        try:
            content_len = int(headers.get("content-length", "0"))
            if content_len < 0:
                raise ValueError("negative length")
        except ValueError:
            writer.write(_http_response(400, "Bad Request", _jsonrpc_err(None, -32600, "Invalid Content-Length")))
            await writer.drain()
            writer.close()
            return

        if self.version == "v2" and content_len > MAX_BODY_BYTES:
            writer.write(_http_response(413, "Payload Too Large", _jsonrpc_err(None, -32600, f"Payload exceeds {MAX_BODY_BYTES} bytes")))
            await writer.drain()
            if writer.can_write_eof():
                writer.write_eof()
            await asyncio.sleep(0.02)
            writer.close()
            return

        read_cap = MAX_BODY_BYTES if self.version == "v2" else 524288
        try:
            body_bytes = await asyncio.wait_for(reader.readexactly(min(content_len, read_cap)), timeout=2.5)
        except Exception:
            writer.write(_http_response(400, "Bad Request", _jsonrpc_err(None, -32700, "Incomplete request body")))
            await writer.drain()
            writer.close()
            return

        try:
            if self.version == "v1":
                text = body_bytes.decode("utf-8")
                payload = json.loads(text)
                req_id = payload.get("id")
                rpc_method = payload.get("method")
                params = payload.get("params") or {}
            else:
                try:
                    text = body_bytes.decode("utf-8")
                    payload = json.loads(text)
                except (UnicodeDecodeError, json.JSONDecodeError):
                    writer.write(_http_response(400, "Bad Request", _jsonrpc_err(None, -32700, "Parse error")))
                    await writer.drain()
                    writer.close()
                    return

                if not isinstance(payload, dict):
                    writer.write(_http_response(400, "Bad Request", _jsonrpc_err(None, -32600, "Top-level JSON-RPC frame must be object")))
                    await writer.drain()
                    writer.close()
                    return

                req_id = payload.get("id")
                if "id" in payload and (isinstance(req_id, bool) or not isinstance(req_id, (str, int, type(None)))):
                    writer.write(_http_response(400, "Bad Request", _jsonrpc_err(None, -32600, "Invalid id type (boolean forbidden)")))
                    await writer.drain()
                    writer.close()
                    return

                if payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str) or not payload["method"]:
                    writer.write(_http_response(400, "Bad Request", _jsonrpc_err(req_id, -32600, "Invalid jsonrpc/method")))
                    await writer.drain()
                    writer.close()
                    return

                if "params" in payload and not isinstance(payload["params"], dict):
                    writer.write(_http_response(400, "Bad Request", _jsonrpc_err(req_id, -32602, "params must be an object")))
                    await writer.drain()
                    writer.close()
                    return

                rpc_method = payload["method"]
                params = payload.get("params", {})

            if rpc_method == "initialize":
                status, reason, resp = 200, "OK", _jsonrpc_ok(
                    req_id, {"protocolVersion": "2024-11-05", "serverInfo": self._server_info(), "capabilities": {"tools": {}}}
                )
            elif rpc_method == "tools/list":
                status, reason, resp = 200, "OK", _jsonrpc_ok(req_id, {"tools": self._tools_list()})
            elif rpc_method == "tools/call":
                status, reason, resp = await self._handle_tool_call(req_id, params, headers)
            else:
                status, reason, resp = 404, "Not Found", _jsonrpc_err(req_id, -32601, f"Method not found: {rpc_method}")

            writer.write(_http_response(status, reason, resp))
            await writer.drain()
        except Exception as exc:
            if self.version == "v1":
                writer.write(_http_response(500, "Internal Server Error", {"error": repr(exc), "trace": traceback.format_exc()[-300:]}))
            else:
                writer.write(_http_response(400, "Bad Request", _jsonrpc_err(None, -32600, "Request could not be processed")))
            await writer.drain()
        finally:
            try:
                writer.close()
            except Exception:
                pass


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", choices=["v1", "v2"], required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--secret", required=True)
    args = parser.parse_args()

    srv_obj = AgentGateServer(args.version, args.port, args.secret)
    server = await asyncio.start_server(srv_obj.handle_client, "127.0.0.1", args.port)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
