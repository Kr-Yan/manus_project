#!/usr/bin/env python3
"""
Real zero-mock desktop E2E vertical slice test (H1):
  Isolated Xvfb :99 + openbox + isolated PulseAudio virtual mic
  + real Chromium textarea + real Alt+Space XGrabKey + real Chinese WAV
  + real manus-speech-to-text + real gpt-6-luna + real clipboard restore
  + real desktop & Control Center screenshots.
"""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voxtype.proc_guard import ProcessRegistry  # noqa: E402

DISPLAY = ":99"
CANARY_CLIPBOARD = "CANARY_CLIPBOARD_原文保留_🔒_2026"
ARTIFACT_DIR = ROOT / "artifacts"
ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)


def pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def cdp_eval(cdp_port: int, expression: str, timeout: float = 5.0):
    """Minimal stdlib RFC6455 WebSocket client to run Chromium CDP Runtime.evaluate."""
    with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json", timeout=timeout) as resp:
        targets = json.loads(resp.read().decode("utf-8"))
    page = next((t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")), None)
    if not page:
        raise RuntimeError(f"No CDP page target found: {targets}")
    ws_url = page["webSocketDebuggerUrl"]
    assert ws_url.startswith("ws://")
    host_port, path = ws_url[5:].split("/", 1)
    host, port_s = host_port.split(":")
    path = "/" + path

    sock = socket.create_connection((host, int(port_s)), timeout=timeout)
    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP handshake closed")
            buf += chunk

        payload = json.dumps(
            {"id": 1, "method": "Runtime.evaluate", "params": {"expression": expression, "returnByValue": True}}
        ).encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        plen = len(payload)
        if plen < 126:
            header.append(0x80 | plen)
        elif plen < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", plen))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", plen))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        sock.sendall(bytes(header) + masked)

        def recv_exact(n: int) -> bytes:
            out = b""
            while len(out) < n:
                c = sock.recv(n - len(out))
                if not c:
                    raise RuntimeError("CDP socket EOF")
                out += c
            return out

        while True:
            b1, b2 = recv_exact(2)
            opcode = b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", recv_exact(8))[0]
            data = recv_exact(length)
            if opcode == 1:
                msg = json.loads(data.decode("utf-8"))
                if msg.get("id") == 1:
                    return msg.get("result", {}).get("result", {}).get("value")
    finally:
        sock.close()


