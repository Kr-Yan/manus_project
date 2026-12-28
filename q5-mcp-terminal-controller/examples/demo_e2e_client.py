"""Real official MCP Client E2E walkthrough demonstrating persistent PTY control."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters, stdio_client


def _parse_tool_result(result: Any) -> dict[str, Any]:
    sc = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    if sc:
        if isinstance(sc, dict):
            return sc
    for block in result.content:
        text = getattr(block, "text", None)
        if text:
            return json.loads(text)
    raise RuntimeError(f"Unparseable MCP tool result: {result}")


async def run_demo() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    python_bin = str(repo_root / ".venv" / "bin" / "python")

    with tempfile.TemporaryDirectory(prefix="mcp_term_demo_") as workspace:
        ws = Path(workspace)
        (ws / "subdir").mkdir()
        prompt_script = ws / "ask_confirm.py"
        prompt_script.write_text(
            "import sys\n"
            "ans = input('Deploy to staging? [y/n]: ')\n"
            "print(f'ANSWER_RECEIVED={ans.strip().upper()}')\n",
            encoding="utf-8",
        )

        params = StdioServerParameters(
            command=python_bin,
            args=["-m", "mcp_terminal.cli", "--transport", "stdio", "--workspace-root", str(ws)],
        )

        async with stdio_client(params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as client:
                init = await client.initialize()
                print(f"=== Connected MCP Server: {init.server_info.name} v{init.server_info.version} ===")

                tools = await client.list_tools()
                print("Tools exposed:", [t.name for t in tools.tools])

                resources = await client.list_resources()
                print("Resources exposed:", [str(r.uri) for r in resources.resources])

                # 1. Persistent shell session: cd + export state continuity
                s1 = _parse_tool_result(
                    await client.call_tool("terminal_create_session", {"label": "interactive-shell"})
                )
                sid = s1["session_id"]
                print(f"\n[1] Created shell session: {sid} (pid={s1['pid']}, cwd={s1['cwd']})")

                r1 = _parse_tool_result(
                    await client.call_tool(
                        "terminal_run_command",
                        {"session_id": sid, "command": "cd subdir && export DEMO_TAG=wave1_mcp && pwd && echo $DEMO_TAG"},
                    )
                )
                print(f"[1] Persistent state output (settled={r1['settled']}, cursor={r1['next_cursor']}):")
                print(r1["output"].strip())

                # 2. Interactive Python REPL
                await client.call_tool(
                    "terminal_run_command",
                    {"session_id": sid, "command": "python3 -q", "wait_ms": 1500, "settle_ms": 200},
                )
                await client.call_tool(
                    "terminal_write",
                    {"session_id": sid, "data": "x = 21 * 2; print('REPL_SUM=', x)", "append_newline": True},
                )
                repl_read = _parse_tool_result(
                    await client.call_tool("terminal_read", {"session_id": sid, "wait_ms": 1500})
                )
                print("\n[2] Interactive Python REPL output:")
                print(repl_read["output"].strip())

                # Exit REPL with CTRL_D
                await client.call_tool("terminal_write", {"session_id": sid, "special_key": "CTRL_D"})
                await client.call_tool("terminal_read", {"session_id": sid, "wait_ms": 800})

                # 3. Interactive y/n confirmation prompt
                ask_res = _parse_tool_result(
                    await client.call_tool(
                        "terminal_run_command",
                        {"session_id": sid, "command": f"python3 {prompt_script}", "wait_ms": 1500, "settle_ms": 200},
                    )
                )
                print("\n[3] Prompt received:", repr(ask_res["output"].strip()))
                await client.call_tool(
                    "terminal_write",
                    {"session_id": sid, "data": "y", "append_newline": True},
                )
                confirm_res = _parse_tool_result(
                    await client.call_tool("terminal_read", {"session_id": sid, "wait_ms": 1500})
                )
                print("[3] Post-answer output:", repr(confirm_res["output"].strip()))

                # 4. Direct command session + incremental cursor streaming
                s2 = _parse_tool_result(
                    await client.call_tool(
                        "terminal_create_session",
                        {
                            "label": "streaming-job",
                            "command": "for i in 1 2 3; do echo STREAM_TICK_$i; sleep 0.35; done; echo STREAM_DONE",
                        },
                    )
                )
                sid2 = s2["session_id"]
                print(f"\n[4] Created direct-command streaming session: {sid2}")
                cursor = 0
                chunks: list[str] = []
                for step in range(1, 8):
                    rd = _parse_tool_result(
                        await client.call_tool(
                            "terminal_read",
                            {"session_id": sid2, "cursor": cursor, "wait_ms": 1000},
                        )
                    )
                    if rd["output"]:
                        print(f"    chunk #{step} (cursor {rd['start_cursor']}->{rd['next_cursor']}, status={rd['status']}): {rd['output'].strip()!r}")
                        chunks.append(rd["output"])
                    cursor = rd["next_cursor"]
                    if rd["status"] != "running" and rd["unread_bytes"] == 0:
                        print(f"    finished with status={rd['status']}, exit_code={rd['exit_code']}")
                        break

                # 5. Long-running child process + CTRL_C + clean terminate
                await client.call_tool(
                    "terminal_run_command",
                    {"session_id": sid, "command": "sleep 60", "wait_ms": 300, "settle_ms": 100},
                )
                await client.call_tool("terminal_write", {"session_id": sid, "special_key": "CTRL_C"})
                ctrl_c_out = _parse_tool_result(
                    await client.call_tool("terminal_read", {"session_id": sid, "wait_ms": 800})
                )
                print("\n[5] After CTRL_C on `sleep 60`:", repr(ctrl_c_out["output"].strip()))

                # Resource snapshot
                res_read = await client.read_resource("terminal://sessions")
                overview = json.loads(res_read.contents[0].text)
                print(
                    f"\n[6] Resource terminal://sessions -> active={overview['active_sessions']}, "
                    f"closed_retained={overview['closed_retained_sessions']}"
                )

                term_res = _parse_tool_result(
                    await client.call_tool("terminal_terminate_session", {"session_id": sid, "remove": False})
                )
                print(
                    f"[7] Terminated {sid}: status={term_res['status']}, "
                    f"total_bytes={term_res['total_bytes']}, retained_readable=True"
                )


if __name__ == "__main__":
    asyncio.run(run_demo())
