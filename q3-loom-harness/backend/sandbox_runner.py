"""Isolated subprocess worker for LoomHarness plugins.

Defense-in-depth layers active inside this subprocess:
1. Clean environment (spawned by host with strictly whitelisted ENV; zero host secrets).
2. POSIX resource limits (rlimit CPU, file descriptors, address space).
3. Dedicated RPC file descriptor; sys.stdout redirected to sys.stderr so stray print()
   never corrupts NDJSON JSON-RPC 2.0 framing.
4. PEP 578 sys.addaudithook installed BEFORE executing plugin code:
   - Allows read-only access ONLY to Python stdlib/site-packages, plugin_dir, and
     manifest-declared fs_read paths.
   - Allows writes ONLY inside manifest-declared fs_write paths.
   - Explicitly denies host source directory, host data/loom.db, .env, .secrets,
     /etc/passwd, /etc/shadow, and ~/.ssh even if nested or accessed via traversal.
   - Blocks subprocess spawning, network sockets, and ctypes unless declared.
"""

from __future__ import annotations

import importlib.util
import json
import os
import platform
import re
import resource
import site
import sys
import traceback
from typing import Any

# Pre-import stdlib modules before activating kernel isolation and audit hook to prevent self-lock.
import collections
import datetime
import fnmatch
import hashlib
import pathlib
import time
import urllib.parse

_PRELOADED = (
    re, json, os, sys, site, traceback, platform,
    collections, datetime, fnmatch, hashlib, pathlib, time, urllib.parse,
)


def _apply_rlimits() -> None:
    try:
        # 15s soft / 20s hard CPU cap per subprocess lifetime
        resource.setrlimit(resource.RLIMIT_CPU, (15, 20))
    except (ValueError, OSError):
        pass
    try:
        # Max 128 open file descriptors
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        limit = min(128, hard) if hard != resource.RLIM_INFINITY else 128
        resource.setrlimit(resource.RLIMIT_NOFILE, (limit, hard))
    except (ValueError, OSError):
        pass
    try:
        # 1 GiB virtual memory ceiling (generous enough for Python 3.12 runtime, blocks memory bombs)
        mem_cap = 1024 * 1024 * 1024
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        if hard == resource.RLIM_INFINITY or mem_cap < hard:
            resource.setrlimit(resource.RLIMIT_AS, (mem_cap, hard))
    except (ValueError, OSError):
        pass


def _is_under(path: str, roots: list[str]) -> bool:
    for root in roots:
        if not root:
            continue
        try:
            if os.path.commonpath([path, root]) == root:
                return True
        except ValueError:
            continue
    return False


def _resolve_declared_paths(raw_list: list[str], workspace_root: str) -> list[str]:
    resolved: list[str] = []
    for item in raw_list or []:
        expanded = str(item).replace("$WORKSPACE", workspace_root)
        if expanded:
            resolved.append(os.path.realpath(expanded))
    return resolved


def _compute_stdlib_roots(plugin_dir: str) -> list[str]:
    """Read-only runtime roots strictly for Python interpreter / stdlib / this plugin."""
    stdlib_roots: list[str] = []
    candidates: set[str] = {
        os.path.dirname(os.__file__),
        plugin_dir,
    }
    try:
        for sp in site.getsitepackages():
            if sp:
                candidates.add(sp)
    except Exception:
        pass
    for p in sys.path:
        if p and ("python3" in p or "site-packages" in p or "dist-packages" in p):
            candidates.add(p)
    for candidate in sorted(candidates):
        if candidate:
            real_c = os.path.realpath(candidate)
            if real_c not in ("/", "/usr", "/usr/local", "/etc", "/home"):
                stdlib_roots.append(real_c)
    return stdlib_roots


