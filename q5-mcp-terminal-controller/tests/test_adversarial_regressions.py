"""Permanent adversarial regression tests closing all P0/P1 findings from Gate 3 audit."""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client

from mcp_terminal.manager import SessionManager
from mcp_terminal.security import SecurityConfig, SecurityPolicy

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


def _proc_state(pid: int) -> str | None:
    try:
        content = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="ignore")
        rparen = content.rfind(")")
        return content[rparen + 2 :].split()[0] if rparen != -1 else None
    except OSError:
        return None


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.mark.asyncio
async def test_p0_1_invalid_run_command_params_produce_zero_side_effects(tmp_path: Path) -> None:
    params = StdioServerParameters(
        command=PYTHON_BIN,
        args=["-m", "mcp_terminal.cli", "--transport", "stdio", "--workspace-root", str(tmp_path)],
    )
    async with stdio_client(params) as (rs, ws):
        async with ClientSession(rs, ws) as client:
            await client.initialize()
            s = _parse_tool_result(await client.call_tool("terminal_create_session", {}))
            sid = s["session_id"]

            for bad_args, marker_name in [
                ({"wait_ms": -1}, "side_effect_wait.txt"),
                ({"settle_ms": -1}, "side_effect_settle.txt"),
                ({"max_bytes": 1}, "side_effect_maxbytes.txt"),
                ({"wait_ms": 999999}, "side_effect_bigwait.txt"),
            ]:
                marker = tmp_path / marker_name
                res = _parse_tool_result(
                    await client.call_tool(
                        "terminal_run_command",
                        {
                            "session_id": sid,
                            "command": f"echo EXECUTED > {marker}",
                            **bad_args,
                        },
                    )
                )
                assert res["ok"] is False
                assert res["error_code"] == "INVALID_ARGUMENT"
                await asyncio.sleep(0.15)
                assert not marker.exists(), f"Command executed despite INVALID_ARGUMENT for {bad_args}"

            await client.call_tool("terminal_terminate_session", {"session_id": sid, "remove": True})


@pytest.mark.asyncio
@pytest.mark.parametrize("force", [True, False])
async def test_p0_2_interactive_shell_foreground_and_background_jobs_ignoring_sighup_cleaned(
    tmp_path: Path, force: bool
) -> None:
    """Interactive bash puts foreground jobs in a distinct PGID; ignoring SIGHUP must not survive terminate."""
    params = StdioServerParameters(
        command=PYTHON_BIN,
        args=["-m", "mcp_terminal.cli", "--transport", "stdio", "--workspace-root", str(tmp_path)],
    )
    async with stdio_client(params) as (rs, ws):
        async with ClientSession(rs, ws) as client:
            await client.initialize()
            s = _parse_tool_result(await client.call_tool("terminal_create_session", {}))
            sid = s["session_id"]
            shell_pid = s["pid"]

            # Launch a background job first
            bg = _parse_tool_result(
                await client.call_tool(
                    "terminal_run_command",
                    {"session_id": sid, "command": "sleep 60 & echo BG_PID=$!"},
                )
            )
            m_bg = re.search(r"BG_PID=(\d+)", bg["output"])
            assert m_bg is not None, f"Missing BG_PID in {bg['output']!r}"
            bg_pid = int(m_bg.group(1))

            # Launch a foreground interactive job that explicitly ignores SIGHUP (distinct PGID in same SID)
            fg = _parse_tool_result(
                await client.call_tool(
                    "terminal_run_command",
                    {
                        "session_id": sid,
                        "command": (
                            'python3 -c "import os,signal,time;'
                            "signal.signal(signal.SIGHUP,signal.SIG_IGN);"
                            "print('FG_PID='+str(os.getpid()),flush=True);time.sleep(60)\""
                        ),
                        "wait_ms": 1000,
                        "settle_ms": 150,
                    },
                )
            )
            m_fg = re.search(r"\nFG_PID=(\d+)", fg["output"]) or re.search(r"FG_PID=(\d+)", fg["output"])
            assert m_fg is not None, f"Missing FG_PID in {fg['output']!r}"
            fg_pid = int(m_fg.group(1))

            assert _proc_state(fg_pid) is not None
            assert _proc_state(bg_pid) is not None

            term = _parse_tool_result(
                await client.call_tool("terminal_terminate_session", {"session_id": sid, "force": force})
            )
            assert term["ok"] is True
            assert term["status"] == "terminated"

            await asyncio.sleep(0.2)
            assert _proc_state(shell_pid) is None, f"Shell PID {shell_pid} survived (state={_proc_state(shell_pid)})"
            assert _proc_state(fg_pid) is None, f"Foreground job PID {fg_pid} survived (state={_proc_state(fg_pid)})"
            assert _proc_state(bg_pid) is None, f"Background job PID {bg_pid} survived (state={_proc_state(bg_pid)})"


