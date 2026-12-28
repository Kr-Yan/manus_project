#!/usr/bin/env python3
"""
CipherPeer Full E2E Cryptographic & Security Verification Suite (Zero-Mock).
Exercises real Web Crypto API, WebRTC DataChannel P2P, WSS Blind Relay,
Tamper/AAD/Replay attack rejection, Rekey + Concurrent Rekey tie-breaker,
ROOM_FULL intruder rejection, XSS neutralization, Privacy Curtain, Panic Wipe,
zero storage persistence, and mobile viewport layout.
"""

import socket
import subprocess
import sys
import time
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:3000"
CHROMIUM_PATH = "/usr/bin/chromium"
SECRET_MARKER = "TOP_SECRET_E2E_9421"
XSS_PAYLOAD = '<img src=x onerror="window.__cipherpeer_xss=1"><script>window.__cipherpeer_xss=2</script>'


def assert_eq(actual, expected, label: str):
    if actual != expected:
        raise AssertionError(f"[{label}] expected {expected!r}, got {actual!r}")


def main() -> int:
    console_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, executable_path=CHROMIUM_PATH)
        ctx_a = browser.new_context(viewport={"width": 1360, "height": 840})
        ctx_b = browser.new_context(viewport={"width": 1360, "height": 840})
        ctx_c = browser.new_context(viewport={"width": 1360, "height": 840})
        ctx_mobile = browser.new_context(viewport={"width": 390, "height": 844})

        page_a = ctx_a.new_page()
        page_b = ctx_b.new_page()
        page_c = ctx_c.new_page()
        page_m = ctx_mobile.new_page()

        for tag, pg in [("A", page_a), ("B", page_b), ("C", page_c), ("M", page_m)]:
            pg.on("console", lambda m, t=tag: console_errors.append(f"{t}:console:{m.text}") if m.type == "error" else None)
            pg.on("pageerror", lambda e, t=tag: console_errors.append(f"{t}:pageerror:{e}"))

        # ── E2E-1: Accountless room join, #room= URL scrubbing, WebRTC P2P Direct, Safety Number ──
        print("[E2E-1] Testing room creation, #room= URL scrubbing, WebRTC P2P Direct & Safety Number...")
        page_a.goto(BASE, wait_until="networkidle")
        page_a.get_by_test_id("generate-room-code-btn").click()
        room_code = page_a.get_by_test_id("room-code-input").input_value()
        assert len(room_code) >= 16, f"Unexpected short room code: {room_code}"
        page_a.get_by_test_id("join-room-btn").click()
        page_a.get_by_test_id("waiting-peer-card").wait_for(timeout=6000)

        page_b.goto(f"{BASE}/#room={room_code}", wait_until="networkidle")
        assert "#room=" not in page_b.url, f"URL fragment leaked in address bar: {page_b.url}"
        assert_eq(page_b.get_by_test_id("room-code-input").input_value(), room_code, "fragment_import")
        page_b.get_by_test_id("join-room-btn").click()

        page_a.get_by_test_id("wiretap-p2p-banner").wait_for(timeout=10000)
        page_b.get_by_test_id("wiretap-p2p-banner").wait_for(timeout=10000)

        # Bidirectional P2P encrypted messages with Chinese + Emoji multi-byte UTF-8
        p2p_msg_a = "你好 Peer B 🔐！这是一条 WebRTC P2P 直连加密消息。"
        page_a.get_by_test_id("message-input").fill(p2p_msg_a)
        page_a.get_by_test_id("send-message-btn").click()
        page_b.get_by_test_id("msg-peer").first.wait_for(timeout=5000)
        assert p2p_msg_a in page_b.get_by_test_id("msg-peer").first.inner_text()

        # Verify P2P wiretap honestly displays 0 ciphertexts via server
        assert "0 条" in page_a.get_by_test_id("wiretap-p2p-banner").inner_text()

        # Verify identical Safety Numbers
        page_a.get_by_test_id("audit-tab-verify").click()
        page_b.get_by_test_id("audit-tab-verify").click()
        sn_a_e1 = page_a.get_by_test_id("safety-number-readout").inner_text().strip()
        sn_b_e1 = page_b.get_by_test_id("safety-number-readout").inner_text().strip()
        assert_eq(sn_a_e1, sn_b_e1, "epoch1_safety_number")
        page_a.get_by_test_id("toggle-verify-btn").click()
        assert "已核验" in page_a.get_by_test_id("verify-status-badge").inner_text()
        print(f"  PASS: WebRTC P2P Direct connected; Safety Number E1 = {sn_a_e1}; 0 server ciphertexts.")

        # ── E2E-2: Blind Relay Wiretap Zero-Plaintext Audit ──
        print("[E2E-2] Testing Blind Relay fallback & Server-Eye Wiretap zero-plaintext audit...")
        page_a.get_by_test_id("audit-tab-wiretap").click()
        page_a.get_by_test_id("audit-force-relay-switch").click()
        page_a.get_by_test_id("wiretap-relay-banner").wait_for(timeout=5000)

        page_a.get_by_test_id("message-input").fill(SECRET_MARKER)
        page_a.get_by_test_id("send-message-btn").click()
        page_a.get_by_test_id("wiretap-cipher-card").first.wait_for(timeout=5000)

        # Peer B decrypts the blind-relayed message cleanly
        page_b.wait_for_function(
            f"() => document.querySelector('[data-testid=\"chat-timeline\"]').innerText.includes('{SECRET_MARKER}')",
            timeout=5000,
        )
        wiretap_text = page_a.get_by_test_id("wiretap-panel").inner_text()
        assert SECRET_MARKER not in wiretap_text, "CRITICAL: plaintext leaked into Server-Eye Wiretap!"
        assert room_code not in wiretap_text, "CRITICAL: raw roomCode leaked into Server-Eye Wiretap!"
        ct_b64 = page_a.get_by_test_id("wiretap-ciphertext-b64").first.inner_text().strip()
        assert len(ct_b64) >= 24, f"Expected real Base64 ciphertext, got: {ct_b64}"
        print(f"  PASS: Blind Relay ciphertext captured ({len(ct_b64)} B64 chars); ZERO plaintext/roomCode.")

        # ── E2E-3 & E2E-4: Live 1-bit Ciphertext Tamper, AAD Tamper & Replay Rejection ──
        print("[E2E-3/4] Testing live 1-bit Tamper, AAD Tamper & Replay attack rejections...")
        page_a.get_by_test_id("audit-tab-lab").click()
        page_b.get_by_test_id("audit-tab-lab").click()

        page_a.get_by_test_id("lab-tamper-ct-btn").click()
        page_b.wait_for_function(
            "() => document.querySelector('[data-testid=\"stat-tamper-blocked\"]').innerText.trim() === '1'",
            timeout=5000,
        )

        page_a.get_by_test_id("lab-tamper-aad-btn").click()
        page_b.wait_for_function(
            "() => document.querySelector('[data-testid=\"stat-tamper-blocked\"]').innerText.trim() === '2'",
            timeout=5000,
        )

        page_a.get_by_test_id("lab-replay-btn").click()
        page_b.wait_for_function(
            "() => document.querySelector('[data-testid=\"stat-replay-blocked\"]').innerText.trim() === '1'",
            timeout=5000,
        )

        timeline_b = page_b.get_by_test_id("chat-timeline").inner_text()
        assert "TAMPER_PROBE_PAYLOAD" not in timeline_b, "Tampered payload rendered in chat!"
        assert "AAD_TAMPER_PROBE" not in timeline_b, "AAD tampered payload rendered in chat!"
        assert "TAMPER_DETECTED" in timeline_b and "REPLAY_REJECTED" in timeline_b
        print("  PASS: Peer B blocked 2 tamper attacks (ct + AAD) and 1 replay attack with crimson alerts.")

        # ── E2E-5: Active Rekey (E1 -> E2) & Concurrent Rekey Tie-Breaker (E2 -> E3) ──
        print("[E2E-5] Testing active Rekey (Epoch 1 -> 2) & concurrent Rekey tie-breaker (Epoch 2 -> 3)...")
        page_a.get_by_test_id("audit-tab-verify").click()
        page_b.get_by_test_id("audit-tab-verify").click()

        page_a.get_by_test_id("rekey-btn").click()
        page_a.wait_for_function(
            f"() => document.querySelector('[data-testid=\"safety-number-readout\"]').innerText.trim() !== '{sn_a_e1}'",
            timeout=6000,
        )
        page_b.wait_for_function(
            f"() => document.querySelector('[data-testid=\"safety-number-readout\"]').innerText.trim() !== '{sn_b_e1}'",
            timeout=6000,
        )
        sn_a_e2 = page_a.get_by_test_id("safety-number-readout").inner_text().strip()
        sn_b_e2 = page_b.get_by_test_id("safety-number-readout").inner_text().strip()
        assert_eq(sn_a_e2, sn_b_e2, "epoch2_safety_number")
        assert sn_a_e2 != sn_a_e1, "Safety Number did not rotate after Rekey"
        # Verification status MUST reset to 待核验 on new Epoch
        assert "待核验" in page_a.get_by_test_id("verify-status-badge").inner_text()

        # Verify post-rekey messaging works cleanly with seq reset
        rekey_msg = "Epoch 2 post-rekey verified message"
        page_a.get_by_test_id("message-input").fill(rekey_msg)
        page_a.get_by_test_id("send-message-btn").click()
        page_b.wait_for_function(
            f"() => document.querySelector('[data-testid=\"chat-timeline\"]').innerText.includes('{rekey_msg}')",
            timeout=5000,
        )

        # Concurrent Rekey collision: trigger both buttons near-simultaneously
        page_a.get_by_test_id("rekey-btn").click()
        page_b.get_by_test_id("rekey-btn").click()
        page_a.wait_for_function(
            f"() => document.querySelector('[data-testid=\"safety-number-readout\"]').innerText.trim() !== '{sn_a_e2}'",
            timeout=6000,
        )
        page_b.wait_for_function(
            f"() => document.querySelector('[data-testid=\"safety-number-readout\"]').innerText.trim() !== '{sn_b_e2}'",
            timeout=6000,
        )
        sn_a_e3 = page_a.get_by_test_id("safety-number-readout").inner_text().strip()
        sn_b_e3 = page_b.get_by_test_id("safety-number-readout").inner_text().strip()
        assert_eq(sn_a_e3, sn_b_e3, "epoch3_concurrent_rekey_safety_number")
        print(f"  PASS: Rekey E1->E2 ({sn_a_e2}) & concurrent Rekey E2->E3 ({sn_a_e3}) succeeded with 0 deadlock.")

        # ── E2E-6: 3rd Peer ROOM_FULL, XSS Neutralization, Privacy Curtain, Panic Wipe, Zero Storage & Mobile ──
        print("[E2E-6] Testing ROOM_FULL, XSS neutralization, Privacy Curtain, Panic Wipe, zero storage & mobile...")
        # 3rd peer blocked
        page_c.goto(BASE, wait_until="networkidle")
        page_c.get_by_test_id("room-code-input").fill(room_code)
        page_c.get_by_test_id("join-room-btn").click()
        page_c.get_by_test_id("lobby-error-banner").wait_for(timeout=5000)
        assert "已满" in page_c.get_by_test_id("lobby-error-banner").inner_text()

        # XSS payload sent as plain text -> must NOT execute script
        page_a.get_by_test_id("message-input").fill(XSS_PAYLOAD)
        page_a.get_by_test_id("send-message-btn").click()
        page_b.wait_for_function(
            "() => document.querySelector('[data-testid=\"chat-timeline\"]').innerText.includes('<img src=x')",
            timeout=5000,
        )
        xss_flag = page_b.evaluate("() => window.__cipherpeer_xss")
        assert xss_flag is None, f"CRITICAL: XSS executed! flag={xss_flag}"

        # Privacy Curtain toggle
        # D1 Strict Full-DOM Typography (<12px), WCAG AA Contrast (>=4.5:1), ARIA Roles & Real Keyboard Tab + Enter State Toggle
        def audit_typography_and_contrast(pg, label: str):
            report = pg.evaluate(
                """() => {
                  const cv = document.createElement('canvas');
                  cv.width = 1; cv.height = 1;
                  const ctx = cv.getContext('2d', { willReadFrequently: true });
                  const parseColor = (s) => {
                    if (!s || s === 'transparent') return null;
                    ctx.clearRect(0, 0, 1, 1);
                    ctx.fillStyle = 'rgba(0,0,0,0)';
                    ctx.fillStyle = s;
                    ctx.fillRect(0, 0, 1, 1);
                    const d = ctx.getImageData(0, 0, 1, 1).data;
                    if (d[3] === 0) return null;
                    return [d[0], d[1], d[2], d[3] / 255];
                  };
                  const blend = (fg, bg) => {
                    const a = fg[3];
                    return [fg[0]*a + bg[0]*(1-a), fg[1]*a + bg[1]*(1-a), fg[2]*a + bg[2]*(1-a), 1];
                  };
                  const effectiveBg = (el) => {
                    const layers = [];
                    let cur = el;
                    while (cur && cur.nodeType === 1) {
                      const st = getComputedStyle(cur);
                      const c = parseColor(st.backgroundColor);
                      const op = parseFloat(st.opacity);
                      if (c && c[3] * op > 0) layers.push([c[0], c[1], c[2], c[3] * op]);
                      cur = cur.parentElement;
                    }
                    let acc = [9, 12, 16, 1]; // #090C10 base canvas
                    for (let i = layers.length - 1; i >= 0; i--) acc = blend(layers[i], acc);
                    return acc;
                  };
                  const effectiveOpacity = (el) => {
                    let op = 1;
                    let cur = el;
                    while (cur && cur.nodeType === 1) {
                      op *= parseFloat(getComputedStyle(cur).opacity);
                      cur = cur.parentElement;
                    }
                    return op;
                  };
                  const relLum = ([r, g, b]) => {
                    const toLin = v => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4); };
                    return 0.2126 * toLin(r) + 0.7152 * toLin(g) + 0.7152 * toLin(b);
                  };
                  const ratio = (c1, c2) => {
                    const l1 = relLum(c1), l2 = relLum(c2);
                    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
                  };
                  const smallFonts = [];
                  const lowContrast = [];
                  for (const el of document.body.querySelectorAll('*')) {
                    const st = getComputedStyle(el);
                    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) continue;
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) continue;
                    const hasDirectText = Array.from(el.childNodes).some(
                      n => n.nodeType === 3 && n.textContent && n.textContent.trim().length > 0
                    );
                    if (!hasDirectText) continue;
                    const fs = parseFloat(st.fontSize);
                    if (fs < 12) smallFonts.push({ tag: el.tagName, fs, txt: el.innerText.slice(0, 30) });
                    const fgRaw = parseColor(st.color);
                    if (fgRaw) {
                      const effOp = effectiveOpacity(el);
                      const bg = effectiveBg(el);
                      const fg = blend([fgRaw[0], fgRaw[1], fgRaw[2], fgRaw[3] * effOp], bg);
                      const cr = ratio(fg, bg);
                      if (cr < 4.5) lowContrast.push({ tag: el.tagName, cr: Number(cr.toFixed(2)), txt: el.innerText.slice(0, 30) });
                    }
                  }
                  return { smallFonts, lowContrast };
                }"""
            )
            assert len(report["smallFonts"]) == 0, f"[{label}] Strict <12px visible text found: {report['smallFonts']}"
            assert len(report["lowContrast"]) == 0, f"[{label}] Sub-4.5:1 WCAG AA contrast text found: {report['lowContrast']}"

        for tab_id in ["wiretap", "verify", "lab", "boundaries"]:
            page_a.get_by_test_id(f"audit-tab-{tab_id}").click()
            audit_typography_and_contrast(page_a, f"workspace:{tab_id}")

        # Verify ARIA live-region & tablist semantics exist
        assert_eq(page_a.get_by_test_id("chat-timeline").get_attribute("role"), "log", "chat_timeline_role_log")
        assert_eq(page_a.get_by_test_id("chat-timeline").get_attribute("aria-live"), "polite", "chat_timeline_aria_live")

        # Real keyboard Tab traversal -> main-verify-btn -> Enter toggles verify-status-badge from 待核验 to 已核验 -> Tab to message-input
        page_a.get_by_test_id("audit-tab-verify").click()
        assert "待核验" in page_a.get_by_test_id("verify-status-badge").inner_text()
        page_a.evaluate("() => { if (document.activeElement) document.activeElement.blur(); }")
        reached_verify = False
        for _ in range(25):
            page_a.keyboard.press("Tab")
            cur_id = page_a.evaluate("() => document.activeElement?.getAttribute('data-testid')")
            if cur_id == "main-verify-btn":
                reached_verify = True
                break
        assert reached_verify, "Real keyboard Tab traversal did not reach main-verify-btn!"
        page_a.keyboard.press("Enter")
        page_a.wait_for_function(
            "() => document.querySelector('[data-testid=\"verify-status-badge\"]').innerText.includes('已核验')",
            timeout=3000,
        )
        reached_composer = False
        for _ in range(25):
            page_a.keyboard.press("Tab")
            cur_id = page_a.evaluate("() => document.activeElement?.getAttribute('data-testid')")
            if cur_id == "message-input":
                reached_composer = True
                break
        assert reached_composer, "Real keyboard Tab traversal did not reach message-input!"

        page_a.get_by_test_id("privacy-curtain-btn").click()
        page_a.get_by_test_id("privacy-curtain-overlay").wait_for(timeout=3000)
        page_a.get_by_test_id("privacy-curtain-overlay").click()
        page_a.get_by_test_id("privacy-curtain-overlay").wait_for(state="hidden", timeout=3000)

        # Panic Wipe on Peer A -> returns to lobby & Peer B locks composer
        page_a.get_by_test_id("panic-wipe-btn").click()
        page_a.get_by_test_id("room-code-input").wait_for(timeout=5000)
        assert_eq(page_a.get_by_test_id("room-code-input").input_value(), "", "panic_wipe_clears_code")
        page_b.get_by_test_id("peer-left-banner").wait_for(timeout=5000)
        assert page_b.get_by_test_id("message-input").is_disabled(), "Composer must lock after peer leaves"

        # Zero persistence check on both contexts
        for label, pg in [("A", page_a), ("B", page_b)]:
            storage = pg.evaluate(
                "() => ({ ls: localStorage.length, ss: sessionStorage.length, cookie: document.cookie })"
            )
            assert_eq(storage["ls"], 0, f"{label}_localStorage_empty")
            assert_eq(storage["ss"], 0, f"{label}_sessionStorage_empty")
            assert_eq(storage["cookie"], "", f"{label}_cookie_empty")

        # Mobile narrow viewport check (390x844) -> zero horizontal overflow
        page_m.goto(BASE, wait_until="networkidle")
        audit_typography_and_contrast(page_m, "mobile:lobby")
        overflow = page_m.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth")
        assert not overflow, "Mobile lobby has horizontal overflow!"

        # ── E2E-7: Real Browser Load of Live Production Bundle (NODE_ENV=production dist/index.js) -> 0 CSP Violations ──
        print("[E2E-7] Verifying real Chromium browser load against NODE_ENV=production dist/index.js (strict CSP)...")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            prod_port = s.getsockname()[1]
        prod_env = dict(**__import__("os").environ, NODE_ENV="production", PORT=str(prod_port))
        prod_proc = subprocess.Popen(
            ["node", "dist/index.js"],
            env=prod_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            prod_url = f"http://127.0.0.1:{prod_port}/"
            ctx_prod = browser.new_context(viewport={"width": 1280, "height": 800})
            page_prod = ctx_prod.new_page()
            prod_errors = []
            page_prod.on("pageerror", lambda err: prod_errors.append(f"pageerror:{err}"))
            page_prod.on("console", lambda msg: prod_errors.append(f"console:{msg.text}") if msg.type == "error" else None)
            page_prod.add_init_script(
                "window.__csp_violations = []; window.addEventListener('securitypolicyviolation', e => window.__csp_violations.push(e.violatedDirective));"
            )
            resp = None
            for _ in range(40):
                try:
                    resp = page_prod.goto(prod_url, wait_until="networkidle", timeout=3000)
                    if resp and resp.status == 200:
                        break
                except Exception:
                    time.sleep(0.1)
            assert resp is not None and resp.status == 200, "Production server failed to respond 200"
            prod_csp = resp.headers.get("content-security-policy", "")
            assert "script-src 'self';" in prod_csp, f"Missing strict prod script-src: {prod_csp}"
            assert "connect-src 'self';" in prod_csp, f"Missing strict prod connect-src: {prod_csp}"
            assert "'unsafe-inline'" not in prod_csp and "'unsafe-eval'" not in prod_csp, f"Unsafe prod CSP: {prod_csp}"
            page_prod.get_by_test_id("room-code-input").wait_for(timeout=5000)
            csp_violations = page_prod.evaluate("() => window.__csp_violations")
            assert len(csp_violations) == 0, f"Browser reported CSP violations on prod bundle: {csp_violations}"
            assert len(prod_errors) == 0, f"Browser errors on prod bundle: {prod_errors}"
            ctx_prod.close()
            print("  PASS: Production dist/index.js rendered cleanly in Chromium with strict CSP & 0 violations!")
        finally:
            prod_proc.terminate()
            try:
                prod_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                prod_proc.kill()

        assert len(console_errors) == 0, f"Browser console/page errors detected: {console_errors}"
        print("  PASS: ROOM_FULL, XSS neutralization, Privacy Curtain, Panic Wipe, zero storage, mobile & 0 console errors!")
        browser.close()

    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"E2E VERIFICATION FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
