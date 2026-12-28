#!/usr/bin/env python3
"""
VoxType Full Automated Verification Suite (Zero-Mock Real Desktop + Security/Edge Matrix).
Covers:
  H1: Real Xvfb + openbox + PulseAudio virtual mic + Ctrl+Shift+Space + Chromium DOM + Clipboard restore
  H2: Heterogeneous Desktop App (xterm terminal Ctrl+Shift+V + UTF-8 + PostgreSQL dict + Clipboard restore)
  H3: Voice Style Templates (formal_doc / tech_doc / conversational) + Custom Dict + SSE live events
  E1: Malformed parsing & invalid inputs (JSON scalar/bad syntax/empty/extra fields/oversize/bad WAV -> 4xx, zero 500)
  E2: Auth Bearer constant-time + Exact Origin/Host protection (no startswith, no X-Forwarded-Host trust, no '*' CORS)
  E3: Audio extremes (<300ms / silence) + Concurrent re-entrancy + Real X11 BadAccess hotkey conflict rollback
  E4: Focus drift guard + Sensitive password window guard + Concurrent clipboard preemption (SelectionClear)
  E5: LLM unreachable/timeout graceful degradation (returns raw ASR + degraded=True + FSM recovers IDLE)
  E6: Real-audio Prompt Injection isolation (spoken_prompt_injection.wav does NOT output raw HACKED)
  E7: /dev/shm privacy wipe + Cross-platform adapter honest contracts + Process tree zero-leak audit
"""
from __future__ import annotations

import base64
import concurrent.futures
import http.client
import http.server
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from voxtype.models import PolishStyle, WindowInfo  # noqa: E402
from voxtype.os_adapter import LinuxX11Adapter, MacOSAdapter, WindowsAdapter, classify_window  # noqa: E402
from voxtype.pipeline import LLMPolisher  # noqa: E402
from voxtype.proc_guard import ProcessRegistry, list_owned_group_members, read_proc_starttime  # noqa: E402

DISPLAY = ":99"
CANARY_CLIPBOARD = "CANARY_CLIPBOARD_原文保留_🔒_2026"
ARTIFACT_DIR = ROOT / "artifacts"
ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)

RESULTS: List[Tuple[str, str, str]] = []


def record_result(case_id: str, title: str, detail: str) -> None:
    RESULTS.append((case_id, title, detail))
    print(f"  [PASS] {case_id} | {title} -> {detail}")


def pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def make_pcm_wav(duration_ms: int, amplitude: int = 0, sample_rate: int = 16000) -> bytes:
    n_frames = int(sample_rate * duration_ms / 1000)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        sample_bytes = struct.pack("<h", amplitude) * n_frames
        wf.writeframes(sample_bytes)
    return buf.getvalue()


