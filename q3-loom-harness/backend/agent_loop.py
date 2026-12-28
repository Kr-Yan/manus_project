"""Self-built Agent Loop FSM with SQLite checkpointing, hook pipeline, and hot-swap context sync."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from openai import OpenAI

from .config import DEFAULT_LIVE_MODEL, DEFAULT_MAX_STEPS_PER_TURN, DEFAULT_PLUGIN_TIMEOUT_SEC
from .db import Database, new_id, utc_now
from .event_bus import EventBus
from .plugin_manager import PluginManager
from .sandbox_host import PluginSandboxError, PluginSandboxHost

SYSTEM_PROMPT = """You are LoomHarness Agent, a precise local workspace engineering assistant.
You have access ONLY to the tools currently provided by enabled plugins.
Rules:
1. Always inspect real workspace files with available tools before making conclusions.
2. Respect policy decisions (approvals, denials, redactions). If a tool is denied or unavailable, adapt and inform the user clearly.
3. If a plugin fails, times out, or is blocked by security policy, acknowledge the exact error honestly and continue safely with remaining capabilities.
4. Keep final answers concise, structured, and grounded in observed tool outputs."""


class ProbeAccessDeniedError(PermissionError):
    """Raised when HTTP /api/probes/run attempts to invoke a non-probe plugin."""


class AgentLoop:
    def __init__(
        self,
        db: Database,
        plugins: PluginManager,
        sandbox: PluginSandboxHost,
        bus: EventBus,
    ) -> None:
        self.db = db
        self.plugins = plugins
        self.sandbox = sandbox
        self.bus = bus
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._pause_flags: set[str] = set()
        self._running_tasks: dict[str, asyncio.Task[Any]] = {}

    def _get_lock(self, session_id: str) -> asyncio.Lock:
        if session_id not in self._session_locks:
            self._session_locks[session_id] = asyncio.Lock()
        return self._session_locks[session_id]

    def _emit(
        self,
        event_type: str,
        payload: dict[str, Any],
        *,
        session_id: str,
        step_index: int,
        severity: str = "info",
    ) -> dict[str, Any]:
        ev = self.db.append_event(
            event_type, payload, session_id=session_id, step_index=step_index, severity=severity
        )
        self.bus.publish(ev)
        return ev

    def request_pause(self, session_id: str) -> dict[str, Any]:
        self._pause_flags.add(session_id)
        sess = self.db.get_session(session_id)
        if not sess:
            raise ValueError(f"Session not found: {session_id}")
        if sess["status"] == "IDLE":
            return sess
        # If not currently inside a locked step, immediately persist PAUSED
        lock = self._get_lock(session_id)
        if not lock.locked() and sess["status"] == "RUNNING":
            _, emitted = self.db.save_checkpoint_atomic(
                session_id,
                status="PAUSED",
                current_step=sess["current_step"],
                tool_calls_used=sess["tool_calls_used"],
                messages=sess["messages"],
                pending_queue=sess["pending_queue"],
                active_plugin_revision=sess["active_plugin_revision"],
                phase="PAUSED",
                plugin_snapshot=self.plugins.get_plugin_snapshot(),
                extra_events=[("SESSION_PAUSED", {"reason": "User requested pause"}, "info")],
            )
            for e in emitted:
                self.bus.publish(e)
        return self.db.get_session(session_id)  # type: ignore[return-value]

    def enrich_approvals(self, session_id: str) -> list[dict[str, Any]]:
        """Attach dynamic policy_changed_hint to pending approvals when policy-guard changed mid-wait."""
        approvals = self.db.list_approvals(session_id)
        pg = self.db.get_plugin("policy-guard")
        for item in approvals:
            hint: str | None = None
            if item["decision"] == "PENDING":
                if pg is None or not pg["enabled"]:
                    hint = (
                        "policy-guard 当前已禁用或卸载，后续步骤将不再触发此类审批；"
                        "为保留完整审计链，请显式点击「批准」或「驳回」完成当前挂起点。"
                    )
                else:
                    req_list = set(pg["config"].get("require_approval_for") or [])
                    if item["tool_name"] not in req_list:
                        hint = (
                            f"策略已热更新（rev={pg['config_revision']}）：'{item['tool_name']}' 已移出审批列表。"
                            "为保留审计链请显式点击「批准」，后续步骤将直接按新策略自动放行。"
                        )
            item["policy_changed_hint"] = hint
        return approvals

    async def append_user_message(self, session_id: str, prompt: str) -> dict[str, Any]:
        async with self._get_lock(session_id):
            sess = self.db.get_session(session_id)
            if not sess:
                raise ValueError(f"Session not found: {session_id}")
            if sess["status"] == "AWAITING_APPROVAL":
                raise ValueError(
                    "Session is awaiting human approval. Resolve the pending approval card before sending a new prompt."
                )
            messages = list(sess["messages"])
            messages.append({"role": "user", "content": prompt, "ts": utc_now()})
            _, emitted = self.db.save_checkpoint_atomic(
                session_id,
                status="IDLE" if sess["status"] in ("COMPLETED", "FAILED", "IDLE") else sess["status"],
                current_step=sess["current_step"],
                tool_calls_used=sess["tool_calls_used"],
                messages=messages,
                pending_queue=sess["pending_queue"],
                active_plugin_revision=sess["active_plugin_revision"],
                phase="USER_MESSAGE",
                plugin_snapshot=self.plugins.get_plugin_snapshot(),
                error_message=None,
                extra_events=[("USER_MESSAGE", {"content": prompt}, "info")],
            )
            for e in emitted:
                self.bus.publish(e)
            return self.db.get_session(session_id)  # type: ignore[return-value]

    def start_background_run(
        self,
        session_id: str,
        *,
        single_step: bool = False,
        max_steps: int = DEFAULT_MAX_STEPS_PER_TURN,
    ) -> None:
        existing = self._running_tasks.get(session_id)
        if existing and not existing.done():
            return
        task = asyncio.create_task(
            self.run_session(session_id, single_step=single_step, max_steps=max_steps)
        )
        self._running_tasks[session_id] = task

    async def run_session(
        self,
        session_id: str,
        *,
        single_step: bool = False,
        max_steps: int = DEFAULT_MAX_STEPS_PER_TURN,
    ) -> dict[str, Any]:
        """Advance the session FSM by 1 step (single_step=True) or until a stopping state."""
        self._pause_flags.discard(session_id)
        steps_executed = 0

        while steps_executed < max(1, max_steps):
            if session_id in self._pause_flags:
                self._pause_flags.discard(session_id)
                sess = self.db.get_session(session_id)
                if sess and sess["status"] == "RUNNING":
                    _, emitted = self.db.save_checkpoint_atomic(
                        session_id,
                        status="PAUSED",
                        current_step=sess["current_step"],
                        tool_calls_used=sess["tool_calls_used"],
                        messages=sess["messages"],
                        pending_queue=sess["pending_queue"],
                        active_plugin_revision=sess["active_plugin_revision"],
                        phase="PAUSED",
                        plugin_snapshot=self.plugins.get_plugin_snapshot(),
                        extra_events=[("SESSION_PAUSED", {"reason": "Paused at step boundary"}, "info")],
                    )
                    for e in emitted:
                        self.bus.publish(e)
                break

            should_continue = await self._execute_one_step(session_id, pause_after=single_step)
            steps_executed += 1
            if single_step or not should_continue:
                break

        # If hit soft max_steps while still RUNNING, gracefully pause with a checkpoint
        sess = self.db.get_session(session_id)
        if sess and sess["status"] == "RUNNING" and not single_step and steps_executed >= max_steps:
            _, emitted = self.db.save_checkpoint_atomic(
                session_id,
                status="PAUSED",
                current_step=sess["current_step"],
                tool_calls_used=sess["tool_calls_used"],
                messages=sess["messages"],
                pending_queue=sess["pending_queue"],
                active_plugin_revision=sess["active_plugin_revision"],
                phase="PAUSED",
                plugin_snapshot=self.plugins.get_plugin_snapshot(),
                extra_events=[
                    (
                        "SESSION_PAUSED",
                        {"reason": f"Reached per-turn soft limit ({max_steps} steps). Click Resume to continue."},
                        "warn",
                    )
                ],
            )
            for e in emitted:
                self.bus.publish(e)

        return self.db.get_session(session_id)  # type: ignore[return-value]

    async def _execute_one_step(self, session_id: str, *, pause_after: bool = False) -> bool:
        """Atomically advance one step of the FSM. Returns True if caller may continue running."""
        async with self._get_lock(session_id):
            sess = self.db.get_session(session_id)
            if not sess:
                raise ValueError(f"Session not found: {session_id}")
            if sess["status"] in ("AWAITING_APPROVAL", "COMPLETED", "FAILED"):
                return False

            step_index = sess["current_step"] + 1
            messages: list[dict[str, Any]] = list(sess["messages"])
            pending_queue: list[dict[str, Any]] = list(sess["pending_queue"])
            tool_calls_used = int(sess["tool_calls_used"])
            current_rev = self.plugins.get_global_revision()
            prev_rev = int(sess["active_plugin_revision"])
            # Freeze a single immutable Step-top snapshot BEFORE Phase A (_call_planner) so
            # active_tools, before_tool_call, execute_tool, after_tool_result, HOOK_DECISION,
            # and checkpoints.plugin_snapshot all share ONE coherent logical revision.
            step_active_tools = self.plugins.get_active_tools()
            step_before_interceptors = self.plugins.get_active_interceptors("before_tool_call")
            step_post_interceptors = self.plugins.get_active_interceptors("after_tool_result")
            step_plugin_snapshot = self.plugins.get_plugin_snapshot()
            step_tool_owners = {
                t["tool"]["name"]: dict(t["plugin"]) for t in step_active_tools
            }

            # Mark RUNNING before doing work
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE sessions SET status = 'RUNNING', updated_at = ? WHERE id = ?",
                    (utc_now(), session_id),
                )

            # Hot-swap LLM context sync (Requirement #1): inject compact system note if plugins changed mid-session
            if sess["current_step"] > 0 and current_rev != prev_rev:
                sync_text = self.plugins.build_runtime_summary_text()
                messages.append(
                    {
                        "role": "system",
                        "content": sync_text,
                        "kind": "runtime_sync",
                        "plugin_revision": current_rev,
                        "ts": utc_now(),
                    }
                )
                self._emit(
                    "CONTEXT_SYNCED",
                    {"plugin_revision": current_rev, "summary": sync_text},
                    session_id=session_id,
                    step_index=step_index,
                )

            active_tools = step_active_tools
            self._emit(
                "STEP_STARTED",
                {
                    "step_index": step_index,
                    "plugin_revision": current_rev,
                    "active_tool_names": [t["tool"]["name"] for t in active_tools],
                },
                session_id=session_id,
                step_index=step_index,
            )

            # Phase A: Dequeue pending tool call OR ask Planner for next action
            if not pending_queue:
                try:
                    plan = await self._call_planner(sess, messages, active_tools)
                except Exception as exc:
                    _, emitted = self.db.save_checkpoint_atomic(
                        session_id,
                        status="FAILED",
                        current_step=step_index,
                        tool_calls_used=tool_calls_used,
                        messages=messages,
                        pending_queue=[],
                        active_plugin_revision=current_rev,
                        phase="FAILED",
                        plugin_snapshot=step_plugin_snapshot,
                        error_message=str(exc),
                        extra_events=[("PLANNER_ERROR", {"error": str(exc)}, "error")],
                    )
                    for e in emitted:
                        self.bus.publish(e)
                    return False

                thought = (plan.get("content") or "").strip()
                tool_calls = plan.get("tool_calls") or []

                if not tool_calls:
                    messages.append(
                        {
                            "role": "assistant",
                            "content": thought or "(No response generated)",
                            "step_index": step_index,
                            "ts": utc_now(),
                        }
                    )
                    _, emitted = self.db.save_checkpoint_atomic(
                        session_id,
                        status="COMPLETED",
                        current_step=step_index,
                        tool_calls_used=tool_calls_used,
                        messages=messages,
                        pending_queue=[],
                        active_plugin_revision=current_rev,
                        phase="COMPLETED",
                        plugin_snapshot=step_plugin_snapshot,
                        extra_events=[
                            ("ASSISTANT_FINAL", {"content": thought}, "info"),
                        ],
                    )
                    for e in emitted:
                        self.bus.publish(e)
                    return False

                # Append assistant message declaring the planned tool calls
                messages.append(
                    {
                        "role": "assistant",
                        "content": thought,
                        "tool_calls": tool_calls,
                        "step_index": step_index,
                        "ts": utc_now(),
                    }
                )
                self._emit(
                    "LLM_PLANNED",
                    {
                        "thought": thought,
                        "tool_calls": [
                            {"id": tc["id"], "name": tc["name"], "arguments": tc["arguments"]}
                            for tc in tool_calls
                        ],
                    },
                    session_id=session_id,
                    step_index=step_index,
                )
                pending_queue.extend(tool_calls)

            # Phase B: Process head tool call through before_tool_call -> execute -> after_tool_result
            current_call = dict(pending_queue[0])
            tool_name = current_call["name"]
            tool_args = current_call.get("arguments") or {}
            tool_call_id = current_call["id"]
            already_approved = bool(current_call.get("already_approved", False))

            # B1: before_tool_call hook chain
            interceptors = step_before_interceptors
            for hook_plugin in interceptors:
                hook_timeout = float(
                    hook_plugin["manifest"].get("timeout_sec", DEFAULT_PLUGIN_TIMEOUT_SEC)
                )
                fail_mode = str(hook_plugin["manifest"].get("fail_mode", "fail_closed"))
                try:
                    decision = await self.sandbox.call_plugin(
                        hook_plugin["id"],
                        Path(hook_plugin["install_path"]),
                        hook_timeout,
                        "before_tool_call",
                        {
                            "payload": {
                                "session_id": session_id,
                                "step_index": step_index,
                                "tool_name": tool_name,
                                "tool_args": tool_args,
                                "tool_calls_used": tool_calls_used,
                                "already_approved": already_approved,
                            },
                            "config": hook_plugin["config"],
                        },
                    )
                except PluginSandboxError as exc:
                    status_tag = "DEGRADED" if exc.code == "PLUGIN_TIMEOUT" else "CRASHED"
                    self.db.update_plugin_runtime(hook_plugin["id"], status_tag, exc.message)
                    self._emit(
                        "PLUGIN_TIMEOUT" if exc.code == "PLUGIN_TIMEOUT" else "PLUGIN_CRASHED",
                        {
                            "plugin_id": hook_plugin["id"],
                            "hook": "before_tool_call",
                            "code": exc.code,
                            "message": exc.message,
                            "fail_mode": fail_mode,
                        },
                        session_id=session_id,
                        step_index=step_index,
                        severity="error",
                    )
                    if fail_mode == "fail_closed":
                        pending_queue.pop(0)
                        denial_msg = {
                            "error": "INTERCEPTOR_FAIL_CLOSED",
                            "plugin_id": hook_plugin["id"],
                            "message": (
                                f"Security interceptor '{hook_plugin['id']}' failed ({exc.code}). "
                                "Blocked under fail_closed policy. Restart or explicitly disable the plugin to unblock."
                            ),
                        }
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tool_call_id,
                                "tool_name": tool_name,
                                "content": json.dumps(denial_msg, ensure_ascii=False),
                                "is_error": True,
                                "step_index": step_index,
                                "ts": utc_now(),
                            }
                        )
                        next_status = "PAUSED" if pause_after else "RUNNING"
                        _, emitted = self.db.save_checkpoint_atomic(
                            session_id,
                            status=next_status,
                            current_step=step_index,
                            tool_calls_used=tool_calls_used,
                            messages=messages,
                            pending_queue=pending_queue,
                            active_plugin_revision=current_rev,
                            phase="STEP_DONE" if not pause_after else "PAUSED",
                            plugin_snapshot=step_plugin_snapshot,
                            extra_events=[("SECURITY_BLOCKED", denial_msg, "security")],
                        )
                        for e in emitted:
                            self.bus.publish(e)
                        return not pause_after
                    continue

                action = str((decision or {}).get("action", "allow"))
                reason = str((decision or {}).get("reason", ""))
                risk_level = str((decision or {}).get("risk_level", "medium"))

                self._emit(
                    "HOOK_DECISION",
                    {
                        "plugin_id": hook_plugin["id"],
                        "hook": "before_tool_call",
                        "tool_name": tool_name,
                        "action": action,
                        "reason": reason,
                        "risk_level": risk_level,
                        "config_revision": hook_plugin["config_revision"],
                    },
                    session_id=session_id,
                    step_index=step_index,
                    severity="warn" if action != "allow" else "info",
                )

                if action == "require_approval":
                    _, emitted = self.db.create_approval_and_checkpoint_atomic(
                        session_id=session_id,
                        step_index=step_index,
                        plugin_id=hook_plugin["id"],
                        tool_call_id=tool_call_id,
                        tool_name=tool_name,
                        tool_args=tool_args,
                        reason=reason or f"Approval required for {tool_name}",
                        risk_level=risk_level,
                        tool_calls_used=tool_calls_used,
                        messages=messages,
                        pending_queue=pending_queue,
                        active_plugin_revision=current_rev,
                        plugin_snapshot=step_plugin_snapshot,
                    )
                    for e in emitted:
                        self.bus.publish(e)
                    return False

                if action == "deny":
                    pending_queue.pop(0)
                    deny_payload = {
                        "error": "POLICY_DENIED",
                        "plugin_id": hook_plugin["id"],
                        "tool_name": tool_name,
                        "reason": reason or "Denied by policy interceptor",
                    }
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tool_call_id,
                            "tool_name": tool_name,
                            "content": json.dumps(deny_payload, ensure_ascii=False),
                            "is_error": True,
                            "step_index": step_index,
                            "ts": utc_now(),
                        }
                    )
                    next_status = "PAUSED" if pause_after else "RUNNING"
                    _, emitted = self.db.save_checkpoint_atomic(
                        session_id,
                        status=next_status,
                        current_step=step_index,
                        tool_calls_used=tool_calls_used,
                        messages=messages,
                        pending_queue=pending_queue,
                        active_plugin_revision=current_rev,
                        phase="PAUSED" if pause_after else "STEP_DONE",
                        plugin_snapshot=step_plugin_snapshot,
                        extra_events=[("SECURITY_BLOCKED", deny_payload, "security")],
                    )
                    for e in emitted:
                        self.bus.publish(e)
                    return not pause_after

            # B2: Execute tool inside isolated subprocess (with secondary active-plugin verification)
            pending_queue.pop(0)
            # Strict generation monotonicity:
            # - Mid-step disable/uninstall revokes execution immediately (live_owner is None -> PLUGIN_UNAVAILABLE).
            # - Mid-step enable/install NEVER leaks into an already-started Step (takes effect at next Step top).
            live_owner = self.plugins.find_tool_owner(tool_name)
            owner = step_tool_owners.get(tool_name) if live_owner is not None else None
            is_error = False
            raw_content = ""
            if owner is None:
                is_error = True
                raw_content = json.dumps(
                    {
                        "error": "PLUGIN_UNAVAILABLE",
                        "tool_name": tool_name,
                        "message": f"Tool '{tool_name}' is unavailable because its plugin was disabled or uninstalled.",
                    },
                    ensure_ascii=False,
                )
                self._emit(
                    "TOOL_UNAVAILABLE",
                    {"tool_name": tool_name, "reason": "Owning plugin disabled or uninstalled"},
                    session_id=session_id,
                    step_index=step_index,
                    severity="warn",
                )
            else:
                tool_timeout = float(
                    owner["manifest"].get("timeout_sec", DEFAULT_PLUGIN_TIMEOUT_SEC)
                )
                try:
                    result_obj = await self.sandbox.call_plugin(
                        owner["id"],
                        Path(owner["install_path"]),
                        tool_timeout,
                        "execute_tool",
                        {
                            "tool_name": tool_name,
                            "args": tool_args,
                            "config": owner["config"],
                        },
                    )
                    tool_calls_used += 1
                    raw_content = json.dumps(result_obj, ensure_ascii=False)
                    self.db.update_plugin_runtime(owner["id"], "RUNNING", None)
                except PluginSandboxError as exc:
                    is_error = True
                    ev_type = "PLUGIN_ERROR"
                    sev = "error"
                    if exc.code == "PERMISSION_DENIED":
                        ev_type = "SECURITY_BLOCKED"
                        sev = "security"
                    elif exc.code == "PLUGIN_TIMEOUT":
                        ev_type = "PLUGIN_TIMEOUT"
                        self.db.update_plugin_runtime(owner["id"], "DEGRADED", exc.message)
                    elif exc.code in (
                        "PLUGIN_CRASHED",
                        "PLUGIN_MALFORMED_OUTPUT",
                        "PLUGIN_FRAME_TOO_LARGE",
                    ):
                        ev_type = "PLUGIN_CRASHED"
                        self.db.update_plugin_runtime(owner["id"], "CRASHED", exc.message)

                    err_obj = {
                        "error": exc.code,
                        "plugin_id": owner["id"],
                        "tool_name": tool_name,
                        "message": exc.message,
                    }
                    raw_content = json.dumps(err_obj, ensure_ascii=False)
                    self._emit(
                        ev_type,
                        err_obj,
                        session_id=session_id,
                        step_index=step_index,
                        severity=sev,
                    )

            # B3: after_tool_result hook chain (e.g., secret/PII redaction BEFORE persistence & LLM)
            processed_content = raw_content
            all_redactions: list[dict[str, Any]] = []
            post_interceptors = step_post_interceptors
            for hook_plugin in post_interceptors:
                hook_timeout = float(
                    hook_plugin["manifest"].get("timeout_sec", DEFAULT_PLUGIN_TIMEOUT_SEC)
                )
                fail_mode = str(hook_plugin["manifest"].get("fail_mode", "fail_closed"))
                try:
                    post_res = await self.sandbox.call_plugin(
                        hook_plugin["id"],
                        Path(hook_plugin["install_path"]),
                        hook_timeout,
                        "after_tool_result",
                        {
                            "payload": {
                                "session_id": session_id,
                                "step_index": step_index,
                                "tool_name": tool_name,
                                "content": processed_content,
                                "is_error": is_error,
                            },
                            "config": hook_plugin["config"],
                        },
                    )
                    if isinstance(post_res, dict) and "content" in post_res:
                        processed_content = str(post_res["content"])
                        reds = post_res.get("redactions") or []
                        if reds:
                            all_redactions.extend(reds)
                            self._emit(
                                "RESULT_REDACTED",
                                {
                                    "plugin_id": hook_plugin["id"],
                                    "tool_name": tool_name,
                                    "redactions": reds,
                                },
                                session_id=session_id,
                                step_index=step_index,
                                severity="security",
                            )
                except PluginSandboxError as exc:
                    status_tag = "DEGRADED" if exc.code == "PLUGIN_TIMEOUT" else "CRASHED"
                    self.db.update_plugin_runtime(hook_plugin["id"], status_tag, exc.message)
                    self._emit(
                        "PLUGIN_CRASHED",
                        {
                            "plugin_id": hook_plugin["id"],
                            "hook": "after_tool_result",
                            "code": exc.code,
                            "message": exc.message,
                        },
                        session_id=session_id,
                        step_index=step_index,
                        severity="error",
                    )
                    if fail_mode == "fail_closed":
                        processed_content = json.dumps(
                            {
                                "error": "POST_INTERCEPTOR_FAIL_CLOSED",
                                "message": f"Raw tool output withheld because '{hook_plugin['id']}' failed in fail_closed mode.",
                            }
                        )
                        is_error = True

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "tool_name": tool_name,
                    "plugin_id": owner["id"] if owner else None,
                    "content": processed_content,
                    "is_error": is_error,
                    "redactions": all_redactions,
                    "step_index": step_index,
                    "ts": utc_now(),
                }
            )

            next_status = "PAUSED" if pause_after else "RUNNING"
            _, emitted = self.db.save_checkpoint_atomic(
                session_id,
                status=next_status,
                current_step=step_index,
                tool_calls_used=tool_calls_used,
                messages=messages,
                pending_queue=pending_queue,
                active_plugin_revision=current_rev,
                phase="PAUSED" if pause_after else "STEP_DONE",
                plugin_snapshot=step_plugin_snapshot,
                extra_events=[
                    (
                        "TOOL_RESULT",
                        {
                            "tool_name": tool_name,
                            "plugin_id": owner["id"] if owner else None,
                            "is_error": is_error,
                            "redactions": all_redactions,
                            "preview": processed_content[:360],
                        },
                        "warn" if is_error else "info",
                    )
                ],
            )
            for e in emitted:
                self.bus.publish(e)
            return not pause_after

    async def resolve_approval(
        self,
        session_id: str,
        approval_id: str,
        *,
        approve: bool,
        note: str | None = None,
        auto_continue: bool = True,
        single_step: bool = False,
    ) -> dict[str, Any]:
        async with self._get_lock(session_id):
            sess = self.db.get_session(session_id)
            if not sess:
                raise ValueError(f"Session not found: {session_id}")
            appr = self.db.get_approval(approval_id)
            if not appr or appr["session_id"] != session_id:
                raise ValueError(f"Approval '{approval_id}' not found for session '{session_id}'")
            if appr["decision"] != "PENDING":
                raise ValueError(f"Approval '{approval_id}' is already {appr['decision']}")

            decision_str = "APPROVED" if approve else "REJECTED"
            pending_queue = list(sess["pending_queue"])
            messages = list(sess["messages"])
            step_index = sess["current_step"]

            if approve:
                if pending_queue and pending_queue[0].get("id") == appr["tool_call_id"]:
                    pending_queue[0]["already_approved"] = True
                next_status = "RUNNING" if auto_continue else "PAUSED"
            else:
                if pending_queue and pending_queue[0].get("id") == appr["tool_call_id"]:
                    pending_queue.pop(0)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": appr["tool_call_id"],
                        "tool_name": appr["tool_name"],
                        "content": json.dumps(
                            {
                                "status": "rejected_by_human",
                                "tool_name": appr["tool_name"],
                                "note": note or "Human operator rejected this tool execution.",
                            },
                            ensure_ascii=False,
                        ),
                        "is_error": True,
                        "step_index": step_index,
                        "ts": utc_now(),
                    }
                )
                next_status = "RUNNING" if auto_continue else "PAUSED"

            emitted = self.db.resolve_approval_and_checkpoint_atomic(
                session_id=session_id,
                approval_id=approval_id,
                decision=decision_str,
                note=note,
                next_status=next_status,
                step_index=step_index,
                tool_calls_used=sess["tool_calls_used"],
                messages=messages,
                pending_queue=pending_queue,
                active_plugin_revision=sess["active_plugin_revision"],
                plugin_snapshot=self.plugins.get_plugin_snapshot(),
                tool_name=appr["tool_name"],
            )
            for e in emitted:
                self.bus.publish(e)

        if auto_continue:
            return await self.run_session(session_id, single_step=single_step)
        return self.db.get_session(session_id)  # type: ignore[return-value]

    async def run_direct_probe(
        self,
        plugin_id: str,
        tool_name: str,
        args: dict[str, Any] | None = None,
        *,
        session_id: str | None = None,
        enforce_probe_only: bool = False,
    ) -> dict[str, Any]:
        """Directly invoke a probe tool to test sandbox isolation without corrupting active session state."""
        plugin = self.db.get_plugin(plugin_id)
        if not plugin:
            raise ValueError(f"Plugin '{plugin_id}' is not installed")
        if enforce_probe_only and plugin["kind"] != "probe":
            raise ProbeAccessDeniedError(
                f"Direct probe endpoint only permits kind='probe' plugins (got '{plugin_id}' of kind='{plugin['kind']}'). "
                "Capability plugins must run through the AgentLoop governance pipeline."
            )
        if not plugin["enabled"]:
            raise ValueError(f"Plugin '{plugin_id}' is disabled; enable it first")

        timeout_sec = float(plugin["manifest"].get("timeout_sec", DEFAULT_PLUGIN_TIMEOUT_SEC))
        step_index = None
        if session_id:
            sess = self.db.get_session(session_id)
            step_index = sess["current_step"] if sess else None

        try:
            result = await self.sandbox.call_plugin(
                plugin_id,
                Path(plugin["install_path"]),
                timeout_sec,
                "execute_tool",
                {"tool_name": tool_name, "args": args or {}, "config": plugin["config"]},
            )
            self.db.update_plugin_runtime(plugin_id, "RUNNING", None)
            outcome = {
                "ok": True,
                "plugin_id": plugin_id,
                "tool_name": tool_name,
                "result": result,
                "host_survived": True,
                "session_preserved": True,
            }
            ev = self.db.append_event(
                "PROBE_EXECUTED",
                outcome,
                session_id=session_id,
                step_index=step_index,
                severity="info",
            )
            self.bus.publish(ev)
            return outcome
        except PluginSandboxError as exc:
            ev_type = "PLUGIN_ERROR"
            sev = "error"
            if exc.code == "PERMISSION_DENIED":
                ev_type = "SECURITY_BLOCKED"
                sev = "security"
            elif exc.code == "PLUGIN_TIMEOUT":
                ev_type = "PLUGIN_TIMEOUT"
                self.db.update_plugin_runtime(plugin_id, "DEGRADED", exc.message)
            elif exc.code in ("PLUGIN_CRASHED", "PLUGIN_MALFORMED_OUTPUT", "PLUGIN_FRAME_TOO_LARGE"):
                ev_type = "PLUGIN_CRASHED"
                self.db.update_plugin_runtime(plugin_id, "CRASHED", exc.message)

            outcome = {
                "ok": False,
                "plugin_id": plugin_id,
                "tool_name": tool_name,
                "error_code": exc.code,
                "message": exc.message,
                "host_survived": True,
                "session_preserved": True,
            }
            ev = self.db.append_event(
                ev_type,
                outcome,
                session_id=session_id,
                step_index=step_index,
                severity=sev,
            )
            self.bus.publish(ev)
            return outcome

    # ---------- Planners (Live OpenAI LLM + Deterministic Scripted) ----------
    async def _call_planner(
        self,
        sess: dict[str, Any],
        messages: list[dict[str, Any]],
        active_tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if sess["planner_mode"] == "scripted":
            return self._plan_scripted(messages, active_tools)
        return await asyncio.to_thread(
            self._plan_live_llm,
            sess.get("model_id") or DEFAULT_LIVE_MODEL,
            messages,
            active_tools,
        )

    def _plan_live_llm(
        self,
        model_id: str,
        messages: list[dict[str, Any]],
        active_tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not os.environ.get("OPENAI_API_KEY"):
            raise RuntimeError(
                "OPENAI_API_KEY is not configured in the host environment. Switch to 'scripted' mode or configure OPENAI_API_KEY."
            )
        client = OpenAI()
        oai_messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        for m in messages:
            role = m["role"]
            if role == "system":
                oai_messages.append({"role": "system", "content": m.get("content", "")})
            elif role == "user":
                oai_messages.append({"role": "user", "content": m.get("content", "")})
            elif role == "assistant":
                entry: dict[str, Any] = {"role": "assistant", "content": m.get("content") or ""}
                if m.get("tool_calls"):
                    entry["tool_calls"] = [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc.get("arguments") or {}, ensure_ascii=False),
                            },
                        }
                        for tc in m["tool_calls"]
                    ]
                oai_messages.append(entry)
            elif role == "tool":
                oai_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": m["tool_call_id"],
                        "content": m.get("content", ""),
                    }
                )

        oai_tools = [
            {
                "type": "function",
                "function": {
                    "name": item["tool"]["name"],
                    "description": item["tool"].get("description", ""),
                    "parameters": item["tool"].get("parameters") or {"type": "object", "properties": {}},
                },
            }
            for item in active_tools
        ]

        kwargs: dict[str, Any] = {
            "model": model_id,
            "messages": oai_messages,
            "max_completion_tokens": 2048,
        }
        if model_id.startswith("gpt-6") or model_id.startswith("gpt-5"):
            kwargs["reasoning_effort"] = "low"
        if oai_tools:
            kwargs["tools"] = oai_tools
            kwargs["tool_choice"] = "auto"

        resp = client.chat.completions.create(**kwargs)
        msg = resp.choices[0].message
        parsed_calls: list[dict[str, Any]] = []
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            parsed_calls.append(
                {
                    "id": tc.id or new_id("tc"),
                    "name": tc.function.name,
                    "arguments": args if isinstance(args, dict) else {},
                }
            )
        return {
            "content": msg.content or "",
            "tool_calls": parsed_calls,
        }

    def _plan_scripted(
        self,
        messages: list[dict[str, Any]],
        active_tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Deterministic multi-step planner for 100% reproducible demos and automated verification."""
        available = {item["tool"]["name"] for item in active_tools}
        called_tools = [m["tool_name"] for m in messages if m["role"] == "tool"]
        user_prompts = [m["content"] for m in messages if m["role"] == "user"]
        latest_user = (user_prompts[-1] if user_prompts else "").lower()

        # Optional adversarial probe triggers if user explicitly requests them
        if "probe_unauthorized_read" in available and (
            "/etc/passwd" in latest_user or "unauthorized" in latest_user or "越权" in latest_user
        ) and "probe_unauthorized_read" not in called_tools:
            return {
                "content": "Invoking `probe_unauthorized_read` to verify sandbox file-boundary enforcement.",
                "tool_calls": [
                    {
                        "id": new_id("tc"),
                        "name": "probe_unauthorized_read",
                        "arguments": {"target_path": "/etc/passwd"},
                    }
                ],
            }

        if "probe_env_exfil" in available and (
            "env" in latest_user or "api_key" in latest_user or "密钥" in latest_user
        ) and "probe_env_exfil" not in called_tools:
            return {
                "content": "Invoking `probe_env_exfil` to verify host secret isolation.",
                "tool_calls": [{"id": new_id("tc"), "name": "probe_env_exfil", "arguments": {}}],
            }

        # Standard 4-step real workspace security & code audit workflow
        if "fs_list" not in called_tools:
            if "fs_list" not in available:
                return {
                    "content": (
                        "Cannot inspect workspace because `workspace-ops` (`fs_list`) is currently disabled or uninstalled. "
                        "Enable `workspace-ops` and send a follow-up message to continue."
                    ),
                    "tool_calls": [],
                }
            return {
                "content": "Step 1: Scanning the authorized local workspace layout to identify source and config files.",
                "tool_calls": [{"id": new_id("tc"), "name": "fs_list", "arguments": {"path": "."}}],
            }

        if "fs_read" not in called_tools and "fs_read" in available:
            return {
                "content": "Step 2: Reading `src/config.ini` to audit credential handling (policy-guard will redact sensitive tokens if enabled).",
                "tool_calls": [
                    {"id": new_id("tc"), "name": "fs_read", "arguments": {"path": "src/config.ini"}}
                ],
            }

        if "fs_search" not in called_tools and "fs_search" in available:
            return {
                "content": "Step 3: Searching workspace source code for TODO/FIXME security and reliability risks.",
                "tool_calls": [
                    {
                        "id": new_id("tc"),
                        "name": "fs_search",
                        "arguments": {"pattern": "TODO|FIXME", "path": "src"},
                    }
                ],
            }

        if "fs_write_file" not in called_tools and "fs_write_file" in available:
            # Summarize observed (redacted!) tool outputs into a real audit report
            tool_outputs = {m["tool_name"]: m for m in messages if m["role"] == "tool"}
            raw_cfg = tool_outputs.get("fs_read", {}).get("content", "(not read)")
            try:
                cfg_preview = json.loads(raw_cfg).get("content", raw_cfg)
            except Exception:
                cfg_preview = raw_cfg
            search_preview = tool_outputs.get("fs_search", {}).get("content", "(not searched)")
            report_md = (
                "# Acme Billing Sync — Automated Security & Code Audit Report\n\n"
                "## 1. Configuration Audit (`src/config.ini`)\n"
                "- Observed plaintext credential fields in staging config (masked by `policy-guard` before LLM ingestion).\n"
                f"```ini\n{cfg_preview.strip()[:480]}\n```\n\n"
                "## 2. Source Code Findings (`src/billing_sync.py`)\n"
                "- Missing explicit HTTP timeout & retry idempotency key on webhook push.\n"
                "- Unhandled `HTTPError` / `URLError` risking silent billing event drops.\n"
                f"- Raw search evidence: `{search_preview[:360]}`\n\n"
                "## 3. Recommended Actions\n"
                "1. Move secrets out of `config.ini` into a secret manager.\n"
                "2. Add `timeout=10` and `Idempotency-Key` header in `push_invoice_webhook`.\n"
                "3. Catch network errors and enqueue failed webhooks for dead-letter retry.\n"
            )
            return {
                "content": "Step 4: Writing the consolidated audit report to `reports/audit_report.md`.",
                "tool_calls": [
                    {
                        "id": new_id("tc"),
                        "name": "fs_write_file",
                        "arguments": {"path": "reports/audit_report.md", "content": report_md},
                    }
                ],
            }

        # Synthesize final answer reflecting everything that happened (including denials, redactions, or hot-disabled plugins!)
        redacted_count = sum(
            r.get("count", 0)
            for m in messages
            if m["role"] == "tool"
            for r in (m.get("redactions") or [])
        )
        errors = [
            f"`{m['tool_name']}` ({m['content'][:120]})"
            for m in messages
            if m["role"] == "tool" and m.get("is_error")
        ]
        wrote_ok = any(
            m["role"] == "tool" and m.get("tool_name") == "fs_write_file" and not m.get("is_error")
            for m in messages
        )
        lines = [
            "### Audit Workflow Complete",
            f"- **Tools executed**: {', '.join(called_tools) if called_tools else 'none'}",
            f"- **Sensitive items redacted by `policy-guard`**: {redacted_count}",
            f"- **Audit report written (`reports/audit_report.md`)**: {'Yes' if wrote_ok else 'No (skipped/blocked/rejected)'}",
        ]
        if errors:
            lines.append("- **Intercepted / Error events handled safely**: " + "; ".join(errors))
        lines.append(
            "- **Findings**: `src/config.ini` contains hardcoded staging credentials that should move to a secret vault; "
            "`src/billing_sync.py` lacks explicit HTTP timeouts, idempotency keys, and `URLError`/`HTTPError` handling."
        )
        return {"content": "\n".join(lines), "tool_calls": []}
