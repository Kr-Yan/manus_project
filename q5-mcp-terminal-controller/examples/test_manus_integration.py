"""End-to-end integration test simulating a Manus Custom MCP Client over Streamable HTTP.

Usage:
  # Local loopback test (default):
  .venv/bin/python examples/test_manus_integration.py

  # Public HTTPS forwarding test (exact Manus Cloud Custom MCP path):
  .venv/bin/python examples/test_manus_integration.py --public-host 8765-<sandbox>.us5.manus.computer
"""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import httpx
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

REPO_ROOT = Path(__file__).resolve().parent.parent
PYTHON_BIN = str(REPO_ROOT / ".venv" / "bin" / "python")


def _parse(res: Any) -> dict[str, Any]:
    sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if isinstance(sc, dict):
        return sc
    for block in res.content:
        text = getattr(block, "text", None)
        if text:
            return json.loads(text)
    raise AssertionError(f"Unexpected MCP tool response: {res}")


async def run_manus_integration_suite(port: int, public_host: str | None) -> None:
    token = secrets.token_urlsafe(24)
    bind_host = "0.0.0.0" if public_host else "127.0.0.1"
    allowed_hosts = f"127.0.0.1:*,localhost:*,{public_host}" if public_host else "127.0.0.1:*,localhost:*"
    base_url = f"https://{public_host}" if public_host else f"http://127.0.0.1:{port}"
    mcp_url = f"{base_url}/mcp"

    with tempfile.TemporaryDirectory(prefix="manus_mcp_e2e_") as tmp:
        ws = Path(tmp)
        (ws / "app").mkdir()
        (ws / "confirm.py").write_text(
            "ans = input('Release v1.0? [yes/no]: ')\nprint('RELEASE_DECISION=' + ans.strip())\n",
            encoding="utf-8",
        )

        proc = subprocess.Popen(
            [
                PYTHON_BIN,
                "-m",
                "mcp_terminal.cli",
                "--transport",
                "streamable-http",
                "--host",
                bind_host,
                "--port",
                str(port),
                "--auth-token",
                token,
                "--allowed-hosts",
                allowed_hosts,
                "--workspace-root",
                str(ws),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )

        try:
            # Wait for local readiness first
            async with httpx.AsyncClient(timeout=5.0) as hc:
                for _ in range(40):
                    try:
                        if (await hc.get(f"http://127.0.0.1:{port}/health")).status_code == 200:
                            break
                    except Exception:
                        await asyncio.sleep(0.1)

                # Case 1: Security perimeter (/health, 401 unauth, 401 bad token, 403 bad Origin)
                r_health = await hc.get(f"{base_url}/health")
                assert r_health.status_code == 200 and r_health.json()["status"] == "ok"

                r_no_auth = await hc.post(mcp_url, json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
                assert r_no_auth.status_code == 401

                r_bad_auth = await hc.post(
                    mcp_url,
                    headers={"Authorization": "Bearer invalid-token"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                )
                assert r_bad_auth.status_code == 401

                r_bad_origin = await hc.post(
                    mcp_url,
                    headers={"Authorization": f"Bearer {token}", "Origin": "https://evil.example"},
                    json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
                )
                assert r_bad_origin.status_code == 403
                print(f"[PASS] Case 1: Perimeter checks on {base_url} (health=200, unauth=401, bad_origin=403)")

            # Case 2-5: Authenticated official MCP Client (identical protocol to Manus Custom MCP)
            async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=15.0) as hc2:
                async with streamable_http_client(mcp_url, http_client=hc2) as (rs, ws_stream):
                    async with ClientSession(rs, ws_stream) as client:
                        init = await client.initialize()
                        tools = await client.list_tools()
                        resources = await client.list_resources()
                        assert init.server_info.name == "mcp-terminal-controller"
                        assert len(tools.tools) == 8
                        assert any(str(r.uri) == "terminal://sessions" for r in resources.resources)
                        print(f"[PASS] Case 2: MCP handshake & discovery ({len(tools.tools)} tools, 1 resource)")

                        # Case 3: Persistent shell + interactive y/n prompt
                        s = _parse(await client.call_tool("terminal_create_session", {"label": "manus-agent-shell"}))
                        sid = s["session_id"]
                        await client.call_tool(
                            "terminal_run_command",
                            {"session_id": sid, "command": "cd app && export MANUS_SESSION=live"},
                        )
                        check = _parse(
                            await client.call_tool(
                                "terminal_run_command",
                                {"session_id": sid, "command": "pwd && echo $MANUS_SESSION"},
                            )
                        )
                        assert str((ws / "app").resolve()) in check["output"] and "live" in check["output"]

                        prompt = _parse(
                            await client.call_tool(
                                "terminal_run_command",
                                {"session_id": sid, "command": f"python3 {ws / 'confirm.py'}"},
                            )
                        )
                        assert "Release v1.0?" in prompt["output"]
                        await client.call_tool(
                            "terminal_write",
                            {"session_id": sid, "data": "yes", "append_newline": True},
                        )
                        reply = _parse(await client.call_tool("terminal_read", {"session_id": sid, "wait_ms": 1500}))
                        assert "RELEASE_DECISION=yes" in reply["output"]
                        print("[PASS] Case 3: Persistent shell state & interactive prompt write/read")

                        # Case 4: Streaming direct command + CTRL_C recovery
                        stream_s = _parse(
                            await client.call_tool(
                                "terminal_create_session",
                                {"command": "for i in 1 2 3; do echo STEP_$i; sleep 0.15; done"},
                            )
                        )
                        cur = 0
                        collected = ""
                        for _ in range(10):
                            rd = _parse(
                                await client.call_tool(
                                    "terminal_read",
                                    {"session_id": stream_s["session_id"], "cursor": cur, "wait_ms": 800},
                                )
                            )
                            collected += rd["output"]
                            cur = rd["next_cursor"]
                            if rd["status"] != "running" and rd["unread_bytes"] == 0:
                                assert rd["exit_code"] == 0
                                break
                        assert all(f"STEP_{i}" in collected for i in (1, 2, 3))

                        await client.call_tool(
                            "terminal_run_command",
                            {"session_id": sid, "command": "sleep 60", "wait_ms": 250, "settle_ms": 100},
                        )
                        await client.call_tool("terminal_write", {"session_id": sid, "special_key": "CTRL_C"})
                        await asyncio.sleep(0.15)
                        alive = _parse(
                            await client.call_tool(
                                "terminal_run_command", {"session_id": sid, "command": "echo SHELL_RECOVERED"}
                            )
                        )
                        assert "SHELL_RECOVERED" in alive["output"]
                        print("[PASS] Case 4: Incremental cursor streaming & CTRL_C interrupt recovery")

                        # Case 5: Workspace violation guard + clean teardown
                        denied = _parse(await client.call_tool("terminal_create_session", {"cwd": "/etc"}))
                        assert denied["ok"] is False and denied["error_code"] == "WORKSPACE_VIOLATION"

                        term = _parse(
                            await client.call_tool(
                                "terminal_terminate_session", {"session_id": sid, "remove": True}
                            )
                        )
                        assert term["status"] == "terminated" and term["removed"] is True

            async with httpx.AsyncClient(timeout=5.0) as hc:
                final_health = (await hc.get(f"{base_url}/health")).json()
                assert final_health["active_sessions"] == 0
                print(f"[PASS] Case 5: Workspace guard & clean teardown (active_sessions={final_health['active_sessions']})")
                print("\n=== ALL MANUS INTEGRATION TEST CASES PASSED ===")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--public-host", default=None, help="Public HTTPS forwarded host without scheme.")
    args = parser.parse_args()
    asyncio.run(run_manus_integration_suite(args.port, args.public_host))


if __name__ == "__main__":
    main()
