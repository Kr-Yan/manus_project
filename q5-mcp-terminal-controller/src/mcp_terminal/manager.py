"""SessionManager: coordinates active PTY sessions, decoupled retained output, and process cleanup."""

from __future__ import annotations

import asyncio
import atexit
import secrets
import time
from typing import Any

from .errors import (
    InvalidArgumentError,
    MaxSessionsReachedError,
    SessionNotFoundError,
    SessionNotRunningError,
    TerminalError,
)
from .process_tracker import SessionProcessTracker
from .pty_session import PtySession, SessionConfig
from .retained_output import RetainedSessionOutput
from .security import AuditLogger, SecurityPolicy


class SessionManager:
    """Single-event-loop asyncio coordinator with decoupled active/retained/cleanup lifecycles.

    Three distinct state containers prevent responsibility leaks:
      - `_active_sessions`: live PTY sessions counting against `max_active_sessions`.
      - `_retained_outputs`: pure read-only post-exit output buffers & metadata (no OS fds/handles).
      - `_pending_cleanups`: independent `SessionProcessTracker` instances for sessions whose
        same-SID child processes still need teardown, tracked until verified clean.
    """

    def __init__(
        self,
        policy: SecurityPolicy,
        audit: AuditLogger | None = None,
        *,
        watchdog_interval_sec: float = 0.5,
    ) -> None:
        self.policy = policy
        self.audit = audit or AuditLogger()
        self._watchdog_interval = watchdog_interval_sec
        self._active_sessions: dict[str, PtySession] = {}
        self._retained_outputs: dict[str, RetainedSessionOutput] = {}
        self._pending_cleanups: dict[str, SessionProcessTracker] = {}
        self._watchdog_task: asyncio.Task[None] | None = None
        self._closed = False
        atexit.register(self._atexit_cleanup)

    def start_watchdog(self) -> None:
        if self._watchdog_task is None or self._watchdog_task.done():
            loop = asyncio.get_running_loop()
            self._watchdog_task = loop.create_task(self._watchdog_loop(), name="mcp-terminal-watchdog")

    async def stop_watchdog(self) -> None:
        if self._watchdog_task is not None and not self._watchdog_task.done():
            self._watchdog_task.cancel()
            try:
                await self._watchdog_task
            except asyncio.CancelledError:
                pass
        self._watchdog_task = None

    async def _watchdog_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self._watchdog_interval)
                await self.reap_expired_once()
            except asyncio.CancelledError:
                break
            except Exception:
                continue

    def _archive_finished_session(self, sess: PtySession) -> RetainedSessionOutput:
        """Detach a finished PtySession into pure read-only output + independent cleanup tracker."""
        sid = sess.session_id
        self._active_sessions.pop(sid, None)
        retained = sess.to_retained_output()
        self._retained_outputs[sid] = retained

        tracker = sess.tracker
        if tracker.mark_retired_if_clean():
            retained.cleanup_complete = True
            self._pending_cleanups.pop(sid, None)
        else:
            retained.cleanup_complete = tracker.cleanup_complete
            self._pending_cleanups[sid] = tracker
        return retained

    def _sync_finished_sessions(self) -> None:
        for sess in list(self._active_sessions.values()):
            if not sess.is_active:
                self._archive_finished_session(sess)

    async def _clean_pending_tracker(self, sid: str, *, force: bool = False, reason: str) -> bool:
        """Run process-tree cleanup for a pending tracker; drop it only when verified clean."""
        tracker = self._pending_cleanups.get(sid)
        if tracker is None:
            return True
        if tracker.mark_retired_if_clean():
            self._pending_cleanups.pop(sid, None)
            if sid in self._retained_outputs:
                self._retained_outputs[sid].cleanup_complete = True
            return True

        self.audit.record(
            "session_evict_cleanup",
            session_id=sid,
            reason=reason,
            pid=tracker.pid,
        )
        ok = await tracker.terminate_tree(force=force)
        if sid in self._retained_outputs:
            self._retained_outputs[sid].cleanup_complete = ok
        if ok and not tracker.has_live_members():
            self._pending_cleanups.pop(sid, None)
            return True
        return False

    async def _evict_retained_if_clean(self, sid: str, *, reason: str) -> bool:
        """Ensure any pending process-tree cleanup succeeds before retiring a closed session."""
        cleaned = await self._clean_pending_tracker(sid, force=False, reason=reason)
        if not cleaned:
            return False
        self._retained_outputs.pop(sid, None)
        return True

    async def reap_expired_once(self) -> None:
        self._sync_finished_sessions()
        now = time.time()
        to_timeout: list[tuple[PtySession, str]] = []

        for sess in list(self._active_sessions.values()):
            idle_sec = now - sess.last_activity_at
            life_sec = now - sess.created_at
            if idle_sec >= sess.idle_timeout_sec:
                to_timeout.append((sess, "idle_timeout"))
            elif life_sec >= sess.max_lifetime_sec:
                to_timeout.append((sess, "max_lifetime"))

        for sess, trigger in to_timeout:
            self.audit.record(
                "session_timeout_reap",
                session_id=sess.session_id,
                trigger=trigger,
                pid=sess.pid,
            )
            await sess.terminate(force=False, reason="timed_out")
            self._archive_finished_session(sess)

        # Sweep expired retained outputs by TTL or max_closed_sessions cap.
        retention = self.policy.config.closed_retention_sec
        survivors: list[RetainedSessionOutput] = []
        for retained in list(self._retained_outputs.values()):
            if now - retained.ended_at >= retention:
                await self._evict_retained_if_clean(retained.session_id, reason="retention_evict")
            else:
                survivors.append(retained)

        max_closed = self.policy.config.max_closed_sessions
        if len(survivors) > max_closed:
            survivors.sort(key=lambda r: r.ended_at)
            for old in survivors[: len(survivors) - max_closed]:
                await self._evict_retained_if_clean(old.session_id, reason="retention_cap_evict")

        # Also retry any orphaned pending cleanups whose output was already detached.
        for sid in list(self._pending_cleanups.keys()):
            if sid not in self._retained_outputs:
                await self._clean_pending_tracker(sid, force=False, reason="pending_cleanup_retry")

    def active_count(self) -> int:
        self._sync_finished_sessions()
        return len(self._active_sessions)

    def closed_count(self) -> int:
        self._sync_finished_sessions()
        return len(self._retained_outputs)

    def pending_cleanup_count(self) -> int:
        self._sync_finished_sessions()
        return len(self._pending_cleanups)

    async def create_session(
        self,
        *,
        cwd: str | None = None,
        shell: str | None = None,
        command: str | None = None,
        env: dict[str, str] | None = None,
        cols: int = 120,
        rows: int = 36,
        idle_timeout_sec: float | None = None,
        max_lifetime_sec: float | None = None,
        label: str | None = None,
    ) -> dict[str, Any]:
        self.start_watchdog()
        await self.reap_expired_once()

        if self.active_count() >= self.policy.config.max_active_sessions:
            self.audit.record("security_reject", reason="MAX_SESSIONS_REACHED", active=self.active_count())
            raise MaxSessionsReachedError(self.policy.config.max_active_sessions)

        try:
            if command is not None:
                if not isinstance(command, str) or command.strip() == "" or "\x00" in command:
                    raise InvalidArgumentError(
                        "command must be a non-empty string without NUL bytes; omit command for interactive shell mode."
                    )
            validated_cwd = self.policy.validate_cwd(cwd)
            validated_shell = self.policy.validate_shell(shell)
            v_cols, v_rows = self.policy.validate_dimensions(cols, rows)
            v_idle, v_max_life = self.policy.validate_timeouts(idle_timeout_sec, max_lifetime_sec)
            safe_env = self.policy.build_safe_env(env, cwd=validated_cwd)
        except TerminalError as exc:
            self.audit.record("security_reject", error_code=exc.code, requested_cwd=cwd)
            raise

        session_id = f"term_{secrets.token_hex(6)}"
        cfg = SessionConfig(
            session_id=session_id,
            cwd=validated_cwd,
            shell=validated_shell,
            env=safe_env,
            cols=v_cols,
            rows=v_rows,
            command=command,
            label=label,
            idle_timeout_sec=v_idle,
            max_lifetime_sec=v_max_life,
            ring_buffer_bytes=self.policy.config.ring_buffer_bytes,
            max_read_bytes=self.policy.config.max_read_bytes,
            max_write_bytes=self.policy.config.max_write_bytes,
            max_wait_ms=self.policy.config.max_wait_ms,
        )
        loop = asyncio.get_running_loop()
        session = PtySession(cfg, loop, on_exit=self._archive_finished_session)
        session.start()
        self._active_sessions[session_id] = session
        if command is None:
            await session.wait_for_initial_ready()

        self.audit.record(
            "session_create",
            session_id=session_id,
            pid=session.pid,
            cwd=str(validated_cwd),
            mode="command" if command else "shell",
            label=label,
        )
        return self.get_status(session_id)

    def get_session(self, session_id: str) -> PtySession | RetainedSessionOutput:
        self._sync_finished_sessions()
        active = self._active_sessions.get(session_id)
        if active is not None:
            return active
        retained = self._retained_outputs.get(session_id)
        if retained is not None:
            return retained
        raise SessionNotFoundError(session_id)

    def get_process_tracker(self, session_id: str) -> SessionProcessTracker | None:
        """Return the active or pending SessionProcessTracker if still tracked, else None."""
        self._sync_finished_sessions()
        active = self._active_sessions.get(session_id)
        if active is not None:
            return active.tracker
        return self._pending_cleanups.get(session_id)

    def _require_active_session(self, session_id: str) -> PtySession:
        self._sync_finished_sessions()
        active = self._active_sessions.get(session_id)
        if active is not None:
            return active
        retained = self._retained_outputs.get(session_id)
        if retained is not None:
            raise SessionNotRunningError(session_id, retained.status)
        raise SessionNotFoundError(session_id)

    async def run_command(
        self,
        session_id: str,
        command: str,
        *,
        wait_ms: int = 2000,
        settle_ms: int = 200,
        max_bytes: int = 16384,
        strip_ansi: bool = True,
    ) -> dict[str, Any]:
        session = self._require_active_session(session_id)
        self.audit.record("run_command", session_id=session_id, command_len=len(command))
        return await session.run_command(
            command,
            wait_ms=wait_ms,
            settle_ms=settle_ms,
            max_bytes=max_bytes,
            strip_ansi=strip_ansi,
        )

    async def write(
        self,
        session_id: str,
        *,
        data: str | None = None,
        special_key: str | None = None,
        append_newline: bool = False,
        sensitive: bool = False,
    ) -> dict[str, Any]:
        session = self._require_active_session(session_id)
        written = await session.write(data=data, special_key=special_key, append_newline=append_newline)
        self.audit.record(
            "session_write",
            session_id=session_id,
            bytes_written=written,
            special_key=special_key,
            sensitive=sensitive,
            payload="[REDACTED]" if sensitive else f"<{written} bytes>",
        )
        return {
            "ok": True,
            "session_id": session_id,
            "bytes_written": written,
            "special_key": special_key,
            "sensitive": sensitive,
            "status": session.status,
        }

    async def read(
        self,
        session_id: str,
        *,
        cursor: int | None = None,
        wait_ms: int = 0,
        max_bytes: int = 16384,
        strip_ansi: bool = True,
    ) -> dict[str, Any]:
        target = self.get_session(session_id)
        if isinstance(target, PtySession):
            return await target.read(
                cursor=cursor,
                wait_ms=wait_ms,
                max_bytes=max_bytes,
                strip_ansi=strip_ansi,
            )
        return target.read(
            cursor=cursor,
            wait_ms=wait_ms,
            max_bytes=max_bytes,
            strip_ansi=strip_ansi,
        )

    def get_status(self, session_id: str) -> dict[str, Any]:
        target = self.get_session(session_id)
        if isinstance(target, PtySession):
            return target.get_status()
        tracker = self._pending_cleanups.get(session_id)
        cleanup_override = tracker.cleanup_complete if tracker is not None else target.cleanup_complete
        return target.get_status(cleanup_complete_override=cleanup_override)

    def resize(self, session_id: str, *, cols: int, rows: int) -> dict[str, Any]:
        v_cols, v_rows = self.policy.validate_dimensions(cols, rows)
        session = self._require_active_session(session_id)
        session.resize(v_cols, v_rows)
        self.audit.record("session_resize", session_id=session_id, cols=v_cols, rows=v_rows)
        return {
            "ok": True,
            "session_id": session_id,
            "cols": v_cols,
            "rows": v_rows,
            "status": session.status,
        }

    def list_sessions(self, *, include_closed: bool = True) -> dict[str, Any]:
        self._sync_finished_sessions()
        items: list[dict[str, Any]] = [s.get_status() for s in self._active_sessions.values()]
        if include_closed:
            for sid, ret in self._retained_outputs.items():
                tracker = self._pending_cleanups.get(sid)
                cleanup_override = tracker.cleanup_complete if tracker is not None else ret.cleanup_complete
                items.append(ret.get_status(cleanup_complete_override=cleanup_override))
        items.sort(key=lambda x: x["created_at"], reverse=True)
        return {
            "ok": True,
            "workspace_root": str(self.policy.workspace_root),
            "active_sessions": len(self._active_sessions),
            "max_active_sessions": self.policy.config.max_active_sessions,
            "closed_retained_sessions": len(self._retained_outputs),
            "pending_cleanups": len(self._pending_cleanups),
            "sessions": items,
        }

    async def terminate_session(
        self,
        session_id: str,
        *,
        force: bool = False,
        remove: bool = False,
    ) -> dict[str, Any]:
        self._sync_finished_sessions()
        active = self._active_sessions.get(session_id)
        if active is not None:
            status = await active.terminate(force=force, reason="terminated")
            self._archive_finished_session(active)
            exit_code = active.exit_code
        else:
            retained = self._retained_outputs.get(session_id)
            tracker = self._pending_cleanups.get(session_id)
            if retained is None and tracker is None:
                raise SessionNotFoundError(session_id)
            exit_code = retained.exit_code if retained is not None else None
            if tracker is not None:
                cleaned = await self._clean_pending_tracker(
                    session_id,
                    force=force,
                    reason="terminated",
                )
                if retained is not None:
                    retained.status = "terminated"
                    retained.termination_reason = "terminated"
                    retained.cleanup_complete = cleaned
                    status = retained.get_status()
                else:
                    status = {
                        "ok": True,
                        "session_id": session_id,
                        "status": "terminated",
                        "cleanup_complete": cleaned,
                    }
                if not cleaned:
                    status["ok"] = False
                    status["error_code"] = "TERMINATION_INCOMPLETE"
                    status["message"] = "One or more session processes remained alive after bounded SIGKILL sweep."
                    status["hint"] = (
                        "Retry terminal_terminate_session with force=true or inspect remaining OS processes in the session."
                    )
            else:
                assert retained is not None
                status = retained.get_status()

        self.audit.record(
            "session_terminate",
            session_id=session_id,
            force=force,
            remove=remove,
            exit_code=exit_code,
        )

        if remove:
            if status.get("cleanup_complete", True) and session_id not in self._pending_cleanups:
                self._retained_outputs.pop(session_id, None)
                status["removed"] = True
            else:
                status["removed"] = False
        else:
            status["removed"] = False
        return status

    async def close_all(self) -> None:
        self._closed = True
        await self.stop_watchdog()
        active_list = list(self._active_sessions.values())
        await asyncio.gather(
            *(s.terminate(force=False, reason="server_shutdown") for s in active_list),
            return_exceptions=True,
        )
        for s in active_list:
            self._archive_finished_session(s)
        pending_ids = list(self._pending_cleanups.keys())
        await asyncio.gather(
            *(self._clean_pending_tracker(sid, force=False, reason="server_shutdown") for sid in pending_ids),
            return_exceptions=True,
        )
        for tracker in list(self._pending_cleanups.values()):
            tracker.close_handles()
        self._active_sessions.clear()
        self._retained_outputs.clear()
        self._pending_cleanups.clear()

    def _atexit_cleanup(self) -> None:
        for sess in list(self._active_sessions.values()):
            sess.force_kill_sync()
        for tracker in list(self._pending_cleanups.values()):
            tracker.force_kill_sync()