@pytest.mark.asyncio
async def test_p1_1_and_p1_2_strict_origin_and_non_ascii_bearer_auth(tmp_path: Path) -> None:
    port = _find_free_port()
    token = "adversarial_http_token_987654"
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
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    url = f"http://127.0.0.1:{port}"
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "adversarial", "version": "1"},
        },
    }
    base_headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json, text/event-stream",
    }
    try:
        async with httpx.AsyncClient() as hc:
            for _ in range(40):
                try:
                    if (await hc.get(f"{url}/health")).status_code == 200:
                        break
                except Exception:
                    await asyncio.sleep(0.1)

            # P1-1: Every malformed / spoofed Origin MUST be rejected with 403
            for bad_origin in [
                "http://localhost:80.evil.example",
                "http://127.0.0.1:123@evil.example",
                "http://localhost:bogus",
                "http://localhost:80/extra-path",
                "http://localhost:99999",
                "https://evil.example",
                "javascript://localhost",
                "http://[localhost",
                "http://[not-ip]",
                "http://localhost:",
                "http://localhost#",
                "http://localhost?",
            ]:
                r = await hc.post(f"{url}/mcp", headers={**base_headers, "Origin": bad_origin}, json=payload)
                assert r.status_code == 403, f"Origin {bad_origin!r} unexpectedly got {r.status_code}"
                assert r.json()["error_code"] == "ORIGIN_FORBIDDEN"

            # Valid canonical loopback Origin MUST succeed (200)
            r_ok = await hc.post(f"{url}/mcp", headers={**base_headers, "Origin": "http://localhost:80"}, json=payload)
            assert r_ok.status_code == 200

            # P1-2: Non-ASCII Bearer token MUST return clean 401 (never 500) and server stays healthy
            raw_headers = {k.encode("ascii"): v.encode("ascii") for k, v in base_headers.items()}
            raw_headers[b"Authorization"] = "Bearer \xe9".encode("latin-1")
            r_non_ascii = await hc.post(f"{url}/mcp", headers=raw_headers, json=payload)
            assert r_non_ascii.status_code == 401
            assert r_non_ascii.json()["error_code"] == "UNAUTHORIZED"

            # Server remains healthy after non-ASCII auth attempt
            r_health = await hc.get(f"{url}/health")
            assert r_health.status_code == 200
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)


@pytest.mark.asyncio
async def test_p1_3_p1_4_p2_4_cursor_isolation_small_utf8_and_empty_command(tmp_path: Path) -> None:
    params = StdioServerParameters(
        command=PYTHON_BIN,
        args=["-m", "mcp_terminal.cli", "--transport", "stdio", "--workspace-root", str(tmp_path)],
    )
    async with stdio_client(params) as (rs, ws):
        async with ClientSession(rs, ws) as client:
            await client.initialize()

            # P2-4: Empty and NUL command rejected cleanly with INVALID_ARGUMENT
            for bad_cmd in ["", "   ", "echo\x00x"]:
                r_cmd = _parse_tool_result(
                    await client.call_tool("terminal_create_session", {"command": bad_cmd})
                )
                assert r_cmd["ok"] is False
                assert r_cmd["error_code"] == "INVALID_ARGUMENT"

            # P1-3: Future cursor rejected AND explicit cursor reads do not poison default cursor
            s = _parse_tool_result(await client.call_tool("terminal_create_session", {}))
            sid = s["session_id"]
            fut = _parse_tool_result(
                await client.call_tool("terminal_read", {"session_id": sid, "cursor": 10**12})
            )
            assert fut["ok"] is False
            assert fut["error_code"] == "INVALID_ARGUMENT"
            assert "total_bytes" in fut.get("details", {})

            await client.call_tool(
                "terminal_write",
                {"session_id": sid, "data": "echo AFTER_FUTURE_OK", "append_newline": True},
            )
            await asyncio.sleep(0.2)
            # Explicit read from 0 should NOT poison implicit default cursor
            _ = _parse_tool_result(
                await client.call_tool("terminal_read", {"session_id": sid, "cursor": 0, "max_bytes": 16})
            )
            implicit = _parse_tool_result(
                await client.call_tool("terminal_read", {"session_id": sid, "wait_ms": 500})
            )
            assert "AFTER_FUTURE_OK" in implicit["output"]
            await client.call_tool("terminal_terminate_session", {"session_id": sid, "remove": True})

            # P1-4: max_bytes < 4 rejected cleanly; max_bytes=4 reads complete multibyte UTF-8 without stall
            uni = _parse_tool_result(
                await client.call_tool("terminal_create_session", {"command": "printf '你好'; sleep 2"})
            )
            usid = uni["session_id"]
            await asyncio.sleep(0.2)
            r_small = _parse_tool_result(
                await client.call_tool("terminal_read", {"session_id": usid, "cursor": 0, "max_bytes": 1})
            )
            assert r_small["ok"] is False
            assert r_small["error_code"] == "INVALID_ARGUMENT"

            u1 = _parse_tool_result(
                await client.call_tool("terminal_read", {"session_id": usid, "cursor": 0, "max_bytes": 4})
            )
            assert u1["ok"] is True
            assert u1["output"] == "你"
            assert u1["next_cursor"] == 3
            assert u1["has_more"] is True

            u2 = _parse_tool_result(
                await client.call_tool("terminal_read", {"session_id": usid, "cursor": u1["next_cursor"], "max_bytes": 4})
            )
            assert u2["output"] == "好"
            assert u2["next_cursor"] == 6
            await client.call_tool("terminal_terminate_session", {"session_id": usid, "force": True, "remove": True})


