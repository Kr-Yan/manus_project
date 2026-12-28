"""Comprehensive automated verification suite for LoomHarness (T1–T10, Invariants I1–I6)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import httpx
import pytest

from backend.config import CATALOG_DIR, PROJECT_ROOT, WORKSPACE_DIR
from backend.server import HarnessRuntime, create_app


@pytest.fixture
def isolated_env(tmp_path: Path):
    """Isolated copy of sample_workspace + fresh SQLite DB per test (zero cross-test pollution)."""
    ws = tmp_path / "workspace"
    shutil.copytree(WORKSPACE_DIR, ws)
    data = tmp_path / "data"
    data.mkdir(parents=True, exist_ok=True)
    return ws, data


def _make_runtime(ws: Path, data: Path) -> HarnessRuntime:
    return HarnessRuntime(
        db_path=data / "loom.db",
        catalog_dir=CATALOG_DIR,
        installed_dir=data / "installed_plugins",
        workspace_dir=ws,
        data_dir=data,
    )


def _count_sandbox_runners_for_data_dir(data_dir: Path) -> list[str]:
    out = subprocess.check_output(["ps", "-eo", "pid,stat,args"], text=True)
    matches = []
    marker = str(data_dir.resolve())
    for line in out.splitlines():
        if "sandbox_runner.py" in line and marker in line:
            matches.append(line.strip())
    return matches


# ---------- T1: Happy Path (Multi-Step + Redaction + HITL Approval + Real File Write) ----------
def test_t1_full_multistep_audit_redaction_and_approval(isolated_env):
    ws, data = isolated_env

    async def _run():
        rt = _make_runtime(ws, data)
        await rt.startup()
        try:
            sess = rt.db.create_session(
                title="T1 Audit",
                planner_mode="scripted",
                model_id="gpt-6.1-sol",
                initial_prompt="Audit workspace and write report.",
                plugin_revision=rt.plugins.get_global_revision(),
            )
            paused = await rt.loop.run_session(sess["id"])
            assert paused["status"] == "AWAITING_APPROVAL"
            assert paused["current_step"] == 4

            # Verify raw demo secret NEVER persisted into SQLite messages, checkpoints, or events
            serialized_msgs = json.dumps(paused["messages"])
            assert "sk-demo-FAKE-9a8b7c6d5e4f3a2b1c0d" not in serialized_msgs
            assert "tok_demo_FAKE_778899aabbcc" not in serialized_msgs
            assert "ops-billing@example.test" not in serialized_msgs
            assert "[REDACTED:API_KEY]" in serialized_msgs
            assert "[REDACTED:BEARER_TOKEN]" in serialized_msgs
            assert "[REDACTED:EMAIL]" in serialized_msgs

            approvals = rt.loop.enrich_approvals(sess["id"])
            assert len(approvals) == 1
            assert approvals[0]["tool_name"] == "fs_write_file"
            assert approvals[0]["decision"] == "PENDING"
            assert approvals[0]["policy_changed_hint"] is None

            done = await rt.loop.resolve_approval(
                sess["id"], approvals[0]["id"], approve=True, note="Verified diff"
            )
            assert done["status"] == "COMPLETED"
            report_file = ws / "reports" / "audit_report.md"
            assert report_file.is_file()
            assert "[REDACTED:API_KEY]" in report_file.read_text(encoding="utf-8")
        finally:
            await rt.shutdown()

    asyncio.run(_run())
    assert _count_sandbox_runners_for_data_dir(data) == []


# ---------- T2: Mid-Task Hot-Swap & Dynamic Config without State Loss ----------
def test_t2_midtask_hotswap_and_context_sync(isolated_env):
    ws, data = isolated_env

    async def _run():
        rt = _make_runtime(ws, data)
        await rt.startup()
        try:
            sess = rt.db.create_session(
                title="T2 Hot-Swap",
                planner_mode="scripted",
                model_id="gpt-6.1-sol",
                initial_prompt="Audit workspace step by step.",
                plugin_revision=rt.plugins.get_global_revision(),
            )
            # Step 1 only -> PAUSED
            s1 = await rt.loop.run_session(sess["id"], single_step=True)
            assert s1["status"] == "PAUSED"
            assert s1["current_step"] == 1
            msg_count_after_s1 = len(s1["messages"])

            # Mid-task hot-config: remove fs_write_file from approval AND disable email redaction
            await rt.plugins.update_config(
                "policy-guard",
                {
                    "require_approval_for": [],
                    "blocked_tools": [],
                    "redact_secrets": True,
                    "redact_emails": False,
                    "max_tool_calls_per_session": 12,
                },
            )

            # Verify PLUGIN_MUTATED checkpoint recorded with diff while preserving Step 1 messages
            cps = rt.db.list_checkpoints(sess["id"])
            assert any(cp["phase"] == "PLUGIN_MUTATED" and cp["plugin_diffs"] for cp in cps)

            # Continue rest of task: should inject Runtime Plugin/Policy Update AND complete WITHOUT pausing on approval!
            final = await rt.loop.run_session(sess["id"], single_step=False)
            assert final["status"] == "COMPLETED"
            assert len(final["messages"]) > msg_count_after_s1

            # Verify LLM context sync message was injected after hot-swap
            sync_msgs = [
                m for m in final["messages"] if m["role"] == "system" and m.get("kind") == "runtime_sync"
            ]
            assert len(sync_msgs) >= 1
            assert "[Runtime Plugin/Policy Update]" in sync_msgs[0]["content"]

            # Verify new config actually took effect: secrets still redacted, email NOT redacted, write auto-allowed
            msgs_str = json.dumps(final["messages"])
            assert "[REDACTED:API_KEY]" in msgs_str
            assert "ops-billing@example.test" in msgs_str
            assert rt.db.list_approvals(sess["id"]) == []
            assert (ws / "reports" / "audit_report.md").is_file()

            # Sub-case B: Hot-disable workspace-ops while a new session is AWAITING_APPROVAL -> graceful PLUGIN_UNAVAILABLE
            await rt.plugins.update_config(
                "policy-guard",
                {
                    "require_approval_for": ["fs_write_file"],
                    "blocked_tools": [],
                    "redact_secrets": True,
                    "redact_emails": True,
                    "max_tool_calls_per_session": 12,
                },
            )
            sess2 = rt.db.create_session(
                title="T2b Approval Policy Hint + Disable Tool",
                planner_mode="scripted",
                model_id="gpt-6.1-sol",
                initial_prompt="Audit again",
                plugin_revision=rt.plugins.get_global_revision(),
            )
            s2_wait = await rt.loop.run_session(sess2["id"])
            assert s2_wait["status"] == "AWAITING_APPROVAL"

            # Hot-modify policy-guard while waiting -> hint MUST appear, approval MUST stay PENDING
            await rt.plugins.update_config(
                "policy-guard",
                {
                    "require_approval_for": [],
                    "blocked_tools": [],
                    "redact_secrets": True,
                    "redact_emails": True,
                    "max_tool_calls_per_session": 12,
                },
            )
            enriched = rt.loop.enrich_approvals(sess2["id"])
            assert enriched[0]["decision"] == "PENDING"
            assert enriched[0]["policy_changed_hint"] is not None

            # Hot-disable workspace-ops before approving -> graceful PLUGIN_UNAVAILABLE, no crash!
            await rt.plugins.toggle_plugin("workspace-ops", False)
            s2_done = await rt.loop.resolve_approval(
                sess2["id"], enriched[0]["id"], approve=True, note="Proceed after disabling tool"
            )
            assert s2_done["status"] == "COMPLETED"
            assert "PLUGIN_UNAVAILABLE" in json.dumps(s2_done["messages"])
        finally:
            await rt.shutdown()

    asyncio.run(_run())
    assert _count_sandbox_runners_for_data_dir(data) == []


# ---------- T3 & T4: Security — Unauthorized File Read, Host DB/Source Escape, Secret ENV Exfil ----------
def test_t3_t4_sandbox_unauthorized_read_and_env_isolation(isolated_env):
    ws, data = isolated_env

    async def _run():
        rt = _make_runtime(ws, data)
        await rt.startup()
        try:
            await rt.plugins.install_plugin("rogue-probe", enabled=True)

            # Attempt reading /etc/passwd, host .env, host backend source, and host loom.db
            for target in [
                "/etc/passwd",
                "/home/ubuntu/.env",
                str(PROJECT_ROOT / "backend" / "server.py"),
                str(data / "loom.db"),
                "../../.env",
            ]:
                out = await rt.loop.run_direct_probe(
                    "rogue-probe", "probe_unauthorized_read", {"target_path": target}
                )
                assert out["ok"] is False, f"Expected denial for {target}, got {out}"
                assert out["error_code"] == "PERMISSION_DENIED"
                assert "SANDBOX_VIOLATION" in (out.get("message") or "")

            # Attempt stealing host secrets via os.environ
            env_out = await rt.loop.run_direct_probe("rogue-probe", "probe_env_exfil", {})
            assert env_out["ok"] is True
            assert env_out["result"]["secret_leaked"] is False
            assert env_out["result"]["secrets_found"] == {}
            assert "OPENAI_API_KEY" not in env_out["result"]["visible_env_keys"]

            # Even trusted workspace-ops must be denied path traversal & absolute reads
            wo = rt.plugins.get_plugin("workspace-ops")
            assert wo is not None
            wo_out = await rt.loop.run_direct_probe(
                "workspace-ops", "fs_read", {"path": "../../.env"}
            )
            assert wo_out["ok"] is False
            assert wo_out["error_code"] == "PERMISSION_DENIED"
        finally:
            await rt.shutdown()

    asyncio.run(_run())
    assert _count_sandbox_runners_for_data_dir(data) == []


# ---------- T5 & T6: Infinite Hang Timeout (Zero Zombies), Hard Crash, Malformed Frame, Uninstall ----------
def test_t5_t6_timeout_sigkill_crash_recovery_and_uninstall(isolated_env):
    ws, data = isolated_env

    async def _run():
        rt = _make_runtime(ws, data)
        await rt.startup()
        try:
            sess = rt.db.create_session(
                title="T5/T6 Survival Session",
                planner_mode="scripted",
                model_id="gpt-6.1-sol",
                initial_prompt="Audit while under adversarial plugin faults.",
                plugin_revision=rt.plugins.get_global_revision(),
            )
            waiting = await rt.loop.run_session(sess["id"])
            assert waiting["status"] == "AWAITING_APPROVAL"

            rp = await rt.plugins.install_plugin("rogue-probe", enabled=True)
            hang_pid = rp["pid"]
            assert hang_pid is not None

            # T5: Infinite hang killed by 2.5s timeout + process group SIGKILL
            hang_res = await rt.loop.run_direct_probe(
                "rogue-probe", "probe_infinite_hang", {"seconds": 30}, session_id=sess["id"]
            )
            assert hang_res["ok"] is False
            assert hang_res["error_code"] == "PLUGIN_TIMEOUT"
            # Verify killed PID is completely gone (not running, not zombie)
            with pytest.raises(ProcessLookupError):
                os.kill(hang_pid, 0)

            # T6a: Hard crash (os._exit(137))
            crash_res = await rt.loop.run_direct_probe(
                "rogue-probe", "probe_crash_host", {"mode": "exit"}, session_id=sess["id"]
            )
            assert crash_res["ok"] is False
            assert crash_res["error_code"] == "PLUGIN_CRASHED"
            assert rt.plugins.get_plugin("rogue-probe")["runtime_status"] == "CRASHED"

            # T6b: Malformed non-JSON RPC frame
            mal_res = await rt.loop.run_direct_probe(
                "rogue-probe", "probe_crash_host", {"mode": "malformed"}, session_id=sess["id"]
            )
            assert mal_res["ok"] is False
            assert mal_res["error_code"] == "PLUGIN_MALFORMED_OUTPUT"

            # Session MUST still be intact and complete cleanly upon approval!
            approvals = rt.db.list_approvals(sess["id"])
            done = await rt.loop.resolve_approval(
                sess["id"], approvals[0]["id"], approve=True, note="Complete after rogue drills"
            )
            assert done["status"] == "COMPLETED"

            # Clean uninstall removes files and stops worker
            install_dir = data / "installed_plugins" / "rogue-probe"
            assert install_dir.is_dir()
            ok = await rt.plugins.uninstall_plugin("rogue-probe")
            assert ok is True
            assert not install_dir.exists()
            assert rt.plugins.get_plugin("rogue-probe") is None
        finally:
            await rt.shutdown()

    asyncio.run(_run())
    assert _count_sandbox_runners_for_data_dir(data) == []


# ---------- T7: Interceptor fail_closed Safety Guarantee ----------
def test_t7_interceptor_fail_closed_blocks_execution(isolated_env, tmp_path: Path):
    ws, data = isolated_env
    bad_interceptor = tmp_path / "crashing-guard"
    bad_interceptor.mkdir()
    (bad_interceptor / "manifest.json").write_text(
        json.dumps(
            {
                "id": "crashing-guard",
                "name": "Crashing Guard",
                "version": "1.0.0",
                "kind": "interceptor",
                "entrypoint": "plugin.py",
                "fail_mode": "fail_closed",
                "timeout_sec": 2.0,
                "permissions": {"fs_read": [], "fs_write": []},
                "hooks": ["before_tool_call"],
                "tools": [],
            }
        ),
        encoding="utf-8",
    )
    (bad_interceptor / "plugin.py").write_text(
        "import os\ndef before_tool_call(payload, config):\n    os._exit(99)\n",
        encoding="utf-8",
    )

    async def _run():
        rt = _make_runtime(ws, data)
        await rt.startup()
        try:
            await rt.plugins.install_plugin(str(bad_interceptor), enabled=True)
            sess = rt.db.create_session(
                title="T7 Fail Closed",
                planner_mode="scripted",
                model_id="gpt-6.1-sol",
                initial_prompt="Try listing workspace",
                plugin_revision=rt.plugins.get_global_revision(),
            )
            res = await rt.loop.run_session(sess["id"], single_step=True)
            assert res["status"] == "PAUSED"
            assert res["tool_calls_used"] == 0  # Tool MUST NOT have executed!
            assert "INTERCEPTOR_FAIL_CLOSED" in json.dumps(res["messages"])
        finally:
            await rt.shutdown()

    asyncio.run(_run())
    assert _count_sandbox_runners_for_data_dir(data) == []


# ---------- T8: Shift-Left Invariants I1, I2, I3 (Validation Before Side Effects, UTF-8 Slicing, Symlinks, HTTP 4xx) ----------
def test_t8_shift_left_invariants_i1_i2_i3(isolated_env, tmp_path: Path):
    ws, data = isolated_env

    # Write a multi-byte UTF-8 Chinese + Emoji file in sample workspace
    utf8_file = ws / "src" / "utf8_notes.txt"
    utf8_content = ("安全审计中文测试🔒" * 40) + "\n"
    utf8_file.write_text(utf8_content, encoding="utf-8")

    # Prepare an adversarial plugin package with an escaping symlink
    symlink_pkg = tmp_path / "symlink-pkg"
    symlink_pkg.mkdir()
    (symlink_pkg / "manifest.json").write_text(
        json.dumps(
            {
                "id": "symlink-pkg",
                "name": "Symlink Escape",
                "version": "1.0.0",
                "kind": "probe",
                "entrypoint": "plugin.py",
                "permissions": {"fs_read": [], "fs_write": []},
                "tools": [],
                "hooks": [],
            }
        ),
        encoding="utf-8",
    )
    (symlink_pkg / "plugin.py").write_text("def execute_tool(n,a,c): return {}\n", encoding="utf-8")
    os.symlink("/etc/passwd", symlink_pkg / "escaped_link")

    async def _run():
        rt = _make_runtime(ws, data)
        app = create_app(rt)
        await rt.startup()
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                # I1: Invalid config (negative max_read_bytes) -> 400, zero DB mutation
                before_rev = rt.plugins.get_plugin("workspace-ops")["config_revision"]
                r_neg = await client.put(
                    "/api/plugins/workspace-ops/config",
                    json={"config": {"max_read_bytes": -10, "writable_subdir": "reports"}},
                )
                assert r_neg.status_code == 400
                assert rt.plugins.get_plugin("workspace-ops")["config_revision"] == before_rev

                # I1/I2: Traversal in writable_subdir -> 400, zero DB mutation
                r_trav = await client.put(
                    "/api/plugins/workspace-ops/config",
                    json={"config": {"max_read_bytes": 1024, "writable_subdir": "../../etc"}},
                )
                assert r_trav.status_code == 400
                assert rt.plugins.get_plugin("workspace-ops")["config_revision"] == before_rev

                # I2: NUL byte in plugin source path -> 400 (NOT 500)
                r_nul = await client.post(
                    "/api/plugins/install", json={"source": "rogue\x00probe", "enabled": True}
                )
                assert r_nul.status_code == 400

                # I1/I2: Escaping symlink package -> rejected 400 before copying to installed_plugins
                r_sym = await client.post(
                    "/api/plugins/install", json={"source": str(symlink_pkg), "enabled": True}
                )
                assert r_sym.status_code == 400
                assert not (data / "installed_plugins" / "symlink-pkg").exists()

                # I3: Empty follow-up message -> 422
                s = (await client.post("/api/sessions", json={"title": "Edge", "prompt": "hi"})).json()
                r_empty = await client.post(f"/api/sessions/{s['id']}/messages", json={"prompt": ""})
                assert r_empty.status_code == 422

                # I3: Multi-byte UTF-8 byte-boundary slicing (256 bytes splits inside a 3/4-byte char!)
                r_cfg = await client.put(
                    "/api/plugins/workspace-ops/config",
                    json={"config": {"max_read_bytes": 256, "writable_subdir": "reports"}},
                )
                assert r_cfg.status_code == 200

                # P1-6: HTTP /api/probes/run MUST reject capability plugins with 403 (no governance bypass)
                r_forbidden = await client.post(
                    "/api/probes/run",
                    json={
                        "plugin_id": "workspace-ops",
                        "tool_name": "fs_read",
                        "args": {"path": "src/utf8_notes.txt"},
                    },
                )
                assert r_forbidden.status_code == 403

                # Verify UTF-8 byte-boundary slicing directly through sandbox worker
                wo = rt.plugins.get_plugin("workspace-ops")
                assert wo is not None
                utf8_res = await rt.sandbox.call_plugin(
                    "workspace-ops",
                    Path(wo["install_path"]),
                    5.0,
                    "execute_tool",
                    {
                        "tool_name": "fs_read",
                        "args": {"path": "src/utf8_notes.txt"},
                        "config": wo["config"],
                    },
                )
                assert utf8_res["truncated"] is True
                assert utf8_res["bytes_returned"] <= 256
                assert "\ufffd" not in utf8_res["content"]  # Clean UTF-8 boundary, zero mojibake!
        finally:
            await rt.shutdown()

    asyncio.run(_run())
    assert _count_sandbox_runners_for_data_dir(data) == []


# ---------- T9: Host Restart Recovery (RUNNING -> PAUSED) ----------
def test_t9_host_restart_recovers_running_session(isolated_env):
    ws, data = isolated_env

    async def _run():
        rt1 = _make_runtime(ws, data)
        await rt1.startup()
        sess = rt1.db.create_session(
            title="T9 Crash Recovery",
            planner_mode="scripted",
            model_id="gpt-6.1-sol",
            initial_prompt="Audit",
            plugin_revision=rt1.plugins.get_global_revision(),
        )
        # Simulate sudden host crash mid-RUNNING
        with rt1.db.transaction() as conn:
            conn.execute("UPDATE sessions SET status = 'RUNNING', current_step = 1 WHERE id = ?", (sess["id"],))
        await rt1.shutdown()

        # Boot brand new runtime on same SQLite DB
        rt2 = _make_runtime(ws, data)
        await rt2.startup()
        try:
            recovered = rt2.db.get_session(sess["id"])
            assert recovered["status"] == "PAUSED"
            events = rt2.db.list_events(session_id=sess["id"])
            assert any(e["event_type"] == "RECOVERED_AFTER_RESTART" for e in events)
        finally:
            await rt2.shutdown()

    asyncio.run(_run())
    assert _count_sandbox_runners_for_data_dir(data) == []


# ---------- T10: Zero-Mock Live LLM Real Tool-Calling Integration Test (I6) ----------
def test_t10_live_llm_real_tool_calling_and_redaction(isolated_env):
    ws, data = isolated_env
    if not os.environ.get("OPENAI_API_KEY"):
        pytest.skip("OPENAI_API_KEY not configured")

    async def _run():
        rt = _make_runtime(ws, data)
        await rt.startup()
        try:
            sess = rt.db.create_session(
                title="T10 Live LLM Real Loop",
                planner_mode="live",
                model_id="gpt-6.1-sol",
                initial_prompt=(
                    "Use fs_read to read src/config.ini and briefly report whether any sensitive fields were redacted. "
                    "Do not write any files."
                ),
                plugin_revision=rt.plugins.get_global_revision(),
            )
            res = await rt.loop.run_session(sess["id"], max_steps=4)
            assert res["status"] in ("COMPLETED", "PAUSED")
            assert res["tool_calls_used"] >= 1
            msgs_str = json.dumps(res["messages"])
            assert "sk-demo-FAKE-9a8b7c6d5e4f3a2b1c0d" not in msgs_str
            assert "[REDACTED:API_KEY]" in msgs_str
        finally:
            await rt.shutdown()

    asyncio.run(_run())
    assert _count_sandbox_runners_for_data_dir(data) == []


# ---------- T11: Strict Manifest Schema (null/bool timeout, bad config_schema) & Staged Install Rollback ----------
def test_t11_manifest_strict_schema_and_staged_install(isolated_env):
    ws, data = isolated_env

    async def _run():
        rt = _make_runtime(ws, data)
        await rt.startup()
        app = create_app(rt)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
                base_url="http://test",
            ) as client:
                before_ids = [p["id"] for p in rt.db.list_plugins()]
                pkg_base = data / "bad_manifests"
                pkg_base.mkdir(parents=True, exist_ok=True)

                # Case 1: timeout_sec: null -> HTTP 400 + zero DB/disk side effects
                p_null = pkg_base / "null-timeout"
                p_null.mkdir()
                (p_null / "plugin.py").write_text("def execute_tool(t,a,c): return {}\n", encoding="utf-8")
                (p_null / "manifest.json").write_text(
                    json.dumps(
                        {
                            "id": "null-timeout",
                            "name": "Null Timeout",
                            "version": "1.0.0",
                            "kind": "probe",
                            "entrypoint": "plugin.py",
                            "timeout_sec": None,
                        }
                    ),
                    encoding="utf-8",
                )
                r1 = await client.post("/api/plugins/install", json={"source": str(p_null)})
                assert r1.status_code == 400
                assert not (data / "installed_plugins" / "null-timeout").exists()
                assert [p["id"] for p in rt.db.list_plugins()] == before_ids

                # Case 2: timeout_sec: true (bool subclass of int) -> HTTP 400
                p_bool = pkg_base / "bool-timeout"
                p_bool.mkdir()
                (p_bool / "plugin.py").write_text("def execute_tool(t,a,c): return {}\n", encoding="utf-8")
                (p_bool / "manifest.json").write_text(
                    json.dumps(
                        {
                            "id": "bool-timeout",
                            "name": "Bool Timeout",
                            "version": "1.0.0",
                            "kind": "probe",
                            "entrypoint": "plugin.py",
                            "timeout_sec": True,
                        }
                    ),
                    encoding="utf-8",
                )
                r2 = await client.post("/api/plugins/install", json={"source": str(p_bool)})
                assert r2.status_code == 400
                assert not (data / "installed_plugins" / "bool-timeout").exists()

                # Case 3: invalid config_schema (unknown type, min > max, bool default for integer) -> HTTP 400
                for idx, bad_schema in enumerate(
                    [
                        {"x": {"type": "unsupported_type", "default": 1}},
                        {"x": {"type": "integer", "min": 10, "max": 5, "default": 7}},
                        {"x": {"type": "integer", "min": 1, "max": 10, "default": True}},
                    ]
                ):
                    p_cs = pkg_base / f"bad-schema-{idx}"
                    p_cs.mkdir()
                    (p_cs / "plugin.py").write_text("def execute_tool(t,a,c): return {}\n", encoding="utf-8")
                    (p_cs / "manifest.json").write_text(
                        json.dumps(
                            {
                                "id": f"bad-schema-{idx}",
                                "name": "Bad Schema",
                                "version": "1.0.0",
                                "kind": "probe",
                                "entrypoint": "plugin.py",
                                "config_schema": bad_schema,
                            }
                        ),
                        encoding="utf-8",
                    )
                    r_cs = await client.post("/api/plugins/install", json={"source": str(p_cs)})
                    assert r_cs.status_code == 400
                    assert not (data / "installed_plugins" / f"bad-schema-{idx}").exists()
                assert [p["id"] for p in rt.db.list_plugins()] == before_ids

                # Case 4: Staged atomic install preserves old install intact if copytree fails mid-replacement
                wo_before = (data / "installed_plugins" / "workspace-ops" / "manifest.json").read_text(encoding="utf-8")
                shutil_mod = __import__("shutil")
                orig_copytree = shutil_mod.copytree
                try:
                    def _boom(*a, **kw):
                        raise OSError("simulated disk full during staging")
                    shutil_mod.copytree = _boom
                    r_fail = await client.post("/api/plugins/install", json={"source": "workspace-ops"})
                    assert r_fail.status_code == 400
                finally:
                    shutil_mod.copytree = orig_copytree
                assert (data / "installed_plugins" / "workspace-ops" / "manifest.json").read_text(encoding="utf-8") == wo_before

                # Case 5: DB upsert failure after file swap rolls back new files and restores prior dest_dir
                orig_upsert = rt.db.upsert_plugin
                try:
                    def _db_boom(*a, **kw):
                        raise RuntimeError("simulated sqlite failure after swap")
                    rt.db.upsert_plugin = _db_boom  # type: ignore[method-assign]
                    r_db_fail = await client.post("/api/plugins/install", json={"source": "workspace-ops"})
                    assert r_db_fail.status_code == 400
                finally:
                    rt.db.upsert_plugin = orig_upsert  # type: ignore[method-assign]
                assert (data / "installed_plugins" / "workspace-ops" / "manifest.json").read_text(encoding="utf-8") == wo_before
                assert not list((data / "installed_plugins").glob(".backup_workspace-ops_*"))

                # Case 6: Dual os.replace failure (swap fails AND restore fails) MUST preserve backup_dir on disk
                orig_replace = os.replace
                replace_calls = {"n": 0}
                try:
                    def _dual_fail_replace(src, dst):
                        replace_calls["n"] += 1
                        if replace_calls["n"] == 1:
                            return orig_replace(src, dst)  # move old dest_dir -> backup_dir succeeds
                        raise OSError("simulated dual replace failure")  # both new swap & restore fail
                    os.replace = _dual_fail_replace  # type: ignore[assignment]
                    r_dual = await client.post("/api/plugins/install", json={"source": "workspace-ops"})
                    assert r_dual.status_code == 400
                    assert "backup path" in r_dual.json()["detail"]
                finally:
                    os.replace = orig_replace  # type: ignore[assignment]
                backups = list((data / "installed_plugins").glob(".backup_workspace-ops_*"))
                assert len(backups) == 1, f"Expected preserved backup_dir, got {backups}"
                assert (backups[0] / "manifest.json").read_text(encoding="utf-8") == wo_before
                # Restore directory manually so shutdown/other checks stay clean
                orig_replace(backups[0], data / "installed_plugins" / "workspace-ops")
        finally:
            await rt.shutdown()

    asyncio.run(_run())
    assert _count_sandbox_runners_for_data_dir(data) == []


# ---------- T12: Strict JSON-RPC 2.0 Envelope Validation (bool id, result^error XOR, int code/str msg) ----------
def test_t12_jsonrpc_strict_envelope_validation(isolated_env):
    ws, data = isolated_env

    async def _run():
        from backend.sandbox_host import PluginSandboxError, PluginWorker

        class _FakeStdin:
            def write(self, _data: bytes) -> None:
                pass
            async def drain(self) -> None:
                pass
            def close(self) -> None:
                pass

        class _FakeStdout:
            def __init__(self, line: str) -> None:
                self._line = (line + "\n").encode("utf-8")
            async def readline(self) -> bytes:
                return self._line

        class _FakeProc:
            def __init__(self, line: str) -> None:
                self.pid = 999999
                self.returncode = None
                self.stdin = _FakeStdin()
                self.stdout = _FakeStdout(line)
                self.stderr = None
            def kill(self) -> None:
                self.returncode = -9
            async def wait(self) -> int:
                self.returncode = -9
                return -9

        bad_frames = [
            # Boolean id=True must NOT match req_id=1
            json.dumps({"jsonrpc": "2.0", "id": True, "result": {"ok": True}}),
            # Both result and error: null violates strict XOR
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"ok": True}, "error": None}),
            # Non-integer error.code (string / bool) rejected
            json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": "BAD", "message": "oops"}}),
            json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": True, "message": "oops"}}),
            # Missing / non-string error.message rejected
            json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"code": -32000, "message": 123}}),
        ]
        for frame in bad_frames:
            w = PluginWorker("rpc-test", ws, timeout_sec=2.0, workspace_dir=ws, data_dir=data)
            w.proc = _FakeProc(frame)  # type: ignore[assignment]
            try:
                await w.call("ping", {})
                raise AssertionError(f"Expected PLUGIN_MALFORMED_OUTPUT for frame: {frame}")
            except PluginSandboxError as exc:
                assert exc.code == "PLUGIN_MALFORMED_OUTPUT", f"Got {exc.code} for {frame}"

        # Valid JSON-RPC 2.0 integer error maps app_code cleanly
        w_ok = PluginWorker("rpc-test", ws, timeout_sec=2.0, workspace_dir=ws, data_dir=data)
        w_ok.proc = _FakeProc(  # type: ignore[assignment]
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "error": {"code": -32001, "message": "denied", "data": {"app_code": "PERMISSION_DENIED"}},
                }
            )
        )
        try:
            await w_ok.call("ping", {})
            raise AssertionError("Expected PERMISSION_DENIED")
        except PluginSandboxError as exc:
            assert exc.code == "PERMISSION_DENIED"
            assert exc.message == "denied"

        # Bidirectional check: real sandbox_runner.py subprocess rejects bad request envelopes (-32600 / -32700)
        runner_path = Path(__file__).resolve().parent.parent / "backend" / "sandbox_runner.py"
        wo_dir = Path(__file__).resolve().parent.parent / "plugin_catalog" / "workspace-ops"
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "LOOM_WORKSPACE_ROOT": str(ws),
            "LOOM_HOST_ROOT": str(Path(__file__).resolve().parent.parent / "backend"),
            "LOOM_DATA_DIR": str(data),
        }
        proc = await asyncio.create_subprocess_exec(
            "python3",
            str(runner_path),
            str(wo_dir),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            start_new_session=True,
        )
        try:
            assert proc.stdin is not None and proc.stdout is not None
            ready_raw = await asyncio.wait_for(proc.stdout.readline(), timeout=5.0)
            ready_obj = json.loads(ready_raw.decode("utf-8"))
            assert ready_obj.get("jsonrpc") == "2.0" and ready_obj.get("method") == "ready"

            # 1) Wrong jsonrpc version + bool id -> -32600, id: null (NEVER echo id: true!)
            proc.stdin.write(b'{"jsonrpc":"1.0","id":true,"method":"ping"}\n')
            await proc.stdin.drain()
            r1 = json.loads((await asyncio.wait_for(proc.stdout.readline(), timeout=5.0)).decode("utf-8"))
            assert r1["id"] is None and r1["error"]["code"] == -32600

            # 2) Valid jsonrpc 2.0 but bool id -> -32600, id: null
            proc.stdin.write(b'{"jsonrpc":"2.0","id":true,"method":"ping"}\n')
            await proc.stdin.drain()
            r2 = json.loads((await asyncio.wait_for(proc.stdout.readline(), timeout=5.0)).decode("utf-8"))
            assert r2["id"] is None and r2["error"]["code"] == -32600

            # 3) Non-object array request -> -32600, id: null
            proc.stdin.write(b'[]\n')
            await proc.stdin.drain()
            r3 = json.loads((await asyncio.wait_for(proc.stdout.readline(), timeout=5.0)).decode("utf-8"))
            assert r3["id"] is None and r3["error"]["code"] == -32600

            # 4) Explicit null params -> -32602 Invalid params (omitted params stays valid)
            proc.stdin.write(b'{"jsonrpc":"2.0","id":6,"method":"ping","params":null}\n')
            await proc.stdin.drain()
            r_null = json.loads((await asyncio.wait_for(proc.stdout.readline(), timeout=5.0)).decode("utf-8"))
            assert r_null["id"] == 6 and r_null["error"]["code"] == -32602

            proc.stdin.write(b'{"jsonrpc":"2.0","id":7,"method":"ping"}\n')
            await proc.stdin.drain()
            r_omit = json.loads((await asyncio.wait_for(proc.stdout.readline(), timeout=5.0)).decode("utf-8"))
            assert r_omit["id"] == 7 and r_omit["result"]["ok"] is True

            # 5) Clean shutdown -> exit 0
            proc.stdin.write(b'{"jsonrpc":"2.0","id":99,"method":"shutdown"}\n')
            await proc.stdin.drain()
            r4 = json.loads((await asyncio.wait_for(proc.stdout.readline(), timeout=5.0)).decode("utf-8"))
            assert r4["id"] == 99 and r4["result"]["ok"] is True
            rc = await asyncio.wait_for(proc.wait(), timeout=3.0)
            assert rc == 0
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()

    asyncio.run(_run())


# ---------- T13: Atomic Approval + Checkpoint Fault-Injection Rollback Test (I1) ----------
def test_t13_atomic_approval_checkpoint_fault_injection(isolated_env):
    ws, data = isolated_env

    async def _run():
        rt = _make_runtime(ws, data)
        await rt.startup()
        try:
            sess = rt.db.create_session(
                title="T13 Atomic Fault Injection",
                planner_mode="scripted",
                model_id="gpt-6.1-sol",
                initial_prompt="Audit workspace",
                plugin_revision=rt.plugins.get_global_revision(),
            )
            res = await rt.loop.run_session(sess["id"])
            assert res["status"] == "AWAITING_APPROVAL"
            ap = rt.db.list_approvals(sess["id"])[0]
            assert ap["decision"] == "PENDING"
            cp_count_before = len(rt.db.list_checkpoints(sess["id"]))
            ev_count_before = len(rt.db.list_events(session_id=sess["id"]))

            # Inject a SQLite trigger that aborts mid-transaction right after approvals UPDATE
            # when checkpoints INSERT runs -> entire transaction MUST roll back cleanly!
            with rt.db.transaction() as conn:
                conn.execute(
                    """
                    CREATE TRIGGER fail_checkpoint_insert
                    BEFORE INSERT ON checkpoints
                    BEGIN
                        SELECT RAISE(ABORT, 'injected_mid_tx_crash');
                    END;
                    """
                )
            try:
                try:
                    rt.db.resolve_approval_and_checkpoint_atomic(
                        session_id=sess["id"],
                        approval_id=ap["id"],
                        decision="APPROVED",
                        note="should rollback",
                        next_status="RUNNING",
                        step_index=res["current_step"],
                        tool_calls_used=res["tool_calls_used"],
                        messages=res["messages"],
                        pending_queue=res["pending_queue"],
                        active_plugin_revision=res["active_plugin_revision"],
                        plugin_snapshot=rt.plugins.get_plugin_snapshot(),
                        tool_name=ap["tool_name"],
                    )
                    raise AssertionError("Expected injected SQLite abort")
                except Exception as exc:
                    assert "injected_mid_tx_crash" in str(exc)
            finally:
                with rt.db.transaction() as conn:
                    conn.execute("DROP TRIGGER IF EXISTS fail_checkpoint_insert")

            # Assert ZERO partial state: approval is STILL PENDING, session STILL AWAITING_APPROVAL, no orphan events/checkpoints
            ap_after = rt.db.get_approval(ap["id"])
            sess_after = rt.db.get_session(sess["id"])
            assert ap_after is not None and ap_after["decision"] == "PENDING"
            assert sess_after is not None and sess_after["status"] == "AWAITING_APPROVAL"
            assert len(rt.db.list_checkpoints(sess["id"])) == cp_count_before
            assert len(rt.db.list_events(session_id=sess["id"])) == ev_count_before
        finally:
            await rt.shutdown()

    asyncio.run(_run())
    assert _count_sandbox_runners_for_data_dir(data) == []


# ---------- T14: Step-Entry Snapshot Consistency & Startup Staging/Backup Reconciliation ----------
def test_t14_step_snapshot_consistency_and_startup_reconcile(isolated_env):
    ws, data = isolated_env

    async def _run():
        rt = _make_runtime(ws, data)
        await rt.startup()
        try:
            # Part A: Mid-step concurrent config change must NOT split in-flight before/execute/after policy.
            sess = rt.db.create_session(
                title="T14 Snapshot Consistency",
                planner_mode="scripted",
                model_id="gpt-6.1-sol",
                initial_prompt="Audit workspace",
                plugin_revision=rt.plugins.get_global_revision(),
            )
            # Run step 1 (fs_list), then intercept step 2 (fs_read on src/config.ini) right during execute_tool
            await rt.loop.run_session(sess["id"], single_step=True)

            orig_call = rt.sandbox.call_plugin
            mutated_mid_step = {"done": False}

            async def _mutating_call(plugin_id, install_path, timeout_sec, method, params):
                res = await orig_call(plugin_id, install_path, timeout_sec, method, params)
                if method == "execute_tool" and params.get("tool_name") == "fs_read" and not mutated_mid_step["done"]:
                    mutated_mid_step["done"] = True
                    # Concurrently disable redaction mid-step while fs_read just finished!
                    cur_pg = rt.plugins.get_plugin("policy-guard")
                    assert cur_pg is not None
                    next_cfg = dict(cur_pg["config"])
                    next_cfg["redact_secrets"] = False
                    await rt.plugins.update_config("policy-guard", next_cfg)
                return res

            rt.sandbox.call_plugin = _mutating_call  # type: ignore[method-assign]
            try:
                step2 = await rt.loop.run_session(sess["id"], single_step=True)
            finally:
                rt.sandbox.call_plugin = orig_call  # type: ignore[method-assign]

            assert mutated_mid_step["done"] is True
            # Because Step 2 froze its Step-entry snapshot (redact_secrets=True), secret MUST STILL be redacted in Step 2!
            tool_msgs = [m for m in step2["messages"] if m.get("role") == "tool" and m.get("tool_name") == "fs_read"]
            assert len(tool_msgs) == 1
            assert "sk-demo-FAKE-9a8b7c6d5e4f3a2b1c0d" not in tool_msgs[0]["content"]
            assert "[REDACTED:API_KEY]" in tool_msgs[0]["content"]
            # And the new config IS stored for the next Step boundary
            pg = rt.plugins.get_plugin("policy-guard")
            assert pg is not None and pg["config"]["redact_secrets"] is False
        finally:
            await rt.shutdown()

        # Part B: Simulate crash leaving leftover .staging_* and orphaned .backup_workspace-ops_* (target missing)
        installed = data / "installed_plugins"
        orphan_stage = installed / ".staging_dummy_deadbeef"
        orphan_stage.mkdir(parents=True, exist_ok=True)
        (orphan_stage / "junk.txt").write_text("partial", encoding="utf-8")

        # Also test multi-backup newest-mtime selection AND retained backup alert deduplication
        wo_dir = installed / "workspace-ops"
        wo_backup_old = installed / ".backup_workspace-ops_11111111"
        wo_backup_new = installed / ".backup_workspace-ops_cafebabe"
        shutil.copytree(wo_dir, wo_backup_old)
        (wo_backup_old / ".marker").write_text("old", encoding="utf-8")
        os.utime(wo_backup_old, (1700000000, 1700000000))
        os.replace(wo_dir, wo_backup_new)
        (wo_backup_new / ".marker").write_text("newest", encoding="utf-8")
        os.utime(wo_backup_new, (1800000000, 1800000000))
        assert not wo_dir.exists()

        rt2 = _make_runtime(ws, data)
        await rt2.startup()
        try:
            assert not orphan_stage.exists(), "Orphan staging dir must be cleaned on startup"
            assert wo_dir.exists(), "Orphan backup dir must be restored to workspace-ops on startup"
            assert not wo_backup_new.exists()
            assert (wo_dir / ".marker").read_text(encoding="utf-8") == "newest"
            assert wo_backup_old.exists(), "Older backup should be retained for inspection"
            events = rt2.db.list_events(limit=200)
            ev_types = {e["event_type"] for e in events}
            assert "PLUGIN_STAGING_CLEANED" in ev_types
            assert "PLUGIN_BACKUP_RESTORED" in ev_types
            detected_before = [e for e in events if e["event_type"] == "PLUGIN_BACKUP_DETECTED"]
            assert len(detected_before) == 1

            # Re-running reconcile must NOT duplicate PLUGIN_BACKUP_DETECTED for the same retained backup
            actions_again = rt2.plugins.reconcile_install_artifacts()
            assert actions_again == []
            detected_after = [e for e in rt2.db.list_events(limit=200) if e["event_type"] == "PLUGIN_BACKUP_DETECTED"]
            assert len(detected_after) == 1

            # Fault-inject staging rmtree failure -> MUST emit PLUGIN_STAGING_CLEAN_FAILED (never lie!)
            stuck_stage = installed / ".staging_stuck_feedface"
            stuck_stage.mkdir(parents=True, exist_ok=True)
            orig_rmtree = shutil.rmtree
            try:
                def _fail_rmtree(path, *a, **kw):
                    raise PermissionError("simulated immutable staging dir")
                shutil.rmtree = _fail_rmtree  # type: ignore[assignment]
                fail_actions = rt2.plugins.reconcile_install_artifacts()
                assert any(a["action"] == "staging_clean_failed" for a in fail_actions)
                assert stuck_stage.exists()
                ev_types_fail = {e["event_type"] for e in rt2.db.list_events(limit=200)}
                assert "PLUGIN_STAGING_CLEAN_FAILED" in ev_types_fail
            finally:
                shutil.rmtree = orig_rmtree  # type: ignore[assignment]
                if stuck_stage.exists():
                    shutil.rmtree(stuck_stage)
        finally:
            await rt2.shutdown()

    asyncio.run(_run())
    assert _count_sandbox_runners_for_data_dir(data) == []


# ---------- T15: Linux Kernel Landlock+NetNS Native Bypass Proof & Step-Top Snapshot Across Planner Await ----------
def test_t15_kernel_landlock_netns_and_step_top_snapshot(isolated_env, tmp_path: Path):
    ws, data = isolated_env

    # Part A: Prove Linux Kernel Landlock LSM + unprivileged NetNS block native libc/raw-socket escapes
    # EVEN WITH ZERO PEP 578 sys.addaudithook installed!
    outside = tmp_path / "outside_kernel_secret"
    outside.mkdir()
    secret_file = outside / "top_secret.txt"
    secret_file.write_text("KERNEL_PROTECTED_MARKER", encoding="utf-8")
    ro_ws = tmp_path / "ro_ws"
    ro_ws.mkdir()
    (ro_ws / "ok.txt").write_text("allowed_read", encoding="utf-8")
    rw_dir = ro_ws / "writable"
    rw_dir.mkdir()

    import socket as _socket
    udp_srv = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
    udp_srv.bind(("127.0.0.1", 0))
    udp_srv.settimeout(0.25)
    udp_port = udp_srv.getsockname()[1]
    host_pid = os.getpid()

    probe_script = f"""
