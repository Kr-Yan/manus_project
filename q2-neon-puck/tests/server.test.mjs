import assert from "node:assert/strict";
import test from "node:test";
import {
  ARENA_H,
  ARENA_W,
  CORNER_BEVEL,
  DASH_COOLDOWN_MS,
  MAX_PUCK_SPEED,
  PADDLE_RADIUS,
  PUCK_RADIUS,
  STALL_TIMEOUT_MS,
  TICK_DT,
} from "../dist/tests/constants.mjs";
import {
  clampPaddlePosition,
  createInitialPhysicsState,
  resetPositionsForServe,
  stepPhysics,
} from "../dist/tests/physics.mjs";
import {
  generateResumeToken,
  parseHostHeader,
  parseOriginHeader,
  verifyResumeToken,
  verifyWebSocketOrigin,
} from "../dist/tests/security.mjs";
import { parseClientMessage, sanitizeNickname } from "../dist/tests/protocol.mjs";

test("Physics: half-court boundary and paddle speed clamping prevent midline crossing & teleport", () => {
  const st = createInitialPhysicsState();
  const targets = {
    p1: { tx: 950, ty: 10, dashRequested: false }, // illegal cross-midline attempt
    p2: { tx: 50, ty: 590, dashRequested: false },
  };
  for (let i = 0; i < 120; i++) {
    stepPhysics(st, targets, TICK_DT, 1000 + i * 16, { p1: 0, p2: 0 });
  }
  assert.ok(st.paddles.p1.x <= ARENA_W / 2 - PADDLE_RADIUS + 0.01, "P1 must not cross midline");
  assert.ok(st.paddles.p2.x >= ARENA_W / 2 + PADDLE_RADIUS - 0.01, "P2 must not cross midline");
  assert.ok(st.paddles.p1.y >= PADDLE_RADIUS - 0.01);
  assert.ok(st.paddles.p2.y <= ARENA_H - PADDLE_RADIUS + 0.01);
  assert.deepEqual(clampPaddlePosition("p1", 9999, -9999), {
    x: ARENA_W / 2 - PADDLE_RADIUS,
    y: PADDLE_RADIUS,
  });
});

test("Physics: beveled corner ramps prevent corner trapping and bounce puck inward", () => {
  const st = createInitialPhysicsState();
  // Fire puck straight into top-left corner at high speed
  st.puck = { x: 80, y: 80, vx: -900, vy: -900 };
  const targets = {
    p1: { tx: 170, ty: 300, dashRequested: false },
    p2: { tx: 830, ty: 300, dashRequested: false },
  };
  for (let i = 0; i < 20; i++) {
    stepPhysics(st, targets, TICK_DT, 2000 + i * 16, { p1: 0, p2: 0 });
  }
  assert.ok(
    st.puck.x + st.puck.y >= CORNER_BEVEL + PUCK_RADIUS * Math.SQRT2 - 1,
    "Puck must stay outside top-left bevel plane",
  );
  assert.ok(st.puck.vx > 0 && st.puck.vy > 0, "Puck must rebound inward from corner bevel");
});

test("Physics: 3-second stall auto-nudge breaks deadlocks and pushes away from near walls", () => {
  const st = createInitialPhysicsState();
  st.puck = { x: 60, y: 40, vx: 1, vy: -1 }; // stalled near top-left wall
  const targets = {
    p1: { tx: 170, ty: 300, dashRequested: false },
    p2: { tx: 830, ty: 300, dashRequested: false },
  };
  let nudged = false;
  const ticksNeeded = Math.ceil(STALL_TIMEOUT_MS / (TICK_DT * 1000)) + 5;
  for (let i = 0; i < ticksNeeded; i++) {
    const evs = stepPhysics(st, targets, TICK_DT, 5000 + i * 16, { p1: 0, p2: 3 });
    if (evs.some((e) => e.kind === "stall_nudge")) {
      nudged = true;
      break;
    }
  }
  assert.equal(nudged, true, "Stalled puck must emit stall_nudge after 3s");
  assert.ok(st.puck.vx > 0 && st.puck.vy > 0, "Stall nudge near top-left wall must push inward");
});

test("Physics: fair serve launches toward conceding side and resets dash cooldown", () => {
  const st = createInitialPhysicsState();
  st.paddles.p1.dashReadyAt = 999999;
  st.paddles.p2.dashReadyAt = 999999;
  resetPositionsForServe(st, "p2");
  assert.ok(st.puck.vx > 0, "Conceding P2 must receive serve toward right (+vx)");
  assert.equal(st.paddles.p1.dashReadyAt, 0);
  assert.equal(st.paddles.p2.dashReadyAt, 0);

  resetPositionsForServe(st, "p1");
  assert.ok(st.puck.vx < 0, "Conceding P1 must receive serve toward left (-vx)");
});