@pytest.mark.asyncio
async def test_echo_off_password_and_30_cycle_zero_fd_leak(tmp_path: Path) -> None:
    policy = SecurityPolicy(SecurityConfig(workspace_root=tmp_path))
    manager = SessionManager(policy)
    try:
        # Password ECHO-off PTY verification
        pw = await manager.create_session(
            command="python3 -c \"import getpass; p=getpass.getpass('PW:'); print('LEN='+str(len(p)))\""
        )
        sid = pw["session_id"]
        await manager.read(sid, cursor=0, wait_ms=500)
        await manager.write(sid, data="never-echo-secret-99", append_newline=True, sensitive=True)
        out = ""
        cur = 0
        for _ in range(10):
            r = await manager.read(sid, cursor=cur, wait_ms=300)
            out += r["output"]
            cur = r["next_cursor"]
            if r["status"] != "running" and r["unread_bytes"] == 0:
                break
        assert "LEN=20" in out
        assert "never-echo-secret-99" not in out
        await manager.terminate_session(sid, remove=True)

        # 30 create/terminate/remove cycles must not leak file descriptors
        fd_before = len(os.listdir("/proc/self/fd"))
        for _ in range(30):
            s = await manager.create_session(command="echo fd_ok; sleep 5")
            await manager.terminate_session(s["session_id"], force=True, remove=True)
        await asyncio.sleep(0.1)
        fd_after = len(os.listdir("/proc/self/fd"))
        assert fd_after <= fd_before + 1, f"FD leak detected: before={fd_before}, after={fd_after}"
    finally:
        await manager.close_all()


