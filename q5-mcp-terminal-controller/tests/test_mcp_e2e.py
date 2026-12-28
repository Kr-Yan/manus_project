"""End-to-end protocol tests using the official MCP Client SDK over stdio and Streamable HTTP."""

from __future__ import annotations

import asyncio
import json
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client

PYTHON_BIN = sys.executable


def _parse_tool_result(result: Any) -> dict[str, Any]:
    sc = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    if isinstance(sc, dict):
        return sc
    for block in result.content:
        text = getattr(block, "text", None)
        if text:
            return json.loads(text)
    raise AssertionError(f"Could not parse tool result: {result}")


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.asyncio
async def test_stdio_e2e_full_interactive_and_streaming_lifecycle(tmp_path: Path) -> None:
    sub = tmp_path / "project_a"
    sub.mkdir()
    prompt_script = tmp_path / "confirm.py"
    prompt_script.write_text(
        "ans = input('Proceed? [y/n]: ')\nprint('CONFIRMED_' + ans.strip().upper())\n",
        encoding="utf-8",
    )

    params = StdioServerParameters(
        command=PYTHON_BIN,
        args=["-m", "mcp_terminal.cli", "--transport", "stdio", "--workspace-root", str(tmp_path)],
    )

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as client:
            init = await client.initialize()
            assert init.server_info.name == "mcp-terminal-controller"

            tools = await client.list_tools()
            tool_names = {t.name for t in tools.tools}
            assert {
                "terminal_create_session",
                "terminal_run_command",
                "terminal_write",
                "terminal_read",
                "terminal_get_status",
                "terminal_list_sessions",
                "terminal_terminate_session",
                "terminal_resize",
            }.issubset(tool_names)

            # 1. Persistent shell session: cd + export continuity + clean first command (no double-echo)
            s1 = _parse_tool_result(await client.call_tool("terminal_create_session", {"label": "main-shell"}))
            assert s1["ok"] is True
            sid = s1["session_id"]

            r1 = _parse_tool_result(
                await client.call_tool(
                    "terminal_run_command",
                    {"session_id": sid, "command": "cd project_a && export E2E_VAR=ok_42"},
                )
            )
            assert r1["ok"] is True
            # Verify no double-echo on first command after wait_for_initial_ready
            assert r1["output"].count("export E2E_VAR=ok_42") == 1

            r2 = _parse_tool_result(
                await client.call_tool("terminal_run_command", {"session_id": sid, "command": "pwd && echo $E2E_VAR"})
            )
            assert str(sub.resolve()) in r2["output"]
            assert "ok_42" in r2["output"]

            # 2. Terminal resize verification via stty size
            rz = _parse_tool_result(
                await client.call_tool("terminal_resize", {"session_id": sid, "cols": 96, "rows": 28})
            )
            assert rz["ok"] is True
            stty_out = _parse_tool_result(
                await client.call_tool("terminal_run_command", {"session_id": sid, "command": "stty size"})
            )
            assert "28 96" in stty_out["output"]

            # 3. Interactive Python REPL + CTRL_D exit
            await client.call_tool(
                "terminal_run_command",
                {"session_id": sid, "command": "python3 -q", "wait_ms": 1500, "settle_ms": 200},
            )
            await client.call_tool(
                "terminal_write",
                {"session_id": sid, "data": "print('CALC=', 6 * 7)", "append_newline": True},
            )
            repl_rd = _parse_tool_result(
                await client.call_tool("terminal_read", {"session_id": sid, "wait_ms": 1500})
            )
            assert "CALC= 42" in repl_rd["output"]
            await client.call_tool("terminal_write", {"session_id": sid, "special_key": "CTRL_D"})
            await asyncio.sleep(0.25)
            await client.call_tool("terminal_read", {"session_id": sid, "wait_ms": 500})

            # 4. Interactive y/n prompt
            p_res = _parse_tool_result(
                await client.call_tool(
                    "terminal_run_command",
                    {"session_id": sid, "command": f"python3 {prompt_script}", "wait_ms": 1500, "settle_ms": 200},
                )
            )
            assert "Proceed? [y/n]:" in p_res["output"]
            await client.call_tool(
                "terminal_write",
                {"session_id": sid, "data": "y", "append_newline": True},
            )
            ans_rd = _parse_tool_result(
                await client.call_tool("terminal_read", {"session_id": sid, "wait_ms": 1500})
            )
            assert "CONFIRMED_Y" in ans_rd["output"]

            # 5. Direct-command streaming with monotonic cursor and exact exit_code
            s2 = _parse_tool_result(
                await client.call_tool(
                    "terminal_create_session",
                    {
                        "label": "streamer",
                        "command": "for n in 1 2 3; do echo TICK_$n; sleep 0.15; done; exit 0",
                    },
                )
            )
            sid2 = s2["session_id"]
            cursor = 0
            combined = ""
            for _ in range(12):
                rd = _parse_tool_result(
                    await client.call_tool("terminal_read", {"session_id": sid2, "cursor": cursor, "wait_ms": 800})
                )
                assert rd["next_cursor"] >= cursor
                combined += rd["output"]
                cursor = rd["next_cursor"]
                if rd["status"] != "running" and rd["unread_bytes"] == 0:
                    assert rd["status"] == "exited"
                    assert rd["exit_code"] == 0
                    break
            assert combined.count("TICK_1") == 1
            assert combined.count("TICK_2") == 1
            assert combined.count("TICK_3") == 1

            # 6. CTRL_C interrupts long-running foreground command while keeping shell alive
            await client.call_tool(
                "terminal_run_command",
                {"session_id": sid, "command": "sleep 60", "wait_ms": 250, "settle_ms": 100},
            )
            await client.call_tool("terminal_write", {"session_id": sid, "special_key": "CTRL_C"})
            await asyncio.sleep(0.15)
            after_sigint = _parse_tool_result(
                await client.call_tool(
                    "terminal_run_command",
                    {"session_id": sid, "command": "echo ALIVE_AFTER_CTRL_C"},
                )
            )
            assert "ALIVE_AFTER_CTRL_C" in after_sigint["output"]

            # 7. Resource read + terminate + remove
            res = await client.read_resource("terminal://sessions")
            overview = json.loads(res.contents[0].text)
            assert overview["active_sessions"] == 1

            t_res = _parse_tool_result(
                await client.call_tool("terminal_terminate_session", {"session_id": sid, "remove": True})
            )
            assert t_res["ok"] is True
            assert t_res["status"] == "terminated"
            assert t_res["removed"] is True

            missing = _parse_tool_result(await client.call_tool("terminal_get_status", {"session_id": sid}))
            assert missing["ok"] is False
            assert missing["error_code"] == "SESSION_NOT_FOUND"