def _apply_kernel_isolation(
    *,
    plugin_dir: str,
    stdlib_roots: list[str],
    allowed_read: list[str],
    allowed_write: list[str],
    allow_network: bool,
) -> dict[str, Any]:
    """Apply real unprivileged Linux kernel isolation BEFORE loading plugin code.

    Layers attempted (all unprivileged, zero root/Docker required):
    1. unshare(CLONE_NEWUSER | CLONE_NEWNET) when allow_network=False (blocks raw TCP/UDP in kernel).
    2. prctl(PR_SET_NO_NEW_PRIVS, 1) (prevents privilege escalation; prerequisite for Landlock).
    3. Linux Landlock LSM (ABI v1..v7, clamped to host kernel ABI) enforcing read/write filesystem
       subtrees and TCP bind/connect denial (ABI >= 4) directly inside the Linux kernel.

    Gracefully degrades on non-Linux or older kernels and reports exact active primitives honestly.
    """
    status: dict[str, Any] = {
        "platform": platform.system().lower(),
        "netns": False,
        "no_new_privs": False,
        "landlock": False,
        "landlock_abi": 0,
        "landlock_net": False,
        "landlock_scope_signal": False,
        "landlock_scope_abstract_unix": False,
        "audit_hook": False,
        "rlimit": False,
        "mode": "app_layer_guard",
    }
    if platform.system() != "Linux":
        return status

    import ctypes

    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)

        # 1. Unprivileged User + Network Namespace isolation when network is forbidden
        if not allow_network:
            uid = os.getuid()
            gid = os.getgid()
            CLONE_NEWUSER = 0x10000000
            CLONE_NEWNET = 0x40000000
            if libc.unshare(CLONE_NEWUSER | CLONE_NEWNET) == 0:
                # Preserve 1:1 UID/GID mapping inside userns so workspace writes keep owner semantics
                try:
                    with open("/proc/self/setgroups", "w", encoding="utf-8") as fh:
                        fh.write("deny\n")
                    with open("/proc/self/uid_map", "w", encoding="utf-8") as fh:
                        fh.write(f"{uid} {uid} 1\n")
                    with open("/proc/self/gid_map", "w", encoding="utf-8") as fh:
                        fh.write(f"{gid} {gid} 1\n")
                except OSError:
                    pass
                status["netns"] = True

        # 2. PR_SET_NO_NEW_PRIVS (38) — irrevocable
        PR_SET_NO_NEW_PRIVS = 38
        if libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) == 0:
            status["no_new_privs"] = True

        # 3. Linux Landlock LSM (syscalls 444/445/446 on both x86_64 and aarch64)
        SYS_landlock_create_ruleset = 444
        SYS_landlock_add_rule = 445
        SYS_landlock_restrict_self = 446
        LANDLOCK_CREATE_RULESET_VERSION = 1 << 0
        LANDLOCK_RULE_PATH_BENEATH = 1

        abi = int(libc.syscall(SYS_landlock_create_ruleset, None, 0, LANDLOCK_CREATE_RULESET_VERSION))
        if abi >= 1 and status["no_new_privs"]:
            status["landlock_abi"] = abi
            # ABI v1 FS flags (bits 0..12)
            fs_exec = 1 << 0
            fs_read = (1 << 2) | (1 << 3)  # READ_FILE | READ_DIR
            fs_write = (
                (1 << 1)   # WRITE_FILE
                | (1 << 4) # REMOVE_DIR
                | (1 << 5) # REMOVE_FILE
                | (1 << 6) # MAKE_CHAR
                | (1 << 7) # MAKE_DIR
                | (1 << 8) # MAKE_REG
                | (1 << 9) # MAKE_SOCK
                | (1 << 10) # MAKE_FIFO
                | (1 << 11) # MAKE_BLOCK
                | (1 << 12) # MAKE_SYM
            )
            if abi >= 2:
                fs_write |= 1 << 13  # LANDLOCK_ACCESS_FS_REFER
            if abi >= 3:
                fs_write |= 1 << 14  # LANDLOCK_ACCESS_FS_TRUNCATE

            handled_fs = fs_exec | fs_read | fs_write
            handled_net = ((1 << 0) | (1 << 1)) if (abi >= 4 and not allow_network) else 0
            # ABI v6+: LANDLOCK_SCOPE_ABSTRACT_UNIX_SOCKET (1<<0) | LANDLOCK_SCOPE_SIGNAL (1<<1)
            scoped_flags = ((1 << 0) | (1 << 1)) if abi >= 6 else 0

            if abi >= 6:
                class _RulesetAttrV6(ctypes.Structure):
                    _fields_ = [
                        ("handled_access_fs", ctypes.c_uint64),
                        ("handled_access_net", ctypes.c_uint64),
                        ("scoped", ctypes.c_uint64),
                    ]
                attr = _RulesetAttrV6(handled_fs, handled_net, scoped_flags)
            elif abi >= 4:
                class _RulesetAttr(ctypes.Structure):
                    _fields_ = [
                        ("handled_access_fs", ctypes.c_uint64),
                        ("handled_access_net", ctypes.c_uint64),
                    ]
                attr = _RulesetAttr(handled_fs, handled_net)
            else:
                class _RulesetAttrV1(ctypes.Structure):
                    _fields_ = [("handled_access_fs", ctypes.c_uint64)]
                attr = _RulesetAttrV1(handled_fs)

            class _PathBeneathAttr(ctypes.Structure):
                _pack_ = 1
                _fields_ = [
                    ("allowed_access", ctypes.c_uint64),
                    ("parent_fd", ctypes.c_int32),
                ]

            ruleset_fd = int(
                libc.syscall(
                    SYS_landlock_create_ruleset,
                    ctypes.byref(attr),
                    ctypes.sizeof(attr),
                    0,
                )
            )
            if ruleset_fd >= 0:
                try:
                    def _allow_tree(path: str, access: int) -> None:
                        if not path or not os.path.exists(path):
                            return
                        fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
                        try:
                            pb = _PathBeneathAttr(access, fd)
                            libc.syscall(
                                SYS_landlock_add_rule,
                                ruleset_fd,
                                LANDLOCK_RULE_PATH_BENEATH,
                                ctypes.byref(pb),
                                0,
                            )
                        finally:
                            os.close(fd)

                    _allow_tree(plugin_dir, fs_read)
                    for r in stdlib_roots:
                        _allow_tree(r, fs_read | fs_exec)
                    for r in allowed_read:
                        _allow_tree(r, fs_read)
                    for w in allowed_write:
                        _allow_tree(w, fs_read | fs_write)

                    rc = int(libc.syscall(SYS_landlock_restrict_self, ruleset_fd, 0))
                    if rc == 0:
                        status["landlock"] = True
                        status["landlock_net"] = bool(handled_net)
                        status["landlock_scope_abstract_unix"] = bool(scoped_flags & (1 << 0))
                        status["landlock_scope_signal"] = bool(scoped_flags & (1 << 1))
                finally:
                    os.close(ruleset_fd)

        if status["landlock"] and status["netns"]:
            status["mode"] = f"kernel_landlock_v{status['landlock_abi']}_netns"
        elif status["landlock"]:
            status["mode"] = f"kernel_landlock_v{status['landlock_abi']}"
        elif status["netns"]:
            status["mode"] = "kernel_netns_app_guard"
    except Exception:
        pass
    finally:
        # Purge ctypes from sys.modules BEFORE plugin code runs so `import ctypes`
        # inside plugins ALWAYS triggers PEP 578 import audit denial.
        for mod_key in list(sys.modules.keys()):
            if mod_key == "ctypes" or mod_key.startswith("ctypes.") or mod_key == "_ctypes":
                sys.modules.pop(mod_key, None)

    return status


