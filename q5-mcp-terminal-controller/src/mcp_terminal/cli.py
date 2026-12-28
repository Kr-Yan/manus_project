"""CLI entrypoint for MCP Terminal Controller (stdio and Streamable HTTP)."""

from __future__ import annotations

import argparse
import os
import secrets
import sys
from pathlib import Path

import uvicorn

from .manager import SessionManager
from .security import AuditLogger, SecurityConfig, SecurityPolicy
from .server import build_http_asgi_app, create_mcp_server


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="mcp-terminal-server",
        description="MCP Server for persistent POSIX PTY terminal sessions (stdio & Streamable HTTP).",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "streamable-http"),
        default=os.environ.get("MCP_TERMINAL_TRANSPORT", "stdio"),
        help="MCP transport protocol (default: stdio).",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("MCP_TERMINAL_HOST", "127.0.0.1"),
        help="Bind host for streamable-http transport (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("MCP_TERMINAL_PORT", "8765")),
        help="Bind port for streamable-http transport (default: 8765).",
    )
    parser.add_argument(
        "--path",
        default=os.environ.get("MCP_TERMINAL_HTTP_PATH", "/mcp"),
        help="Streamable HTTP endpoint path (default: /mcp).",
    )
    parser.add_argument(
        "--workspace-root",
        default=os.environ.get("MCP_TERMINAL_WORKSPACE", os.getcwd()),
        help="Allowed workspace root directory for session cwd confinement (default: cwd).",
    )
    parser.add_argument(
        "--default-shell",
        default=os.environ.get("MCP_TERMINAL_SHELL", "/bin/bash"),
        help="Default POSIX shell executable (default: /bin/bash).",
    )
    parser.add_argument(
        "--max-sessions",
        type=int,
        default=int(os.environ.get("MCP_TERMINAL_MAX_SESSIONS", "8")),
        help="Maximum concurrent active PTY sessions (default: 8).",
    )
    parser.add_argument(
        "--buffer-bytes",
        type=int,
        default=int(os.environ.get("MCP_TERMINAL_BUFFER_BYTES", str(1024 * 1024))),
        help="Per-session bounded ring buffer size in bytes (default: 1048576 / 1 MiB).",
    )
    parser.add_argument(
        "--auth-token",
        default=os.environ.get("MCP_TERMINAL_AUTH_TOKEN"),
        help="Bearer token for streamable-http (auto-generates a random high-entropy token if omitted).",
    )
    parser.add_argument(
        "--allowed-hosts",
        default=os.environ.get("MCP_TERMINAL_ALLOWED_HOSTS", ""),
        help="Comma-separated allowed Host headers (exact host or 'host:*' port wildcard, e.g. '127.0.0.1:*,example.com').",
    )
    parser.add_argument(
        "--allowed-origins",
        default=os.environ.get("MCP_TERMINAL_ALLOWED_ORIGINS", ""),
        help="Comma-separated allowed Origin headers for browser requests.",
    )
    parser.add_argument(
        "--audit-log",
        default=os.environ.get("MCP_TERMINAL_AUDIT_LOG"),
        help="Optional path to append structured JSONL audit logs.",
    )
    parser.add_argument(
        "--audit-stderr",
        action="store_true",
        help="Emit structured audit events to stderr.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    workspace = Path(args.workspace_root)
    config = SecurityConfig(
        workspace_root=workspace,
        default_shell=args.default_shell,
        max_active_sessions=args.max_sessions,
        ring_buffer_bytes=args.buffer_bytes,
    )
    policy = SecurityPolicy(config)
    audit = AuditLogger(log_path=args.audit_log, emit_stderr=args.audit_stderr)
    manager = SessionManager(policy, audit)
    mcp = create_mcp_server(manager)

    if args.transport == "stdio":
        # stdio transport MUST keep stdout clean for JSON-RPC frames; log diagnostics only to stderr.
        mcp.run(transport="stdio")
        return

    token = args.auth_token or secrets.token_urlsafe(32)
    allowed_hosts = [h.strip() for h in args.allowed_hosts.split(",") if h.strip()] or None
    allowed_origins = [o.strip() for o in args.allowed_origins.split(",") if o.strip()] or None

    app = build_http_asgi_app(
        mcp,
        manager,
        auth_token=token,
        host=args.host,
        streamable_http_path=args.path,
        allowed_hosts=allowed_hosts,
        allowed_origins=allowed_origins,
    )

    if not args.auth_token:
        sys.stderr.write(
            f"[mcp-terminal-controller] Generated ephemeral Bearer token (set --auth-token or "
            f"MCP_TERMINAL_AUTH_TOKEN to pin): {token}\n"
        )
    sys.stderr.write(
        f"[mcp-terminal-controller] Streamable HTTP listening on http://{args.host}:{args.port}{args.path} "
        f"(workspace_root={policy.workspace_root})\n"
    )
    sys.stderr.flush()

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
