#!/usr/bin/env python3
"""Independent distribution & real-browser keyboard accessibility verification.

1. Builds a standalone wheel (.whl), creates an isolated venv (--system-site-packages),
   runs genuine `pip install --no-deps <wheel>`, and executes the installed `<venv>/bin/voxtype`
   console script with zero PYTHONPATH and cwd=/tmp.
2. Verifies
   `GET /` returns HTTP 200 with bundled `static/index.html`, clean inline token,
   `Cache-Control: no-store`, and all 7 voice style templates.
3. Drives a real headless Chromium browser via CDP against the isolated daemon to verify:
   - Zero pageerror / console errors
   - Real keyboard Tab traversal to `.style-btn[data-style="formal_doc"]` + Enter activation
     updating `aria-pressed="true"` AND backend `/api/state` (`config.style == "formal_doc"`)
   - Real keyboard Space toggle on `#keepHistoryToggle` syncing `keep_history=False`
   - 390x844 mobile viewport: zero horizontal overflow (`scrollWidth <= clientWidth`)
     and single-line `#dismissAlertBtn` height <= 36px.
"""
from __future__ import annotations

import base64
import glob
import http.client
import json
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _ws_connect(url: str) -> socket.socket:
    u = urllib.parse.urlsplit(url)
    s = socket.create_connection((u.hostname, u.port), timeout=10)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall(
        f"GET {u.path} HTTP/1.1\r\n"
        f"Host: {u.netloc}\r\n"
        f"Upgrade: websocket\r\n"
        f"Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        f"Sec-WebSocket-Version: 13\r\n\r\n".encode()
    )
    buf = b""
    while b"\r\n\r\n" not in buf:
        buf += s.recv(4096)
    return s


def _ws_send(s: socket.socket, text: str) -> None:
    data = text.encode()
    mask = os.urandom(4)
    hdr = bytearray([0x81])
    n = len(data)
    if n < 126:
        hdr.append(0x80 | n)
    elif n < 65536:
        hdr.append(0x80 | 126)
        hdr.extend(struct.pack("!H", n))
    else:
        hdr.append(0x80 | 127)
        hdr.extend(struct.pack("!Q", n))
    hdr.extend(mask)
    hdr.extend(bytes(b ^ mask[i % 4] for i, b in enumerate(data)))
    s.sendall(hdr)


