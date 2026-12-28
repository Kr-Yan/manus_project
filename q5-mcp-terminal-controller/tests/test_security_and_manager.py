"""Integration & security tests for SecurityPolicy, AuditLogger, and SessionManager."""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path

import pytest

from mcp_terminal.errors import MaxSessionsReachedError, WorkspaceViolationError
from mcp_terminal.manager import SessionManager
from mcp_terminal.security import AuditLogger, SecurityConfig, SecurityPolicy


def _is_pid_alive_or_zombie(pid: int) -> tuple[bool, bool]:
    """Return (exists_in_proc, is_zombie) for a Linux PID."""
    stat_path = Path(f"/proc/{pid}/stat")
    if not stat_path.exists():
        return False, False
    try:
        content = stat_path.read_text(encoding="utf-8", errors="ignore")
        # Format: pid (comm) state ...
        rparen = content.rfind(")")
        state = content[rparen + 2 : rparen + 3] if rparen != -1 else "?"
        return True, state == "Z"
    except OSError:
        return False, False


def test_workspace_confinement_blocks_traversal_absolute_and_symlink_escape(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    sub = ws / "app"
    sub.mkdir()
    outside = tmp_path / "outside_secret"
    outside.mkdir()

    # Create a symlink INSIDE workspace pointing OUTSIDE workspace
    evil_link = ws / "escape_link"
    evil_link.symlink_to(outside)

    policy = SecurityPolicy(SecurityConfig(workspace_root=ws))

    # Allowed paths
    assert policy.validate_cwd(None) == ws.resolve()
    assert policy.validate_cwd("app") == sub.resolve()
    assert policy.validate_cwd(str(sub)) == sub.resolve()

    # Blocked paths
    with pytest.raises(WorkspaceViolationError):
        policy.validate_cwd("/etc")
    with pytest.raises(WorkspaceViolationError):
        policy.validate_cwd("../outside_secret")
    with pytest.raises(WorkspaceViolationError):
        policy.validate_cwd("app/../../outside_secret")
    with pytest.raises(WorkspaceViolationError):
        policy.validate_cwd(str(evil_link))
    with pytest.raises(WorkspaceViolationError):
        policy.validate_cwd("escape_link")


@pytest.mark.asyncio
async def test_env_secret_scrubbing_and_audit_redaction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-super-secret-host-key-999")
    monkeypatch.setenv("MY_CUSTOM_SECRET_TOKEN", "tok_host_leak_test_123")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws_host_secret_456")

    audit_file = tmp_path / "audit.jsonl"
    policy = SecurityPolicy(SecurityConfig(workspace_root=tmp_path))
    manager = SessionManager(policy, AuditLogger(log_path=audit_file))

    try:
        sess = await manager.create_session(command="env")
        sid = sess["session_id"]
        # Wait for direct command to finish
        output_parts: list[str] = []
        cursor = 0
        for _ in range(10):
            rd = await manager.read(sid, cursor=cursor, wait_ms=500)
            output_parts.append(rd["output"])
            cursor = rd["next_cursor"]
            if rd["status"] != "running" and rd["unread_bytes"] == 0:
                break
        full_env = "".join(output_parts)
        assert "sk-super-secret-host-key-999" not in full_env
        assert "tok_host_leak_test_123" not in full_env
        assert "aws_host_secret_456" not in full_env
        assert "TERM=xterm-256color" in full_env

        # Test sensitive=True write redaction in audit log
        s2 = await manager.create_session()
        sid2 = s2["session_id"]
        await manager.write(sid2, data="TopSecretPass!789", append_newline=True, sensitive=True)
        await manager.terminate_session(sid2, remove=True)

        audit_text = audit_file.read_text(encoding="utf-8")
        assert "TopSecretPass!789" not in audit_text
        records = [json.loads(line) for line in audit_text.strip().splitlines()]
        write_events = [r for r in records if r["event"] == "session_write"]
        assert len(write_events) == 1
        assert write_events[0]["sensitive"] is True
        assert write_events[0]["payload"] == "[REDACTED]"
    finally:
        await manager.close_all()


@pytest.mark.asyncio
async def test_max_active_sessions_quota_and_closed_retention_separation(tmp_path: Path) -> None:
    policy = SecurityPolicy(SecurityConfig(workspace_root=tmp_path, max_active_sessions=2))
    manager = SessionManager(policy)
    try:
        s1 = await manager.create_session(label="s1")
        s2 = await manager.create_session(label="s2")

        with pytest.raises(MaxSessionsReachedError):
            await manager.create_session(label="s3-blocked")

        # Run a quick output and terminate s1 WITHOUT removing it (retained closed session)
        await manager.run_command(s1["session_id"], "echo LAST_WORDS_42")
        await manager.terminate_session(s1["session_id"], remove=False)

        # Retained closed session must still be readable
        rd = await manager.read(s1["session_id"], cursor=0)
        assert "LAST_WORDS_42" in rd["output"]
        assert rd["status"] == "terminated"

        # Active slot is freed so s3 now succeeds
        s3 = await manager.create_session(label="s3-allowed")
        assert s3["status"] == "running"
        listing = manager.list_sessions(include_closed=True)
        assert listing["active_sessions"] == 2
        assert listing["closed_retained_sessions"] == 1
    finally:
        await manager.close_all()


@pytest.mark.asyncio
async def test_idle_timeout_watchdog_reaps_session_without_zombies(tmp_path: Path) -> None:
    policy = SecurityPolicy(SecurityConfig(workspace_root=tmp_path))
    manager = SessionManager(policy, watchdog_interval_sec=0.15)
    try:
        sess = await manager.create_session(command="sleep 30", idle_timeout_sec=1.0)
        sid = sess["session_id"]
        pid = sess["pid"]
        assert pid is not None

        await asyncio.sleep(1.6)
        status = manager.get_status(sid)
        assert status["status"] == "timed_out"

        exists, is_zombie = _is_pid_alive_or_zombie(pid)
        assert not exists, f"Timed-out PID {pid} still exists (zombie={is_zombie})"
    finally:
        await manager.close_all()


@pytest.mark.asyncio
async def test_process_group_termination_cleans_nested_children_no_zombies(tmp_path: Path) -> None:
    policy = SecurityPolicy(SecurityConfig(workspace_root=tmp_path))
    manager = SessionManager(policy)
    try:
        # Spawn a shell that forks a background child `sleep 60` and prints its PID
        sess = await manager.create_session(
            command="sleep 60 & echo CHILD_PID=$!; wait",
        )
        sid = sess["session_id"]
        leader_pid = sess["pid"]
        assert leader_pid is not None

        rd = await manager.read(sid, cursor=0, wait_ms=2000)
        m = re.search(r"CHILD_PID=(\d+)", rd["output"])
        assert m is not None, f"Did not observe CHILD_PID in output: {rd['output']!r}"
        child_pid = int(m.group(1))

        # Both leader and child should be alive right now
        assert _is_pid_alive_or_zombie(leader_pid)[0] is True
        assert _is_pid_alive_or_zombie(child_pid)[0] is True

        term = await manager.terminate_session(sid, force=False)
        assert term["status"] == "terminated"

        await asyncio.sleep(0.15)
        l_exists, l_zombie = _is_pid_alive_or_zombie(leader_pid)
        c_exists, c_zombie = _is_pid_alive_or_zombie(child_pid)
        assert not l_exists and not l_zombie, f"Leader PID {leader_pid} leaked (zombie={l_zombie})"
        assert not c_exists and not c_zombie, f"Child PID {child_pid} leaked (zombie={c_zombie})"
    finally:
        await manager.close_all()
