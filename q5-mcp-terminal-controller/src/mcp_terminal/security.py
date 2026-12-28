"""Security boundaries: workspace realpath confinement, env secret scrubbing, and audit logging."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import InvalidArgumentError, WorkspaceViolationError

_SAFE_ENV_EXACT = frozenset(
    {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TZ",
        "TMPDIR",
        "TMP",
        "TEMP",
        "SHELL",
        "PWD",
        "SHLVL",
        "EDITOR",
        "PAGER",
        "VIRTUAL_ENV",
        "XDG_RUNTIME_DIR",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
    }
)

_SENSITIVE_KEY_RE = re.compile(
    r"(?:^|_)(?:KEY|SECRET|TOKEN|PASSWORD|PASSWD|PWD_HASH|CREDENTIAL|AUTH|PRIVATE|COOKIE|SESSION_ID)(?:$|_)"
    r"|^(?:OPENAI|ANTHROPIC|AWS|AZURE|GCP|GOOGLE|GITHUB|GITLAB|STRIPE|SLACK|MANUS|HF|HUGGINGFACE|DATABASE_URL|REDIS_URL)",
    re.IGNORECASE,
)

_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True, slots=True)
class SecurityConfig:
    workspace_root: Path
    default_shell: str = "/bin/bash"
    max_active_sessions: int = 8
    max_closed_sessions: int = 20
    closed_retention_sec: float = 300.0
    ring_buffer_bytes: int = 1024 * 1024
    max_read_bytes: int = 65536
    max_write_bytes: int = 65536
    max_wait_ms: int = 10000
    default_idle_timeout_sec: float = 600.0
    max_idle_timeout_sec: float = 3600.0
    default_max_lifetime_sec: float = 3600.0
    max_lifetime_sec_cap: float = 14400.0


class SecurityPolicy:
    """Enforces spawn-time path confinement, secret-scrubbed environments, and parameter bounds."""

    def __init__(self, config: SecurityConfig) -> None:
        resolved_root = Path(os.path.realpath(config.workspace_root))
        if not resolved_root.exists() or not resolved_root.is_dir():
            raise ValueError(f"workspace_root does not exist or is not a directory: {resolved_root}")
        self.config = SecurityConfig(
            workspace_root=resolved_root,
            default_shell=config.default_shell,
            max_active_sessions=config.max_active_sessions,
            max_closed_sessions=config.max_closed_sessions,
            closed_retention_sec=config.closed_retention_sec,
            ring_buffer_bytes=config.ring_buffer_bytes,
            max_read_bytes=config.max_read_bytes,
            max_write_bytes=config.max_write_bytes,
            max_wait_ms=config.max_wait_ms,
            default_idle_timeout_sec=min(config.default_idle_timeout_sec, config.max_idle_timeout_sec),
            max_idle_timeout_sec=config.max_idle_timeout_sec,
            default_max_lifetime_sec=min(config.default_max_lifetime_sec, config.max_lifetime_sec_cap),
            max_lifetime_sec_cap=config.max_lifetime_sec_cap,
        )

    @property
    def workspace_root(self) -> Path:
        return self.config.workspace_root

    def validate_cwd(self, cwd: str | None) -> Path:
        """Resolve `cwd` against workspace_root, rejecting traversal and external symlinks."""
        root_str = str(self.workspace_root)
        if cwd is None or cwd.strip() == "":
            return self.workspace_root

        if "\x00" in cwd:
            raise InvalidArgumentError("cwd must not contain NUL bytes.")

        candidate = Path(cwd)
        if not candidate.is_absolute():
            candidate = self.workspace_root / candidate

        resolved_str = os.path.realpath(candidate)
        try:
            common = os.path.commonpath([root_str, resolved_str])
        except ValueError as exc:
            raise WorkspaceViolationError(cwd, root_str) from exc

        if common != root_str:
            raise WorkspaceViolationError(cwd, root_str)

        resolved = Path(resolved_str)
        if not resolved.exists():
            raise InvalidArgumentError(
                f"Working directory does not exist: '{cwd}'.",
                hint="Create the directory inside the workspace root first or omit cwd to use the workspace root.",
            )
        if not resolved.is_dir():
            raise InvalidArgumentError(f"Working directory path is not a directory: '{cwd}'.")
        return resolved

    def validate_shell(self, shell: str | None) -> str:
        target = (shell or self.config.default_shell).strip()
        if not target or "\x00" in target:
            raise InvalidArgumentError("Invalid shell executable.")
        found = shutil.which(target) if not os.path.isabs(target) else (target if os.access(target, os.X_OK) else None)
        if not found or not os.path.isfile(found):
            raise InvalidArgumentError(
                f"Shell executable not found or not executable: '{target}'.",
                hint="Use an installed POSIX shell such as '/bin/bash' or '/bin/sh'.",
            )
        return found

    def validate_dimensions(self, cols: int, rows: int) -> tuple[int, int]:
        if not (20 <= cols <= 300):
            raise InvalidArgumentError(f"cols must be between 20 and 300 (got {cols}).")
        if not (5 <= rows <= 120):
            raise InvalidArgumentError(f"rows must be between 5 and 120 (got {rows}).")
        return cols, rows

    def validate_timeouts(
        self,
        idle_timeout_sec: float | None,
        max_lifetime_sec: float | None,
    ) -> tuple[float, float]:
        idle = self.config.default_idle_timeout_sec if idle_timeout_sec is None else float(idle_timeout_sec)
        max_life = self.config.default_max_lifetime_sec if max_lifetime_sec is None else float(max_lifetime_sec)
        if not (1.0 <= idle <= self.config.max_idle_timeout_sec):
            raise InvalidArgumentError(
                f"idle_timeout_sec must be between 1 and {self.config.max_idle_timeout_sec} (got {idle})."
            )
        if not (1.0 <= max_life <= self.config.max_lifetime_sec_cap):
            raise InvalidArgumentError(
                f"max_lifetime_sec must be between 1 and {self.config.max_lifetime_sec_cap} (got {max_life})."
            )
        return idle, max_life

    def build_safe_env(self, extra_env: dict[str, str] | None = None, *, cwd: Path) -> dict[str, str]:
        """Build a child process environment with sensitive host credentials stripped."""
        env: dict[str, str] = {}
        for key, value in os.environ.items():
            if _SENSITIVE_KEY_RE.search(key):
                continue
            if key in _SAFE_ENV_EXACT or key.startswith("LC_"):
                env[key] = value

        env.setdefault("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env["PYTHONUNBUFFERED"] = "1"
        env["PWD"] = str(cwd)

        if extra_env:
            for key, value in extra_env.items():
                if not isinstance(key, str) or not _ENV_NAME_RE.match(key):
                    raise InvalidArgumentError(f"Invalid environment variable name: '{key}'.")
                if not isinstance(value, str) or "\x00" in value:
                    raise InvalidArgumentError(f"Invalid environment variable value for '{key}'.")
                env[key] = value

        return env


class AuditLogger:
    """Structured JSONL audit logger that avoids leaking sensitive input payloads or tokens."""

    def __init__(self, log_path: str | Path | None = None, *, emit_stderr: bool = False) -> None:
        self._log_path = Path(log_path) if log_path else None
        self._emit_stderr = emit_stderr
        if self._log_path:
            self._log_path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, event: str, **fields: Any) -> None:
        entry = {
            "ts": round(time.time(), 3),
            "event": event,
            **fields,
        }
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
        if self._log_path:
            try:
                with self._log_path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                pass
        if self._emit_stderr:
            try:
                sys.stderr.write(f"[mcp-terminal-audit] {line}\n")
                sys.stderr.flush()
            except OSError:
                pass
