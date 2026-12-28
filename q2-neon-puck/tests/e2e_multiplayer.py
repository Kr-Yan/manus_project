import json
import os
import sys
import time
from playwright.sync_api import sync_playwright

PORT = int(os.environ.get("E2E_PORT", "3103"))
URL = f"http://127.0.0.1:{PORT}"


def attach_error_listeners(page, tag, errors):
    page.on("pageerror", lambda err: errors.append(f"[{tag}] pageerror: {err}"))
    page.on(
        "console",
        lambda msg: errors.append(f"[{tag}] console.error: {msg.text}") if msg.type == "error" else None,
    )


def play_until_finished(page_a, page_b):
    """Drives real two-player mouse + Pulse Dash rallies until authoritative FINISHED (winScore=2)."""
    box_a = page_a.locator("canvas").bounding_box()
    box_b = page_b.locator("canvas").bounding_box()

    def move_a(x, y, steps=3):
        page_a.mouse.move(box_a["x"] + box_a["width"] * (x / 1000.0), box_a["y"] + box_a["height"] * (y / 600.0), steps=steps)

    def move_b(x, y, steps=3):
        page_b.mouse.move(box_b["x"] + box_b["width"] * (x / 1000.0), box_b["y"] + box_b["height"] * (y / 600.0), steps=steps)

    def move_p2_clear():
        move_b(880.0, 80.0, steps=3)

    move_p2_clear()
    last_snap = None
    saw_goal_pause = False
    deadline = time.time() + 20.0
    while time.time() < deadline:
        dbg = page_a.evaluate("() => window.__NEON_PUCK_DEBUG__()")
        snap = dbg["snapshot"]
        last_snap = snap
        if snap and snap["phase"] == "GOAL_PAUSE":
            saw_goal_pause = True
            time.sleep(0.08)
            continue
        if snap and snap["phase"] == "FINISHED":
            return saw_goal_pause
        if snap and snap["phase"] == "PLAYING":
            raw_px = snap["puck"]["x"]
            raw_py = snap["puck"]["y"]
            vx = snap["puck"]["vx"]
            vy = snap["puck"]["vy"]
            px = max(30.0, min(970.0, raw_px + vx * 0.06))
            py = max(36.0, min(564.0, raw_py + vy * 0.06))
            p1x = snap["paddles"]["p1"]["x"]
            if px <= 525:
                # P2 stays completely clear of right goal mouth
                move_p2_clear()
                dx = 1000.0 - px
                dy = 300.0 - py
                dist = max(1.0, (dx * dx + dy * dy) ** 0.5)
                ux, uy = dx / dist, dy / dist
                sx = max(46.0, min(452.0, px - ux * 66.0))
                sy = max(46.0, min(554.0, py - uy * 66.0))
                tx = max(56.0, min(496.0, px + ux * 34.0))
                ty = max(46.0, min(554.0, py + uy * 34.0))
                if p1x > px - 18.0:
                    detour_y = 90.0 if py >= 300.0 else 510.0
                    move_a(p1x, detour_y, steps=1)
                    move_a(sx, detour_y, steps=1)
                move_a(sx, sy, steps=2)
                move_a(tx, ty, steps=2)
                page_a.mouse.down()
                page_a.mouse.up()
            else:
                # P1 steps clear of left goal mouth while P2 strikes cleanly toward P1's goal (0, 300) for a fast real 2-player rally
                move_a(120.0, 80.0, steps=2)
                dx = 0.0 - px
                dy = 300.0 - py
                dist = max(1.0, (dx * dx + dy * dy) ** 0.5)
                ux, uy = dx / dist, dy / dist
                bx = max(546.0, min(954.0, px - ux * 66.0))
                by = max(46.0, min(554.0, py - uy * 66.0))
                hx = max(538.0, min(946.0, px + ux * 34.0))
                hy = max(46.0, min(554.0, py + uy * 34.0))
                move_b(bx, by, steps=2)
                move_b(hx, hy, steps=2)
                page_b.mouse.down()
                page_b.mouse.up()
        time.sleep(0.04)

    raise AssertionError(
        f"Timed out completing real match to FINISHED; last_snap={json.dumps(last_snap)}"
    )


