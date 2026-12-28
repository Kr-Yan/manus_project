"""Structured error types for MCP Terminal Controller."""

from __future__ import annotations

from typing import Any

DEFAULT_ERROR_HINT = "Check the tool JSON Schema, parameter bounds, and session status before retrying."


class TerminalError(Exception):
    """Base error with machine-readable error code and actionable hint."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        hint: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "error_code": self.code,
            "message": self.message,
            "hint": (
                self.hint.strip()
                if isinstance(self.hint, str) and self.hint.strip()
                else DEFAULT_ERROR_HINT
            ),
        }
        if self.details:
            payload["details"] = self.details
        return payload


class SessionNotFoundError(TerminalError):
    def __init__(self, session_id: str) -> None:
        super().__init__(
            "SESSION_NOT_FOUND",
            f"Terminal session '{session_id}' does not exist or has been purged.",
            hint="Call terminal_list_sessions to inspect available session IDs, or create a new session.",
            details={"session_id": session_id},
        )


class SessionNotRunningError(TerminalError):
    def __init__(self, session_id: str, status: str) -> None:
        super().__init__(
            "SESSION_NOT_RUNNING",
            f"Terminal session '{session_id}' is not running (status='{status}').",
            hint="Use terminal_read to inspect any remaining buffered output, or create a new session.",
            details={"session_id": session_id, "status": status},
        )


class WorkspaceViolationError(TerminalError):
    def __init__(self, requested: str, workspace_root: str) -> None:
        super().__init__(
            "WORKSPACE_VIOLATION",
            f"Requested cwd '{requested}' resolves outside the allowed workspace root.",
            hint=f"Specify a directory inside '{workspace_root}' without parent traversal or external symlinks.",
            details={"requested_cwd": requested},
        )


class MaxSessionsReachedError(TerminalError):
    def __init__(self, limit: int) -> None:
        super().__init__(
            "MAX_SESSIONS_REACHED",
            f"Active terminal session limit ({limit}) has been reached.",
            hint="Terminate an unused session with terminal_terminate_session before creating a new one.",
            details={"max_active_sessions": limit},
        )


class InvalidArgumentError(TerminalError):
    def __init__(self, message: str, *, hint: str | None = None, details: dict[str, Any] | None = None) -> None:
        super().__init__("INVALID_ARGUMENT", message, hint=hint, details=details)


class SpawnFailedError(TerminalError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            "SPAWN_FAILED",
            message,
            hint="Verify the shell/command executable exists and working directory is accessible.",
            details=details,
        )


class WriteFailedError(TerminalError):
    def __init__(self, session_id: str, reason: str) -> None:
        super().__init__(
            "WRITE_FAILED",
            f"Failed to write to session '{session_id}': {reason}",
            hint="Check terminal_get_status; the child process may have just exited.",
            details={"session_id": session_id},
        )