@pytest.mark.asyncio
async def test_p0_2_leader_early_exit_cleanup_and_starttime_reuse_guard(tmp_path: Path) -> None:
    """Leader exits immediately while a HUP-ignoring child remains in the same POSIX session (SID).

    1. terminate_session must still discover and clean up the surviving child with cleanup_complete=True.
    2. A second terminate_session call after retirement must be an idempotent no-op.
    3. If a PID's /proc/<pid>/stat starttime does not match leader_starttime, _signal_session_tree
       must NOT send any signal to that recycled PID.
    """
    policy = SecurityPolicy(SecurityConfig(workspace_root=tmp_path))
    manager = SessionManager(policy)
    try:
        sess_info = await manager.create_session(
            command=(
                'trap "" HUP; python3 -c "import time; time.sleep(60)" >/dev/null 2>&1 & '
                'echo ORPHAN_PID=$!; exit 0'
            )
        )
        sid = sess_info["session_id"]
        leader_pid = sess_info["pid"]

        rd = await manager.read(sid, cursor=0, wait_ms=2000)
        m = re.search(r"ORPHAN_PID=(\d+)", rd["output"])
        assert m is not None, f"Missing ORPHAN_PID in {rd['output']!r}"
        orphan_pid = int(m.group(1))

        # Wait for the shell leader to exit early while the HUP-ignoring child stays alive in the same SID.
        for _ in range(20):
            if _proc_state(leader_pid) is None:
                break
            await asyncio.sleep(0.05)
        assert _proc_state(orphan_pid) is not None, "Expected child to still be alive after leader exited"

        term = await manager.terminate_session(sid, force=True)
        assert term["ok"] is True
        assert term["status"] == "terminated"
        assert term["cleanup_complete"] is True

        await asyncio.sleep(0.15)
        assert _proc_state(orphan_pid) is None, f"Surviving child PID {orphan_pid} was not cleaned up"

        # Idempotent second terminate after SID retirement must be a safe no-op
        # After clean termination, the session is archived into read-only RetainedSessionOutput
        # and its SessionProcessTracker is retired & removed from _pending_cleanups.
        assert manager.get_process_tracker(sid) is None
        term2 = await manager.terminate_session(sid, force=True)
        assert term2["ok"] is True
        assert term2["cleanup_complete"] is True

        # Explicit PID-reuse starttime guard check: point a synthetic SessionProcessTracker at an unrelated
        # live process with a mismatched leader_starttime and confirm discover_targets / signal_tree skips it.
        from mcp_terminal.process_tracker import SessionProcessTracker

        decoy = subprocess.Popen([PYTHON_BIN, "-c", "import time; time.sleep(10)"])
        try:
            synthetic_tracker = SessionProcessTracker("term_decoy_guard")
            synthetic_tracker._sid_retired = False
            synthetic_tracker.pid = decoy.pid
            synthetic_tracker.pgid = os.getpgid(decoy.pid)
            synthetic_tracker.sid = 99999999  # non-matching SID
            synthetic_tracker.leader_starttime = 1  # mismatched starttime (simulating recycled PID)
            pgids, pids = synthetic_tracker.discover_targets()
            assert decoy.pid not in pids
            assert decoy.poll() is None
            synthetic_tracker.signal_tree(9)
            await asyncio.sleep(0.05)
            assert decoy.poll() is None, "Recycled PID with mismatched starttime was erroneously killed!"
        finally:
            synthetic_tracker._sid_retired = True
            decoy.terminate()
            decoy.wait(timeout=3)
    finally:
        await manager.close_all()