@pytest.mark.asyncio
async def test_stdio_e2e_output_flood_and_security_errors(tmp_path: Path) -> None:
    params = StdioServerParameters(
        command=PYTHON_BIN,
        args=[
            "-m",
            "mcp_terminal.cli",
            "--transport",
            "stdio",
            "--workspace-root",
            str(tmp_path),
            "--buffer-bytes",
            "32768",
        ],
    )

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as client:
            await client.initialize()

            # 1. Workspace escape rejected
            esc = _parse_tool_result(
                await client.call_tool("terminal_create_session", {"cwd": "/etc"})
            )
            assert esc["ok"] is False
            assert esc["error_code"] == "WORKSPACE_VIOLATION"

            # 2. Output flood (~400 KiB into 32 KiB ring buffer) -> no OOM, explicit truncation
            flood = _parse_tool_result(
                await client.call_tool(
                    "terminal_create_session",
                    {
                        "command": "python3 -c \"for i in range(4000): print(f'LINE_{i:05d}_' + 'X'*90); print('FLOOD_TAIL_END')\"",
                    },
                )
            )
            sid = flood["session_id"]
            # Wait for process to finish flooding
            for _ in range(20):
                st = _parse_tool_result(await client.call_tool("terminal_get_status", {"session_id": sid}))
                if st["status"] != "running":
                    break
                await asyncio.sleep(0.1)

            st = _parse_tool_result(await client.call_tool("terminal_get_status", {"session_id": sid}))
            assert st["status"] == "exited"
            assert st["buffered_bytes"] <= 32768
            assert st["truncated_ever"] is True

            rd = _parse_tool_result(
                await client.call_tool("terminal_read", {"session_id": sid, "cursor": 0, "max_bytes": 65536})
            )
            assert rd["truncated"] is True
            assert rd["dropped_bytes"] > 0
            assert "FLOOD_TAIL_END" in rd["output"]

            # 3. Writing to exited session returns SESSION_NOT_RUNNING
            bad_write = _parse_tool_result(
                await client.call_tool("terminal_write", {"session_id": sid, "data": "hello"})
            )
            assert bad_write["ok"] is False
            assert bad_write["error_code"] == "SESSION_NOT_RUNNING"

            # 4. Invalid arguments return INVALID_ARGUMENT
            bad_dim = _parse_tool_result(
                await client.call_tool("terminal_create_session", {"cols": 5})
            )
            assert bad_dim["ok"] is False
            assert bad_dim["error_code"] == "INVALID_ARGUMENT"