test("Physics: 2x sub-step prevents tunneling and authoritative dash cooldown is enforced", () => {
  const st = createInitialPhysicsState();
  st.puck = { x: 500, y: 300, vx: 0, vy: 0 };
  const targets = {
    p1: { tx: 460, ty: 300, dashRequested: true },
    p2: { tx: 830, ty: 300, dashRequested: false },
  };
  const ev1 = stepPhysics(st, targets, TICK_DT, 10000, { p1: 0, p2: 0 });
  assert.ok(ev1.some((e) => e.kind === "dash" && e.seat === "p1"), "First dash should trigger");

  // Attempt second dash within cooldown
  targets.p1.dashRequested = true;
  const ev2 = stepPhysics(st, targets, TICK_DT, 10000 + DASH_COOLDOWN_MS - 100, { p1: 0, p2: 0 });
  assert.equal(ev2.some((e) => e.kind === "dash"), false, "Dash inside cooldown must be rejected");

  // Max puck speed strictly capped
  st.puck.vx = 5000;
  st.puck.vy = 5000;
  stepPhysics(st, targets, TICK_DT, 15000, { p1: 0, p2: 0 });
  assert.ok(Math.hypot(st.puck.vx, st.puck.vy) <= MAX_PUCK_SPEED + 0.01);
});

test("Security: TLS-terminated reverse proxy Origin matching rejects prefix bypass & XFH spoofing", () => {
  const emptySet = new Set();
  // Valid local loopback
  assert.equal(
    verifyWebSocketOrigin(
      { headers: { host: "127.0.0.1:3000", origin: "http://127.0.0.1:3000" } },
      emptySet,
    ).ok,
    true,
  );
  // Valid TLS-terminated Sandbox reverse proxy (https Origin vs plain Host)
  assert.equal(
    verifyWebSocketOrigin(
      {
        headers: {
          host: "3000-ii5zrarvlb3uhn9yna2h9-85edd636.us5.manus.computer",
          origin: "https://3000-ii5zrarvlb3uhn9yna2h9-85edd636.us5.manus.computer",
        },
      },
      emptySet,
    ).ok,
    true,
  );
  // Prefix bypass MUST fail
  assert.equal(
    verifyWebSocketOrigin(
      {
        headers: {
          host: "3000-sandbox.manus.computer",
          origin: "https://3000-sandbox.manus.computer.evil.test",
        },
      },
      emptySet,
    ).ok,
    false,
  );
  // X-Forwarded-Host MUST NOT be trusted
  assert.equal(
    verifyWebSocketOrigin(
      {
        headers: {
          host: "127.0.0.1:3000",
          "x-forwarded-host": "evil.test",
          origin: "https://evil.test",
        },
      },
      emptySet,
    ).ok,
    false,
  );
  // Malformed Host / Origin / null Origin
  assert.equal(parseHostHeader("http://[localhost"), null);
  assert.equal(parseOriginHeader("null"), null);
  assert.equal(parseOriginHeader("http://[localhost"), null);
  assert.equal(parseOriginHeader("javascript:alert(1)"), null);

  // Constant-time token check
  const tok = generateResumeToken();
  assert.equal(verifyResumeToken(tok, tok), true);
  assert.equal(verifyResumeToken(tok, tok.slice(0, -1) + (tok.endsWith("A") ? "B" : "A")), false);
  assert.equal(verifyResumeToken(tok, "short"), false);
});

test("Protocol: strict schema parsing & multibyte UTF-8 nickname truncation", () => {
  assert.equal(parseClientMessage("not-json").ok, false);
  assert.equal(parseClientMessage("123").ok, false);
  assert.equal(parseClientMessage("null").ok, false);
  assert.equal(parseClientMessage("[]").ok, false);
  assert.equal(parseClientMessage('{"type":"create_room","__proto__":{}}').ok, false);
  assert.equal(parseClientMessage('{"type":"input","seq":1,"tx":1e9,"ty":10}').ok, false);
  assert.equal(parseClientMessage('{"type":"emote","emote":"<script>"}').ok, false);

  assert.equal(sanitizeNickname("", "ABCD"), "Player-ABCD");
  assert.equal(sanitizeNickname("A", "ABCD"), "A");
  const multi = sanitizeNickname("霓虹⚡王🚀一二三四五六七八九十甲乙丙", "ABCD");
  assert.equal(Array.from(multi).length, 16);
});