def main():
    errors = []
    report = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path="/usr/bin/chromium", headless=True)

        # 3 completely isolated browser contexts: Player A, Player B, Spectator C
        ctx_a = browser.new_context(viewport={"width": 1280, "height": 800})
        ctx_b = browser.new_context(viewport={"width": 1280, "height": 800})
        ctx_c = browser.new_context(viewport={"width": 1280, "height": 800})

        page_a = ctx_a.new_page()
        page_b = ctx_b.new_page()
        page_c = ctx_c.new_page()
        attach_error_listeners(page_a, "P1", errors)
        attach_error_listeners(page_b, "P2", errors)
        attach_error_listeners(page_c, "SPEC", errors)

        # 1. Create room & invite link join
        page_a.goto(URL, wait_until="networkidle")
        page_a.wait_for_function("() => window.__NEON_PUCK_DEBUG__ && window.__NEON_PUCK_DEBUG__().status === 'connected'", timeout=8000)
        page_a.fill("[data-testid='nickname-input']", "AlphaP1")
        page_a.click("[data-testid='create-room-btn']")
        page_a.wait_for_selector("[data-testid='room-code-display']", timeout=5000)
        code = page_a.text_content("[data-testid='room-code-display']").strip()
        assert len(code) == 6, f"Invalid room code: {code}"

        page_b.goto(f"{URL}/?room={code}", wait_until="networkidle")
        page_b.wait_for_function("() => window.__NEON_PUCK_DEBUG__ && window.__NEON_PUCK_DEBUG__().status === 'connected'", timeout=8000)
        page_b.fill("[data-testid='nickname-input']", "BetaP2")
        page_b.click("[data-testid='join-room-btn']")

        # 2. Synchronized COUNTDOWN -> PLAYING
        page_a.wait_for_function("() => window.__NEON_PUCK_DEBUG__().snapshot?.phase === 'COUNTDOWN'", timeout=5000)
        page_b.wait_for_function("() => window.__NEON_PUCK_DEBUG__().snapshot?.phase === 'COUNTDOWN'", timeout=5000)
        page_a.wait_for_function("() => window.__NEON_PUCK_DEBUG__().snapshot?.phase === 'PLAYING'", timeout=6000)
        page_b.wait_for_function("() => window.__NEON_PUCK_DEBUG__().snapshot?.phase === 'PLAYING'", timeout=6000)

        # 3. Spectator C joins full room -> read-only badge + live sync
        page_c.goto(f"{URL}/?room={code}", wait_until="networkidle")
        page_c.wait_for_function("() => window.__NEON_PUCK_DEBUG__ && window.__NEON_PUCK_DEBUG__().status === 'connected'", timeout=8000)
        page_c.click("[data-testid='join-room-btn']")
        page_c.wait_for_selector("[data-testid='spectator-badge']", timeout=5000)
        dbg_c = page_c.evaluate("() => window.__NEON_PUCK_DEBUG__()")
        assert dbg_c["role"] == "spectator"
        # Spectator clicking canvas must not produce errors or mutate scores
        box_c = page_c.locator("canvas").bounding_box()
        page_c.mouse.click(box_c["x"] + box_c["width"] * 0.5, box_c["y"] + box_c["height"] * 0.5)
        report["spectator_readonly"] = True

        # 4. Real match scoring to FINISHED (server started with MATCH_WIN_SCORE=2)
        saw_goal_pause = play_until_finished(page_a, page_b)
        assert saw_goal_pause, "Expected match to transition through GOAL_PAUSE before FINISHED"

        page_a.wait_for_selector("[data-testid='finished-overlay']", timeout=6000)
        page_b.wait_for_selector("[data-testid='finished-overlay']", timeout=6000)
        dbg_a = page_a.evaluate("() => window.__NEON_PUCK_DEBUG__()")
        dbg_b = page_b.evaluate("() => window.__NEON_PUCK_DEBUG__()")
        dbg_c2 = page_c.evaluate("() => window.__NEON_PUCK_DEBUG__()")
        score_a = dbg_a["snapshot"]["score"]
        score_b = dbg_b["snapshot"]["score"]
        score_c = dbg_c2["snapshot"]["score"]
        assert score_a == score_b == score_c, f"Cross-client score mismatch: A={score_a}, B={score_b}, C={score_c}"
        winner = dbg_a["snapshot"]["winner"]
        assert winner in ("p1", "p2") and dbg_b["snapshot"]["winner"] == winner and dbg_c2["snapshot"]["winner"] == winner
        assert score_a[winner] == 2, f"Expected winner {winner} to have score 2, got {score_a}"
        assert dbg_a["snapshot"]["winReason"] == "score"
        assert dbg_a["snapshot"]["stats"]["rallyCount"] >= 1, "Expected at least 1 real paddle-puck hit"
        assert dbg_a["rttMs"] > 0 and dbg_b["rttMs"] > 0
        report["full_match_and_sync"] = True

        # 5. Dual-confirmation Rematch -> score resets 0:0 and new match starts
        page_a.click("[data-testid='rematch-btn']")
        page_b.click("[data-testid='rematch-btn']")
        page_a.wait_for_function("() => window.__NEON_PUCK_DEBUG__().snapshot?.phase === 'COUNTDOWN'", timeout=5000)
        page_b.wait_for_function("() => window.__NEON_PUCK_DEBUG__().snapshot?.phase === 'COUNTDOWN'", timeout=5000)
        page_a.wait_for_function("() => window.__NEON_PUCK_DEBUG__().snapshot?.phase === 'PLAYING'", timeout=6000)
        dbg_rem = page_a.evaluate("() => window.__NEON_PUCK_DEBUG__()")
        assert dbg_rem["snapshot"]["score"] == {"p1": 0, "p2": 0}
        report["rematch_reset"] = True

        # 6. Tab-scoped sessionStorage Reconnect on Page B reload!
        page_b.reload(wait_until="networkidle")
        page_b.wait_for_function(
            "() => window.__NEON_PUCK_DEBUG__ && window.__NEON_PUCK_DEBUG__().role === 'p2' && window.__NEON_PUCK_DEBUG__().snapshot?.phase === 'PLAYING'",
            timeout=8000,
        )
        report["reload_seat_resume"] = True

        # 7. Opponent abrupt disconnect -> PAUSED_DISCONNECT countdown -> forfeit win -> return to lobby
        ctx_b.close()
        page_a.wait_for_selector("[data-testid='disconnect-overlay']", timeout=4000)
        page_a.wait_for_selector("[data-testid='finished-overlay']", timeout=6000)
        dbg_forfeit = page_a.evaluate("() => window.__NEON_PUCK_DEBUG__()")
        assert dbg_forfeit["snapshot"]["winner"] == "p1"
        assert dbg_forfeit["snapshot"]["winReason"] == "forfeit"
        page_a.click("[data-testid='back-lobby-btn']")
        page_a.wait_for_selector("[data-testid='lobby-card']", timeout=5000)
        report["disconnect_grace_and_forfeit"] = True

        # 8. Mobile 390x844 narrow viewport check
        ctx_m = browser.new_context(viewport={"width": 390, "height": 844})
        page_m = ctx_m.new_page()
        attach_error_listeners(page_m, "MOBILE", errors)
        page_m.goto(URL, wait_until="networkidle")
        page_m.wait_for_function("() => window.__NEON_PUCK_DEBUG__ && window.__NEON_PUCK_DEBUG__().status === 'connected'", timeout=8000)
        overflow = page_m.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth")
        assert not overflow, "Mobile horizontal overflow detected"
        report["mobile_no_overflow"] = True

        # 9. Narrow 320x844 viewport waiting overlay visibility & button clickability check (P1-5)
        ctx_n = browser.new_context(viewport={"width": 320, "height": 844})
        page_n = ctx_n.new_page()
        attach_error_listeners(page_n, "NARROW320", errors)
        page_n.goto(URL, wait_until="networkidle")
        page_n.wait_for_function("() => window.__NEON_PUCK_DEBUG__ && window.__NEON_PUCK_DEBUG__().status === 'connected'", timeout=8000)
        page_n.click("[data-testid='create-room-btn']")
        page_n.wait_for_selector("[data-testid='copy-invite-btn']", timeout=5000)
        copy_box = page_n.locator("[data-testid='copy-invite-btn']").bounding_box()
        cancel_btn = page_n.locator(".overlay-card button", has_text="取消等待")
        cancel_box = cancel_btn.bounding_box()
        assert copy_box and cancel_box, "Waiting overlay action buttons missing on 320px viewport"
        for label, b in [("copy", copy_box), ("cancel", cancel_box)]:
            assert b["y"] >= 0 and (b["y"] + b["height"]) <= 844, f"320px {label} button vertically clipped: {b}"
            assert b["x"] >= 0 and (b["x"] + b["width"]) <= 320, f"320px {label} button horizontally clipped: {b}"
            assert b["height"] >= 28, f"320px {label} button height too small: {b}"
        cancel_btn.click()
        page_n.wait_for_selector("[data-testid='lobby-card']", timeout=5000)
        overflow_n = page_n.evaluate("() => document.documentElement.scrollWidth > document.documentElement.clientWidth")
        assert not overflow_n, "320px narrow viewport horizontal overflow detected"
        report["narrow_320_overlay_clickable"] = True

        # 10. Real Chromium expired-room reconnect: tab retains sessionStorage while room expires -> returns to lobby & clears session
        ctx_e1 = browser.new_context(viewport={"width": 1280, "height": 800})
        ctx_e2 = browser.new_context(viewport={"width": 1280, "height": 800})
        page_e1 = ctx_e1.new_page()
        page_e2 = ctx_e2.new_page()
        attach_error_listeners(page_e1, "EXPIRE_P1", errors)
        attach_error_listeners(page_e2, "EXPIRE_P2", errors)
        page_e1.goto(URL, wait_until="networkidle")
        page_e1.wait_for_function("() => window.__NEON_PUCK_DEBUG__ && window.__NEON_PUCK_DEBUG__().syncPhase === 'live'", timeout=8000)
        page_e1.click("[data-testid='create-room-btn']")
        page_e1.wait_for_selector("[data-testid='room-code-display']", timeout=5000)
        exp_code = page_e1.text_content("[data-testid='room-code-display']").strip()
        page_e2.goto(f"{URL}/?room={exp_code}", wait_until="networkidle")
        page_e2.wait_for_function("() => window.__NEON_PUCK_DEBUG__ && window.__NEON_PUCK_DEBUG__().syncPhase === 'live'", timeout=8000)
        page_e2.click("[data-testid='join-room-btn']")
        page_e1.wait_for_function("() => window.__NEON_PUCK_DEBUG__().snapshot?.phase === 'PLAYING'", timeout=6000)
        # Navigate P1 away to about:blank (preserving same-tab sessionStorage) & close P2 so room expires past 1.5s grace
        page_e1.goto("about:blank")
        ctx_e2.close()
        time.sleep(2.0)
        # Return P1 to app -> auto-resumes expired room -> receives ROOM_NOT_FOUND -> clears sessionStorage & shows lobby + banner
        page_e1.goto(URL, wait_until="networkidle")
        page_e1.wait_for_selector("[data-testid='lobby-card']", timeout=6000)
        page_e1.wait_for_selector("[data-testid='error-banner']", timeout=6000)
        saved_after = page_e1.evaluate("() => window.sessionStorage.getItem('neon_puck_seat_session_v1')")
        assert saved_after is None, f"Stale sessionStorage not cleared after expired room resume: {saved_after}"
        report["expired_room_browser_exit"] = True
        ctx_e1.close()

        ctx_n.close()
        ctx_m.close()
        ctx_c.close()
        ctx_a.close()
        browser.close()

    assert len(errors) == 0, f"Browser console/page errors encountered: {errors}"
    report["zero_browser_errors"] = True
    print("E2E_MULTIPLAYER_RESULT:", json.dumps(report))


if __name__ == "__main__":
    main()