@pytest.mark.asyncio
async def test_streamable_http_e2e_auth_origin_health_and_session(tmp_path: Path) -> None:
    port = _find_free_port()
    token = "e2e_streamable_http_token_987654321"
    proc = subprocess.Popen(
        [
            PYTHON_BIN,
            "-m",
            "mcp_terminal.cli",
            "--transport",
            "streamable-http",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--auth-token",
            token,
            "--workspace-root",
            str(tmp_path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        # Wait for /health readiness
        ready = False
        for _ in range(40):
            try:
                r = httpx.get(f"{base_url}/health", timeout=0.5)
                if r.status_code == 200:
                    data = r.json()
                    assert data["status"] == "ok"
                    assert data["active_sessions"] == 0
                    ready = True
                    break
            except Exception:
                await asyncio.sleep(0.1)
        assert ready, f"Streamable HTTP server failed to start. stderr={proc.stderr.read() if proc.stderr else ''}"

        # Unauthorized: missing token -> 401
        r_no_auth = httpx.post(f"{base_url}/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}, timeout=2.0)
        assert r_no_auth.status_code == 401
        assert r_no_auth.json()["error_code"] == "UNAUTHORIZED"

        # Unauthorized: wrong token -> 401
        r_bad_auth = httpx.post(
            f"{base_url}/mcp",
            headers={"Authorization": "Bearer wrong_token_value"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            timeout=2.0,
        )
        assert r_bad_auth.status_code == 401

        # Forbidden: disallowed browser Origin -> 403
        r_bad_origin = httpx.post(
            f"{base_url}/mcp",
            headers={"Authorization": f"Bearer {token}", "Origin": "https://attacker.example"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
            timeout=2.0,
        )
        assert r_bad_origin.status_code == 403
        assert r_bad_origin.json()["error_code"] == "ORIGIN_FORBIDDEN"

        # Authorized official MCP Client over Streamable HTTP
        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as hc:
            async with streamable_http_client(f"{base_url}/mcp", http_client=hc) as (rs, ws):
                async with ClientSession(rs, ws) as client:
                    init = await client.initialize()
                    assert init.server_info.name == "mcp-terminal-controller"

                    s = _parse_tool_result(
                        await client.call_tool("terminal_create_session", {"label": "http-session"})
                    )
                    assert s["ok"] is True
                    sid = s["session_id"]

                    cmd = _parse_tool_result(
                        await client.call_tool(
                            "terminal_run_command",
                            {"session_id": sid, "command": "echo STREAMABLE_HTTP_OK"},
                        )
                    )
                    assert "STREAMABLE_HTTP_OK" in cmd["output"]

                    term = _parse_tool_result(
                        await client.call_tool("terminal_terminate_session", {"session_id": sid, "remove": True})
                    )
                    assert term["status"] == "terminated"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