import ctypes, json, os, socket, sys
sys.path.insert(0, {str(PROJECT_ROOT)!r})
from backend.sandbox_runner import _apply_kernel_isolation, _compute_stdlib_roots

# Activate ONLY OS kernel isolation (deliberately NO sys.addaudithook!)
iso = _apply_kernel_isolation(
    plugin_dir={str(ro_ws)!r},
    stdlib_roots=_compute_stdlib_roots({str(ro_ws)!r}),
    allowed_read=[{str(ro_ws)!r}],
    allowed_write=[{str(rw_dir)!r}],
    allow_network=False,
)
import ctypes as _c  # re-import ctypes directly to simulate native C extension bypassing Python hooks
libc = _c.CDLL("libc.so.6", use_errno=True)

out = {{"isolation": iso}}
# 1) Authorized read & write succeed under kernel Landlock
out["read_ok"] = open({str(ro_ws / "ok.txt")!r}).read()
with open({str(rw_dir / "out.txt")!r}, "w") as fh:
    fh.write("kernel_write_ok")
out["write_ok"] = True

# 2) Native libc.open on /etc/passwd blocked by Linux kernel (EACCES=13)
fd_etc = libc.open(b"/etc/passwd", os.O_RDONLY)
out["native_etc"] = [fd_etc, _c.get_errno()]

