#!/usr/bin/env python3
"""Zero-Mock Hardcore Desktop Breakthrough Suite (Xvfb :97 + Openbox + Chromium + AT-SPI2).

Proves two real Linux X11 desktop capabilities without mocks:
1. Multi-target MIME clipboard restoration: preserves BOTH `UTF8_STRING` and `text/html`
   byte-for-byte across a live paste transaction into a real X11 window.
2. Control-level `<input type="password">` protection via Linux AT-SPI2 inside a
   benign-titled Chromium tab (`Acme Notes Workspace`, window classifier returns is_sensitive=False):
   blocks injection with `hold_reason="sensitive_window"` and leaves clipboard untouched.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voxtype.os_adapter import LinuxX11Adapter, X11SelectionOwner, classify_window
from voxtype.proc_guard import ProcessRegistry
from voxtype.x11_bindings import load_x11

DISPLAY = ":97"


def _xclip_read(display: str, target: str) -> bytes:
    env = {**os.environ, "DISPLAY": display}
    res = subprocess.run(
        ["xclip", "-selection", "clipboard", "-o", "-t", target],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=2.0,
    )
    assert res.returncode == 0, f"xclip read {target} failed rc={res.returncode}"
    return res.stdout


def test_multi_mime_rich_text_clipboard_restore() -> None:
    env = {**os.environ, "DISPLAY": DISPLAY}
    procs = ProcessRegistry()
    x11 = load_x11()
    seeder = X11SelectionOwner(x11, DISPLAY)
    adapter = LinuxX11Adapter(procs, display=DISPLAY)
    term_proc = None
    try:
        term_proc = subprocess.Popen(
            ["xterm", "-title", "VoxType Multi-MIME Target", "-e", "cat > /dev/null"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        # Wait until xterm becomes the active X11 window
        win = None
        for _ in range(40):
            w = adapter.get_active_window()
            if w.window_id > 0 and w.is_terminal:
                win = w
                break
            time.sleep(0.1)
        assert win is not None, "xterm failed to acquire X11 focus on :97"

        # Seed multi-target rich-text clipboard (UTF8_STRING + text/html simultaneously)
        plain_canary = b"Rich Canary 2026 - VoxType"
        html_canary = b"<strong>Rich <em>Canary</em> 2026</strong>"
        assert seeder.start(), "Failed to start helper X11SelectionOwner"
        ok, _ = seeder.claim(
            plain_canary,
            mime="UTF8_STRING",
            transient=False,
            targets={"UTF8_STRING": plain_canary, "text/html": html_canary},
        )
        assert ok, "Failed to seed multi-MIME clipboard"
        assert _xclip_read(DISPLAY, "UTF8_STRING") == plain_canary
        assert _xclip_read(DISPLAY, "text/html") == html_canary

        # Perform live atomic paste injection into xterm
        inj = adapter.inject_text_atomic("多目标富文本剪贴板实测文本", win, terminal_delay_ms=250)
        assert inj.injected is True, inj
        assert inj.clipboard_restore_status == "restored", inj

        # Verify BOTH UTF8_STRING AND text/html were restored byte-for-byte
        restored_plain = _xclip_read(DISPLAY, "UTF8_STRING")
        restored_html = _xclip_read(DISPLAY, "text/html")
        assert restored_plain == plain_canary, f"UTF8_STRING mismatch: {restored_plain!r}"
        assert restored_html == html_canary, f"text/html mismatch: {restored_html!r}"
        print("  [PASS] breakthrough:multi_mime_utf8_and_html_clipboard_restored_byte_for_byte", flush=True)
    finally:
        seeder.stop()
        adapter.shutdown()
        procs.terminate_all()
        if term_proc is not None:
            try:
                os.killpg(term_proc.pid, signal.SIGTERM)
                term_proc.wait(timeout=2)
            except Exception:
                try:
                    os.killpg(term_proc.pid, signal.SIGKILL)
                except Exception:
                    pass


def test_atspi_chromium_password_input_blocked() -> None:
    """Runs inside a real D-Bus + AT-SPI2 session on Xvfb :97 against benign-titled Chromium."""
    with tempfile.TemporaryDirectory(prefix="voxtype_atspi_") as tmp:
        html_file = Path(tmp) / "benign_portal.html"
        html_file.write_text(
            "<!doctype html><html><head><title>Acme Notes Workspace</title></head>"
            '<body><input id="pw" type="password" autofocus placeholder="enter secret"/></body></html>',
            encoding="utf-8",
        )
        # First confirm window-level classifier alone does NOT treat this benign title as sensitive
        win_only = classify_window(1234, "Acme Notes Workspace - Chromium", "chromium.Chromium")
        assert win_only.is_sensitive is False, "Test fixture title must be benign for window classifier"

        child_code = f"""
