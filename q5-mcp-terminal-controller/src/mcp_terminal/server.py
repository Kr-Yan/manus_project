"""MCP Server exposing persistent POSIX PTY terminal controller tools and resources."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.server.mcpserver.utilities.func_metadata import ArgModelBase, FuncMetadata, UntitledJsonSchema
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import MCPError
from mcp.types import CallToolRequestParams, CallToolResult, InputRequiredResult, TextContent
from pydantic import (
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    ValidationError,
    create_model,
    model_validator,
)
from starlette.types import ASGIApp

from . import __version__
from .errors import DEFAULT_ERROR_HINT, TerminalError
from .http_auth import StreamableHttpAuthMiddleware
from .manager import SessionManager
from .sanitizer import SPECIAL_KEYS

logger = logging.getLogger(__name__)

# Default dimension bounds (runtime SecurityPolicy enforces identical limits).
SCHEMA_MIN_COLS = 20
SCHEMA_MAX_COLS = 300
SCHEMA_MIN_ROWS = 5
SCHEMA_MAX_ROWS = 120
SCHEMA_MIN_READ_BYTES = 4
SCHEMA_MAX_READ_BYTES = 65536
SCHEMA_MAX_WRITE_BYTES = 65536
SCHEMA_MAX_WAIT_MS = 10000
SCHEMA_MIN_TIMEOUT_SEC = 1.0
SCHEMA_MAX_IDLE_TIMEOUT_SEC = 3600.0
SCHEMA_MAX_LIFETIME_SEC = 14400.0

SpecialKeyName = Literal[
    "BACKSPACE",
    "CTRL_A",
    "CTRL_C",
    "CTRL_D",
    "CTRL_E",
    "CTRL_L",
    "CTRL_U",
    "CTRL_Z",
    "DOWN",
    "END",
    "ENTER",
    "ESC",
    "HOME",
    "LEFT",
    "RIGHT",
    "SPACE",
    "TAB",
    "UP",
]


def _normalize_special_key(value: Any) -> Any:
    """Normalize case/hyphen variants (e.g. 'ctrl-c') before strict Literal enum validation."""
    if isinstance(value, str):
        return value.strip().upper().replace("-", "_")
    return value


def _strict_json_number(value: Any) -> Any:
    """Accept JSON numbers (int or float, excluding bool and str) for float timeout parameters."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Input must be a JSON number (int or float), not a string or boolean")
    return float(value)


SpecialKeyParam = Annotated[
    SpecialKeyName | None,
    BeforeValidator(_normalize_special_key),
    Field(
        default=None,
        description=(
            "Optional control or navigation key to send to the PTY. "
            "Accepts canonical uppercase names (case/hyphen normalized)."
        ),
    ),
]


def _wrap_error(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, TerminalError):
        return exc.to_dict()
    return {
        "ok": False,
        "error_code": "INTERNAL_ERROR",
        "message": f"Unexpected internal error: {type(exc).__name__}",
        "hint": "Inspect server stderr logs for diagnostic details.",
    }


def _make_error_result(payload: dict[str, Any]) -> CallToolResult:
    """Build a single unified error CallToolResult (is_error=True + structured JSON payload)."""
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
        structured_content=payload,
        is_error=True,
    )


def _format_validation_error(tool_name: str, exc: ValidationError) -> dict[str, Any]:
    """Convert Pydantic schema ValidationError into the same {ok, error_code, message, hint} envelope."""
    errors = exc.errors()
    fields = sorted({".".join(str(part) for part in err.get("loc", ())) for err in errors if err.get("loc")})
    parts: list[str] = []
    for err in errors[:3]:
        loc = ".".join(str(part) for part in err.get("loc", ())) or "arguments"
        msg = err.get("msg", "Invalid value")
        parts.append(f"{loc}: {msg}")
    summary = "; ".join(parts) if parts else "Tool arguments failed schema validation."
    payload: dict[str, Any] = {
        "ok": False,
        "error_code": "INVALID_ARGUMENT",
        "message": f"Invalid arguments for {tool_name}: {summary}",
        "hint": "Check the tool JSON Schema for required fields, types, enums, and numeric bounds.",
    }
    if fields:
        payload["fields"] = fields
    return payload


