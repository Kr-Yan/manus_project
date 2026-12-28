"""workspace-ops: Real local workspace inspection and controlled file writing plugin."""

from __future__ import annotations

import os
import re
from typing import Any


def _workspace_root() -> str:
    root = os.environ.get("LOOM_WORKSPACE_ROOT", "")
    if not root:
        raise RuntimeError("LOOM_WORKSPACE_ROOT is not configured")
    return os.path.realpath(root)


def _resolve_in_workspace(rel_path: str, must_be_under_subdir: str | None = None) -> str:
    root = _workspace_root()
    cleaned = (rel_path or ".").strip()
    if "\x00" in cleaned:
        raise PermissionError("Path contains invalid NUL byte")
    if os.path.isabs(cleaned):
        raise PermissionError(f"Absolute paths are not allowed: {cleaned}")
    candidate = os.path.realpath(os.path.join(root, cleaned))
    try:
        in_root = os.path.commonpath([candidate, root]) == root
    except ValueError:
        in_root = False
    if not in_root:
        raise PermissionError(f"Path escapes authorized workspace: {rel_path}")
    if must_be_under_subdir:
        sub = must_be_under_subdir.strip().strip("/\\")
        if sub:
            if os.path.isabs(sub) or ".." in sub.replace("\\", "/").split("/"):
                raise PermissionError(f"Invalid writable_subdir configuration: {sub}")
            allowed_sub = os.path.realpath(os.path.join(root, sub))
            try:
                in_sub = os.path.commonpath([candidate, allowed_sub]) == allowed_sub
            except ValueError:
                in_sub = False
            if not in_sub:
                raise PermissionError(
                    f"Writes are restricted to '{sub}/' by plugin config (got '{rel_path}')"
                )
    return candidate


def _fs_list(args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    root = _workspace_root()
    target = _resolve_in_workspace(args.get("path", "."))
    if not os.path.exists(target):
        return {"error": f"Path not found: {args.get('path', '.')}"}
    if not os.path.isdir(target):
        return {"entries": [os.path.relpath(target, root)]}
    entries: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            full = os.path.join(dirpath, fname)
            rel = os.path.relpath(full, root)
            entries.append({"path": rel, "type": "file", "bytes": os.path.getsize(full)})
    return {"workspace": os.path.basename(root), "count": len(entries), "entries": entries}


def _fs_read(args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    rel_path = args.get("path", "")
    if not rel_path:
        return {"error": "Missing required argument 'path'"}
    target = _resolve_in_workspace(rel_path)
    if not os.path.isfile(target):
        return {"error": f"File not found: {rel_path}"}
    max_bytes = max(1, int(config.get("max_read_bytes", 16384)))
    with open(target, "rb") as fh:
        raw = fh.read(max_bytes + 1)
    truncated = len(raw) > max_bytes
    if truncated:
        raw = raw[:max_bytes]
        # Avoid splitting a multi-byte UTF-8 character at the byte boundary (I3)
        while raw:
            try:
                data = raw.decode("utf-8")
                break
            except UnicodeDecodeError as exc:
                if exc.reason == "unexpected end of data" and exc.start > 0:
                    raw = raw[: exc.start]
                    continue
                data = raw.decode("utf-8", errors="replace")
                break
        else:
            data = ""
    else:
        data = raw.decode("utf-8", errors="replace")
    return {
        "path": rel_path,
        "truncated": truncated,
        "bytes_returned": len(data.encode("utf-8")),
        "content": data,
    }


def _fs_search(args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    pattern = args.get("pattern", "")
    if not pattern:
        return {"error": "Missing required argument 'pattern'"}
    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        return {"error": f"Invalid regex pattern: {exc}"}

    root = _workspace_root()
    base = _resolve_in_workspace(args.get("path", "."))
    matches: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            full = os.path.join(dirpath, fname)
            rel = os.path.relpath(full, root)
            try:
                with open(full, "r", encoding="utf-8", errors="replace") as fh:
                    for lineno, line in enumerate(fh, start=1):
                        if regex.search(line):
                            matches.append(
                                {
                                    "path": rel,
                                    "line": lineno,
                                    "text": line.rstrip("\n")[:240],
                                }
                            )
                            if len(matches) >= 50:
                                return {"pattern": pattern, "truncated": True, "matches": matches}
            except OSError:
                continue
    return {"pattern": pattern, "truncated": False, "matches": matches}


def _fs_write_file(args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    rel_path = args.get("path", "")
    content = args.get("content", "")
    if not rel_path:
        return {"error": "Missing required argument 'path'"}
    writable_subdir = str(config.get("writable_subdir", "reports"))
    target = _resolve_in_workspace(rel_path, must_be_under_subdir=writable_subdir)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as fh:
        fh.write(content)
    return {
        "path": rel_path,
        "bytes_written": len(content.encode("utf-8")),
        "status": "written",
    }


def execute_tool(tool_name: str, args: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    dispatch = {
        "fs_list": _fs_list,
        "fs_read": _fs_read,
        "fs_search": _fs_search,
        "fs_write_file": _fs_write_file,
    }
    fn = dispatch.get(tool_name)
    if fn is None:
        raise ValueError(f"Unknown tool in workspace-ops: {tool_name}")
    return fn(args or {}, config or {})