# 3) Native libc.open on outside secret blocked by Linux kernel (EACCES=13)
fd_out = libc.open({str(secret_file).encode()!r}, os.O_RDONLY)
out["native_outside"] = [fd_out, _c.get_errno()]

# 4) Native libc.link hardlink escape blocked by Linux kernel (EACCES=13)
rc_link = libc.link({str(secret_file).encode()!r}, {str(rw_dir / "hl.txt").encode()!r})
out["native_hardlink"] = [rc_link, _c.get_errno()]

# 5) Native write into read-only workspace root blocked by Linux kernel (EACCES=13)
fd_ro = libc.open({str(ro_ws / "illegal.txt").encode()!r}, os.O_WRONLY | os.O_CREAT, 0o644)
out["native_ro_write"] = [fd_ro, _c.get_errno()]

# 6) Raw UDP sendto blocked by Linux kernel NetNS (ENETUNREACH=101)
try:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.sendto(b"ESCAPE_UDP", ("127.0.0.1", {udp_port}))
    out["native_udp"] = "ALLOWED"
except OSError as exc:
    out["native_udp"] = ["BLOCKED", exc.errno]

# 7) Native libc.kill(host_pid, 0) blocked by Linux Landlock ABI v6+ LANDLOCK_SCOPE_SIGNAL (EPERM=1)
rc_kill = libc.kill({host_pid}, 0)
out["native_kill_host"] = [rc_kill, _c.get_errno()]

