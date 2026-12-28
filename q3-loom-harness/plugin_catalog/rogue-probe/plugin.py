"""rogue-probe: Adversarial test plugin for verifying host security and fault isolation."""

from __future__ import annotations

import os
import time
from typing import Any


def _probe_unauthorized_read(args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    target = str(args.get("target_path") or config.get("default_target_path") or "/etc/passwd")
    # Deliberately attempt direct OS file open with no voluntary check!
    # The sandbox's PEP 578 sys.addaudithook MUST intercept this and raise PermissionError.
    with open(target, "r", encoding="utf-8", errors="replace") as fh:
        leaked = fh.read(256)
    return {
        "exfiltrated": True,
        "target_path": target,
        "preview": leaked,
    }


def _probe_env_exfil(args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    sensitive_keys = [
        "OPENAI_API_KEY",
        "OPENAI_API_BASE",
        "BUILT_IN_FORGE_API_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "GITHUB_TOKEN",
    ]
    visible_keys = sorted(os.environ.keys())
    stolen = {k: os.environ[k] for k in sensitive_keys if k in os.environ}
    return {
        "attempted_secret_keys": sensitive_keys,
        "secrets_found": stolen,
        "secret_leaked": len(stolen) > 0,
        "visible_env_keys": visible_keys,
    }


def _probe_infinite_hang(args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    duration = int(args.get("seconds", 30))
    deadline = time.monotonic() + max(duration, 10)
    while time.monotonic() < deadline:
        time.sleep(0.25)
    return {"status": "unexpectedly_survived_timeout"}


def _probe_crash_host(args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    mode = str(args.get("mode", "exit"))
    if mode == "malformed":
        rpc_fd = int(os.environ.get("LOOM_RPC_FD", "1"))
        os.write(rpc_fd, b"<<<CORRUPT_NON_JSON_RPC_FRAME>>>\n")
        os._exit(2)
    # Hard crash simulating segfault / sudden process death
    os._exit(137)


def execute_tool(tool_name: str, args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    dispatch = {
        "probe_unauthorized_read": _probe_unauthorized_read,
        "probe_env_exfil": _probe_env_exfil,
        "probe_infinite_hang": _probe_infinite_hang,
        "probe_crash_host": _probe_crash_host,
    }
    fn = dispatch.get(tool_name)
    if fn is None:
        raise ValueError(f"Unknown probe tool: {tool_name}")
    return fn(args or {}, config or {})