def _build_audit_hook(
    *,
    plugin_dir: str,
    workspace_root: str,
    host_root: str,
    data_dir: str,
    manifest: dict[str, Any],
) -> Any:
    perms = manifest.get("permissions") or {}
    allow_network = bool(perms.get("allow_network", False))
    allow_subprocess = bool(perms.get("allow_subprocess", False))

    allowed_read = _resolve_declared_paths(perms.get("fs_read") or [], workspace_root)
    allowed_write = _resolve_declared_paths(perms.get("fs_write") or [], workspace_root)
    stdlib_roots = _compute_stdlib_roots(plugin_dir)

    explicit_deny_roots: list[str] = []
    for sensitive in (
        host_root,
        os.path.join(data_dir, "loom.db") if data_dir else "",
        "/etc/passwd",
        "/etc/shadow",
        "/etc/hosts",
        "/proc/self/environ",
        os.path.expanduser("~/.ssh"),
    ):
        if sensitive:
            explicit_deny_roots.append(os.path.realpath(sensitive))

    sensitive_basenames = {".env", ".user_env", "loom.db", "loom.db-wal", "loom.db-shm"}
    sensitive_segments = {".secrets", ".ssh", ".aws", ".gnupg"}
    _guard_depth = [0]

    def _is_explicitly_denied(real_path: str) -> bool:
        if _is_under(real_path, explicit_deny_roots):
            return True
        # Block accessing any other plugin or data file inside data_dir outside own plugin_dir
        if data_dir and _is_under(real_path, [data_dir]) and not _is_under(real_path, [plugin_dir]):
            return True
        base = os.path.basename(real_path)
        if base in sensitive_basenames or base.startswith(".env."):
            return True
        parts = set(real_path.split(os.sep))
        if parts & sensitive_segments:
            return True
        return False

    def _check_path(raw_path: Any, is_write: bool, op_name: str) -> None:
        if _guard_depth[0] > 0:
            return
        if isinstance(raw_path, int):
            return  # Already-opened FD (e.g., RPC pipe)
        try:
            path_str = os.fspath(raw_path)
        except TypeError:
            return
        if isinstance(path_str, bytes):
            path_str = path_str.decode("utf-8", errors="replace")
        if not path_str:
            return

        _guard_depth[0] += 1
        try:
            real_path = os.path.realpath(os.path.abspath(path_str))
        finally:
            _guard_depth[0] -= 1

        if _is_explicitly_denied(real_path):
            raise PermissionError(
                f"SANDBOX_VIOLATION: {op_name} denied for protected sensitive path '{path_str}'"
            )

        if is_write:
            if not _is_under(real_path, allowed_write):
                raise PermissionError(
                    f"SANDBOX_VIOLATION: write '{op_name}' outside manifest fs_write boundary ('{path_str}')"
                )
        else:
            if not (_is_under(real_path, allowed_read) or _is_under(real_path, stdlib_roots)):
                raise PermissionError(
                    f"SANDBOX_VIOLATION: read '{op_name}' outside manifest fs_read boundary ('{path_str}')"
                )

    def _audit_hook(event: str, args: tuple[Any, ...]) -> None:
        # Block native FFI escape hatches inside sandboxed Python plugins
        if event == "import":
            mod_name = str(args[0]) if args else ""
            if mod_name in ("ctypes", "_ctypes", "cffi"):
                raise PermissionError(
                    f"SANDBOX_VIOLATION: importing native FFI module '{mod_name}' is forbidden"
                )
            return

        if event == "open":
            path = args[0] if len(args) > 0 else None
            mode = str(args[1]) if len(args) > 1 and args[1] is not None else "r"
            flags = int(args[2]) if len(args) > 2 and isinstance(args[2], int) else 0
            write_flags = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
            is_write = any(ch in mode for ch in ("w", "a", "x", "+")) or bool(flags & write_flags)
            _check_path(path, is_write=is_write, op_name="open")
            return

        if event in ("os.listdir", "os.scandir"):
            if args:
                _check_path(args[0], is_write=False, op_name=event)
            return

        if event in ("os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.chown", "os.truncate"):
            if args:
                _check_path(args[0], is_write=True, op_name=event)
            return

        if event in ("os.rename", "os.replace"):
            for p in args[:2]:
                _check_path(p, is_write=True, op_name=event)
            return

        if event in ("os.link", "os.symlink"):
            # Block both creating unauthorized links and hardlinking/symlinking external files
            if len(args) >= 1:
                _check_path(args[0], is_write=False, op_name=event)
            if len(args) >= 2:
                _check_path(args[1], is_write=True, op_name=event)
            return

        if event in ("os.kill", "os.killpg", "signal.pthread_kill", "signal.siginterrupt"):
            raise PermissionError(
                f"SANDBOX_VIOLATION: process signal operation '{event}' is forbidden inside plugin sandbox"
            )

        if not allow_subprocess and event in (
            "subprocess.Popen",
            "os.system",
            "os.posix_spawn",
            "os.fork",
            "os.exec",
        ):
            raise PermissionError(
                f"SANDBOX_VIOLATION: subprocess execution '{event}' not permitted by manifest"
            )

        if not allow_network and (
            event.startswith("socket.") or event in ("urllib.Request", "http.client.connect")
        ):
            raise PermissionError(
                f"SANDBOX_VIOLATION: network operation '{event}' not permitted by manifest"
            )

    return _audit_hook, _check_path


