#!/usr/bin/env python3
"""
Real headless Chromium E2E & responsive visual check (Desktop 1440x900 + Mobile 390x844).
Asserts: 0 console errors, 0 pageerrors, 0 horizontal overflow, real SSE v1 -> v2 Delta flow,
explicit coverage line visibility, and static PARSE_ERROR rendering.
"""
from __future__ import annotations

import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080").rstrip("/")
OUT_DIR = Path(__file__).resolve().parent.parent / "docs" / "audit_evidence"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def run_check():
    with sync_playwright() as p:
        launch_kwargs = {"headless": True, "args": ["--no-sandbox"]}
        if Path("/usr/bin/chromium").exists():
            launch_kwargs["executable_path"] = "/usr/bin/chromium"
        browser = p.chromium.launch(**launch_kwargs)

        # --- 1. Desktop 1440x900 ---
        ctx_d = browser.new_context(viewport={"width": 1440, "height": 900})
        page = ctx_d.new_page()
        d_console_errs: list[str] = []
        d_page_errs: list[str] = []
        page.on("console", lambda m: d_console_errs.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: d_page_errs.append(str(e)))

        page.goto(BASE, wait_until="networkidle")
        page.click("#btn-run-builtin")
        page.wait_for_function("document.getElementById('verdict-badge').textContent === 'BLOCKED'", timeout=20000)
        cov_txt = page.locator("#coverage-line").inner_text()
        assert "100%" in cov_txt and "builtin_fs_url" in cov_txt, f"Unexpected desktop coverage line: {cov_txt}"
        overflow_d1 = page.evaluate("document.documentElement.scrollWidth > window.innerWidth")
        assert not overflow_d1, "Desktop horizontal overflow detected on v1 view!"
        page.screenshot(path=str(OUT_DIR / "desktop_v1_blocked.png"), full_page=False)

        page.click("#btn-delta-v2")
        page.wait_for_function("document.getElementById('verdict-badge').textContent === 'SHIP_READY'", timeout=20000)
        delta_txt = page.locator("#delta-headline").inner_text()
        assert "Delta Re-Verify" in delta_txt and "翻绿" in delta_txt, delta_txt
        page.screenshot(path=str(OUT_DIR / "desktop_v2_delta.png"), full_page=False)
        assert not d_console_errs, f"Desktop console errors: {d_console_errs}"
        assert not d_page_errs, f"Desktop pageerrors: {d_page_errs}"
        ctx_d.close()
        print(f"[PASS] UI Desktop 1440x900: v1 BLOCKED -> v2 Delta SHIP_READY, 0 console/page errors, 0 overflow ({cov_txt})")

        # --- 2. Mobile 390x844 ---
        ctx_m = browser.new_context(viewport={"width": 390, "height": 844})
        mp = ctx_m.new_page()
        m_console_errs: list[str] = []
        m_page_errs: list[str] = []
        mp.on("console", lambda m: m_console_errs.append(m.text) if m.type == "error" else None)
        mp.on("pageerror", lambda e: m_page_errs.append(str(e)))

        mp.goto(BASE, wait_until="networkidle")
        mp.click("#btn-run-builtin")
        mp.wait_for_function("document.getElementById('verdict-badge').textContent === 'BLOCKED'", timeout=20000)
        m_overflow = mp.evaluate("document.documentElement.scrollWidth > window.innerWidth")
        assert not m_overflow, f"Mobile 390px horizontal overflow detected!"
        mp.screenshot(path=str(OUT_DIR / "mobile_390_v1.png"), full_page=False)

        # Verify Static PARSE_ERROR on mobile viewport too
        mp.click("button[data-mode='static']")
        mp.fill("#static-code", "def broken(:\n  @@@\n")
        mp.click("#btn-run-static")
        mp.wait_for_function("document.getElementById('static-result').innerText.includes('PARSE_ERROR')", timeout=10000)
        m_overflow2 = mp.evaluate("document.documentElement.scrollWidth > window.innerWidth")
        assert not m_overflow2, "Mobile 390px horizontal overflow detected on static tab!"
        assert not m_console_errs, f"Mobile console errors: {m_console_errs}"
        assert not m_page_errs, f"Mobile pageerrors: {m_page_errs}"
        ctx_m.close()
        browser.close()
        print("[PASS] UI Mobile 390x844: live v1 BLOCKED + static PARSE_ERROR, 0 console/page errors, 0 horizontal overflow")


if __name__ == "__main__":
    run_check()
