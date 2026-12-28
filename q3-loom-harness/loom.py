#!/usr/bin/env python3
"""LoomHarness CLI — shares the exact same core runtime as the Local Web Console."""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from pathlib import Path

import uvicorn

from backend.config import DEFAULT_LIVE_MODEL, PROJECT_ROOT
from backend.server import HarnessRuntime, create_app


async def _cmd_plugins(args: argparse.Namespace) -> int:
    rt = HarnessRuntime()
    await rt.startup()
    try:
        action = args.plugin_action
        if action == "list":
            print(json.dumps({"installed": rt.plugins.list_installed(), "catalog": rt.plugins.list_catalog()}, indent=2, ensure_ascii=False))
        elif action == "install":
            res = await rt.plugins.install_plugin(args.source, enabled=not args.disabled)
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif action == "toggle":
            res = await rt.plugins.toggle_plugin(args.plugin_id, args.state == "on")
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif action == "config":
            cfg = json.loads(args.json_config)
            res = await rt.plugins.update_config(args.plugin_id, cfg)
            print(json.dumps(res, indent=2, ensure_ascii=False))
        elif action == "uninstall":
            ok = await rt.plugins.uninstall_plugin(args.plugin_id)
            print(json.dumps({"uninstalled": ok, "plugin_id": args.plugin_id}, indent=2))
        return 0
    finally:
        await rt.shutdown()


async def _cmd_run(args: argparse.Namespace) -> int:
    rt = HarnessRuntime()
    await rt.startup()
    try:
        sess = rt.db.create_session(
            title=args.title,
            planner_mode=args.mode,
            model_id=args.model,
            initial_prompt=args.prompt,
            plugin_revision=rt.plugins.get_global_revision(),
        )
        updated = await rt.loop.run_session(sess["id"], single_step=args.single_step)
        if args.auto_approve and updated["status"] == "AWAITING_APPROVAL":
            approvals = rt.db.list_approvals(sess["id"])
            for ap in approvals:
                if ap["decision"] == "PENDING":
                    updated = await rt.loop.resolve_approval(
                        sess["id"], ap["id"], approve=True, note="Auto-approved via CLI flag"
                    )
        print(
            json.dumps(
                {
                    "session_id": updated["id"],
                    "status": updated["status"],
                    "current_step": updated["current_step"],
                    "tool_calls_used": updated["tool_calls_used"],
                    "last_message": updated["messages"][-1] if updated["messages"] else None,
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        return 0
    finally:
        await rt.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(prog="loom", description="LoomHarness Local AI Agent Harness CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_serve = sub.add_parser("serve", help="Start the local Web Console & API server")
    p_serve.add_argument("--host", default="0.0.0.0")
    p_serve.add_argument("--port", type=int, default=8787)

    p_plug = sub.add_parser("plugins", help="Manage local Harness plugins")
    psub = p_plug.add_subparsers(dest="plugin_action", required=True)
    psub.add_parser("list", help="List installed and catalog plugins")
    pi = psub.add_parser("install", help="Install a plugin by catalog ID or local directory path")
    pi.add_argument("source")
    pi.add_argument("--disabled", action="store_true")
    pt = psub.add_parser("toggle", help="Enable or disable an installed plugin")
    pt.add_argument("plugin_id")
    pt.add_argument("state", choices=["on", "off"])
    pc = psub.add_parser("config", help="Hot-update a plugin's JSON config")
    pc.add_argument("plugin_id")
    pc.add_argument("json_config")
    pu = psub.add_parser("uninstall", help="Uninstall an installed plugin")
    pu.add_argument("plugin_id")

    p_run = sub.add_parser("run", help="Run a multi-step agent task from CLI")
    p_run.add_argument("prompt")
    p_run.add_argument("--title", default="CLI Task")
    p_run.add_argument("--mode", choices=["scripted", "live"], default="scripted")
    p_run.add_argument("--model", default=DEFAULT_LIVE_MODEL)
    p_run.add_argument("--single-step", action="store_true")
    p_run.add_argument("--auto-approve", action="store_true")

    sub.add_parser("verify", help="Run reproducible end-to-end verification suite (verify.sh)")

    args = parser.parse_args()
    if args.command == "serve":
        uvicorn.run(create_app(), host=args.host, port=args.port, log_level="info")
        return 0
    if args.command == "plugins":
        return asyncio.run(_cmd_plugins(args))
    if args.command == "run":
        return asyncio.run(_cmd_run(args))
    if args.command == "verify":
        verify_sh = PROJECT_ROOT / "verify.sh"
        return subprocess.call(["bash", str(verify_sh)])
    return 1


if __name__ == "__main__":
    sys.exit(main())