def main() -> None:
    if len(sys.argv) < 2:
        sys.stderr.write("Usage: sandbox_runner.py <plugin_dir>\n")
        sys.exit(2)

    plugin_dir = os.path.realpath(sys.argv[1])
    workspace_root = os.path.realpath(os.environ.get("LOOM_WORKSPACE_ROOT", ""))
    host_root = os.path.realpath(os.environ.get("LOOM_HOST_ROOT", ""))
    data_dir = os.path.realpath(os.environ.get("LOOM_DATA_DIR", ""))

    # Separate RPC output pipe from sys.stdout so stray plugin print() cannot corrupt framing
    rpc_fd = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    os.environ["LOOM_RPC_FD"] = str(rpc_fd)
    rpc_out = os.fdopen(rpc_fd, "w", encoding="utf-8", buffering=1)

    manifest_path = os.path.join(plugin_dir, "manifest.json")
    with open(manifest_path, "r", encoding="utf-8") as fh:
        manifest = json.load(fh)

    entrypoint = os.path.join(plugin_dir, manifest.get("entrypoint", "plugin.py"))

    _apply_rlimits()

    perms = manifest.get("permissions") or {}
    isolation_status = _apply_kernel_isolation(
        plugin_dir=plugin_dir,
        stdlib_roots=_compute_stdlib_roots(plugin_dir),
        allowed_read=_resolve_declared_paths(perms.get("fs_read") or [], workspace_root),
        allowed_write=_resolve_declared_paths(perms.get("fs_write") or [], workspace_root),
        allow_network=bool(perms.get("allow_network", False)),
    )
    isolation_status["rlimit"] = True

    # Install non-removable PEP 578 audit hook BEFORE loading plugin code
    hook, check_path = _build_audit_hook(
        plugin_dir=plugin_dir,
        workspace_root=workspace_root,
        host_root=host_root,
        data_dir=data_dir,
        manifest=manifest,
    )
    # Guard os.readlink (CPython 3.12 emits no PEP 578 audit event for os.readlink)
    _orig_readlink = os.readlink

    def _guarded_readlink(path: Any, *a: Any, **kw: Any) -> Any:
        check_path(path, is_write=False, op_name="os.readlink")
        return _orig_readlink(path, *a, **kw)

    os.readlink = _guarded_readlink  # type: ignore[assignment]
    sys.addaudithook(hook)
    isolation_status["audit_hook"] = True

    spec = importlib.util.spec_from_file_location("loom_plugin_mod", entrypoint)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Failed to load plugin entrypoint: {entrypoint}")
    plugin_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(plugin_mod)

    def _send(obj: dict[str, Any]) -> None:
        rpc_out.write(json.dumps(obj, ensure_ascii=False) + "\n")
        rpc_out.flush()

    # Signal ready to host
    _send(
        {
            "jsonrpc": "2.0",
            "method": "ready",
            "params": {
                "plugin_id": manifest["id"],
                "pid": os.getpid(),
                "isolation": isolation_status,
            },
        }
    )

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        req_id = None
        try:
            try:
                req = json.loads(line)
            except json.JSONDecodeError as exc:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {
                            "code": -32700,
                            "message": f"Parse error: {exc}",
                            "data": {"app_code": "INVALID_REQUEST"},
                        },
                    }
                )
                continue

            if not isinstance(req, dict) or req.get("jsonrpc") != "2.0":
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {
                            "code": -32600,
                            "message": "Invalid Request: expected JSON-RPC 2.0 object",
                            "data": {"app_code": "INVALID_REQUEST"},
                        },
                    }
                )
                continue

            raw_id = req.get("id")
            if (
                "id" not in req
                or isinstance(raw_id, bool)
                or not isinstance(raw_id, (int, str))
            ):
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {
                            "code": -32600,
                            "message": "Invalid Request: 'id' must be a non-boolean integer or string",
                            "data": {"app_code": "INVALID_REQUEST"},
                        },
                    }
                )
                continue

            req_id = raw_id
            method = req.get("method")
            if not isinstance(method, str) or not method.strip():
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {
                            "code": -32600,
                            "message": "Invalid Request: 'method' must be a non-empty string",
                            "data": {"app_code": "INVALID_REQUEST"},
                        },
                    }
                )
                continue

            raw_params = req.get("params")
            if "params" not in req:
                params: dict[str, Any] = {}
            elif isinstance(raw_params, dict):
                params = raw_params
            else:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {
                            "code": -32602,
                            "message": "Invalid params: 'params' must be a JSON object (null is not permitted)",
                            "data": {"app_code": "INVALID_PARAMS"},
                        },
                    }
                )
                continue

            if method == "ping":
                _send({"jsonrpc": "2.0", "id": req_id, "result": {"ok": True, "pid": os.getpid()}})
            elif method == "shutdown":
                _send({"jsonrpc": "2.0", "id": req_id, "result": {"ok": True}})
                break
            elif method == "execute_tool":
                fn = getattr(plugin_mod, "execute_tool", None)
                if not callable(fn):
                    raise RuntimeError("Plugin does not implement execute_tool")
                res = fn(params.get("tool_name"), params.get("args") or {}, params.get("config") or {})
                _send({"jsonrpc": "2.0", "id": req_id, "result": res})
            elif method == "before_tool_call":
                fn = getattr(plugin_mod, "before_tool_call", None)
                if not callable(fn):
                    _send({"jsonrpc": "2.0", "id": req_id, "result": {"action": "allow"}})
                else:
                    res = fn(params.get("payload") or {}, params.get("config") or {})
                    _send({"jsonrpc": "2.0", "id": req_id, "result": res})
            elif method == "after_tool_result":
                fn = getattr(plugin_mod, "after_tool_result", None)
                if not callable(fn):
                    _send(
                        {
                            "jsonrpc": "2.0",
                            "id": req_id,
                            "result": {"content": (params.get("payload") or {}).get("content", ""), "redactions": []},
                        }
                    )
                else:
                    res = fn(params.get("payload") or {}, params.get("config") or {})
                    _send({"jsonrpc": "2.0", "id": req_id, "result": res})
            else:
                _send(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {
                            "code": -32601,
                            "message": f"Unknown RPC method: {method}",
                            "data": {"app_code": "UNKNOWN_METHOD"},
                        },
                    }
                )
        except PermissionError as exc:
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32001,
                        "message": str(exc),
                        "data": {"app_code": "PERMISSION_DENIED"},
                    },
                }
            )
        except Exception as exc:
            _send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32000,
                        "message": str(exc),
                        "data": {
                            "app_code": "PLUGIN_RUNTIME_ERROR",
                            "detail": traceback.format_exc(limit=4),
                        },
                    },
                }
            )


if __name__ == "__main__":
    main()
