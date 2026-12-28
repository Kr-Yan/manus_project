#!/usr/bin/env python3
"""Permanent real-Chromium Playwright UI E2E regression for LoomHarness.

Runs against an isolated ephemeral uvicorn server on a free random port (zero impact on port 8787).
Verifies:
  1. Scenario A: Existing-session initial 450ms delayed /api/health + in-flight SSE event ->
     triggers trailing convergence (strictly 2 /api/health calls, never cancelled by activeSessionId switch).
  2. Scenario B: 4-second continuous 80ms SSE burst during HTTP 500 error ->
     strictly 1 /api/health call (zero storm), persistent error banner, Retry recovers cleanly.
  3. Scenario C: 1440x900 desktop & 390x844 mobile (+ 3 mobile tabs) ->
     zero pageerror, zero console.error, zero horizontal overflow, live Kernel Landlock badge visible.
"""

from __future__ import annotations

import asyncio
import shutil
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import uvicorn
from playwright.sync_api import sync_playwright

from backend.server import HarnessRuntime, create_app

CHROMIUM_PATH = "/usr/bin/chromium"


def _free_port() -> int:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def _start_isolated_server(tmp: Path) -> tuple[str, HarnessRuntime, uvicorn.Server, threading.Thread]:
    ws = tmp / "workspace"
    data = tmp / "data"
    data.mkdir(parents=True, exist_ok=True)
    shutil.copytree(ROOT / "sample_workspace", ws)

    rt = HarnessRuntime(
        db_path=data / "loom.db",
        catalog_dir=ROOT / "plugin_catalog",
        installed_dir=data / "installed_plugins",
        workspace_dir=ws,
        data_dir=data,
    )
    app = create_app(rt)
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
    server = uvicorn.Server(config)

    def _run_srv() -> None:
        asyncio.run(server.serve())

    t = threading.Thread(target=_run_srv, daemon=True)
    t.start()

    # Wait for server ready
    import urllib.request
    base_url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            with urllib.request.urlopen(f"{base_url}/api/health", timeout=0.5) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(0.05)
    else:
        raise RuntimeError("Isolated UI E2E server failed to start")

    # Seed one existing session so Scenario A tests the exact existing-session auto-select path!
    rt.db.create_session(
        title="Existing UI E2E Session",
        planner_mode="scripted",
        model_id="gpt-6.1-sol",
        initial_prompt="Audit workspace",
        plugin_revision=rt.plugins.get_global_revision(),
    )
    return base_url, rt, server, t


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="loom_ui_e2e_") as tmp_str:
        tmp = Path(tmp_str)
        base_url, rt, server, thread = _start_isolated_server(tmp)
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=CHROMIUM_PATH, headless=True)
                try:
                    # ---------- Scenario A: Existing-session 450ms delayed health + in-flight SSE trailing sync ----------
                    ctx_a = browser.new_context(viewport={"width": 1440, "height": 900})
                    page_a = ctx_a.new_page()
                    page_a_errors: list[str] = []
                    page_a_console_errs: list[str] = []
                    page_a.on("pageerror", lambda e: page_a_errors.append(str(e)))
                    page_a.on(
                        "console",
                        lambda m: page_a_console_errs.append(m.text) if m.type == "error" else None,
                    )

                    # Replace EventSource with controllable harness to inject an exact in-flight SSE event
                    page_a.add_init_script(
                        """
                        window.__mockES = [];
                        class MockES {
                            constructor(url) {
                                this.url = url;
                                this.listeners = {};
                                window.__mockES.push(this);
                                setTimeout(() => { if (this.onopen) this.onopen({}); }, 10);
                            }
                            addEventListener(type, fn) {
                                (this.listeners[type] = this.listeners[type] || []).push(fn);
                            }
                            emit(type, data) {
                                for (const fn of (this.listeners[type] || [])) fn({ data: JSON.stringify(data) });
                            }
                            close() {}
                        }
                        window.EventSource = MockES;
                        """
                    )

                    health_times_a: list[float] = []
                    t0 = time.monotonic()

                    def _delay_health(route):
                        health_times_a.append(time.monotonic() - t0)
                        if len(health_times_a) == 1:
                            time.sleep(0.45)
                        route.continue_()

                    page_a.route("**/api/health", _delay_health)
                    page_a.goto(base_url, wait_until="domcontentloaded")
                    # Wait ~180ms so initial /api/health is definitely in-flight, then emit SSE event
                    page_a.wait_for_timeout(180)
                    page_a.evaluate("window.__mockES.forEach(es => es.emit('loom', {id: 999}))")
                    # Wait for initial 450ms + 260ms trailing debounce + completion
                    page_a.wait_for_timeout(1100)

                    assert len(health_times_a) == 2, (
                        f"Scenario A FAIL: expected 2 /api/health calls (initial + trailing), got {len(health_times_a)}: {health_times_a}"
                    )
                    assert not page_a_errors, f"Scenario A pageerrors: {page_a_errors}"
                    assert not page_a_console_errs, f"Scenario A console errors: {page_a_console_errs}"
                    print(f"PASS | ui:scenario_a_trailing_sync | health_calls={len(health_times_a)} times={[round(x,3) for x in health_times_a]}")
                    ctx_a.close()

                    # ---------- Scenario B: 4s continuous 80ms SSE under HTTP 500 -> strictly 1 health + Retry recovers ----------
                    ctx_b = browser.new_context(viewport={"width": 1440, "height": 900})
                    page_b = ctx_b.new_page()
                    page_b_errors: list[str] = []
                    page_b.on("pageerror", lambda e: page_b_errors.append(str(e)))
                    page_b.add_init_script(
                        """
                        window.__mockES = [];
                        class MockES {
                            constructor(url) {
                                this.url = url;
                                this.listeners = {};
                                window.__mockES.push(this);
                                setTimeout(() => { if (this.onopen) this.onopen({}); }, 10);
                            }
                            addEventListener(type, fn) {
                                (this.listeners[type] = this.listeners[type] || []).push(fn);
                            }
                            emit(type, data) {
                                for (const fn of (this.listeners[type] || [])) fn({ data: JSON.stringify(data) });
                            }
                            close() {}
                        }
                        window.EventSource = MockES;
                        """
                    )

                    fail_mode = {"active": True}
                    health_count_b = {"n": 0}

                    def _fail_health(route):
                        health_count_b["n"] += 1
                        if fail_mode["active"]:
                            route.fulfill(status=500, content_type="application/json", body='{"detail":"injected_500"}')
                        else:
                            route.continue_()

                    page_b.route("**/api/health", _fail_health)
                    page_b.goto(base_url, wait_until="domcontentloaded")
                    # Pump continuous SSE events every 80ms for 4.0 seconds (~50 events)
                    for i in range(50):
                        page_b.wait_for_timeout(80)
                        page_b.evaluate(f"window.__mockES.forEach(es => es.emit('loom', {{id: {i}}}))")

                    assert health_count_b["n"] == 1, (
                        f"Scenario B FAIL: expected strictly 1 /api/health call in 4s error window, got {health_count_b['n']}"
                    )
                    retry_btn = page_b.get_by_role("button", name="Retry", exact=True)
                    assert retry_btn.is_visible(), "Scenario B FAIL: Retry button / error banner not persistently visible"

                    # Disable 500 injection, click Retry -> immediate recovery
                    fail_mode["active"] = False
                    retry_btn.click()
                    page_b.wait_for_timeout(600)
                    assert health_count_b["n"] == 2
                    assert not retry_btn.is_visible(), "Scenario B FAIL: error banner did not clear after Retry"
                    assert not page_b_errors, f"Scenario B pageerrors: {page_b_errors}"
                    print(f"PASS | ui:scenario_b_4s_error_budget_and_retry | 4s_calls=1 after_retry=2")
                    ctx_b.close()

                    # ---------- Scenario C: Desktop 1440x900 & Mobile 390x844 (3 tabs) + Kernel Badge ----------
                    for label, vp in [("desktop_1440", {"width": 1440, "height": 900}), ("mobile_390", {"width": 390, "height": 844})]:
                        ctx_c = browser.new_context(viewport=vp)
                        page_c = ctx_c.new_page()
                        errs: list[str] = []
                        cerrs: list[str] = []
                        page_c.on("pageerror", lambda e: errs.append(str(e)))
                        page_c.on("console", lambda m: cerrs.append(m.text) if m.type == "error" else None)
                        page_c.goto(base_url, wait_until="networkidle")
                        page_c.wait_for_timeout(300)

                        if label == "mobile_390":
                            for tab_name in ["Tasks", "Agent Stage", "Plugins"]:
                                btn = page_c.get_by_role("button", name=tab_name, exact=False).first
                                assert btn.is_visible(), f"Mobile tab button '{tab_name}' not visible"
                                btn.click()
                                page_c.wait_for_timeout(150)
                                overflow = page_c.evaluate("document.documentElement.scrollWidth > window.innerWidth")
                                assert not overflow, f"Horizontal overflow on mobile tab {tab_name}"
                        else:
                            overflow = page_c.evaluate("document.documentElement.scrollWidth > window.innerWidth")
                            assert not overflow, "Horizontal overflow on desktop 1440x900"

                        body_text = page_c.inner_text("body")
                        assert "Landlock" in body_text, "Expected live Kernel Landlock badge in UI"
                        assert not errs, f"{label} pageerrors: {errs}"
                        assert not cerrs, f"{label} console errors: {cerrs}"
                        print(f"PASS | ui:scenario_c_{label} | overflow=False errors=0 landlock_badge=True")
                        ctx_c.close()

                    # ---------- Scenario D: Interactive Audit Timeline filter chips & Toast feedback ----------
                    ctx_d = browser.new_context(viewport={"width": 1440, "height": 900})
                    page_d = ctx_d.new_page()
                    d_errs: list[str] = []
                    d_cerrs: list[str] = []
                    page_d.on("pageerror", lambda e: d_errs.append(str(e)))
                    page_d.on("console", lambda m: d_cerrs.append(m.text) if m.type == "error" else None)
                    page_d.goto(base_url, wait_until="networkidle")
                    page_d.wait_for_timeout(250)

                    # 1) Advance 1 step via Step (+1) -> Toast appears & Policy audit event recorded
                    page_d.get_by_role("button", name="Step (+1)").click()
                    toast_loc = page_d.get_by_test_id("loom-toast")
                    toast_loc.wait_for(state="visible", timeout=5000)
                    assert "step" in toast_loc.inner_text().lower()

                    # Dismiss toast explicitly via X button
                    page_d.get_by_role("button", name="Dismiss notification").click()
                    page_d.wait_for_timeout(150)
                    assert not toast_loc.is_visible(), "Toast should dismiss on close button click"

                    # 2) Hot-toggle policy-guard OFF then ON -> triggers Hot-Swap Toast + PLUGIN_TOGGLED audit events
                    toggle_btns = page_d.get_by_role("button", name="ON", exact=True)
                    assert toggle_btns.count() >= 1
                    toggle_btns.first.click()
                    toast_loc.wait_for(state="visible", timeout=5000)
                    assert "preserved" in toast_loc.inner_text().lower()
                    page_d.wait_for_timeout(300)

                    # 3) Verify Audit Timeline filter chips filter events cleanly
                    timeline = page_d.get_by_test_id("audit-timeline")
                    timeline.wait_for(state="visible", timeout=5000)
                    page_d.get_by_test_id("audit-filter-hotswap").click()
                    page_d.wait_for_timeout(100)
                    assert page_d.get_by_test_id("audit-filter-hotswap").get_attribute("aria-pressed") == "true"
                    hotswap_items = timeline.locator("[data-event-type]")
                    assert hotswap_items.count() >= 1
                    for idx in range(hotswap_items.count()):
                        ev_type = hotswap_items.nth(idx).get_attribute("data-event-type")
                        assert ev_type in {
                            "PLUGIN_TOGGLED",
                            "PLUGIN_CONFIG_UPDATED",
                            "PLUGIN_INSTALLED",
                            "PLUGIN_UNINSTALLED",
                            "PLUGIN_MUTATED",
                        }, f"Unexpected event type in Hot-Swap filter: {ev_type}"

                    # Switch to Security & Faults (0 security events yet -> honest empty filter message)
                    page_d.get_by_test_id("audit-filter-security").click()
                    page_d.wait_for_timeout(100)
                    assert page_d.get_by_test_id("audit-filter-empty").is_visible()

                    # Switch to Policy & Approvals (HOOK_DECISION from Step 1)
                    page_d.get_by_test_id("audit-filter-policy").click()
                    page_d.wait_for_timeout(100)
                    policy_items = timeline.locator("[data-event-type]")
                    assert policy_items.count() >= 1

                    # Back to All
                    page_d.get_by_test_id("audit-filter-all").click()
                    page_d.wait_for_timeout(100)
                    assert not d_errs, f"Scenario D pageerrors: {d_errs}"
                    assert not d_cerrs, f"Scenario D console errors: {d_cerrs}"
                    print(
                        f"PASS | ui:scenario_d_audit_filters_and_toast | hotswap={hotswap_items.count()} policy={policy_items.count()} errors=0"
                    )
                    ctx_d.close()
                finally:
                    browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=5.0)
    print("SUMMARY | UI_E2E=PASS (5/5)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