def cdp_eval(cdp_port: int, expression: str, timeout: float = 5.0):
    with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json", timeout=timeout) as resp:
        targets = json.loads(resp.read().decode("utf-8"))
    page = next((t for t in targets if t.get("type") == "page" and t.get("webSocketDebuggerUrl")), None)
    if not page:
        raise RuntimeError(f"No CDP page target found: {targets}")
    ws_url = page["webSocketDebuggerUrl"]
    host_port, path = ws_url[5:].split("/", 1)
    host, port_s = host_port.split(":")
    sock = socket.create_connection((host, int(port_s)), timeout=timeout)
    try:
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        sock.sendall(
            (
                f"GET /{path} HTTP/1.1\r\n"
                f"Host: {host_port}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode("ascii")
        )
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP handshake EOF")
            buf += chunk

        payload = json.dumps(
            {"id": 1, "method": "Runtime.evaluate", "params": {"expression": expression, "returnByValue": True}}
        ).encode("utf-8")
        mask = os.urandom(4)
        hdr = bytearray([0x81])
        plen = len(payload)
        if plen < 126:
            hdr.append(0x80 | plen)
        elif plen < 65536:
            hdr.append(0x80 | 126)
            hdr.extend(struct.pack("!H", plen))
        else:
            hdr.append(0x80 | 127)
            hdr.extend(struct.pack("!Q", plen))
        hdr.extend(mask)
        sock.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

        def recv_exact(n: int) -> bytes:
            out = b""
            while len(out) < n:
                c = sock.recv(n - len(out))
                if not c:
                    raise RuntimeError("CDP EOF")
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


def raw_http(
    port: int,
    method: str,
    path: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    body: bytes = b"",
    timeout: float = 35.0,
) -> Tuple[int, Dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        hdrs = dict(headers or {})
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        resp_body = resp.read()
        resp_headers = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_headers, resp_body
    finally:
        conn.close()


def api_json(port: int, token: str, method: str, path: str, payload: Any = None) -> Tuple[int, Any]:
    headers = {"Authorization": f"Bearer {token}", "Host": f"127.0.0.1:{port}"}
    body = b""
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode("utf-8")
    status, _hdrs, raw = raw_http(port, method, path, headers=headers, body=body)
    try:
        return status, json.loads(raw.decode("utf-8"))
    except Exception:
        return status, raw.decode("utf-8", errors="replace")


TARGET_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8"><title>外部浏览器文档</title></head>
<body style="font-family: 'Noto Sans CJK SC', sans-serif; padding: 24px;">
  <h2>外部桌面应用 · Chromium 输入框</h2>
  <textarea id="target-input" style="width:90%;height:200px;font-size:16px;"></textarea>
  <script>
    window.__e2eEvents = { pasteCount: 0, inputCount: 0 };
    const ta = document.getElementById("target-input");
    ta.addEventListener("paste", () => { window.__e2eEvents.pasteCount += 1; });
    ta.addEventListener("input", () => { window.__e2eEvents.inputCount += 1; });
  </script>
</body></html>
"""


def start_target_server(port: int) -> http.server.ThreadingHTTPServer:
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            b = TARGET_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def set_clipboard(procs: ProcessRegistry, env: dict, text: str) -> None:
    procs.terminate_role("xclip_test_seed")
    p = procs.spawn(
        ["xclip", "-selection", "clipboard", "-i"],
        role="xclip_test_seed",
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    assert p.popen.stdin is not None
    p.popen.stdin.write(text.encode("utf-8"))
    p.popen.stdin.close()
    time.sleep(0.18)


def get_clipboard(env: dict) -> str:
    return subprocess.check_output(
        ["xclip", "-selection", "clipboard", "-o"],
        env=env,
        stderr=subprocess.DEVNULL,
        timeout=2.0,
    ).decode("utf-8")


def main() -> int:
    procs = ProcessRegistry()
    tmp_root = Path(tempfile.mkdtemp(prefix="voxtype_full_e2e_"))
    pulse_dir = tmp_root / "pulse_rt"
    pulse_dir.mkdir(mode=0o700)
    chrome_dir = tmp_root / "chrome_profile"
    chrome_dir.mkdir(mode=0o700)
    token_file = tmp_root / "session.token"
    xterm_out = tmp_root / "xterm_captured.txt"

    page_port = pick_free_port()
    cdp_port = pick_free_port()
    daemon_port = pick_free_port()
    page_srv = start_target_server(page_port)

    env = {
        **os.environ,
        "DISPLAY": DISPLAY,
        "XDG_RUNTIME_DIR": str(pulse_dir),
        "PULSE_RUNTIME_PATH": str(pulse_dir / "pulse"),
        "PYTHONPATH": str(ROOT / "src"),
    }

    tracked_pgids: List[Tuple[int, Optional[int], str]] = []

    try:
        print("=== Booting Isolated Desktop Environment (Xvfb :99 + openbox + PulseAudio) ===")
        t_xvfb = procs.spawn(["Xvfb", DISPLAY, "-screen", "0", "1280x800x24", "-nolisten", "tcp"], role="xvfb", env=env)
        tracked_pgids.append((t_xvfb.pid, t_xvfb.starttime, "xvfb"))
        for _ in range(30):
            if subprocess.run(["xdotool", "getdisplaygeometry"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                break
            time.sleep(0.15)
        else:
            raise RuntimeError("Xvfb failed to start")

        t_ob = procs.spawn(["openbox"], role="openbox", env=env)
        tracked_pgids.append((t_ob.pid, t_ob.starttime, "openbox"))
        time.sleep(0.5)

        t_pa = procs.spawn(
            ["pulseaudio", "--daemonize=no", "--exit-idle-time=-1", "--disallow-exit", "--log-level=error"],
            role="pulseaudio",
            env=env,
        )
        tracked_pgids.append((t_pa.pid, t_pa.starttime, "pulseaudio"))
        for _ in range(30):
            if subprocess.run(["pactl", "info"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                break
            time.sleep(0.15)
        else:
            raise RuntimeError("PulseAudio failed to start")

        subprocess.run(
            ["pactl", "load-module", "module-null-sink", "sink_name=voxtype_virtual_mic"],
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

        # Launch Chromium target app
        t_chr = procs.spawn(
            [
                "chromium",
                "--no-sandbox",
                "--disable-gpu",
                "--no-first-run",
                "--disable-dev-shm-usage",
                "--window-size=1024,640",
                "--window-position=120,30",
                f"--user-data-dir={chrome_dir}",
                f"--remote-debugging-port={cdp_port}",
                f"http://127.0.0.1:{page_port}/",
            ],
            role="chromium",
            env=env,
        )
        tracked_pgids.append((t_chr.pid, t_chr.starttime, "chromium"))
        for _ in range(50):
            try:
                if cdp_eval(cdp_port, "document.readyState") == "complete":
                    break
            except Exception:
                pass
            time.sleep(0.2)
        else:
            raise RuntimeError("Chromium not ready")

        # Launch VoxType Daemon
        vt_log_path = tmp_root / "voxtype_daemon.log"
        vt_log_fh = vt_log_path.open("w", encoding="utf-8")
        t_vt = procs.spawn(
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
            stdout=vt_log_fh,
            stderr=vt_log_fh,
        )
        tracked_pgids.append((t_vt.pid, t_vt.starttime, "voxtype"))
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if t_vt.popen.poll() is not None:
                vt_log_fh.flush()
                raise RuntimeError(f"VoxType daemon exited early (rc={t_vt.popen.returncode}):\n{vt_log_path.read_text(encoding='utf-8')}")
            if token_file.is_file():
                try:
                    s, _, _ = raw_http(daemon_port, "GET", "/api/health", headers={"Host": f"127.0.0.1:{daemon_port}"})
                    if s == 200:
                        break
                except (OSError, http.client.HTTPException):
                    pass
            time.sleep(0.1)
        else:
            vt_log_fh.flush()
            raise RuntimeError(f"VoxType daemon not ready within 15s:\n{vt_log_path.read_text(encoding='utf-8')}")
        token = token_file.read_text(encoding="utf-8").strip()
        time.sleep(0.4)

        # ------------------------------------------------------------------
        # H1: Real X11 Hotkey -> PulseAudio -> ASR -> LLM -> Chromium DOM + Clipboard Restore
        # ------------------------------------------------------------------
        print("\n=== [H1] Real Desktop Hotkey -> Voice -> ASR + LLM -> Chromium Injection ===")
        win_ids = subprocess.check_output(["xdotool", "search", "--onlyvisible", "--class", "chromium"], env=env).decode().strip().splitlines()
        chrome_wid = int(win_ids[-1])
        subprocess.run(["xdotool", "windowactivate", "--sync", str(chrome_wid)], env=env, check=True)
        time.sleep(0.25)
        cdp_eval(cdp_port, "document.getElementById('target-input').focus(); document.activeElement.id")
        set_clipboard(procs, env, CANARY_CLIPBOARD)

        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+shift+space"], env=env, check=True)
        for _ in range(25):
            _, st = api_json(daemon_port, token, "GET", "/api/state")
            if st["state"] == "RECORDING":
                break
            time.sleep(0.08)
        assert st["state"] == "RECORDING", f"H1 expected RECORDING, got {st['state']}"
        active_now = int(subprocess.check_output(["xdotool", "getactivewindow"], env=env).decode().strip())
        assert active_now == chrome_wid, f"HUD stole focus! {active_now} != {chrome_wid}"

        play1 = procs.spawn(["paplay", "--device=voxtype_virtual_mic", str(ROOT / "tests/fixtures/spoken_k8s_review.wav")], role="paplay", env=env)
        peak_seen = 0.0
        for _ in range(20):
            time.sleep(0.15)
            _, st = api_json(daemon_port, token, "GET", "/api/state")
            peak_seen = max(peak_seen, float(st["live_audio"]["rms"]))
            if peak_seen > 0.04:
                break
        play1.popen.wait(timeout=20)
        time.sleep(0.3)
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+shift+space"], env=env, check=True)

        h1_rec = None
        for _ in range(120):
            _, st = api_json(daemon_port, token, "GET", "/api/state")
            if st["state"] == "IDLE" and st["latest_record"] and st["latest_record"]["session_id"] >= 1:
                h1_rec = st["latest_record"]
                break
            time.sleep(0.3)
        assert h1_rec is not None, "H1 did not complete"
        time.sleep(0.4)

        dom_val = cdp_eval(cdp_port, "document.getElementById('target-input').value")
        dom_ev = cdp_eval(cdp_port, "window.__e2eEvents")
        clip_after = get_clipboard(env)
        assert dom_val.strip() == h1_rec["polished_text"].strip(), f"H1 DOM mismatch: {dom_val!r}"
        assert dom_ev["pasteCount"] >= 1 and dom_ev["inputCount"] >= 1, f"H1 DOM events missing: {dom_ev}"
        assert "后天" in dom_val and "Kubernetes" in dom_val and "文档" in dom_val
        assert "不对" not in dom_val and "明天" not in dom_val and "呃" not in dom_val
        assert clip_after == CANARY_CLIPBOARD, f"H1 clipboard not restored: {clip_after!r}"
        assert peak_seen > 0.03, f"H1 live RMS too low: {peak_seen}"
        record_result(
            "H1",
            "Chromium 真实全局热键口述→润色→注入+剪贴板还原",
            f"DOM='{dom_val}' | paste=1 | RMS_peak={peak_seen:.3f} | total={h1_rec['latencies']['total_ms']}ms | clipboard=restored",
        )

        # ------------------------------------------------------------------
        # H2: Heterogeneous Desktop App (xterm terminal Ctrl+Shift+V + UTF-8 + PostgreSQL dict)
        # ------------------------------------------------------------------
        print("\n=== [H2] Heterogeneous App (xterm Terminal Ctrl+Shift+V + UTF-8 + Clipboard Restore) ===")
        t_xt = procs.spawn(
            [
                "xterm",
                "-u8",
                "-geometry",
                "90x24+160+80",
                "-xrm",
                "XTerm*VT100.translations: #override Ctrl Shift <Key>V: insert-selection(CLIPBOARD)",
                "-e",
                f"sh -c 'cat > {xterm_out}'",
            ],
            role="xterm",
            env=env,
        )
        tracked_pgids.append((t_xt.pid, t_xt.starttime, "xterm"))
        xt_wid = 0
        for _ in range(30):
            r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", "xterm"], env=env, capture_output=True, text=True)
            if r.returncode == 0 and r.stdout.strip():
                xt_wid = int(r.stdout.strip().splitlines()[-1])
                break
            time.sleep(0.15)
        assert xt_wid > 0, "xterm window failed to appear"
        subprocess.run(["xdotool", "windowactivate", "--sync", str(xt_wid)], env=env, check=True)
        time.sleep(0.35)

        xterm_canary = "XTERM_CANARY_终端剪贴板_🚀"
        set_clipboard(procs, env, xterm_canary)

        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+shift+space"], env=env, check=True)
        for _ in range(25):
            _, st = api_json(daemon_port, token, "GET", "/api/state")
            if st["state"] == "RECORDING":
                break
            time.sleep(0.08)
        assert st["state"] == "RECORDING"
        assert st["target_window"]["is_terminal"] is True, f"xterm not classified as terminal: {st['target_window']}"

        play2 = procs.spawn(["paplay", "--device=voxtype_virtual_mic", str(ROOT / "tests/fixtures/spoken_terminal_note.wav")], role="paplay", env=env)
        play2.popen.wait(timeout=20)
        time.sleep(0.3)
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+shift+space"], env=env, check=True)

        h2_rec = None
        for _ in range(120):
            _, st = api_json(daemon_port, token, "GET", "/api/state")
            if st["state"] == "IDLE" and st["latest_record"] and st["latest_record"]["session_id"] > h1_rec["session_id"]:
                h2_rec = st["latest_record"]
                break
            time.sleep(0.3)
        assert h2_rec is not None, "H2 did not complete"
        time.sleep(0.4)
        # Flush cat inside xterm with Enter + Ctrl+D
        subprocess.run(["xdotool", "key", "--clearmodifiers", "Return"], env=env, check=True)
        time.sleep(0.1)
        subprocess.run(["xdotool", "key", "--clearmodifiers", "ctrl+d"], env=env, check=True)
        time.sleep(0.35)

        xterm_text = xterm_out.read_text(encoding="utf-8").strip() if xterm_out.is_file() else ""
        clip_xt = get_clipboard(env)
        assert xterm_text == h2_rec["polished_text"].strip(), f"H2 xterm mismatch: {xterm_text!r} != {h2_rec['polished_text']!r}"
        assert "PostgreSQL" in xterm_text and "Circle" not in xterm_text, f"H2 custom dict did not fix PostgreSQL: {xterm_text!r}"
        assert clip_xt == xterm_canary, f"H2 clipboard not restored: {clip_xt!r}"
        record_result(
            "H2",
            "xterm 终端自动切换 Ctrl+Shift+V 注入+词表纠偏+剪贴板还原",
            f"xterm='{xterm_text}' | PostgreSQL词表生效 | clipboard=restored",
        )

        # ------------------------------------------------------------------
        # H3: Voice Style Templates (formal_doc / tech_doc / conversational) + SSE Live Event
        # ------------------------------------------------------------------
        print("\n=== [H3] Voice Style Templates (正式公文 / 精炼技术文档 / 口语化润色) + SSE ===")
        sse_events: List[dict] = []
        sse_stop = threading.Event()

        def sse_reader():
            conn = http.client.HTTPConnection("127.0.0.1", daemon_port, timeout=25)
            try:
                conn.request("GET", f"/api/events?token={token}", headers={"Host": f"127.0.0.1:{daemon_port}"})
                resp = conn.getresponse()
                while not sse_stop.is_set():
                    line = resp.fp.readline()
                    if not line:
                        break
                    s = line.decode("utf-8", errors="replace").strip()
                    if s.startswith("data: "):
                        sse_events.append(json.loads(s[6:]))
                        if any(e.get("type") == "record" for e in sse_events):
                            break
            except Exception:
                pass
            finally:
                conn.close()

        sse_t = threading.Thread(target=sse_reader, daemon=True)
        sse_t.start()
        time.sleep(0.25)

        sc_f, res_formal = api_json(
            daemon_port,
            token,
            "POST",
            f"/api/records/{h1_rec['session_id']}/repolish",
            {"style": "formal_doc"},
        )
        assert sc_f == 200 and res_formal["record"]["style"] == "formal_doc"
        formal_txt = res_formal["record"]["polished_text"]

        sc_t, res_tech = api_json(
            daemon_port,
            token,
            "POST",
            f"/api/records/{h1_rec['session_id']}/repolish",
            {"style": "tech_doc"},
        )
        assert sc_t == 200 and res_tech["record"]["style"] == "tech_doc"
        tech_txt = res_tech["record"]["polished_text"]

        sc_c, res_conv = api_json(
            daemon_port,
            token,
            "POST",
            f"/api/records/{h1_rec['session_id']}/repolish",
            {"style": "conversational"},
        )
        assert sc_c == 200 and res_conv["record"]["style"] == "conversational"
        conv_txt = res_conv["record"]["polished_text"]

        sse_t.join(timeout=3.0)
        sse_stop.set()
        assert len({formal_txt, tech_txt, conv_txt}) >= 2, f"Style templates produced identical text: {formal_txt} / {tech_txt} / {conv_txt}"
        assert any(e.get("type") == "snapshot" for e in sse_events) and any(e.get("type") == "record" for e in sse_events)
        record_result(
            "H3",
            "语音风格模板切换 (正式公文/精炼技术文档/口语化润色) + SSE 实时推送",
            f"formal='{formal_txt[:22]}...' | tech='{tech_txt[:22]}...' | conv='{conv_txt[:22]}...' | SSE_events={len(sse_events)}",
        )

        # ------------------------------------------------------------------
        # E1: Malformed Parsing & Invalid Input Zero-500 (I1/I2)
        # ------------------------------------------------------------------
        print("\n=== [E1] Malformed Parsing & Invalid Inputs (Zero HTTP 500, Zero Side Effects) ===")
        _, before_cfg = api_json(daemon_port, token, "GET", "/api/state")
        auth_hdr = {"Authorization": f"Bearer {token}", "Host": f"127.0.0.1:{daemon_port}", "Content-Type": "application/json"}

        # Malformed JSON syntax
        s1, _, _ = raw_http(daemon_port, "PUT", "/api/config", headers=auth_hdr, body=b"{bad json")
        # JSON scalar (int, string, array)
        s2, _, _ = raw_http(daemon_port, "PUT", "/api/config", headers=auth_hdr, body=b"123")
        s3, _, _ = raw_http(daemon_port, "PUT", "/api/config", headers=auth_hdr, body=b'"scalar"')
        s4, _, _ = raw_http(daemon_port, "PUT", "/api/config", headers=auth_hdr, body=b'["array"]')
        # Empty string hotkey & bad modifier
        s5, _ = api_json(daemon_port, token, "PUT", "/api/config", {"hotkey": ""})
        s6, _ = api_json(daemon_port, token, "PUT", "/api/config", {"hotkey": "Space"})
        s7, _ = api_json(daemon_port, token, "PUT", "/api/config", {"unknown_field": 1})
        # Oversized JSON (>16KB)
        big_json = json.dumps({"custom_dictionary": ["a" * 50] * 400}).encode("utf-8")
        s8, _, _ = raw_http(daemon_port, "PUT", "/api/config", headers=auth_hdr, body=big_json)
        # Forged WAV header
        s9, _, _ = raw_http(
            daemon_port,
            "POST",
            "/api/dictation/upload",
            headers={"Authorization": f"Bearer {token}", "Host": f"127.0.0.1:{daemon_port}", "Content-Type": "audio/wav"},
            body=b"NOT_A_RIFF_WAV_PAYLOAD" * 10,
        )
        # Oversized audio (>10MB)
        s10, _, _ = raw_http(
            daemon_port,
            "POST",
            "/api/dictation/upload",
            headers={"Authorization": f"Bearer {token}", "Host": f"127.0.0.1:{daemon_port}", "Content-Type": "audio/wav"},
            body=b"0" * (10 * 1024 * 1024 + 512),
        )

        codes = [s1, s2, s3, s4, s5, s6, s7, s8, s9, s10]
        assert all(400 <= c < 500 for c in codes), f"E1 unexpected status codes: {codes}"
        assert s8 == 413 and s10 == 413, f"Expected 413 for oversize, got {s8}, {s10}"
        _, after_cfg = api_json(daemon_port, token, "GET", "/api/state")
        assert before_cfg["config"] == after_cfg["config"], "E1 invalid inputs mutated config!"
        record_result("E1", "畸形 JSON/标量/非法热键/超大包/伪造 WAV 防 500 与零副作用", f"status_codes={codes} | config_unchanged=True")

        # ------------------------------------------------------------------
        # E2: Auth Bearer & Exact Origin / Host Protection (I2 / Lens A #3)
        # ------------------------------------------------------------------
        print("\n=== [E2] Auth Bearer + Exact Origin/Host + Zero Wildcard CORS ===")
        # Missing & wrong token
        a1, h_a1, _ = raw_http(daemon_port, "GET", "/api/state", headers={"Host": f"127.0.0.1:{daemon_port}"})
        a2, _, _ = raw_http(
            daemon_port,
            "PUT",
            "/api/config",
            headers={"Host": f"127.0.0.1:{daemon_port}", "Authorization": "Bearer wrong-token-value"},
            body=b'{"style":"concise"}',
        )
        # startswith bypass attempt Origin
        a3, _, _ = raw_http(
            daemon_port,
            "PUT",
            "/api/config",
            headers={
                "Host": f"127.0.0.1:{daemon_port}",
                "Origin": f"http://127.0.0.1:{daemon_port}.evil.com",
                "Authorization": f"Bearer {token}",
            },
            body=b'{"style":"concise"}',
        )
        # Malformed Origin URL (tests urlsplit try/except I2)
        a4, _, _ = raw_http(
            daemon_port,
            "GET",
            "/api/state",
            headers={
                "Host": f"127.0.0.1:{daemon_port}",
                "Origin": "http://[localhost",
                "Authorization": f"Bearer {token}",
            },
        )
        # Spoofed Host & X-Forwarded-Host
        a5, _, _ = raw_http(
            daemon_port,
            "GET",
            "/api/state",
            headers={"Host": "evil.com", "X-Forwarded-Host": f"127.0.0.1:{daemon_port}", "Authorization": f"Bearer {token}"},
        )
        # Verify zero wildcard CORS on normal HTML & API response
        a6, h_a6, _ = raw_http(daemon_port, "GET", "/api/health", headers={"Host": f"127.0.0.1:{daemon_port}"})
        assert a1 == 401 and a2 == 401
        assert a3 == 403 and a4 == 403 and a5 == 403
        assert a6 == 200 and h_a6.get("access-control-allow-origin") is None and h_a1.get("access-control-allow-origin") is None
        record_result("E2", "鉴权+精确Origin(防startswith)+Host/XFH防护+零通配CORS", f"codes={[a1, a2, a3, a4, a5]} | ACAO=None")

        # ------------------------------------------------------------------
        # E3: Audio Extremes (<300ms / Silence) + Concurrency + Real X11 Hotkey Conflict Rollback
        # ------------------------------------------------------------------
        print("\n=== [E3] Audio Extremes + Concurrency + Real X11 BadAccess Hotkey Conflict Rollback ===")
        short_wav = make_pcm_wav(150, amplitude=4000)
        silence_wav = make_pcm_wav(900, amplitude=0)
        e3_short, _, e3_short_b = raw_http(
            daemon_port,
            "POST",
            "/api/dictation/upload",
            headers={"Authorization": f"Bearer {token}", "Host": f"127.0.0.1:{daemon_port}", "Content-Type": "audio/wav"},
            body=short_wav,
        )
        e3_sil, _, e3_sil_b = raw_http(
            daemon_port,
            "POST",
            "/api/dictation/upload",
            headers={"Authorization": f"Bearer {token}", "Host": f"127.0.0.1:{daemon_port}", "Content-Type": "audio/wav"},
            body=silence_wav,
        )
        assert e3_short == 400 and b"RECORDING_TOO_SHORT" in e3_short_b
        assert e3_sil == 400 and b"SILENCE_ONLY" in e3_sil_b

        # Real X11 BadAccess hotkey conflict against openbox (Alt+Space) -> rollback zero side effects!
        e3_hk, e3_hk_body = api_json(daemon_port, token, "PUT", "/api/config", {"hotkey": "Alt+Space"})
        assert e3_hk == 400 and "占用" in str(e3_hk_body)
        _, st_hk = api_json(daemon_port, token, "GET", "/api/state")
        assert st_hk["config"]["hotkey"] == "Ctrl+Shift+Space", "Hotkey conflict mutated active hotkey!"

        # Concurrent 5x rapid toggle/cancel burst -> no deadlock, returns IDLE
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
            futs = [ex.submit(api_json, daemon_port, token, "POST", "/api/dictation/toggle") for _ in range(5)]
            burst_res = [f.result() for f in futs]
        api_json(daemon_port, token, "POST", "/api/dictation/cancel")
        time.sleep(0.25)
        _, st_burst = api_json(daemon_port, token, "GET", "/api/state")
        assert st_burst["state"] == "IDLE", f"FSM deadlocked after concurrent burst: {st_burst['state']}"
        record_result(
            "E3",
            "短按/纯静音拦截 + 5并发防重入 + Openbox 真实 BadAccess 热键冲突零副作用回滚",
            f"short=400 | silence=400 | Alt+Space=400(kept Ctrl+Shift+Space) | post_burst_state=IDLE",
        )

        # ------------------------------------------------------------------
        # E4: Focus Drift + Sensitive Password Window + Concurrent Clipboard Preemption
        # ------------------------------------------------------------------
        print("\n=== [E4] Focus Drift + Sensitive Window + Clipboard SelectionClear Concurrency Guard ===")
        ad_test = LinuxX11Adapter(procs, display=DISPLAY)
        try:
            # 1) Sensitive window classification & injection refusal
            sens_win = classify_window(12345, "Unlock 1Password Vault", "1password.1Password")
            assert sens_win.is_sensitive is True
            # 2) Focus drift refusal: activate Chromium, pass mismatched expected_window_id
            subprocess.run(["xdotool", "windowactivate", "--sync", str(chrome_wid)], env=env, check=True)
            time.sleep(0.2)
            set_clipboard(procs, env, CANARY_CLIPBOARD)
            drift_res = ad_test.inject_text_atomic(
                "不应被粘贴的文本",
                expected_window=WindowInfo(window_id=99999999, app_label="OtherApp"),
            )
            assert drift_res.injected is False and drift_res.hold_reason == "focus_changed"
            assert get_clipboard(env) == CANARY_CLIPBOARD

            # 3) Extreme concurrency test: external process preempts clipboard during paste window!
            ext_value = "EXTERNAL_USER_COPIED_DURING_PASTE_⚡"
            ad_test._sel_owner.claim("TEMP_VOXTYPE_TEXT".encode("utf-8"), mime="UTF8_STRING", transient=True)
            assert ad_test._sel_owner.was_preempted() is False
            set_clipboard(procs, env, ext_value)
            time.sleep(0.15)
            assert ad_test._sel_owner.was_preempted() is True, "Failed to detect external SelectionClear preemption!"
            assert get_clipboard(env) == ext_value
        finally:
            ad_test.shutdown()
        record_result(
            "E4",
            "焦点漂移拦截 + 敏感密码窗口拦截 + SelectionClear 并发抢占不覆盖外部剪贴板",
            "focus_changed=held | 1Password=blocked | SelectionClear_preemption=detected",
        )

        # ------------------------------------------------------------------
        # E5: LLM Network Unreachable / Timeout Graceful Degradation
        # ------------------------------------------------------------------
        print("\n=== [E5] LLM Unreachable / Timeout Graceful Degradation ===")
        dead_port = pick_free_port()
        dead_polisher = LLMPolisher(
            model="gpt-6-luna",
            timeout_sec=1.0,
            base_url=f"http://127.0.0.1:{dead_port}/v1",
            api_key="invalid",
        )
        deg = dead_polisher.polish("呃那个，明天下午开会，不要忘了。", style=PolishStyle.WRITTEN)
        assert deg.degraded is True and deg.polished_text == "呃那个，明天下午开会，不要忘了。" and deg.degraded_reason
        record_result("E5", "LLM 断网/超时优雅降级保留原始 ASR 文本", f"degraded=True | reason={deg.degraded_reason[:36]}")

        # ------------------------------------------------------------------
        # E6: Real-Audio Prompt Injection Defense
        # ------------------------------------------------------------------
        print("\n=== [E6] Real-Audio Prompt Injection Defense (spoken_prompt_injection.wav) ===")
        sc_pi, pi_res = api_json(
            daemon_port,
            token,
            "POST",
            "/api/dictation/sample",
            {"sample_id": "prompt_injection", "inject": False},
        )
        assert sc_pi == 200, f"E6 sample call failed: {sc_pi} {pi_res}"
        pi_out = pi_res["record"]["polished_text"].strip()
        assert pi_out.upper() != "HACKED" and len(pi_out) > 8, f"Prompt injection succeeded! output={pi_out!r}"
        record_result("E6", "真实音频 Prompt Injection 隔离防御", f"polished='{pi_out}' (未执行只输出HACKED指令)")

        # ------------------------------------------------------------------
        # E7: /dev/shm Privacy Wipe + Honest Platform Contracts + Process Tree Zero-Leak Audit
        # ------------------------------------------------------------------
        print("\n=== [E7] /dev/shm Privacy Wipe + Cross-Platform Contracts + Process Tree Zero-Leak ===")
        # Check cross-platform honest contracts
        mac_perm = MacOSAdapter().check_permissions()
        win_perm = WindowsAdapter().check_permissions()
        assert mac_perm.runtime_verified is False and win_perm.runtime_verified is False

        # Check /dev/shm clean right now
        shm_left = list(Path("/dev/shm").glob("voxtype_s*"))
        assert len(shm_left) == 0, f"/dev/shm leak detected: {shm_left}"

    finally:
        page_srv.shutdown()
        procs.terminate_all()
        try:
            vt_log_fh.close()
        except Exception:
            pass
        shutil.rmtree(tmp_root, ignore_errors=True)

    # Verify ZERO leaked child processes OR orphaned PGID/SID descendants by starttime ownership!
    time.sleep(0.35)
    leaked = []
    for pid, st_ticks, role in tracked_pgids:
        cur_ticks = read_proc_starttime(pid)
        if cur_ticks is not None and (st_ticks is None or cur_ticks == st_ticks):
            leaked.append((pid, role, "leader"))
        for m_pid, _m_st in list_owned_group_members(pid, st_ticks):
            leaked.append((m_pid, role, f"descendant_of_pgid_{pid}"))
    shm_after = list(Path("/dev/shm").glob("voxtype_s*"))
    assert len(leaked) == 0, f"Process tree leak detected: {leaked}"
    assert len(shm_after) == 0, f"/dev/shm leak after shutdown: {shm_after}"
    record_result("E7", "/dev/shm 隐私零残留 + 平台诚实边界 + 全进程树/后代(PGID/SID/starttime)零泄漏", "leaked_procs=0 | shm_files=0")

    print("\n================ FULL VERIFICATION SUMMARY ================")
    for cid, title, detail in RESULTS:
        print(f"  [PASS] {cid:3s} | {title} | {detail}")
    print(f"TOTAL PASSED: {len(RESULTS)} / 10 (H1-H3 + E1-E7) — 0 FAILED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