@pytest.mark.asyncio
async def test_d1_tool_json_schema_bounds_enums_and_unified_error_contract(tmp_path: Path) -> None:
    """Verify all 8 MCP tools expose explicit JSON Schema bounds/enums and ONE unified error contract.

    Both Pydantic schema validation failures (bad types, out-of-range numbers, invalid enums,
    missing required fields) and domain/runtime errors (e.g. SESSION_NOT_FOUND, WORKSPACE_VIOLATION)
    must return the exact same CallToolResult shape:
      - is_error == True
      - structured JSON envelope {ok: False, error_code: ..., message: ..., hint: ...}
        present in both text content and structured_content.
    """
    params = StdioServerParameters(
        command=PYTHON_BIN,
        args=["-m", "mcp_terminal.cli", "--transport", "stdio", "--workspace-root", str(tmp_path)],
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as client:
            await client.initialize()
            tools_resp = await client.list_tools()
            schemas = {
                t.name: (getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {})
                for t in tools_resp.tools
            }

            # 1. Verify numeric bounds & minLength in JSON Schemas
            create_props = schemas["terminal_create_session"]["properties"]
            assert create_props["cols"]["minimum"] == 20 and create_props["cols"]["maximum"] == 300
            assert create_props["rows"]["minimum"] == 5 and create_props["rows"]["maximum"] == 120

            run_props = schemas["terminal_run_command"]["properties"]
            assert run_props["wait_ms"]["minimum"] == 0 and run_props["wait_ms"]["maximum"] == 10000
            assert run_props["settle_ms"]["minimum"] == 0 and run_props["settle_ms"]["maximum"] == 10000
            assert run_props["max_bytes"]["minimum"] == 4 and run_props["max_bytes"]["maximum"] == 65536
            assert run_props["command"]["minLength"] == 1

            read_props = schemas["terminal_read"]["properties"]
            assert read_props["wait_ms"]["minimum"] == 0 and read_props["wait_ms"]["maximum"] == 10000
            assert read_props["max_bytes"]["minimum"] == 4 and read_props["max_bytes"]["maximum"] == 65536

            resize_props = schemas["terminal_resize"]["properties"]
            assert resize_props["cols"]["minimum"] == 20 and resize_props["cols"]["maximum"] == 300
            assert resize_props["rows"]["minimum"] == 5 and resize_props["rows"]["maximum"] == 120

            # 2. Verify special_key enum is exposed directly in terminal_write JSON Schema
            write_special = schemas["terminal_write"]["properties"]["special_key"]
            special_schema_str = json.dumps(write_special)
            assert '"enum"' in special_schema_str
            for expected_key in ("CTRL_C", "CTRL_D", "ENTER", "UP", "DOWN", "ESC"):
                assert expected_key in special_schema_str

            # 3. Verify unified error contract across schema errors (type/range/enum/missing) AND domain errors
            cases: list[tuple[str, dict[str, Any], str]] = [
                # Wrong parameter type (Pydantic ValidationError)
                ("terminal_run_command", {"session_id": "term_x", "command": "echo hi", "wait_ms": "not_an_int"}, "INVALID_ARGUMENT"),
                # Out-of-range schema bound (Pydantic ValidationError)
                ("terminal_resize", {"session_id": "term_x", "cols": 5, "rows": 30}, "INVALID_ARGUMENT"),
                # Invalid enum value (Pydantic ValidationError)
                ("terminal_write", {"session_id": "term_x", "special_key": "NON_EXISTENT_KEY"}, "INVALID_ARGUMENT"),
                # Missing required field (Pydantic ValidationError)
                ("terminal_get_status", {}, "INVALID_ARGUMENT"),
                # Domain runtime error (TerminalError)
                ("terminal_get_status", {"session_id": "term_does_not_exist"}, "SESSION_NOT_FOUND"),
                # Security domain error (WorkspaceViolationError)
                ("terminal_create_session", {"cwd": "/etc"}, "WORKSPACE_VIOLATION"),
                # Domain InvalidArgumentError paths that previously omitted `hint` (R3-1)
                ("terminal_create_session", {"command": "   "}, "INVALID_ARGUMENT"),
                ("terminal_create_session", {"cwd": "\x00"}, "INVALID_ARGUMENT"),
                # Unknown tool name
                ("terminal_nonexistent_tool", {}, "UNKNOWN_TOOL"),
            ]
            for tool_name, args, expected_code in cases:
                res = await client.call_tool(tool_name, args)
                assert res.is_error is True, f"Expected is_error=True for {tool_name}({args}), got {res}"
                payload = _parse_tool_result(res)
                assert payload["ok"] is False, f"Expected ok=False for {tool_name}({args}), got {payload}"
                assert payload["error_code"] == expected_code, f"Expected {expected_code}, got {payload}"
                assert isinstance(payload.get("message"), str) and payload["message"]
                assert isinstance(payload.get("hint"), str) and payload["hint"].strip()
                # Text block must ALSO parse to the exact same JSON envelope
                text_payload = json.loads(res.content[0].text)
                assert text_payload == payload

            # 4. Verify case-insensitive special_key normalization still works seamlessly via BeforeValidator
            created = await client.call_tool("terminal_create_session", {})
            assert created.is_error is False
            sid = _parse_tool_result(created)["session_id"]
            try:
                w_res = await client.call_tool("terminal_write", {"session_id": sid, "special_key": "ctrl-c"})
                assert w_res.is_error is False
                w_payload = _parse_tool_result(w_res)
                assert w_payload["ok"] is True and w_payload["special_key"] == "CTRL_C"
            finally:
                await client.call_tool("terminal_terminate_session", {"session_id": sid, "force": True, "remove": True})


@pytest.mark.asyncio
async def test_r3_2_natural_exit_same_sid_child_cleaned_on_retention_ttl_and_cap_eviction(tmp_path: Path) -> None:
    """Natural leader exit leaving a HUP-ignoring same-SID child must be cleaned before retention eviction (TTL & cap)."""
    # Part 1: TTL retention eviction cleans surviving same-SID child before popping session
    policy_ttl = SecurityPolicy(
        SecurityConfig(workspace_root=tmp_path, closed_retention_sec=0.1, max_closed_sessions=10)
    )
    mgr_ttl = SessionManager(policy_ttl, watchdog_interval_sec=10.0)
    try:
        s1 = await mgr_ttl.create_session(
            command='trap "" HUP; python3 -c "import time; time.sleep(20)" >/dev/null 2>&1 & echo CHILD=$!; exit 0'
        )
        sid1 = s1["session_id"]
        rd1 = await mgr_ttl.read(sid1, cursor=0, wait_ms=2000)
        m1 = re.search(r"CHILD=(\d+)", rd1["output"])
        assert m1 is not None, f"Missing CHILD PID in {rd1['output']!r}"
        child_pid_1 = int(m1.group(1))

        for _ in range(30):
            if mgr_ttl.get_status(sid1)["status"] == "exited":
                break
            await asyncio.sleep(0.05)
        assert mgr_ttl.get_status(sid1)["status"] == "exited"
        assert _proc_state(child_pid_1) is not None, "Expected same-SID child alive after leader exit"

        await asyncio.sleep(0.15)
        await mgr_ttl.reap_expired_once()
        assert mgr_ttl.list_sessions(include_closed=True)["sessions"] == []
        await asyncio.sleep(0.1)
        assert _proc_state(child_pid_1) is None, f"TTL eviction leaked same-SID child PID {child_pid_1}"
    finally:
        await mgr_ttl.close_all()

    # Part 2: max_closed_sessions cap eviction also cleans surviving same-SID child before popping
    policy_cap = SecurityPolicy(
        SecurityConfig(workspace_root=tmp_path, closed_retention_sec=300.0, max_closed_sessions=1)
    )
    mgr_cap = SessionManager(policy_cap, watchdog_interval_sec=10.0)
    try:
        s2 = await mgr_cap.create_session(
            command='trap "" HUP; python3 -c "import time; time.sleep(20)" >/dev/null 2>&1 & echo CHILD2=$!; exit 0'
        )
        sid2 = s2["session_id"]
        rd2 = await mgr_cap.read(sid2, cursor=0, wait_ms=2000)
        m2 = re.search(r"CHILD2=(\d+)", rd2["output"])
        assert m2 is not None, f"Missing CHILD2 PID in {rd2['output']!r}"
        child_pid_2 = int(m2.group(1))
        for _ in range(30):
            if mgr_cap.get_status(sid2)["status"] == "exited":
                break
            await asyncio.sleep(0.05)
        assert _proc_state(child_pid_2) is not None

        # Create a second short-lived session so s2 is evicted by max_closed_sessions=1
        s3 = await mgr_cap.create_session(command="echo SECOND_DONE; exit 0")
        sid3 = s3["session_id"]
        for _ in range(30):
            if mgr_cap.get_status(sid3)["status"] == "exited":
                break
            await asyncio.sleep(0.05)

        await mgr_cap.reap_expired_once()
        remaining_ids = [item["session_id"] for item in mgr_cap.list_sessions(include_closed=True)["sessions"]]
        assert sid2 not in remaining_ids
        await asyncio.sleep(0.1)
        assert _proc_state(child_pid_2) is None, f"Cap eviction leaked same-SID child PID {child_pid_2}"
    finally:
        await mgr_cap.close_all()


@pytest.mark.asyncio
async def test_r5_d1_strict_dynamic_schema_and_custom_config_http_wire(tmp_path: Path) -> None:
    """Verify dynamic SecurityConfig JSON Schema bounds, strict typing, extra='forbid', and write anyOf over live Streamable HTTP."""
    import uvicorn
    import httpx2
    from mcp.client.streamable_http import streamable_http_client
    from mcp_terminal.server import build_http_asgi_app, create_mcp_server

    port = _find_free_port()
    token = "r5_custom_http_token_abc123"
    custom_cfg = SecurityConfig(
        workspace_root=tmp_path,
        max_wait_ms=50,
        max_read_bytes=128,
        max_write_bytes=256,
        max_idle_timeout_sec=120.0,
        max_lifetime_sec_cap=600.0,
    )
    manager = SessionManager(SecurityPolicy(custom_cfg))
    mcp = create_mcp_server(manager)
    asgi_app = build_http_asgi_app(mcp, manager, auth_token=token, host="127.0.0.1")

    uv_config = uvicorn.Config(asgi_app, host="127.0.0.1", port=port, log_level="warning")
    uv_server = uvicorn.Server(uv_config)
    serve_task = asyncio.create_task(uv_server.serve())
    url = f"http://127.0.0.1:{port}"

    try:
        async with httpx.AsyncClient() as hc:
            ready = False
            for _ in range(40):
                try:
                    if (await hc.get(f"{url}/health")).status_code == 200:
                        ready = True
                        break
                except Exception:
                    await asyncio.sleep(0.05)
            assert ready, "Custom-config Streamable HTTP server did not become ready"

        async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as auth_client:
            async with streamable_http_client(f"{url}/mcp", http_client=auth_client) as (r_stream, w_stream):
                async with ClientSession(r_stream, w_stream) as client:
                    await client.initialize()
                    tools_resp = await client.list_tools()
                    schemas = {
                        t.name: (getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {})
                        for t in tools_resp.tools
                    }

                    # 1. All 8 tools must advertise additionalProperties=False
                    for tname, sch in schemas.items():
                        assert sch.get("additionalProperties") is False, f"{tname} missing additionalProperties=False"

                    # 2. Custom config limits must propagate directly into JSON Schema
                    assert schemas["terminal_read"]["properties"]["wait_ms"]["maximum"] == 50
                    assert schemas["terminal_read"]["properties"]["max_bytes"]["maximum"] == 128
                    assert schemas["terminal_run_command"]["properties"]["wait_ms"]["maximum"] == 50
                    assert schemas["terminal_run_command"]["properties"]["wait_ms"]["default"] == 50
                    assert schemas["terminal_run_command"]["properties"]["max_bytes"]["maximum"] == 128
                    assert schemas["terminal_run_command"]["properties"]["command"]["maxLength"] == 256
                    assert schemas["terminal_create_session"]["properties"]["idle_timeout_sec"]["anyOf"][0]["maximum"] == 120.0

                    # 3. terminal_write must declare anyOf requiring non-null string data or special_key
                    assert schemas["terminal_write"].get("anyOf") == [
                        {"required": ["data"], "properties": {"data": {"type": "string"}}},
                        {"required": ["special_key"], "properties": {"special_key": {"type": "string"}}},
                    ]

                    # 4. Live Streamable HTTP wire checks: custom bound, strict types, extra='forbid', write anyOf
                    strict_cases: list[tuple[str, dict[str, Any]]] = [
                        ("terminal_read", {"session_id": "term_x", "wait_ms": 100}),
                        ("terminal_read", {"session_id": "term_x", "max_bytes": 256}),
                        ("terminal_read", {"session_id": "term_x", "wait_ms": "10"}),
                        ("terminal_terminate_session", {"session_id": "term_x", "force": "true"}),
                        ("terminal_resize", {"session_id": "term_x", "cols": True, "rows": 24}),
                        ("terminal_create_session", {"idle_timeout_sec": "30"}),
                        ("terminal_create_session", {"unknown_extra_field": 123}),
                        ("terminal_write", {"session_id": "term_x"}),
                        ("terminal_write", {"session_id": "term_x", "data": None}),
                    ]
                    for tool_name, bad_args in strict_cases:
                        res = await client.call_tool(tool_name, bad_args)
                        assert res.is_error is True, f"Expected is_error=True for {tool_name}({bad_args})"
                        payload = _parse_tool_result(res)
                        assert payload["ok"] is False
                        assert payload["error_code"] == "INVALID_ARGUMENT"
                        assert isinstance(payload.get("hint"), str) and payload["hint"].strip()
                        assert json.loads(res.content[0].text) == payload

                    # 5. Valid JSON int for float timeout field (idle_timeout_sec=30) must succeed cleanly
                    ok_res = await client.call_tool("terminal_create_session", {"idle_timeout_sec": 30})
                    assert ok_res.is_error is False
                    sid = _parse_tool_result(ok_res)["session_id"]
                    await client.call_tool("terminal_terminate_session", {"session_id": sid, "force": True, "remove": True})
    finally:
        uv_server.should_exit = True
        try:
            await asyncio.wait_for(serve_task, timeout=5.0)
        except asyncio.TimeoutError:
            serve_task.cancel()
        await manager.close_all()


@pytest.mark.asyncio
async def test_r5_d3_pidfd_atomic_signaling_and_decoupled_lifecycle(tmp_path: Path) -> None:
    """Verify Linux pidfd atomic signaling, zero pidfd FD leak, and decoupled active/retained/pending containers."""
    from mcp_terminal.process_tracker import HAS_PIDFD
    from mcp_terminal.retained_output import RetainedSessionOutput

    policy = SecurityPolicy(
        SecurityConfig(workspace_root=tmp_path, closed_retention_sec=0.1, max_closed_sessions=5)
    )
    manager = SessionManager(policy, watchdog_interval_sec=10.0)
    fd_before = len(os.listdir("/proc/self/fd"))
    try:
        s = await manager.create_session(
            command='trap "" HUP; python3 -c "import time; time.sleep(20)" >/dev/null 2>&1 & echo PIDFD_CHILD=$!; exit 0'
        )
        sid = s["session_id"]
        saved_tracker = manager.get_process_tracker(sid)
        assert saved_tracker is not None
        if HAS_PIDFD:
            assert s["signal_method"] == "pidfd"

        rd = await manager.read(sid, cursor=0, wait_ms=2000)
        m = re.search(r"PIDFD_CHILD=(\d+)", rd["output"])
        assert m is not None
        child_pid = int(m.group(1))

        # Wait for natural exit: session moves out of _active_sessions into pure read-only _retained_outputs,
        # while surviving same-SID child keeps its SessionProcessTracker in _pending_cleanups independently.
        for _ in range(30):
            if manager.get_status(sid)["status"] == "exited":
                break
            await asyncio.sleep(0.05)

        assert sid not in manager._active_sessions
        assert isinstance(manager._retained_outputs.get(sid), RetainedSessionOutput)
        assert sid in manager._pending_cleanups
        assert manager.list_sessions()["pending_cleanups"] == 1
        assert _proc_state(child_pid) is not None

        # Read-only post-exit replay still works via RetainedSessionOutput
        replay = await manager.read(sid, cursor=0)
        assert replay["ok"] is True
        assert "PIDFD_CHILD=" in replay["output"]

        # TTL eviction cleans _pending_cleanups via pidfd/SID tracker and closes leader pidfd cleanly
        await asyncio.sleep(0.15)
        await manager.reap_expired_once()
        assert sid not in manager._retained_outputs
        assert sid not in manager._pending_cleanups
        assert manager.list_sessions()["pending_cleanups"] == 0
        assert saved_tracker._leader_pidfd is None
        await asyncio.sleep(0.1)
        assert _proc_state(child_pid) is None
        fd_after = len(os.listdir("/proc/self/fd"))
        assert fd_after <= fd_before + 2, f"FD leak detected: before={fd_before}, after={fd_after}"
    finally:
        await manager.close_all()


@pytest.mark.asyncio
async def test_r5_1_active_to_retained_cursor_handoff_and_pidfd_enosys_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify zero cursor replay across active->retained exit handoff (R5-1) and pidfd ENOSYS fallback (R5-2)."""
    import errno
    import signal
    import subprocess
    from mcp_terminal.process_tracker import SessionProcessTracker, read_proc_stat

    # Part 1: 5 consecutive manager-level shell-exit runs must have 0/5 duplicate implicit reads
    policy = SecurityPolicy(SecurityConfig(workspace_root=tmp_path))
    mgr = SessionManager(policy, watchdog_interval_sec=10.0)
    try:
        for run_idx in range(5):
            created = await mgr.create_session()
            sid = created["session_id"]
            await mgr.read(sid, wait_ms=200)
            rc = await mgr.run_command(sid, "printf END; exit", wait_ms=1500, settle_ms=300)
            assert "END" in rc["output"], f"run {run_idx}: missing END in {rc}"
            for _ in range(30):
                if mgr.get_status(sid)["status"] == "exited":
                    break
                await asyncio.sleep(0.05)
            follow = await mgr.read(sid)
            assert follow["output"] == "", f"run {run_idx}: replayed already-consumed output: {follow}"
            assert follow["start_cursor"] == rc["next_cursor"]
            assert follow["next_cursor"] == follow["total_bytes"]
            assert mgr.get_status(sid)["unread_bytes"] == 0
            await mgr.terminate_session(sid, force=True, remove=True)
    finally:
        await mgr.close_all()

    # Part 2: Real official stdio MCP Client run_command("printf END; exit") -> implicit terminal_read
    params = StdioServerParameters(
        command=PYTHON_BIN,
        args=["-m", "mcp_terminal.cli", "--transport", "stdio", "--workspace-root", str(tmp_path)],
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as client:
            await client.initialize()
            c_res = await client.call_tool("terminal_create_session", {})
            sid = _parse_tool_result(c_res)["session_id"]
            await client.call_tool("terminal_read", {"session_id": sid, "wait_ms": 200})
            run_res = await client.call_tool(
                "terminal_run_command",
                {"session_id": sid, "command": "printf END; exit", "wait_ms": 1500, "settle_ms": 300},
            )
            run_payload = _parse_tool_result(run_res)
            assert "END" in run_payload["output"]
            next_res = await client.call_tool("terminal_read", {"session_id": sid})
            next_payload = _parse_tool_result(next_res)
            assert next_payload["output"] == "", f"stdio implicit read replayed output: {next_payload}"
            assert next_payload["start_cursor"] == run_payload["next_cursor"]
            await client.call_tool("terminal_terminate_session", {"session_id": sid, "force": True, "remove": True})

    # Part 3: R5-2 runtime ENOSYS fallback on os.pidfd_open must still signal via verified starttime + os.kill
    proc = subprocess.Popen([PYTHON_BIN, "-c", "import time; time.sleep(20)"], start_new_session=True)
    try:
        st = read_proc_stat(proc.pid)
        assert st is not None
        tracker = SessionProcessTracker("term_enosys_test")
        tracker.sid = os.getsid(proc.pid)
        tracker.leader_starttime = st[4]

        def _fake_pidfd_enosys(_pid: int, _flags: int = 0) -> int:
            raise OSError(errno.ENOSYS, "Function not implemented")

        monkeypatch.setattr(os, "pidfd_open", _fake_pidfd_enosys)
        tracker._signal_pid_atomic(proc.pid, st[4], int(signal.SIGTERM))
        rc = proc.wait(timeout=3.0)
        assert rc == -signal.SIGTERM
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2.0)