TARGET_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <title>外部桌面应用 — 团队协作文档（Chromium）</title>
  <style>
    body { margin: 0; background: #F8FAFC; font-family: "Noto Sans CJK SC", sans-serif; color: #0F172A; }
    .bar { background: #FFFFFF; border-bottom: 1px solid #E2E8F0; padding: 14px 24px; display:flex; justify-content:space-between; align-items:center; }
    .bar h1 { margin: 0; font-size: 16px; }
    .badge { font-size: 12px; color: #475569; background: #F1F5F9; padding: 4px 10px; border-radius: 999px; }
    .wrap { max-width: 780px; margin: 28px auto; background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 14px; padding: 24px; box-shadow: 0 2px 10px rgba(15,23,42,0.04); }
    label { display:block; font-size: 13px; font-weight: 700; color: #334155; margin-bottom: 10px; }
    textarea { width: 100%; height: 260px; border: 1.5px solid #CBD5E1; border-radius: 10px; padding: 16px; font-size: 17px; line-height: 1.65; color: #0F172A; font-family: inherit; resize: none; box-sizing: border-box; }
    textarea:focus { outline: none; border-color: #3730A3; box-shadow: 0 0 0 3px rgba(55,48,163,0.12); }
    .foot { margin-top: 12px; font-size: 12.5px; color: #64748B; display:flex; justify-content:space-between; }
  </style>
</head>
<body>
  <div class="bar">
    <h1>团队协作周报 · 外部浏览器输入框（Chromium）</h1>
    <span class="badge">按下全局热键 Ctrl+Shift+Space 直接口述</span>
  </div>
  <div class="wrap">
    <label for="target-input">会议通知草稿</label>
    <textarea id="target-input" placeholder="点击此处聚焦后，按下全局热键 Ctrl+Shift+Space 开始说话..."></textarea>
    <div class="foot">
      <span id="evInfo">等待语音输入...</span>
      <span>目标应用无任何 VoxType 插件，纯操作系统级跨应用注入</span>
    </div>
  </div>
  <script>
    window.__e2eEvents = { pasteCount: 0, inputCount: 0 };
    const ta = document.getElementById("target-input");
    ta.addEventListener("paste", () => {
      window.__e2eEvents.pasteCount += 1;
      document.getElementById("evInfo").textContent =
        "收到系统粘贴事件 (" + window.__e2eEvents.pasteCount + ") · 字数: " + ta.value.length;
    });
    ta.addEventListener("input", () => {
      window.__e2eEvents.inputCount += 1;
      document.getElementById("evInfo").textContent =
        "已通过系统粘贴注入 · paste=" + window.__e2eEvents.pasteCount + " · 字数=" + ta.value.length;
    });
  </script>
</body>
</html>
"""


def start_target_page_server(port: int) -> http.server.ThreadingHTTPServer:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = TARGET_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def grab_screen(env: dict, out_png: Path) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "x11grab",
            "-video_size",
            "1280x800",
            "-i",
            DISPLAY,
            "-frames:v",
            "1",
            str(out_png),
        ],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=5.0,
        check=True,
    )


def api_json(url: str, token: str, method: str = "GET", payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=40) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_h1_slice() -> int:
    procs = ProcessRegistry()
    tmp_root = Path(tempfile.mkdtemp(prefix="voxtype_e2e_"))
    pulse_dir = tmp_root / "pulse_rt"
    pulse_dir.mkdir(mode=0o700)
    chrome_dir = tmp_root / "chrome_profile"
    chrome_dir.mkdir(mode=0o700)
    token_file = tmp_root / "session.token"

    page_port = pick_free_port()
    cdp_port = pick_free_port()
    daemon_port = pick_free_port()
    page_srv = start_target_page_server(page_port)

    env = {
        **os.environ,
        "DISPLAY": DISPLAY,
        "XDG_RUNTIME_DIR": str(pulse_dir),
        "PULSE_RUNTIME_PATH": str(pulse_dir / "pulse"),
        "PYTHONPATH": str(ROOT / "src"),
    }

    try:
        print("[1/7] Starting isolated Xvfb :99 + openbox...")
        procs.spawn(
            ["Xvfb", DISPLAY, "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
            role="xvfb",
            env=env,
        )
        for _ in range(30):
            r = subprocess.run(["xdotool", "getdisplaygeometry"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if r.returncode == 0:
                break
            time.sleep(0.15)
        else:
            raise RuntimeError("Xvfb :99 did not become ready")

        procs.spawn(["openbox"], role="openbox", env=env)
        time.sleep(0.5)

        print("[2/7] Starting isolated PulseAudio + virtual microphone...")
        procs.spawn(
            ["pulseaudio", "--daemonize=no", "--exit-idle-time=-1", "--disallow-exit", "--log-level=error"],
            role="pulseaudio",
            env=env,
        )
        for _ in range(30):
            r = subprocess.run(["pactl", "info"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if r.returncode == 0:
                break
            time.sleep(0.15)
        else:
            raise RuntimeError("PulseAudio did not become ready")

        subprocess.run(
            [
                "pactl",
                "load-module",
                "module-null-sink",
                "sink_name=voxtype_virtual_mic",
                "sink_properties=device.description=VoxTypeVirtualMic",
            ],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        subprocess.run(
            ["pactl", "set-default-source", "voxtype_virtual_mic.monitor"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )

        print("[3/7] Launching real Chromium with external target textarea...")
        procs.spawn(
            [
                "chromium",
                "--no-sandbox",
                "--disable-gpu",
                "--no-first-run",
                "--disable-dev-shm-usage",
                "--window-size=1040,650",
                "--window-position=120,28",
                f"--user-data-dir={chrome_dir}",
                f"--remote-debugging-port={cdp_port}",
                f"http://127.0.0.1:{page_port}/",
            ],
            role="chromium",
            env=env,
        )
        for _ in range(50):
            try:
                ready = cdp_eval(cdp_port, "document.readyState")
                if ready == "complete":
                    break
            except Exception:
                pass
            time.sleep(0.2)
        else:
            raise RuntimeError("Chromium target page did not become ready")

        # Activate Chromium window and click textarea via real X11 events
        win_out = subprocess.check_output(
            ["xdotool", "search", "--onlyvisible", "--class", "chromium"],
            env=env,
        ).decode().strip().splitlines()
        chrome_win_id = int(win_out[-1])
        subprocess.run(["xdotool", "windowactivate", "--sync", str(chrome_win_id)], env=env, check=True)
        time.sleep(0.3)
        subprocess.run(["xdotool", "mousemove", "--window", str(chrome_win_id), "520", "280", "click", "1"], env=env, check=True)
        time.sleep(0.2)
        active_el = cdp_eval(cdp_port, "document.activeElement ? document.activeElement.id : ''")
        if active_el != "target-input":
            cdp_eval(cdp_port, "document.getElementById('target-input').focus(); document.activeElement.id")
        print(f"    Chromium active window={chrome_win_id}, activeElement={cdp_eval(cdp_port, 'document.activeElement.id')}")

        # Seed canary clipboard via bounded xclip
        xclip_seed = procs.spawn(
            ["xclip", "-selection", "clipboard", "-i"],
            role="xclip_seed",
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        assert xclip_seed.popen.stdin is not None
        xclip_seed.popen.stdin.write(CANARY_CLIPBOARD.encode("utf-8"))
        xclip_seed.popen.stdin.close()
        time.sleep(0.2)
        seeded = subprocess.check_output(["xclip", "-selection", "clipboard", "-o"], env=env, timeout=2.0).decode("utf-8")
        assert seeded == CANARY_CLIPBOARD, f"Canary clipboard seed mismatch: {seeded!r}"
        print(f"    Seeded canary clipboard: {seeded}")

        print("[4/7] Starting VoxType Desktop Daemon...")
        procs.spawn(
            [
                sys.executable,
                "-m",
                "voxtype",
                "--host",
                "127.0.0.1",
                "--port",
                str(daemon_port),
                "--display",
                DISPLAY,
                "--hotkey",
                "Ctrl+Shift+Space",
                "--audio-source",
                "voxtype_virtual_mic.monitor",
                "--token-file",
                str(token_file),
            ],
            role="voxtype",
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for _ in range(40):
            if token_file.is_file():
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{daemon_port}/api/health", timeout=1.5) as r:
                        if r.status == 200:
                            break
                except Exception:
                    pass
            time.sleep(0.2)
        else:
            raise RuntimeError("VoxType daemon failed to start")

        token = token_file.read_text(encoding="utf-8").strip()
        time.sleep(0.4)

        print("[5/7] Pressing REAL X11 global hotkey Ctrl+Shift+Space to start recording...")
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+shift+space"], env=env, check=True)
        for _ in range(25):
            st = api_json(f"http://127.0.0.1:{daemon_port}/api/state", token)
            if st["state"] == "RECORDING":
                break
            time.sleep(0.08)
        else:
            raise RuntimeError(f"Daemon did not enter RECORDING after Ctrl+Shift+Space: {st['state']} (hotkey_error={st.get('hotkey_error')})")

        # Verify HUD did NOT steal focus from Chromium!
        cur_active = int(subprocess.check_output(["xdotool", "getactivewindow"], env=env).decode().strip())
        assert cur_active == chrome_win_id, f"Focus stolen! expected {chrome_win_id}, got {cur_active}"
        print(f"    Verified RECORDING state & focus preserved on Chromium ({cur_active})")

        print("[6/7] Playing REAL Chinese spoken WAV into PulseAudio virtual mic & capturing HUD screenshot...")
        wav_fixture = ROOT / "tests" / "fixtures" / "spoken_k8s_review.wav"
        play_proc = procs.spawn(
            ["paplay", "--device=voxtype_virtual_mic", str(wav_fixture)],
            role="paplay",
            env=env,
        )
        # Wait until live RMS waveform bars are actively jumping on real speech, then capture desktop screenshot
        snap_rec = None
        for _ in range(30):
            time.sleep(0.12)
            snap_rec = api_json(f"http://127.0.0.1:{daemon_port}/api/state", token)
            if snap_rec["live_audio"]["rms"] > 0.03:
                break
        assert snap_rec is not None
        live_rms = snap_rec["live_audio"]["rms"]
        grab_screen(env, ARTIFACT_DIR / "h1_desktop_recording_hud.png")
        print(f"    Captured recording HUD screenshot (live RMS={live_rms:.4f}, bars={snap_rec['live_audio']['bars']})")

        play_proc.popen.wait(timeout=20)
        time.sleep(0.35)

        print("    Pressing Ctrl+Shift+Space again to stop recording -> real ASR -> real LLM polish -> real Chromium paste...")
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+shift+space"], env=env, check=True)

        latest = None
        for _ in range(120):
            st = api_json(f"http://127.0.0.1:{daemon_port}/api/state", token)
            if st["state"] == "IDLE" and st["latest_record"]:
                latest = st["latest_record"]
                break
            time.sleep(0.3)
        if not latest:
            raise RuntimeError("Pipeline did not finish in time")

        time.sleep(0.45)
        grab_screen(env, ARTIFACT_DIR / "h1_desktop_injected_chromium.png")

        print("[7/7] Verifying Chromium real DOM value, semantic polish, clipboard restore, and /dev/shm privacy...")
        dom_val = cdp_eval(cdp_port, "document.getElementById('target-input').value")
        dom_events = cdp_eval(cdp_port, "window.__e2eEvents")
        restored_clip = subprocess.check_output(["xclip", "-selection", "clipboard", "-o"], env=env, timeout=2.0).decode("utf-8")

        print(f"    Raw ASR       : {latest['raw_transcript']}")
        print(f"    Polished text : {latest['polished_text']}")
        print(f"    Chromium DOM  : {dom_val}")
        print(f"    DOM Events    : {dom_events}")
        print(f"    Latencies(ms) : {latest['latencies']}")
        print(f"    Clipboard now : {restored_clip} (status={latest['clipboard_restore_status']}, consumed={latest['paste_consumed']})")

        assert dom_val.strip() == latest["polished_text"].strip(), f"DOM mismatch: {dom_val!r} != {latest['polished_text']!r}"
        assert dom_events["pasteCount"] >= 1, f"Expected real paste DOM event, got {dom_events}"
        assert "后天" in dom_val and "Kubernetes" in dom_val and "文档" in dom_val, f"Missing key facts: {dom_val}"
        assert "不对" not in dom_val and "明天" not in dom_val and "呃" not in dom_val, f"Self-correction/fillers remained: {dom_val}"
        assert restored_clip == CANARY_CLIPBOARD, f"Clipboard not restored! got {restored_clip!r}"

        leftover_shm = list(Path("/dev/shm").glob("voxtype_s*"))
        assert len(leftover_shm) == 0, f"Privacy leak! /dev/shm leftover: {leftover_shm}"

        # Also capture a clean screenshot of the Control Center Web UI showing this exact real Diff!
        print("    Capturing Control Center UI screenshot with live Diff...")
        cdp_eval(cdp_port, f"window.location.href = 'http://127.0.0.1:{daemon_port}/'")
        time.sleep(1.5)
        grab_screen(env, ARTIFACT_DIR / "h1_control_center_ui.png")

        print("SUCCESS: H1 Real Zero-Mock Desktop Slice PASSED 100%!")
        return 0
    finally:
        page_srv.shutdown()
        procs.terminate_all()
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(run_h1_slice())