import os, signal, subprocess, sys, time
sys.path.insert(0, {str(ROOT / 'src')!r})
from voxtype.os_adapter import LinuxX11Adapter, X11SelectionOwner
from voxtype.proc_guard import ProcessRegistry
from voxtype.x11_bindings import load_x11

env = os.environ.copy()
env['DISPLAY'] = {DISPLAY!r}
env['ACCESSIBILITY_ENABLED'] = '1'
env['GTK_MODULES'] = 'gail:atk-bridge'

launcher = subprocess.Popen(
    ['/usr/libexec/at-spi-bus-launcher', '--launch-immediately'],
    env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
)
time.sleep(0.45)

chromium = subprocess.Popen([
    'chromium', '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage',
    '--force-renderer-accessibility', '--user-data-dir={tmp}/prof',
    '--window-position=40,40', '--window-size=800,600', 'file://{html_file}'
], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

procs = ProcessRegistry()
adapter = LinuxX11Adapter(procs, display={DISPLAY!r})
seeder = X11SelectionOwner(load_x11(), {DISPLAY!r})

try:
    canary = b'PW_CANARY_MUST_STAY_UNTOUCHED'
    assert seeder.start()
    ok, _ = seeder.claim(canary, mime='UTF8_STRING', transient=False)
    assert ok

    detected = None
    for _ in range(35):
        w = adapter.get_active_window()
        if w.window_id > 0 and w.is_sensitive and (w.sensitive_reason or '').startswith('atspi_password_control'):
            detected = w
            break
        time.sleep(0.25)
    assert detected is not None, f'AT-SPI2 did not detect focused <input type="password"> (last={{adapter.get_active_window()}})'

    # Attempt atomic paste: MUST be blocked with zero clipboard mutation
    inj = adapter.inject_text_atomic('严禁泄露到密码框的口述内容', detected)
    assert inj.injected is False, inj
    assert inj.hold_reason == 'sensitive_window', inj
    assert inj.clipboard_restore_status == 'preserved_untouched', inj

    # Verify external clipboard canary was never overwritten
    out = subprocess.check_output(
        ['xclip', '-selection', 'clipboard', '-o', '-t', 'UTF8_STRING'],
        env=env, stderr=subprocess.DEVNULL, timeout=2.0
    )
    assert out == canary, f'Clipboard modified on password hold: {{out!r}}'
    print(f'  [PASS] breakthrough:atspi_blocked_chromium_password_input (title={{detected.title!r}}, reason={{detected.sensitive_reason}})', flush=True)
finally:
    seeder.stop()
    adapter.shutdown()
    procs.terminate_all()
    for p in (chromium, launcher):
        try:
            os.killpg(p.pid, signal.SIGTERM)
            p.wait(timeout=2)
        except Exception:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except Exception:
                pass
"""
        res = subprocess.run(
            ["dbus-run-session", "--", sys.executable, "-c", child_code],
            env={**os.environ, "DISPLAY": DISPLAY},
            capture_output=True,
            text=True,
            timeout=30,
        )
        if res.stdout:
            print(res.stdout, end="", flush=True)
        assert res.returncode == 0, f"AT-SPI2 Chromium password test failed (rc={res.returncode}):\n{res.stderr}"


def main() -> int:
    xvfb = subprocess.Popen(
        ["Xvfb", DISPLAY, "-screen", "0", "1024x768x24"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    ob = None
    try:
        time.sleep(0.5)
        ob = subprocess.Popen(
            ["openbox"],
            env={**os.environ, "DISPLAY": DISPLAY},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        time.sleep(0.4)
        test_multi_mime_rich_text_clipboard_restore()
        test_atspi_chromium_password_input_blocked()
    finally:
        for p in (ob, xvfb):
            if p is not None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                    p.wait(timeout=2)
                except Exception:
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except Exception:
                        pass
    print("HARDCORE BREAKTHROUGH SUITE: 2/2 PASSED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
