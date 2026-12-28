#!/usr/bin/env python3
"""Deterministic branch-level unit regression tests for VoxType safety & recovery invariants."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voxtype.audio import AudioError, create_ephemeral_session_dir, wipe_session_dir
from voxtype.engine import DictationEngine
from voxtype.hud_x11 import FloatingHUDX11
from voxtype.models import ConfigPatch, DictationRecord, PolishStyle, WindowInfo
from voxtype.os_adapter import (
    ClipboardSnapshot,
    LinuxX11Adapter,
    MacOSAdapter,
    OSAdapter,
    WindowsAdapter,
)
from voxtype.pipeline import ASRResult, LLMPolisher, PolishResult
from voxtype.proc_guard import ProcessRegistry


def test_pre_paste_focus_drift_zero_clipboard_touch() -> None:
    ad = LinuxX11Adapter(ProcessRegistry(), display=":19876")
    try:
        wins = iter([
            WindowInfo(window_id=101, title="Editor", wm_class="chromium", app_label="Chromium"),
            WindowInfo(window_id=202, title="Terminal", wm_class="xterm", app_label="xterm", is_terminal=True),
        ])
        claims = []
        ad.get_active_window = lambda: next(wins)  # type: ignore[method-assign]
        ad._snapshot_clipboard = lambda: ClipboardSnapshot(has_content=True, mime="UTF8_STRING", data=b"OLD_SNAPSHOT")  # type: ignore[method-assign]
        ad._sel_owner.claim = lambda data, mime="UTF8_STRING", transient=False: (claims.append((data, mime, transient)) or True, 1)  # type: ignore[method-assign]

        res = ad.inject_text_atomic("NEW_TEXT", WindowInfo(window_id=101, title="Editor", wm_class="chromium", app_label="Chromium"))
        assert res.injected is False
        assert res.hold_reason == "focus_changed", res
        assert res.clipboard_restore_status == "preserved_untouched", res
        assert len(claims) == 0, f"Expected 0 clipboard claims on pre-paste focus drift, got {claims}"
    finally:
        ad.shutdown()


def test_pre_paste_sensitive_window_zero_clipboard_touch() -> None:
    ad = LinuxX11Adapter(ProcessRegistry(), display=":19876")
    try:
        wins = iter([
            WindowInfo(window_id=101, title="Editor", wm_class="chromium", app_label="Chromium"),
            WindowInfo(window_id=101, title="Unlock 1Password", wm_class="1password", app_label="1Password", is_sensitive=True),
        ])
        claims = []
        ad.get_active_window = lambda: next(wins)  # type: ignore[method-assign]
        ad._snapshot_clipboard = lambda: ClipboardSnapshot(has_content=True, mime="UTF8_STRING", data=b"OLD_SNAPSHOT")  # type: ignore[method-assign]
        ad._sel_owner.claim = lambda data, mime="UTF8_STRING", transient=False: (claims.append((data, mime, transient)) or True, 1)  # type: ignore[method-assign]

        res = ad.inject_text_atomic("NEW_TEXT", WindowInfo(window_id=101, title="Editor", wm_class="chromium", app_label="Chromium"))
        assert res.injected is False
        assert res.hold_reason == "sensitive_window", res
        assert res.clipboard_restore_status == "preserved_untouched", res
        assert len(claims) == 0, f"Expected 0 clipboard claims on pre-paste sensitive window, got {claims}"
    finally:
        ad.shutdown()


def test_unknown_window_and_claim_failed_branches() -> None:
    ad = LinuxX11Adapter(ProcessRegistry(), display=":19876")
    try:
        claims = []
        ad._sel_owner.claim = lambda data, mime="UTF8_STRING", transient=False: (claims.append((data, mime, transient)) or False, 0)  # type: ignore[method-assign]

        # Unknown window_id == 0
        ad.get_active_window = lambda: WindowInfo(window_id=0)  # type: ignore[method-assign]
        r_unk = ad.inject_text_atomic("HELLO", None)
        assert r_unk.injected is False and r_unk.hold_reason == "unknown_window"
        assert r_unk.clipboard_restore_status == "preserved_untouched"
        assert len(claims) == 0

        # Claim failed -> must NOT invoke restore claim in finally
        win = WindowInfo(window_id=303, title="Notes", wm_class="chromium", app_label="Chromium")
        ad.get_active_window = lambda: win  # type: ignore[method-assign]
        ad._snapshot_clipboard = lambda: ClipboardSnapshot(has_content=True, mime="UTF8_STRING", data=b"KEEP_ME")  # type: ignore[method-assign]
        r_fail = ad.inject_text_atomic("HELLO", win)
        assert r_fail.injected is False and r_fail.hold_reason == "clipboard_claim_failed"
        assert r_fail.clipboard_restore_status == "preserved_untouched"
        assert len(claims) == 1, f"Expected exactly 1 failed claim and 0 restore claims, got {claims}"
    finally:
        ad.shutdown()


def test_tmpfs_fail_closed_in_privacy_mode() -> None:
    with mock.patch("voxtype.audio.Path.is_dir", return_value=False):
        try:
            create_ephemeral_session_dir(999, privacy_ram_only=True)
        except AudioError as exc:
            assert exc.code == "TMPFS_UNAVAILABLE", exc.code
        else:
            raise AssertionError("Expected TMPFS_UNAVAILABLE when /dev/shm is unavailable in privacy mode")

        # Explicit opt-out permits temp fallback and cleans up cleanly
        fallback_dir = create_ephemeral_session_dir(999, privacy_ram_only=False)
        try:
            assert fallback_dir.exists()
        finally:
            wipe_session_dir(fallback_dir)
        assert not fallback_dir.exists()


def test_tmpfs_non_tmpfs_mount_and_unwritable_fail_closed() -> None:
    with mock.patch("voxtype.audio._is_tmpfs_mount", return_value=False):
        try:
            create_ephemeral_session_dir(998, privacy_ram_only=True)
        except AudioError as exc:
            assert exc.code == "TMPFS_UNAVAILABLE", exc.code
        else:
            raise AssertionError("Expected TMPFS_UNAVAILABLE when /dev/shm is not tmpfs")

    with mock.patch("voxtype.audio.os.access", return_value=False):
        try:
            create_ephemeral_session_dir(997, privacy_ram_only=True)
        except AudioError as exc:
            assert exc.code == "TMPFS_UNAVAILABLE", exc.code
        else:
            raise AssertionError("Expected TMPFS_UNAVAILABLE when /dev/shm is unwritable")


def _fake_llm_client(payload_dict):
    msg = types.SimpleNamespace(content=json.dumps(payload_dict, ensure_ascii=False))
    choice = types.SimpleNamespace(message=msg)
    resp = types.SimpleNamespace(choices=[choice])
    completions = types.SimpleNamespace(create=lambda **_kw: resp)
    return types.SimpleNamespace(chat=types.SimpleNamespace(completions=completions))


def test_llm_polisher_empty_and_length_guardrails() -> None:
    pol = LLMPolisher(model="gpt-6-luna")

    # 1. Empty polished_text -> degrade to raw
    pol._build_client = lambda timeout_override=None: _fake_llm_client(  # type: ignore[method-assign]
        {"polished_text": "   ", "detected_language": "zh", "removed_fillers": []}
    )
    r_empty = pol.polish("明天下午三点开会", style=PolishStyle.WRITTEN)
    assert r_empty.degraded is True and r_empty.polished_text == "明天下午三点开会"

    # 2. Hallucination length bloat (> max(200, len*3)) -> degrade to raw
    pol._build_client = lambda timeout_override=None: _fake_llm_client(  # type: ignore[method-assign]
        {"polished_text": "冗长幻觉" * 80, "detected_language": "zh", "removed_fillers": []}
    )
    r_bloat = pol.polish("好的收到", style=PolishStyle.WRITTEN)
    assert r_bloat.degraded is True and r_bloat.polished_text == "好的收到"


def test_llm_length_guardrail_exact_boundary() -> None:
    """Exact threshold check: len(polished) <= max(200, len(raw)*3) passes; +1 degrades."""
    pol = LLMPolisher(model="gpt-6-luna")

    short_raw = "测试输入"
    pol._build_client = lambda timeout_override=None: _fake_llm_client(  # type: ignore[method-assign]
        {"polished_text": "字" * 200, "detected_language": "zh", "removed_fillers": []}
    )
    r_eq_200 = pol.polish(short_raw, style=PolishStyle.WRITTEN)
    assert r_eq_200.degraded is False and len(r_eq_200.polished_text) == 200

    pol._build_client = lambda timeout_override=None: _fake_llm_client(  # type: ignore[method-assign]
        {"polished_text": "字" * 201, "detected_language": "zh", "removed_fillers": []}
    )
    r_gt_200 = pol.polish(short_raw, style=PolishStyle.WRITTEN)
    assert r_gt_200.degraded is True and r_gt_200.polished_text == short_raw

    long_raw = "测" * 80
    pol._build_client = lambda timeout_override=None: _fake_llm_client(  # type: ignore[method-assign]
        {"polished_text": "文" * 240, "detected_language": "zh", "removed_fillers": []}
    )
    r_eq_240 = pol.polish(long_raw, style=PolishStyle.WRITTEN)
    assert r_eq_240.degraded is False and len(r_eq_240.polished_text) == 240

    pol._build_client = lambda timeout_override=None: _fake_llm_client(  # type: ignore[method-assign]
        {"polished_text": "文" * 241, "detected_language": "zh", "removed_fillers": []}
    )
    r_gt_240 = pol.polish(long_raw, style=PolishStyle.WRITTEN)
    assert r_gt_240.degraded is True and r_gt_240.polished_text == long_raw


def test_keep_history_false_clears_deque_and_latest_record() -> None:
    procs = ProcessRegistry()
    ad = LinuxX11Adapter(procs, display=":19876")
    try:
        dummy_asr = types.SimpleNamespace(transcribe=lambda _p, _t=30.0: ASRResult(text="测试", elapsed_ms=1, backend="test"))
        dummy_pol = types.SimpleNamespace(polish=lambda t, **_kw: PolishResult(polished_text=t, elapsed_ms=1))
        dummy_rec = types.SimpleNamespace(_on_level=None, _on_max_duration=None, abort=lambda: None)
        eng = DictationEngine(
            os_adapter=ad,
            asr=dummy_asr,  # type: ignore[arg-type]
            polisher=dummy_pol,  # type: ignore[arg-type]
            recorder=dummy_rec,  # type: ignore[arg-type]
            hud=FloatingHUDX11(display=":19876", enabled=False),
        )
        rec = DictationRecord(session_id=1, raw_transcript="原话", polished_text="成品")
        eng._latest_record = rec
        eng._records.appendleft(rec)
        asyncio.run(eng.update_config(ConfigPatch(keep_history=False)))
        assert eng._latest_record is None and len(eng._records) == 0
    finally:
        ad.shutdown()
        procs.terminate_all()


def test_platform_skeletons_honest_contracts() -> None:
    mac = MacOSAdapter()
    win = WindowsAdapter()
    assert isinstance(mac, OSAdapter) and isinstance(win, OSAdapter)
    assert mac.runtime_verified is False and mac.implementation_status == "skeleton_not_implemented"
    assert win.runtime_verified is False and win.implementation_status == "skeleton_not_implemented"
    for adapter in (mac, win):
        try:
            adapter.start_hotkey_listener("Ctrl+Shift+Space", lambda: None, lambda: None)
        except NotImplementedError:
            pass
        else:
            raise AssertionError(f"{adapter.platform_name} skeleton must raise NotImplementedError")
    win_inj = win.inject_text_atomic("hello", None)
    assert win_inj.injected is False and win_inj.hold_reason == "not_implemented"


def test_verify_preflight_missing_binary_exits_nonzero() -> None:
    with tempfile.TemporaryDirectory(prefix="voxtype_empty_path_") as empty_dir:
        res = subprocess.run(
            ["/bin/bash", str(ROOT / "verify.sh")],
            cwd=str(ROOT),
            env={"PATH": empty_dir, "HOME": os.environ.get("HOME", "/tmp")},
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res.returncode != 0, f"Expected non-zero exit with empty PATH, got {res.returncode}"
        combined = res.stdout + res.stderr
        assert "Missing required runtime binaries" in combined, combined
        assert "Xvfb" in combined and "xdotool" in combined, combined


def main() -> int:
    tests = [
        ("pre_paste_focus_drift_zero_clipboard_touch", test_pre_paste_focus_drift_zero_clipboard_touch),
        ("pre_paste_sensitive_window_zero_clipboard_touch", test_pre_paste_sensitive_window_zero_clipboard_touch),
        ("unknown_window_and_claim_failed_branches", test_unknown_window_and_claim_failed_branches),
        ("tmpfs_fail_closed_in_privacy_mode", test_tmpfs_fail_closed_in_privacy_mode),
        ("tmpfs_non_tmpfs_mount_and_unwritable_fail_closed", test_tmpfs_non_tmpfs_mount_and_unwritable_fail_closed),
        ("llm_polisher_empty_and_length_guardrails", test_llm_polisher_empty_and_length_guardrails),
        ("llm_length_guardrail_exact_boundary", test_llm_length_guardrail_exact_boundary),
        ("keep_history_false_clears_deque_and_latest_record", test_keep_history_false_clears_deque_and_latest_record),
        ("platform_skeletons_honest_contracts", test_platform_skeletons_honest_contracts),
        ("verify_preflight_missing_binary_exits_nonzero", test_verify_preflight_missing_binary_exits_nonzero),
    ]
    for name, fn in tests:
        fn()
        print(f"  [PASS] unit:{name}", flush=True)
    print(f"UNIT BRANCH SUITE: {len(tests)}/{len(tests)} PASSED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