class _StrictFuncMetadata(FuncMetadata):
    """FuncMetadata subclass that skips string-to-primitive JSON pre-parsing coercion."""

    def validate_arguments(self, arguments_to_validate: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(arguments_to_validate, dict):
            raise ValidationError.from_exception_data(
                self.arg_model.__name__,
                [{"type": "dict_type", "loc": ("arguments",), "input": arguments_to_validate}],
            )
        parsed = self.arg_model.model_validate(arguments_to_validate)
        return parsed.model_dump_one_level()


def _harden_tool_contracts(mcp: MCPServer, cfg: Any) -> None:
    """Apply strict typing, unknown-field rejection (extra='forbid'), and write anyOf schema constraints.

    Replaces each tool's generated Pydantic argument model with a strict, extra-forbidding variant
    whose numeric/length limits dynamically track `SecurityConfig`, and bypasses SDK string
    pre-parsing coercion so `"100"` or `"true"` are rejected cleanly rather than silently coerced.
    """
    tools_map = getattr(getattr(mcp, "_tool_manager", None), "_tools", None)
    if not isinstance(tools_map, dict):
        return

    dynamic_specs: dict[tuple[str, str], dict[str, Any]] = {
        ("terminal_create_session", "idle_timeout_sec"): {
            "ge": SCHEMA_MIN_TIMEOUT_SEC,
            "le": cfg.max_idle_timeout_sec,
            "description": f"Session idle timeout in seconds ({int(SCHEMA_MIN_TIMEOUT_SEC)}..{int(cfg.max_idle_timeout_sec)}).",
        },
        ("terminal_create_session", "max_lifetime_sec"): {
            "ge": SCHEMA_MIN_TIMEOUT_SEC,
            "le": cfg.max_lifetime_sec_cap,
            "description": f"Maximum total session lifetime in seconds ({int(SCHEMA_MIN_TIMEOUT_SEC)}..{int(cfg.max_lifetime_sec_cap)}).",
        },
        ("terminal_run_command", "command"): {
            "min_length": 1,
            "max_length": cfg.max_write_bytes,
            "description": f"Non-empty command line to execute (sent with Enter/CR, max {cfg.max_write_bytes} bytes).",
        },
        ("terminal_run_command", "wait_ms"): {
            "default": min(2000, cfg.max_wait_ms),
            "ge": 0,
            "le": cfg.max_wait_ms,
            "description": f"Maximum wait duration in milliseconds (0..{cfg.max_wait_ms}).",
        },
        ("terminal_run_command", "settle_ms"): {
            "default": min(200, cfg.max_wait_ms),
            "ge": 0,
            "le": cfg.max_wait_ms,
            "description": f"Quiet settle window in milliseconds after output arrives (0..{cfg.max_wait_ms}).",
        },
        ("terminal_run_command", "max_bytes"): {
            "default": min(16384, cfg.max_read_bytes),
            "ge": SCHEMA_MIN_READ_BYTES,
            "le": cfg.max_read_bytes,
            "description": f"Maximum UTF-8 bytes returned ({SCHEMA_MIN_READ_BYTES}..{cfg.max_read_bytes}).",
        },
        ("terminal_write", "data"): {
            "default": None,
            "max_length": cfg.max_write_bytes,
            "description": f"Raw UTF-8 text to write to the PTY stdin (max {cfg.max_write_bytes} bytes).",
        },
        ("terminal_read", "wait_ms"): {
            "default": 0,
            "ge": 0,
            "le": cfg.max_wait_ms,
            "description": f"Bounded long-poll duration in milliseconds (0..{cfg.max_wait_ms}).",
        },
        ("terminal_read", "max_bytes"): {
            "default": min(16384, cfg.max_read_bytes),
            "ge": SCHEMA_MIN_READ_BYTES,
            "le": cfg.max_read_bytes,
            "description": f"Maximum UTF-8 bytes returned ({SCHEMA_MIN_READ_BYTES}..{cfg.max_read_bytes}).",
        },
    }

    strict_config = ConfigDict(
        arbitrary_types_allowed=True,
        hide_input_in_errors=True,
        extra="forbid",
        strict=True,
    )

    for tool_name, tool in tools_map.items():
        old_model = tool.fn_metadata.arg_model
        field_defs: dict[str, Any] = {}
        for fname, finfo in old_model.model_fields.items():
            ann = finfo.annotation
            override = dynamic_specs.get((tool_name, fname))
            if override is not None:
                # Preserve BeforeValidator metadata while replacing numeric/length Field bounds dynamically.
                kept_meta = [m for m in finfo.metadata if isinstance(m, BeforeValidator)]
                if kept_meta:
                    ann = Annotated[(ann, *kept_meta)]  # type: ignore[valid-type]
                field_kwargs: dict[str, Any] = {}
                if "default" in override:
                    field_kwargs["default"] = override["default"]
                elif not finfo.is_required():
                    field_kwargs["default"] = finfo.default
                for k in ("ge", "le", "min_length", "max_length", "description"):
                    if k in override:
                        field_kwargs[k] = override[k]
                field_defs[fname] = (ann, Field(**field_kwargs))
            else:
                if finfo.metadata:
                    ann = Annotated[(ann, *finfo.metadata)]  # type: ignore[valid-type]
                field_defs[fname] = (ann, finfo)

        validators: dict[str, Any] = {}
        if tool_name == "terminal_write":

            @model_validator(mode="after")
            def _require_data_or_special_key(self: Any) -> Any:
                if self.data is None and self.special_key is None:
                    raise ValueError("Either 'data' or 'special_key' must be provided.")
                return self

            validators["_require_data_or_special_key"] = _require_data_or_special_key

        strict_model = create_model(
            f"{old_model.__name__}Strict",
            __base__=ArgModelBase,
            __config__=strict_config,
            __validators__=validators,
            **field_defs,
        )
        old_meta = tool.fn_metadata
        tool.fn_metadata = _StrictFuncMetadata(
            arg_model=strict_model,
            output_schema=old_meta.output_schema,
            output_model=old_meta.output_model,
            wrap_output=old_meta.wrap_output,
        )

        schema = strict_model.model_json_schema(by_alias=True, schema_generator=UntitledJsonSchema)
        schema.pop("title", None)
        schema["additionalProperties"] = False
        if tool_name == "terminal_write":
            schema["anyOf"] = [
                {"required": ["data"], "properties": {"data": {"type": "string"}}},
                {"required": ["special_key"], "properties": {"special_key": {"type": "string"}}},
            ]
        tool.parameters = schema


class TerminalMCPServer(MCPServer):
    """MCPServer subclass enforcing one unified structured error contract across schema & domain errors."""

    async def _handle_call_tool(
        self, ctx: Any, params: CallToolRequestParams
    ) -> CallToolResult | InputRequiredResult:
        context = Context(request_context=ctx, mcp_server=self, input_params=params, subscriptions=self._subscriptions)
        try:
            result = await self.call_tool(params.name, params.arguments or {}, context)
        except MCPError:
            raise
        except Exception as exc:
            if isinstance(exc, ToolError) and not isinstance(exc, UnexpectedToolError):
                cause = exc.__cause__
                if isinstance(cause, ValidationError):
                    payload = _format_validation_error(params.name, cause)
                    logger.info("Tool %r rejected arguments: %r", params.name, payload.get("fields", []))
                    return _make_error_result(payload)
                if "Unknown tool" in str(exc):
                    payload = {
                        "ok": False,
                        "error_code": "UNKNOWN_TOOL",
                        "message": str(exc),
                        "hint": "Call tools/list to inspect available terminal tools.",
                    }
                    logger.info("Tool %r not found", params.name)
                    return _make_error_result(payload)
                payload = {
                    "ok": False,
                    "error_code": "TOOL_ERROR",
                    "message": str(exc),
                    "hint": "Inspect tool arguments and session status before retrying.",
                }
                logger.info("Tool %r failed: %r", params.name, str(exc))
                return _make_error_result(payload)

            logger.exception("Tool %r raised an unexpected exception", params.name)
            return _make_error_result(_wrap_error(exc))

        # Keep domain errors ({ok: False, error_code: ...}) on the exact same MCP is_error=True channel.
        if (
            isinstance(result, CallToolResult)
            and isinstance(result.structured_content, dict)
            and result.structured_content.get("ok") is False
        ):
            payload = dict(result.structured_content)
            if not isinstance(payload.get("hint"), str) or not payload["hint"].strip():
                payload["hint"] = DEFAULT_ERROR_HINT
            return _make_error_result(payload)
        return result


def create_mcp_server(manager: SessionManager) -> MCPServer:
    """Create and configure the MCPServer with dynamic config-synced strict tool schemas."""
    cfg = manager.policy.config

    @asynccontextmanager
    async def server_lifespan(_server: MCPServer) -> AsyncIterator[None]:
        manager.start_watchdog()
        try:
            yield
        finally:
            await manager.close_all()

    mcp = TerminalMCPServer(
        name="mcp-terminal-controller",
        title="MCP Terminal Controller",
        version=__version__,
        description=(
            "Persistent POSIX PTY terminal session controller for AI Agents. "
            "Supports interactive shells, direct command execution, monotonic incremental output streaming, "
            "bounded ring buffers, control keys, and clean process-group teardown."
        ),
        instructions=(
            "Use terminal_create_session to start a persistent PTY session inside the allowed workspace. "
            "Use terminal_run_command for shell commands (auto-waits for quiet output settle), "
            "terminal_write for interactive prompts/REPLs or control keys (CTRL_C, CTRL_D, ENTER, etc.), "
            "terminal_read with cursor for incremental streaming of long-running output, "
            "terminal_get_status to inspect liveness/exit_code/unread bytes, and "
            "terminal_terminate_session to cleanly stop the entire process group."
        ),
        lifespan=server_lifespan,
    )

    @mcp.tool(
        name="terminal_create_session",
        description=(
            "Create a new persistent POSIX PTY terminal session confined to the configured workspace root. "
            "Defaults to an interactive shell (e.g. /bin/bash); optionally provide `command` to run a direct "
            "PTY process whose exit_code directly reflects that command."
        ),
    )
    async def terminal_create_session(
        cwd: Annotated[
            StrictStr | None,
            Field(
                default=None,
                description="Working directory inside the configured workspace root (defaults to workspace root).",
            ),
        ] = None,
        shell: Annotated[
            StrictStr | None,
            Field(
                default=None,
                min_length=1,
                description="POSIX shell executable path or name (defaults to server default_shell, e.g. /bin/bash).",
            ),
        ] = None,
        command: Annotated[
            StrictStr | None,
            Field(
                default=None,
                min_length=1,
                description="Optional non-empty direct command to run in the PTY; omit for interactive shell mode.",
            ),
        ] = None,
        env: Annotated[
            dict[StrictStr, StrictStr] | None,
            Field(
                default=None,
                description="Optional extra environment variables (keys must match ^[A-Za-z_][A-Za-z0-9_]*$).",
            ),
        ] = None,
        cols: Annotated[
            StrictInt,
            Field(
                default=120,
                ge=SCHEMA_MIN_COLS,
                le=SCHEMA_MAX_COLS,
                description=f"Initial terminal width in columns ({SCHEMA_MIN_COLS}..{SCHEMA_MAX_COLS}).",
            ),
        ] = 120,
        rows: Annotated[
            StrictInt,
            Field(
                default=36,
                ge=SCHEMA_MIN_ROWS,
                le=SCHEMA_MAX_ROWS,
                description=f"Initial terminal height in rows ({SCHEMA_MIN_ROWS}..{SCHEMA_MAX_ROWS}).",
            ),
        ] = 36,
        idle_timeout_sec: Annotated[
            float | None,
            BeforeValidator(_strict_json_number),
            Field(
                default=None,
                ge=SCHEMA_MIN_TIMEOUT_SEC,
                le=SCHEMA_MAX_IDLE_TIMEOUT_SEC,
                description=(
                    f"Session idle timeout in seconds ({int(SCHEMA_MIN_TIMEOUT_SEC)}.."
                    f"{int(SCHEMA_MAX_IDLE_TIMEOUT_SEC)})."
                ),
            ),
        ] = None,
        max_lifetime_sec: Annotated[
            float | None,
            BeforeValidator(_strict_json_number),
            Field(
                default=None,
                ge=SCHEMA_MIN_TIMEOUT_SEC,
                le=SCHEMA_MAX_LIFETIME_SEC,
                description=(
                    f"Maximum total session lifetime in seconds ({int(SCHEMA_MIN_TIMEOUT_SEC)}.."
                    f"{int(SCHEMA_MAX_LIFETIME_SEC)})."
                ),
            ),
        ] = None,
        label: Annotated[
            StrictStr | None,
            Field(
                default=None,
                max_length=120,
                description="Optional human-readable label for identifying the session.",
            ),
        ] = None,
    ) -> dict[str, Any]:
        try:
            return await manager.create_session(
                cwd=cwd,
                shell=shell,
                command=command,
                env=env,
                cols=cols,
                rows=rows,
                idle_timeout_sec=idle_timeout_sec,
                max_lifetime_sec=max_lifetime_sec,
                label=label,
            )
        except Exception as exc:
            return _wrap_error(exc)

    @mcp.tool(
        name="terminal_run_command",
        description=(
            "Send a command line (with Enter/CR) to a running PTY session and wait up to `wait_ms` "
            "for output to arrive and settle (`settle_ms` of quiet) or for the process to exit. "
            "Returns incremental output, `next_cursor`, and `settled` flag so long tasks can seamlessly "
            "continue streaming via terminal_read."
        ),
    )
    async def terminal_run_command(
        session_id: Annotated[
            StrictStr,
            Field(min_length=1, description="Target terminal session ID returned by terminal_create_session."),
        ],
        command: Annotated[
            StrictStr,
            Field(
                min_length=1,
                max_length=SCHEMA_MAX_WRITE_BYTES,
                description=f"Non-empty command line to execute (sent with Enter/CR, max {SCHEMA_MAX_WRITE_BYTES} bytes).",
            ),
        ],
        wait_ms: Annotated[
            StrictInt,
            Field(
                default=2000,
                ge=0,
                le=SCHEMA_MAX_WAIT_MS,
                description=f"Maximum wait duration in milliseconds (0..{SCHEMA_MAX_WAIT_MS}).",
            ),
        ] = 2000,
        settle_ms: Annotated[
            StrictInt,
            Field(
                default=200,
                ge=0,
                le=SCHEMA_MAX_WAIT_MS,
                description=f"Quiet settle window in milliseconds after output arrives (0..{SCHEMA_MAX_WAIT_MS}).",
            ),
        ] = 200,
        max_bytes: Annotated[
            StrictInt,
            Field(
                default=16384,
                ge=SCHEMA_MIN_READ_BYTES,
                le=SCHEMA_MAX_READ_BYTES,
                description=f"Maximum UTF-8 bytes returned ({SCHEMA_MIN_READ_BYTES}..{SCHEMA_MAX_READ_BYTES}).",
            ),
        ] = 16384,
        strip_ansi: Annotated[
            StrictBool,
            Field(default=True, description="Strip ANSI/OSC escape sequences and collapse CR progress bars."),
        ] = True,
    ) -> dict[str, Any]:
        try:
            return await manager.run_command(
                session_id,
                command,
                wait_ms=wait_ms,
                settle_ms=settle_ms,
                max_bytes=max_bytes,
                strip_ansi=strip_ansi,
            )
        except Exception as exc:
            return _wrap_error(exc)

    @mcp.tool(
        name="terminal_write",
        description=(
            "Write raw text and/or send a control key to an interactive PTY process (e.g. Python REPL, "
            "y/n prompts, Ctrl+C interrupt). At least one of `data` or `special_key` is required. "
            "Supported special_key values: "
            + ", ".join(sorted(SPECIAL_KEYS))
            + ". Set sensitive=true when entering secrets so audit logs redact the event."
        ),
    )
    async def terminal_write(
        session_id: Annotated[
            StrictStr,
            Field(min_length=1, description="Target terminal session ID."),
        ],
        data: Annotated[
            StrictStr | None,
            Field(
                default=None,
                max_length=SCHEMA_MAX_WRITE_BYTES,
                description=f"Raw UTF-8 text to write to the PTY stdin (max {SCHEMA_MAX_WRITE_BYTES} bytes).",
            ),
        ] = None,
        special_key: SpecialKeyParam = None,
        append_newline: Annotated[
            StrictBool,
            Field(default=False, description="Append CR (Enter) after `data`."),
        ] = False,
        sensitive: Annotated[
            StrictBool,
            Field(default=False, description="When true, audit logs explicitly redact the write payload."),
        ] = False,
    ) -> dict[str, Any]:
        try:
            return await manager.write(
                session_id,
                data=data,
                special_key=special_key,
                append_newline=append_newline,
                sensitive=sensitive,
            )
        except Exception as exc:
            return _wrap_error(exc)

    @mcp.tool(
        name="terminal_read",
        description=(
            "Read incremental output from a terminal session starting at byte `cursor` (defaults to the "
            f"session's last read cursor). Supports bounded long-poll via `wait_ms` (0..{cfg.max_wait_ms}ms) that wakes "
            "immediately on new output or process exit. Explicitly reports `truncated` and `dropped_bytes` "
            "if output volume exceeded the bounded ring buffer."
        ),
    )
    async def terminal_read(
        session_id: Annotated[
            StrictStr,
            Field(min_length=1, description="Target terminal session ID."),
        ],
        cursor: Annotated[
            StrictInt | None,
            Field(
                default=None,
                ge=0,
                description="Monotonic byte offset to read from (>= 0); omit to continue from default cursor.",
            ),
        ] = None,
        wait_ms: Annotated[
            StrictInt,
            Field(
                default=0,
                ge=0,
                le=SCHEMA_MAX_WAIT_MS,
                description=f"Bounded long-poll duration in milliseconds (0..{SCHEMA_MAX_WAIT_MS}).",
            ),
        ] = 0,
        max_bytes: Annotated[
            StrictInt,
            Field(
                default=16384,
                ge=SCHEMA_MIN_READ_BYTES,
                le=SCHEMA_MAX_READ_BYTES,
                description=f"Maximum UTF-8 bytes returned ({SCHEMA_MIN_READ_BYTES}..{SCHEMA_MAX_READ_BYTES}).",
            ),
        ] = 16384,
        strip_ansi: Annotated[
            StrictBool,
            Field(default=True, description="Strip ANSI/OSC escape sequences and collapse CR progress bars."),
        ] = True,
    ) -> dict[str, Any]:
        try:
            return await manager.read(
                session_id,
                cursor=cursor,
                wait_ms=wait_ms,
                max_bytes=max_bytes,
                strip_ansi=strip_ansi,
            )
        except Exception as exc:
            return _wrap_error(exc)

    @mcp.tool(
        name="terminal_get_status",
        description=(
            "Inspect a terminal session's lifecycle status (running/exited/terminated/timed_out), "
            "PID/PGID, exit_code, cwd, uptime, idle time, total/buffered/unread bytes, and truncation state."
        ),
    )
    async def terminal_get_status(
        session_id: Annotated[StrictStr, Field(min_length=1, description="Target terminal session ID.")],
    ) -> dict[str, Any]:
        try:
            return manager.get_status(session_id)
        except Exception as exc:
            return _wrap_error(exc)

    @mcp.tool(
        name="terminal_list_sessions",
        description=(
            "List active and recently closed retained terminal sessions along with workspace root "
            "and concurrency quota usage."
        ),
    )
    async def terminal_list_sessions(
        include_closed: Annotated[
            StrictBool,
            Field(default=True, description="Include recently closed sessions retained for post-exit reads."),
        ] = True,
    ) -> dict[str, Any]:
        try:
            return manager.list_sessions(include_closed=include_closed)
        except Exception as exc:
            return _wrap_error(exc)

    @mcp.tool(
        name="terminal_terminate_session",
        description=(
            "Cleanly terminate a terminal session's process tree (SIGINT -> SIGTERM -> SIGKILL, "
            "or immediate SIGKILL when force=true), reap child processes, and close PTY fds. "
            "Set remove=true to also purge the retained output buffer immediately."
        ),
    )
    async def terminal_terminate_session(
        session_id: Annotated[StrictStr, Field(min_length=1, description="Target terminal session ID.")],
        force: Annotated[
            StrictBool,
            Field(default=False, description="Send immediate SIGKILL instead of graceful SIGINT -> SIGTERM -> SIGKILL."),
        ] = False,
        remove: Annotated[
            StrictBool,
            Field(default=False, description="Also purge retained ring buffer output immediately after termination."),
        ] = False,
    ) -> dict[str, Any]:
        try:
            return await manager.terminate_session(session_id, force=force, remove=remove)
        except Exception as exc:
            return _wrap_error(exc)

    @mcp.tool(
        name="terminal_resize",
        description=(
            f"Resize a running PTY session's terminal dimensions "
            f"(cols: {SCHEMA_MIN_COLS}..{SCHEMA_MAX_COLS}, rows: {SCHEMA_MIN_ROWS}..{SCHEMA_MAX_ROWS}) "
            "and send SIGWINCH."
        ),
    )
    async def terminal_resize(
        session_id: Annotated[StrictStr, Field(min_length=1, description="Target terminal session ID.")],
        cols: Annotated[
            StrictInt,
            Field(
                ge=SCHEMA_MIN_COLS,
                le=SCHEMA_MAX_COLS,
                description=f"New terminal width in columns ({SCHEMA_MIN_COLS}..{SCHEMA_MAX_COLS}).",
            ),
        ],
        rows: Annotated[
            StrictInt,
            Field(
                ge=SCHEMA_MIN_ROWS,
                le=SCHEMA_MAX_ROWS,
                description=f"New terminal height in rows ({SCHEMA_MIN_ROWS}..{SCHEMA_MAX_ROWS}).",
            ),
        ],
    ) -> dict[str, Any]:
        try:
            return manager.resize(session_id, cols=cols, rows=rows)
        except Exception as exc:
            return _wrap_error(exc)

    @mcp.resource(
        "terminal://sessions",
        name="terminal_sessions_overview",
        title="Terminal Sessions Overview",
        description="Read-only JSON snapshot of active and retained terminal sessions and quota usage.",
        mime_type="application/json",
    )
    def read_sessions_resource() -> str:
        return json.dumps(manager.list_sessions(include_closed=True), indent=2)

    _harden_tool_contracts(mcp, cfg)
    return mcp


def build_http_asgi_app(
    mcp: MCPServer,
    manager: SessionManager,
    *,
    auth_token: str,
    host: str = "127.0.0.1",
    streamable_http_path: str = "/mcp",
    allowed_hosts: list[str] | None = None,
    allowed_origins: list[str] | None = None,
) -> ASGIApp:
    """Create the authenticated Streamable HTTP ASGI app with Origin and Host protections."""
    effective_hosts = list(allowed_hosts) if allowed_hosts else ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    effective_origins = list(allowed_origins) if allowed_origins else ["http://127.0.0.1:*", "http://localhost:*"]

    enable_sdk_dns = "*" not in effective_hosts
    transport_security = TransportSecuritySettings(
        enable_dns_rebinding_protection=enable_sdk_dns,
        allowed_hosts=effective_hosts if enable_sdk_dns else [],
        allowed_origins=effective_origins if enable_sdk_dns else [],
        validate_host=enable_sdk_dns,
        validate_origin=False,
    )

    inner_app = mcp.streamable_http_app(
        streamable_http_path=streamable_http_path,
        host=host,
        transport_security=transport_security,
    )

    return StreamableHttpAuthMiddleware(
        inner_app,
        auth_token=auth_token,
        allowed_origins=set(effective_origins),
        health_stats_fn=lambda: {
            "active_sessions": manager.active_count(),
            "max_active_sessions": manager.policy.config.max_active_sessions,
        },
    )
