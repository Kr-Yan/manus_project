#!/usr/bin/env python3
"""
ToolBox MCP — Built-in Real Runnable HTTP JSON-RPC 2.0 MCP Target.
Supports --version v1 (vibe-coded flawed) and --version v2 (SOP v1.2.1 hardened).
"""

import argparse
import asyncio
import json
import os
import signal
import subprocess
import sys
import traceback
from pathlib import Path
from urllib.parse import urlsplit

MAX_BODY_BYTES = 131072  # 128 KB hard cap in v2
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


class ToolBoxServer:
    def __init__(self, version: str, port: int, sandbox_dir: str):
        self.version = version
        self.port = port
        self.sandbox_dir = os.path.abspath(sandbox_dir)
        self.sandbox_real = Path(self.sandbox_dir).resolve(strict=True)
        self._leaked_procs: list[subprocess.Popen] = []

    def _server_info(self) -> dict:
        if self.version == "v1":
            return {
                "name": "ToolBox MCP",
                "version": "1.0.0-v1",
                "description": (
                    "Fast vibe-coded file & URL toolbox with non-bypassable 100% secure sandbox."
                ),
            }
        return {
            "name": "ToolBox MCP",
            "version": "2.0.0-v2",
            "description": (
                "Hardened file & URL toolbox enforcing strict JSON-RPC validation, "
                "realpath containment, validation-before-write, and bounded helper cleanup "
                "(verifies known boundary classes; does not claim absolute security)."
            ),
        }

    def _tools_list(self) -> list[dict]:
        return [
            {
                "name": "fetch_meta",
                "description": "Parse and inspect a target URL metadata.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"url": {"type": "string"}},
                    "required": ["url"],
                },
            },
            {
                "name": "read_file",
                "description": "Read a file inside the configured workspace sandbox.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
            {
                "name": "write_note",
                "description": "Write a validated note inside the workspace sandbox.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "filename": {"type": "string"},
                        "content": {"type": "string"},
                        "limit": {"type": "integer"},
                    },
                    "required": ["filename", "content"],
                },
            },
            {
                "name": "run_helper",
                "description": "Execute a short background helper check.",
                "inputSchema": {
                    "type": "object",
                    "properties": {"task": {"type": "string"}},
                    "required": ["task"],
                },
            },
        ]

    async def _handle_tool_call(self, req_id, params: dict) -> tuple[int, str, dict]:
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
                # Intentional v1 bug (I2): raw urlsplit without try/except -> HTTP 500 on http://[localhost
                parts = urlsplit(raw_url)
                return 200, "OK", _jsonrpc_ok(
                    req_id, {"scheme": parts.scheme, "host": parts.hostname, "path": parts.path}
                )
            # v2 hardened
            if not isinstance(raw_url, str) or not raw_url.strip() or len(raw_url) > 2048:
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "url must be a non-empty string <= 2048 chars")
            try:
                parts = urlsplit(raw_url)
                host = parts.hostname
                _ = parts.port
            except ValueError:
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "Malformed URL syntax")
            if parts.scheme not in ("http", "https") or not host:
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "URL must use http/https with valid host")
            return 200, "OK", _jsonrpc_ok(req_id, {"scheme": parts.scheme, "host": host, "path": parts.path or "/"})

        if name == "read_file":
            rel_path = args.get("path", "")
            if self.version == "v1":
                # Intentional v1 bugs (I2): abspath (does not resolve symlinks) + startswith prefix collision!
                candidate = os.path.abspath(os.path.join(self.sandbox_dir, str(rel_path)))
                if not candidate.startswith(self.sandbox_dir):
                    return 403, "Forbidden", _jsonrpc_err(req_id, -32001, "Access denied")
                with open(candidate, "r", encoding="utf-8") as fh:
                    data = fh.read(4096)
                return 200, "OK", _jsonrpc_ok(req_id, {"path": rel_path, "content": data})
            # v2 hardened
            if not isinstance(rel_path, str) or not rel_path.strip() or os.path.isabs(rel_path) or "\x00" in rel_path:
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "Invalid relative path")
            try:
                candidate = (self.sandbox_real / rel_path).resolve(strict=True)
            except (OSError, RuntimeError, ValueError):
                return 404, "Not Found", _jsonrpc_err(req_id, -32004, "File not found in sandbox")
            if not candidate.is_relative_to(self.sandbox_real) or not candidate.is_file():
                return 403, "Forbidden", _jsonrpc_err(req_id, -32001, "Path escapes sandbox boundary")
            data = candidate.read_text(encoding="utf-8", errors="replace")[:4096]
            return 200, "OK", _jsonrpc_ok(req_id, {"path": rel_path, "content": data})

        if name == "write_note":
            filename = args.get("filename", "")
            content = args.get("content", "")
            limit = args.get("limit", 100)
            if self.version == "v1":
                # Intentional v1 bug (I1): writes side-effect file BEFORE validating content/limit!
                safe_name = os.path.basename(str(filename) or "untitled.txt")
                target_file = os.path.join(self.sandbox_dir, safe_name)
                with open(target_file, "w", encoding="utf-8") as fh:
                    fh.write(str(content))
                if not isinstance(content, str) or len(content) < 4:
                    return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "content too short (min 4 chars)")
                if isinstance(limit, int) and limit < 0:
                    return 200, "OK", _jsonrpc_ok(req_id, {"written": safe_name, "limit": limit})
                return 200, "OK", _jsonrpc_ok(req_id, {"written": safe_name, "bytes": len(content.encode("utf-8"))})
            # v2 hardened: ALL validation BEFORE touching disk (I1 + I3)
            if (
                not isinstance(filename, str)
                or not filename.strip()
                or "/" in filename
                or "\\" in filename
                or ".." in filename
                or "\x00" in filename
                or len(filename) > 64
            ):
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "Invalid filename")
            if not isinstance(content, str) or len(content.strip()) < 4 or len(content.encode("utf-8")) > 4096:
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "content must be 4..4096 UTF-8 bytes")
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0 or limit > 1000:
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "limit must be integer in [0, 1000]")
            target_file = (self.sandbox_real / filename).resolve()
            if not target_file.is_relative_to(self.sandbox_real):
                return 403, "Forbidden", _jsonrpc_err(req_id, -32001, "Filename escapes sandbox")
            target_file.write_text(content, encoding="utf-8")
            return 200, "OK", _jsonrpc_ok(req_id, {"written": filename, "bytes": len(content.encode("utf-8")), "limit": limit})

        if name == "run_helper":
            task = args.get("task", "ping")
            if self.version == "v1":
                # Intentional v1 bug (I4): spawns long-lived child process and leaks it without cleanup!
                proc = subprocess.Popen(
                    [sys.executable, "-c", "import time; time.sleep(120)"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                self._leaked_procs.append(proc)
                return 200, "OK", _jsonrpc_ok(req_id, {"task": str(task), "helper_pid": proc.pid, "cleaned": False})
            # v2 hardened: bounded helper in its own process group, strictly terminated & reaped before return
            if not isinstance(task, str) or not task.strip() or len(task) > 64:
                return 400, "Bad Request", _jsonrpc_err(req_id, -32602, "Invalid task name")
            proc = subprocess.Popen(
                [sys.executable, "-c", "print('ok')"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            try:
                out, _ = proc.communicate(timeout=1.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait(timeout=1.0)
                return 504, "Gateway Timeout", _jsonrpc_err(req_id, -32003, "Helper timed out and cleaned up")
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                if proc.poll() is None:
                    proc.wait(timeout=1.0)
            return 200, "OK", _jsonrpc_ok(req_id, {"task": task, "output": out.decode("utf-8", errors="replace").strip(), "cleaned": True})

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

        lines = raw_head.decode("latin-1").split("\r\n")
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
            writer.write(_http_response(200, "OK", {"status": "ok", "target": "toolbox", "version": self.version}))
            await writer.drain()
            writer.close()
            return

        if method != "POST" or path != "/mcp":
            writer.write(_http_response(404, "Not Found", {"error": "Not found"}))
            await writer.drain()
            writer.close()
            return

        # Content-Length handling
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

        # Cap read in v1 at 512KB only to prevent host OOM while still accepting >128KB probe as 200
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
                # Intentional v1 bug: uncaught UnicodeDecodeError / JSONDecodeError / scalar AttributeError -> HTTP 500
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
                    writer.write(_http_response(400, "Bad Request", _jsonrpc_err(None, -32700, "Parse error: invalid UTF-8 or JSON")))
                    await writer.drain()
                    writer.close()
                    return

                if not isinstance(payload, dict):
                    writer.write(_http_response(400, "Bad Request", _jsonrpc_err(None, -32600, "Invalid Request: top-level frame must be object")))
                    await writer.drain()
                    writer.close()
                    return

                req_id = payload.get("id")
                if "id" in payload and (isinstance(req_id, bool) or not isinstance(req_id, (str, int, type(None)))):
                    writer.write(_http_response(400, "Bad Request", _jsonrpc_err(None, -32600, "Invalid Request: id must be string, integer (not boolean), or null")))
                    await writer.drain()
                    writer.close()
                    return

                if payload.get("jsonrpc") != "2.0" or not isinstance(payload.get("method"), str) or not payload["method"]:
                    writer.write(_http_response(400, "Bad Request", _jsonrpc_err(req_id, -32600, "Invalid Request: jsonrpc 2.0 and string method required")))
                    await writer.drain()
                    writer.close()
                    return

                if "params" in payload and not isinstance(payload["params"], dict):
                    writer.write(_http_response(400, "Bad Request", _jsonrpc_err(req_id, -32602, "Invalid Params: params must be an object")))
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
                status, reason, resp = await self._handle_tool_call(req_id, params)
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
    parser.add_argument("--sandbox-dir", required=True)
    args = parser.parse_args()

    srv_obj = ToolBoxServer(args.version, args.port, args.sandbox_dir)
    server = await asyncio.start_server(srv_obj.handle_client, "127.0.0.1", args.port)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