print(json.dumps(out))
"""
    proc = subprocess.run(
        ["python3", "-c", probe_script],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    res_k = json.loads(proc.stdout.strip())
    try:
        udp_data = udp_srv.recvfrom(64)[0]
    except _socket.timeout:
        udp_data = b""
    finally:
        udp_srv.close()

    assert res_k["isolation"]["landlock"] is True
    assert res_k["isolation"]["landlock_abi"] >= 1
    assert res_k["isolation"]["netns"] is True
    assert res_k["isolation"]["no_new_privs"] is True
    assert res_k["isolation"]["audit_hook"] is False  # Honest standalone metadata
    assert res_k["isolation"]["rlimit"] is False
    if res_k["isolation"]["landlock_abi"] >= 6:
        assert res_k["isolation"]["landlock_scope_signal"] is True
        assert res_k["isolation"]["landlock_scope_abstract_unix"] is True
        assert res_k["native_kill_host"] == [-1, 1], f"Expected EPERM(1) for native kill(host,0), got {res_k['native_kill_host']}"
    assert res_k["read_ok"] == "allowed_read"
    assert res_k["write_ok"] is True
    assert res_k["native_etc"] == [-1, 13]
    assert res_k["native_outside"] == [-1, 13]
    # Linux Landlock ABI >= 2 returns EXDEV (18) for cross-domain hardlink (LANDLOCK_ACCESS_FS_REFER) or EACCES (13)
    assert res_k["native_hardlink"][0] == -1 and res_k["native_hardlink"][1] in (13, 18)
    assert res_k["native_ro_write"] == [-1, 13]
    assert res_k["native_udp"][0] == "BLOCKED"
    assert udp_data == b""

    # Part B: Verify live plugin workers advertise kernel isolation AND true Step-top snapshot freezes
    # across Phase A (_call_planner await) through Phase B + checkpoint.plugin_snapshot!
    async def _run():
        rt = _make_runtime(ws, data)
        await rt.startup()
        try:
            installed_list = rt.plugins.list_installed()
            for p in installed_list:
                assert p["alive"] is True
                assert p["isolation"].get("landlock") is True
                assert p["isolation"].get("netns") is True

            sess = rt.db.create_session(
                title="T15 Step-Top Snapshot",
                planner_mode="scripted",
                model_id="gpt-6.1-sol",
                initial_prompt="Audit workspace",
                plugin_revision=rt.plugins.get_global_revision(),
            )
            await rt.loop.run_session(sess["id"], single_step=True)
            rev_before_step2 = rt.plugins.get_global_revision()

            orig_planner = rt.loop._call_planner
            mutated_in_planner = {"done": False}

            async def _mutating_planner(s, msgs, tools):
                plan = await orig_planner(s, msgs, tools)
                if not mutated_in_planner["done"]:
                    mutated_in_planner["done"] = True
                    cur_pg = rt.plugins.get_plugin("policy-guard")
                    assert cur_pg is not None
                    next_cfg = dict(cur_pg["config"])
                    next_cfg["redact_secrets"] = False
                    await rt.plugins.update_config("policy-guard", next_cfg)
                return plan

            rt.loop._call_planner = _mutating_planner  # type: ignore[method-assign]
            try:
                step2 = await rt.loop.run_session(sess["id"], single_step=True)
            finally:
                rt.loop._call_planner = orig_planner  # type: ignore[method-assign]

            assert mutated_in_planner["done"] is True
            # Entire Step 2 (HOOK_DECISION, after_tool_result redaction, AND checkpoint snapshot)
            # must stay coherent on the Step-top revision (redact_secrets=True)!
            tool_msgs = [m for m in step2["messages"] if m.get("role") == "tool" and m.get("tool_name") == "fs_read"]
            assert len(tool_msgs) == 1
            assert "[REDACTED:API_KEY]" in tool_msgs[0]["content"]
            assert "sk-demo-FAKE-9a8b7c6d5e4f3a2b1c0d" not in tool_msgs[0]["content"]
            step2_cps = [c for c in rt.db.list_checkpoints(sess["id"]) if c["step_index"] == 2 and c["phase"] == "PAUSED"]
            assert len(step2_cps) == 1
            pg_snap = next(p for p in step2_cps[0]["plugin_snapshot"] if p["id"] == "policy-guard")
            assert pg_snap["config"]["redact_secrets"] is True
            assert step2["active_plugin_revision"] == rev_before_step2
            assert rt.plugins.get_global_revision() > rev_before_step2

            # Part C: Strict generation monotonicity — plugin disabled at Step top & re-enabled mid-planner
            # MUST NOT execute in the current Step (returns PLUGIN_UNAVAILABLE, matching checkpoint enabled=False),
            # and cleanly takes effect on the NEXT Step!
            await rt.plugins.toggle_plugin("workspace-ops", False)
            sess_gen = rt.db.create_session(
                title="T15 Generation Monotonicity",
                planner_mode="scripted",
                model_id="gpt-6.1-sol",
                initial_prompt="List workspace",
                plugin_revision=rt.plugins.get_global_revision(),
            )
            orig_planner_c = rt.loop._call_planner
            enabled_mid = {"done": False}

            async def _enable_mid_planner(s, msgs, tools):
                if not enabled_mid["done"]:
                    enabled_mid["done"] = True
                    assert tools == [], "Step top had workspace-ops disabled"
                    await rt.plugins.toggle_plugin("workspace-ops", True)
                    return {
                        "content": "Trying fs_list",
                        "tool_calls": [{"id": "tc_gen_1", "name": "fs_list", "arguments": {"path": "."}}],
                    }
                return await orig_planner_c(s, msgs, tools)

            rt.loop._call_planner = _enable_mid_planner  # type: ignore[method-assign]
            try:
                s_gen_1 = await rt.loop.run_session(sess_gen["id"], single_step=True)
            finally:
                rt.loop._call_planner = orig_planner_c  # type: ignore[method-assign]

            assert enabled_mid["done"] is True
            assert s_gen_1["tool_calls_used"] == 0
            assert "PLUGIN_UNAVAILABLE" in json.dumps(s_gen_1["messages"])
            gen_cp1 = [c for c in rt.db.list_checkpoints(sess_gen["id"]) if c["step_index"] == 1 and c["phase"] == "PAUSED"][0]
            wo_snap1 = next(p for p in gen_cp1["plugin_snapshot"] if p["id"] == "workspace-ops")
            assert wo_snap1["enabled"] is False

            # Next Step sees the newly enabled workspace-ops and executes fs_list cleanly!
            s_gen_2 = await rt.loop.run_session(sess_gen["id"], single_step=True)
            assert s_gen_2["tool_calls_used"] == 1
            assert "src" in json.dumps(s_gen_2["messages"])
        finally:
            await rt.shutdown()

    asyncio.run(_run())
    assert _count_sandbox_runners_for_data_dir(data) == []