def _ws_recv(s: socket.socket) -> str:
    def rx(n: int) -> bytes:
        out = b""
        while len(out) < n:
            chunk = s.recv(n - len(out))
            if not chunk:
                raise EOFError("CDP websocket closed")
            out += chunk
        return out

    while True:
        b1, b2 = rx(2)
        n = b2 & 0x7F
        if n == 126:
            n = struct.unpack("!H", rx(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", rx(8))[0]
        payload = rx(n)
        if (b1 & 0x0F) == 1:
            return payload.decode()


def main() -> int:
    port = _free_port()
    cdp_port = _free_port()
    with tempfile.TemporaryDirectory(prefix="voxtype_wheel_iso_") as tmp:
        tmp_path = Path(tmp)
        whl_dir = tmp_path / "wheelhouse"
        venv_dir = tmp_path / "isolated_venv"
        whl_dir.mkdir()

        # 1. Build standalone wheel and verify bundled static/index.html
        subprocess.run(
            [sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation", "--wheel-dir", str(whl_dir), str(ROOT)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        wheels = glob.glob(str(whl_dir / "voxtype-*.whl"))
        assert len(wheels) == 1, f"Expected 1 wheel, got {wheels}"
        whl_path = Path(wheels[0])
        with zipfile.ZipFile(whl_path) as zf:
            names = zf.namelist()
            assert "voxtype/static/index.html" in names, f"Wheel missing static/index.html: {names}"
        print(f"  [PASS] pkg:standalone_wheel_contains_static_html ({len(names)} members)", flush=True)

        # 2. Install wheel via real pip into an isolated venv and verify generated CLI binary
        venv.create(venv_dir, system_site_packages=True, with_pip=True)
        venv_python = venv_dir / "bin" / "python"
        venv_cli = venv_dir / "bin" / "voxtype"
        subprocess.run(
            [str(venv_python), "-m", "pip", "install", "--no-deps", "--force-reinstall", str(whl_path)],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert venv_cli.is_file(), f"Expected installed CLI binary at {venv_cli}"

        # Verify voxtype resolves from isolated venv site-packages (not repo src/)
        iso_env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        mod_path = subprocess.check_output(
            [str(venv_python), "-c", "import voxtype; print(voxtype.__file__)"],
            cwd="/tmp",
            env=iso_env,
            text=True,
        ).strip()
        assert str(venv_dir) in mod_path and str(ROOT) not in mod_path, f"Unexpected module path: {mod_path}"

        # Launch installed <venv>/bin/voxtype strictly with zero PYTHONPATH and cwd=/tmp
        token_file = tmp_path / "session.token"
        log_file = tmp_path / "daemon.log"

        daemon = subprocess.Popen(
            [
                str(venv_cli),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--display",
                ":19877",
                "--no-hud",
                "--token-file",
                str(token_file),
            ],
            cwd="/tmp",
            env=iso_env,
            stdout=log_file.open("w"),
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

        browser = None
        try:
            deadline = time.monotonic() + 15
            token = ""
            while time.monotonic() < deadline:
                assert daemon.poll() is None, f"Isolated wheel daemon exited early:\n{log_file.read_text()}"
                if token_file.exists():
                    token = token_file.read_text().strip()
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=2) as r:
                            if r.status == 200:
                                break
                    except Exception:
                        pass
                time.sleep(0.1)
            else:
                raise RuntimeError(f"Isolated wheel daemon timeout:\n{log_file.read_text()}")

            # Verify GET / from isolated wheel installation
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/", headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            html = resp.read().decode("utf-8")
            hdrs = {k.lower(): v for k, v in resp.getheaders()}
            conn.close()

            assert resp.status == 200, f"Expected HTTP 200 from isolated wheel GET /, got {resp.status}"
            assert hdrs.get("cache-control") == "no-store", hdrs
            m = re.search(r"const SESSION_TOKEN = (.+?);", html)
            assert m and json.loads(m.group(1)) == token
            for style_id in ("written", "formal_doc", "tech_doc", "conversational", "concise", "formal_email", "clean_only"):
                assert f'data-style="{style_id}"' in html, f"Missing template {style_id}"
            print("  [PASS] pkg:isolated_wheel_serves_control_center_200", flush=True)

            # 3. Real headless Chromium keyboard accessibility + 390px responsive check via CDP
            browser = subprocess.Popen(
                [
                    "chromium",
                    "--headless=new",
                    "--no-sandbox",
                    "--disable-gpu",
                    f"--remote-debugging-port={cdp_port}",
                    "--window-size=1280,900",
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

            targets = None
            for _ in range(50):
                try:
                    targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=1).read())
                    if targets:
                        break
                except Exception:
                    time.sleep(0.15)
            assert targets, "Headless Chromium CDP failed to start"

            ws = _ws_connect(targets[0]["webSocketDebuggerUrl"])
            page_errors = []
            console_errors = []
            log_errors = []
            cid = 0

            def cdp(method: str, params: dict | None = None) -> dict:
                nonlocal cid
                cid += 1
                req_id = cid
                _ws_send(ws, json.dumps({"id": req_id, "method": method, "params": params or {}}))
                while True:
                    msg = json.loads(_ws_recv(ws))
                    if msg.get("method") == "Runtime.exceptionThrown":
                        page_errors.append(msg.get("params"))
                    elif msg.get("method") == "Runtime.consoleAPICalled":
                        if (msg.get("params") or {}).get("type") == "error":
                            console_errors.append(msg.get("params"))
                    elif msg.get("method") == "Log.entryAdded":
                        entry = (msg.get("params") or {}).get("entry", {})
                        if entry.get("level") == "error":
                            log_errors.append(entry)
                    if msg.get("id") == req_id:
                        return msg.get("result", {})

            def eval_js(expr: str):
                res = cdp("Runtime.evaluate", {"expression": expr, "returnByValue": True})
                return res.get("result", {}).get("value")

            def get_api_state() -> dict:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request("GET", "/api/state", headers={"Host": f"127.0.0.1:{port}", "Authorization": f"Bearer {token}"})
                r = c.getresponse()
                data = json.loads(r.read().decode())
                c.close()
                return data

            cdp("Page.enable")
            cdp("Runtime.enable")
            cdp("Log.enable")
            cdp("Page.navigate", {"url": f"http://127.0.0.1:{port}/"})
            time.sleep(1.2)

            # Desktop layout & Empty state check (fresh daemon has 0 records)
            desk_ov = eval_js("({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth})")
            assert desk_ov["sw"] <= desk_ov["cw"], f"Desktop horizontal overflow: {desk_ov}"
            empty_visible = eval_js("getComputedStyle(document.getElementById('emptyHero')).display !== 'none'")
            assert empty_visible is True, "Expected #emptyHero visible on fresh empty daemon"

            # Real keyboard Tab traversal until `.style-btn[data-style="formal_doc"]` is focused
            reached_formal = False
            for _ in range(40):
                cdp("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
                cdp("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
                active_style = eval_js("document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.style : null")
                if active_style == "formal_doc":
                    reached_formal = True
                    break
            assert reached_formal, "Keyboard Tab traversal did not reach formal_doc style button within 40 steps"

            # Activate via real Enter key
            cdp("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "text": "\r"})
            cdp("Input.dispatchKeyEvent", {"type": "char", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "text": "\r"})
            cdp("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
            time.sleep(0.5)

            pressed = eval_js('document.querySelector(\'.style-btn[data-style="formal_doc"]\').getAttribute("aria-pressed")')
            backend_style = get_api_state()["config"]["style"]
            assert pressed == "true" and backend_style == "formal_doc", (pressed, backend_style)
            print("  [PASS] a11y:keyboard_tab_enter_switches_style_template_and_aria_pressed", flush=True)

            # Real keyboard Tab to `#keepHistoryToggle` + Space activation
            reached_toggle = False
            for _ in range(40):
                cdp("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
                cdp("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9})
                if eval_js("document.activeElement && document.activeElement.id") == "keepHistoryToggle":
                    reached_toggle = True
                    break
            assert reached_toggle, "Keyboard Tab traversal did not reach #keepHistoryToggle"
            cdp("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": " ", "code": "Space", "windowsVirtualKeyCode": 32})
            cdp("Input.dispatchKeyEvent", {"type": "keyUp", "key": " ", "code": "Space", "windowsVirtualKeyCode": 32})
            time.sleep(0.5)
            assert eval_js("document.getElementById('keepHistoryToggle').checked") is False
            assert get_api_state()["config"]["keep_history"] is False
            print("  [PASS] a11y:keyboard_tab_space_toggles_keep_history_privacy_control", flush=True)

            # Mobile 390x844 viewport check: 0px horizontal overflow + single-line alert dismiss button
            cdp("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844, "deviceScaleFactor": 1, "mobile": True})
            time.sleep(0.3)
            mob = eval_js("({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, btnH: document.getElementById('dismissAlertBtn').getBoundingClientRect().height})")
            assert mob["sw"] <= mob["cw"], f"Mobile 390px overflow: {mob}"
            assert 0 < mob["btnH"] <= 36, f"Mobile dismiss button wrapped vertically: {mob}"
            assert len(page_errors) == 0, f"Unexpected page errors: {page_errors}"
            assert len(console_errors) == 0, f"Unexpected console.error calls: {console_errors}"
            assert len(log_errors) == 0, f"Unexpected browser Log error entries: {log_errors}"
            print(f"  [PASS] a11y:mobile_390px_zero_overflow_single_line_and_zero_console_errors (sw={mob['sw']}/cw={mob['cw']}, btnH={mob['btnH']}px)", flush=True)

            # Keyboard dismiss alert box (Enter on #dismissAlertBtn) + Disconnected banner state when daemon stops
            eval_js("document.getElementById('dismissAlertBtn').focus()")
            cdp("Input.dispatchKeyEvent", {"type": "rawKeyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "text": "\r"})
            cdp("Input.dispatchKeyEvent", {"type": "char", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "text": "\r"})
            cdp("Input.dispatchKeyEvent", {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13})
            time.sleep(0.2)
            assert eval_js("!document.getElementById('alertBox').classList.contains('show')"), "Alert box did not dismiss via keyboard Enter"

            # Stop daemon and verify SSE disconnected banner activates cleanly
            os.killpg(daemon.pid, signal.SIGKILL)
            daemon.wait(timeout=5)
            banner_shown = False
            for _ in range(20):
                if eval_js("document.getElementById('disconnectedBanner').classList.contains('show')"):
                    banner_shown = True
                    break
                time.sleep(0.15)
            assert banner_shown is True, "Expected #disconnectedBanner to show after daemon disconnect"
            print("  [PASS] a11y:four_ui_states_empty_alert_keyboard_dismiss_and_disconnected_banner", flush=True)
            ws.close()
        finally:
            if browser is not None:
                try:
                    os.killpg(browser.pid, signal.SIGTERM)
                    browser.wait(timeout=3)
                except Exception:
                    try:
                        os.killpg(browser.pid, signal.SIGKILL)
                    except Exception:
                        pass
            try:
                os.killpg(daemon.pid, signal.SIGTERM)
                daemon.wait(timeout=5)
            except Exception:
                try:
                    os.killpg(daemon.pid, signal.SIGKILL)
                except Exception:
                    pass

    print("PACKAGING & A11Y SUITE: 6/6 PASSED", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
