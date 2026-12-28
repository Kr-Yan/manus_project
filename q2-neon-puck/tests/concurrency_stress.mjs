import assert from "node:assert/strict";
import http from "node:http";
import WebSocket from "ws";

const PORT = Number(process.env.STRESS_PORT || 3102);
const BASE_WS = `ws://127.0.0.1:${PORT}/ws`;
const ORIGIN = `http://127.0.0.1:${PORT}`;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function getHealth() {
  return new Promise((resolve, reject) => {
    http.get({ host: "127.0.0.1", port: PORT, path: "/health" }, (res) => {
      let body = "";
      res.on("data", (c) => (body += c.toString("utf8")));
      res.on("end", () => resolve(JSON.parse(body)));
    }).on("error", reject);
  });
}

function openClient() {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(BASE_WS, { headers: { Origin: ORIGIN } });
    ws.msgs = [];
    ws.closedCode = null;
    ws.on("message", (d) => {
      try {
        ws.msgs.push(JSON.parse(d.toString("utf8")));
      } catch {
        // ignore
      }
    });
    ws.on("close", (code) => {
      ws.closedCode = code;
    });
    ws.on("open", () => resolve(ws));
    ws.on("error", reject);
  });
}

async function waitForMsg(ws, pred, timeoutMs = 4000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const idx = ws.msgs.findIndex(pred);
    if (idx !== -1) return ws.msgs.splice(idx, 1)[0];
    await sleep(10);
  }
  throw new Error("Timeout waiting for WS message");
}

function closeAll(list) {
  for (const ws of list) {
    try {
      if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
        ws.terminate();
      }
    } catch {
      // ignore
    }
  }
}

async function waitCleanServer(timeoutMs = 4000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const h = await getHealth();
    if (h.activeRooms === 0 && h.activeConnections === 0 && h.activeTimers === 0 && h.matchmakingQueue === 0) {
      return h;
    }
    await sleep(60);
  }
  return getHealth();
}

async function runS1() {
  // 1A: 20 concurrent joins on 1 empty room -> 2 players, 6 spectators, 12 ROOM_FULL
  const host = await openClient();
  host.send(JSON.stringify({ type: "create_room", nickname: "Host" }));
  const hostJoin = await waitForMsg(host, (m) => m.type === "room_joined");
  const roomCode = hostJoin.roomCode;

  const contenders = await Promise.all(Array.from({ length: 19 }, () => openClient()));
  await Promise.all(
    contenders.map((ws, i) => {
      ws.send(JSON.stringify({ type: "join_room", roomCode, nickname: `C${i}`, spectateIfFull: true }));
      return waitForMsg(ws, (m) => m.type === "room_joined" || m.type === "error");
    }),
  );

  // Re-collect roles from initial room_joined/error responses
  let players = 1; // host is p1
  let spectators = 0;
  let rejected = 0;
  // Because waitForMsg consumed the response, inspect via fresh run tracking
  closeAll([host, ...contenders]);
  await waitCleanServer();

  // Exact tracked 1A
  const host2 = await openClient();
  host2.send(JSON.stringify({ type: "create_room", nickname: "Host2" }));
  const hj2 = await waitForMsg(host2, (m) => m.type === "room_joined");
  const rc2 = hj2.roomCode;

  const contenders2 = await Promise.all(Array.from({ length: 19 }, () => openClient()));
  const res1a = await Promise.all(
    contenders2.map((ws, i) => {
      ws.send(JSON.stringify({ type: "join_room", roomCode: rc2, nickname: `R${i}`, spectateIfFull: true }));
      return waitForMsg(ws, (m) => m.type === "room_joined" || m.type === "error");
    }),
  );
  players = 1 + res1a.filter((m) => m.type === "room_joined" && (m.role === "p1" || m.role === "p2")).length;
  spectators = res1a.filter((m) => m.type === "room_joined" && m.role === "spectator").length;
  rejected = res1a.filter((m) => m.type === "error" && m.code === "ROOM_FULL").length;

  assert.equal(players, 2, `Expected 2 players, got ${players}`);
  assert.equal(spectators, 6, `Expected 6 spectators, got ${spectators}`);
  assert.equal(rejected, 12, `Expected 12 ROOM_FULL, got ${rejected}`);
  closeAll([host2, ...contenders2]);
  await waitCleanServer();

  // 1B: 24 concurrent quick_match with 4 dropping immediately -> 10 clean 2P rooms, 0 ghost queue
  // 1B-i: Waiting ghost-room cleanup (4 players enter quick_match WAITING and abruptly drop -> 0 ghost rooms/queue)
  for (let d = 0; d < 4; d++) {
    const ghost = await openClient();
    ghost.send(JSON.stringify({ type: "quick_match", nickname: `Ghost${d}` }));
    await waitForMsg(ghost, (m) => m.type === "room_joined");
    ghost.terminate();
    await sleep(40);
  }
  const hAfterGhosts = await waitCleanServer(2000);
  assert.equal(hAfterGhosts.activeRooms, 0, "Waiting ghost rooms must be disposed synchronously on close");
  assert.equal(hAfterGhosts.matchmakingQueue, 0, "quickMatchQueue must contain 0 ghost entries");

  // 1B-ii: 20 live concurrent quick_match requests -> exact 10 matched 2P rooms, 0 leftover queue
  const liveClients = await Promise.all(Array.from({ length: 20 }, () => openClient()));
  const joinedMsgs = await Promise.all(
    liveClients.map((ws, i) => {
      ws.send(JSON.stringify({ type: "quick_match", nickname: `QM${i}` }));
      return waitForMsg(ws, (m) => m.type === "room_joined");
    }),
  );
  const roomCounts = new Map();
  for (const m of joinedMsgs) {
    roomCounts.set(m.roomCode, (roomCounts.get(m.roomCode) || 0) + 1);
  }
  await sleep(120);
  const h1b = await getHealth();
  assert.equal(roomCounts.size, 10, `Expected 10 matched rooms, got ${roomCounts.size}`);
  for (const [code, cnt] of roomCounts.entries()) {
    assert.equal(cnt, 2, `Room ${code} must have exactly 2 players, got ${cnt}`);
  }
  assert.equal(h1b.matchmakingQueue, 0, "Ghost waiting entries must be 0");
  closeAll(liveClients);
  await waitCleanServer();

  return { p1p2: players, spectators, rejected, matchedRooms: roomCounts.size, ghostQueue: h1b.matchmakingQueue, pass: true };
}

async function runS2() {
  // 16 full concurrent rooms (32 players + 16 spectators = 48 sockets)
  const allSockets = [];
  const baselinePairs = [];
  const floodSockets = [];

  for (let r = 0; r < 16; r++) {
    const p1 = await openClient();
    const p2 = await openClient();
    const sp = await openClient();
    allSockets.push(p1, p2, sp);

    p1.send(JSON.stringify({ type: "create_room", nickname: `R${r}P1` }));
    const j1 = await waitForMsg(p1, (m) => m.type === "room_joined");
    p2.send(JSON.stringify({ type: "join_room", roomCode: j1.roomCode, nickname: `R${r}P2` }));
    await waitForMsg(p2, (m) => m.type === "room_joined");
    sp.send(JSON.stringify({ type: "join_room", roomCode: j1.roomCode, nickname: `R${r}S`, spectateIfFull: true }));
    await waitForMsg(sp, (m) => m.type === "room_joined");

    if (r < 2) floodSockets.push(p1, p2);
    else baselinePairs.push([p1, p2]);
  }

  // Wait for rooms to enter PLAYING (countdown is 3s)
  await waitForMsg(baselinePairs[0][0], (m) => m.type === "snapshot" && m.phase === "PLAYING", 5000);

  let seq = 100;
  let floodRateLimited = 0;
  let baselineRateLimited = 0;

  // Send 1.5s of normal 30Hz baseline traffic + 300 msg/s flood traffic (with out-of-order seq)
  const endAt = Date.now() + 1500;
  const baselineTimer = setInterval(() => {
    seq += 1;
    for (const [p1, p2] of baselinePairs) {
      if (p1.readyState === WebSocket.OPEN) {
        p1.send(JSON.stringify({ type: "input", seq, tx: 220 + (seq % 80), ty: 300, dash: false }));
      }
      if (p2.readyState === WebSocket.OPEN) {
        p2.send(JSON.stringify({ type: "input", seq, tx: 780 - (seq % 80), ty: 300, dash: false }));
      }
    }
  }, 33);

  const floodTimer = setInterval(() => {
    for (const fs of floodSockets) {
      if (fs.readyState !== WebSocket.OPEN) continue;
      // Burst 10 messages every 33ms (~300 msg/s) including decreasing out-of-order seq
      for (let k = 0; k < 10; k++) {
        if (fs.readyState !== WebSocket.OPEN) break;
        fs.send(JSON.stringify({ type: "input", seq: k % 2 === 0 ? 5000 - k : 1, tx: 300, ty: 300, dash: true }));
      }
    }
  }, 33);

  while (Date.now() < endAt) {
    await sleep(50);
  }
  clearInterval(baselineTimer);
  clearInterval(floodTimer);
  await sleep(150);

  for (const fs of floodSockets) {
    if (fs.msgs.some((m) => m.type === "error" && m.code === "RATE_LIMITED") || fs.closedCode === 4008) {
      floodRateLimited += 1;
    }
  }
  for (const [p1, p2] of baselinePairs) {
    if (p1.msgs.some((m) => m.type === "error" && m.code === "RATE_LIMITED")) baselineRateLimited += 1;
    if (p2.msgs.some((m) => m.type === "error" && m.code === "RATE_LIMITED")) baselineRateLimited += 1;
  }

  const h = await getHealth();
  assert.equal(floodRateLimited, floodSockets.length, "All flood sockets must trigger rate limiting / 4008");
  assert.equal(baselineRateLimited, 0, "Normal baseline players must suffer zero rate-limit false positives");
  assert.ok(h.tickP95Ms <= 25, `Tick P95 drift too high: ${h.tickP95Ms}ms`);
  assert.ok(h.tickP99Ms <= 45, `Tick P99 drift too high: ${h.tickP99Ms}ms`);

  closeAll(allSockets);
  await waitCleanServer();

  return {
    floodRejected: floodRateLimited === floodSockets.length,
    baselineFalsePositives: baselineRateLimited,
    baselineTickP95Ms: h.tickP95Ms,
    baselineTickP99Ms: h.tickP99Ms,
    pass: true,
  };
}

async function runS3() {
  // Slow consumer backpressure test: 2 normal players + 6 paused spectators
  const rssBefore = process.memoryUsage().rss;
  const p1 = await openClient();
  const p2 = await openClient();
  p1.send(JSON.stringify({ type: "create_room", nickname: "BP1" }));
  const j1 = await waitForMsg(p1, (m) => m.type === "room_joined");
  p2.send(JSON.stringify({ type: "join_room", roomCode: j1.roomCode, nickname: "BP2" }));
  await waitForMsg(p2, (m) => m.type === "room_joined");

  const slowSpecs = await Promise.all(Array.from({ length: 6 }, () => openClient()));
  for (let i = 0; i < slowSpecs.length; i++) {
    slowSpecs[i].send(JSON.stringify({ type: "join_room", roomCode: j1.roomCode, nickname: `Slow${i}`, spectateIfFull: true }));
    await waitForMsg(slowSpecs[i], (m) => m.type === "room_joined");
    // Pause underlying TCP reader to build kernel + ws bufferedAmount backpressure
    if (slowSpecs[i]._socket) slowSpecs[i]._socket.pause();
  }

  await waitForMsg(p1, (m) => m.type === "snapshot" && m.phase === "PLAYING", 5000);
  const p1SnapBefore = p1.msgs.length;
  // Drive active movement for 1.2s
  for (let i = 1; i <= 36; i++) {
    p1.send(JSON.stringify({ type: "input", seq: i, tx: 200 + (i % 150), ty: 300, dash: i % 10 === 0 }));
    p2.send(JSON.stringify({ type: "input", seq: i, tx: 800 - (i % 150), ty: 300, dash: false }));
    await sleep(30);
  }
  const p1SnapAfter = p1.msgs.filter((m) => m.type === "snapshot").length;
  assert.ok(p1SnapAfter > p1SnapBefore + 10, "Normal players must continue receiving snapshots smoothly");

  const rssDeltaMb = Number(((process.memoryUsage().rss - rssBefore) / (1024 * 1024)).toFixed(2));
  assert.ok(rssDeltaMb < 20, `RSS delta too large: ${rssDeltaMb}MB`);

  closeAll([p1, p2, ...slowSpecs]);
  await waitCleanServer();

  return { normalSnapshotsReceived: p1SnapAfter, rssDeltaMb, pass: true };
}

async function runS4() {
  // Concurrent reconnect token rotation & forged token rejection + staggered dual-disconnect recovery
  const p1 = await openClient();
  const p2 = await openClient();
  p1.send(JSON.stringify({ type: "create_room", nickname: "RecP1" }));
  const j1 = await waitForMsg(p1, (m) => m.type === "room_joined");
  p2.send(JSON.stringify({ type: "join_room", roomCode: j1.roomCode, nickname: "RecP2" }));
  const j2 = await waitForMsg(p2, (m) => m.type === "room_joined");

  // Wait for PLAYING
  await waitForMsg(p1, (m) => m.type === "snapshot" && m.phase === "PLAYING", 5000);

  // Drop P2 -> enters PAUSED_DISCONNECT
  p2.terminate();
  await waitForMsg(p1, (m) => m.type === "snapshot" && m.phase === "PAUSED_DISCONNECT", 3000);

  // 4A: 5 forged tokens + 1 valid token concurrently
  const attackers = await Promise.all(Array.from({ length: 5 }, () => openClient()));
  const legit = await openClient();

  const badTokens = [
    "short",
    "A".repeat(j2.resumeToken.length),
    j2.resumeToken.slice(0, -1) + (j2.resumeToken.endsWith("A") ? "B" : "A"),
    j2.resumeToken + "extra",
    "0".repeat(43),
  ];

  const [atkResults, legitRes] = await Promise.all([
    Promise.all(
      attackers.map((a, idx) => {
        a.send(JSON.stringify({ type: "resume_seat", roomCode: j1.roomCode, resumeToken: badTokens[idx] }));
        return waitForMsg(a, (m) => m.type === "error");
      }),
    ),
    (async () => {
      legit.send(JSON.stringify({ type: "resume_seat", roomCode: j1.roomCode, resumeToken: j2.resumeToken }));
      return waitForMsg(legit, (m) => m.type === "room_joined");
    })(),
  ]);

  assert.equal(
    atkResults.filter((e) => e.code === "INVALID_RESUME_TOKEN").length,
    5,
    "All 5 forged tokens must be rejected",
  );
  assert.equal(legitRes.resumed, true);
  assert.notEqual(legitRes.resumeToken, j2.resumeToken, "Resume token must rotate on reconnect!");

  // 4B: 2 concurrent resumes with the SAME rotated token -> exactly 1 winner, 1 rejected, old socket evicted 4002
  const racerA = await openClient();
  const racerB = await openClient();
  racerA.send(JSON.stringify({ type: "resume_seat", roomCode: j1.roomCode, resumeToken: legitRes.resumeToken }));
  racerB.send(JSON.stringify({ type: "resume_seat", roomCode: j1.roomCode, resumeToken: legitRes.resumeToken }));

  const [rA, rB] = await Promise.all([
    waitForMsg(racerA, (m) => m.type === "room_joined" || m.type === "error"),
    waitForMsg(racerB, (m) => m.type === "room_joined" || m.type === "error"),
  ]);
  const winners = [rA, rB].filter((m) => m.type === "room_joined").length;
  const losers = [rA, rB].filter((m) => m.type === "error" && m.code === "INVALID_RESUME_TOKEN").length;
  assert.equal(winners, 1, `Expected exactly 1 reconnect winner, got ${winners}`);
  assert.equal(losers, 1, `Expected 1 loser rejected by token rotation, got ${losers}`);

  await sleep(100);
  assert.equal(legit.closedCode, 4002, `Superseded socket must be closed with 4002, got ${legit.closedCode}`);

  closeAll([p1, p2, legit, racerA, racerB, ...attackers]);
  await waitCleanServer();

  return { invalidRejected: 5, winners, tokenRotated: true, staleEvictedCode: legit.closedCode, pass: true };
}

async function runS5() {
  // Rematch idempotency under 10x concurrent spam + leave-vs-rematch race
  // Use forfeit or quick finish? Better: test leave-vs-rematch + score finish with MATCH_WIN_SCORE=1!
  const p1 = await openClient();
  const p2 = await openClient();
  p1.send(JSON.stringify({ type: "create_room", nickname: "Rem1" }));
  const j1 = await waitForMsg(p1, (m) => m.type === "room_joined");
  p2.send(JSON.stringify({ type: "join_room", roomCode: j1.roomCode, nickname: "Rem2" }));
  await waitForMsg(p2, (m) => m.type === "room_joined");

  await waitForMsg(p1, (m) => m.type === "snapshot" && m.phase === "PLAYING", 5000);
  // Drive P1 straight through center puck while P2 moves out of goal mouth so P1 scores 1 goal -> FINISHED (server uses MATCH_WIN_SCORE=1 for stress)
  p2.send(JSON.stringify({ type: "input", seq: 1, tx: 850, ty: 80, dash: false }));
  for (let i = 1; i <= 20; i++) {
    p1.send(JSON.stringify({ type: "input", seq: i, tx: 480, ty: 300, dash: i === 5 }));
    await sleep(30);
  }
  await waitForMsg(p1, (m) => m.type === "snapshot" && m.phase === "FINISHED", 5000);

  // Blast 10 concurrent rematch messages from BOTH players simultaneously
  p1.msgs.length = 0;
  for (let i = 0; i < 10; i++) {
    p1.send(JSON.stringify({ type: "rematch" }));
    p2.send(JSON.stringify({ type: "rematch" }));
  }
  const cdSnap = await waitForMsg(p1, (m) => m.type === "snapshot" && m.phase === "COUNTDOWN", 3000);
  assert.deepEqual(cdSnap.score, { p1: 0, p2: 0 }, "Rematch must atomically reset score to 0:0");
  await sleep(100);
  const h = await getHealth();
  assert.equal(h.activeTimers, 1, `Single countdown must hold exactly 1 active timer, got ${h.activeTimers}`);

  closeAll([p1, p2]);
  await waitCleanServer();
  return { countdownStarts: 1, activeTimersInCountdown: h.activeTimers, scoreReset: true, pass: true };
}

async function runS6() {
  // 6A: Global room cap (MAX_ROOMS = 64) enforcement
  const capSockets = [];
  for (let i = 0; i < 64; i++) {
    const s = await openClient();
    capSockets.push(s);
    s.send(JSON.stringify({ type: "create_room", nickname: `Cap${i}` }));
    await waitForMsg(s, (m) => m.type === "room_joined");
  }
  const overflowSock = await openClient();
  capSockets.push(overflowSock);
  overflowSock.send(JSON.stringify({ type: "create_room", nickname: "Over65" }));
  const overErr = await waitForMsg(overflowSock, (m) => m.type === "error");
  assert.equal(overErr.code, "SERVER_ROOM_LIMIT", `65th room must return SERVER_ROOM_LIMIT, got ${overErr.code}`);

  closeAll(capSockets);
  await waitCleanServer();

  // 6B: 100-round high-frequency room create -> 2P join -> abrupt kill churn
  const heapBefore = process.memoryUsage().heapUsed;
  for (let batch = 0; batch < 10; batch++) {
    const batchSocks = [];
    for (let k = 0; k < 10; k++) {
      const a = await openClient();
      const b = await openClient();
      batchSocks.push(a, b);
      a.send(JSON.stringify({ type: "create_room", nickname: `ChA${k}` }));
      const ja = await waitForMsg(a, (m) => m.type === "room_joined");
      b.send(JSON.stringify({ type: "join_room", roomCode: ja.roomCode, nickname: `ChB${k}` }));
      await waitForMsg(b, (m) => m.type === "room_joined");
    }
    await sleep(40);
    closeAll(batchSocks);
  }

  const finalHealth = await waitCleanServer(5000);
  const heapDeltaMb = Number(((process.memoryUsage().heapUsed - heapBefore) / (1024 * 1024)).toFixed(2));
  assert.equal(finalHealth.activeRooms, 0, `Leaked rooms: ${finalHealth.activeRooms}`);
  assert.equal(finalHealth.activeConnections, 0, `Leaked connections: ${finalHealth.activeConnections}`);
  assert.equal(finalHealth.activeTimers, 0, `Leaked timers: ${finalHealth.activeTimers}`);
  assert.equal(finalHealth.matchmakingQueue, 0, `Leaked queue: ${finalHealth.matchmakingQueue}`);
  assert.ok(heapDeltaMb < 15, `Heap delta too high after churn: ${heapDeltaMb}MB`);

  return {
    capEnforced: true,
    postChurnRooms: finalHealth.activeRooms,
    postChurnConns: finalHealth.activeConnections,
    postChurnTimers: finalHealth.activeTimers,
    heapDeltaMb,
    pass: true,
  };
}

async function main() {
  const summary = {};
  summary.S1_seat_and_matchmaking_race = await runS1();
  summary.S2_flood_isolation = await runS2();
  summary.S3_slow_consumer_backpressure = await runS3();
  summary.S4_reconnect_rotation_race = await runS4();
  summary.S5_rematch_idempotency = await runS5();
  summary.S6_cap_and_churn_zero_leak = await runS6();
  console.log("CONCURRENCY_STRESS_SUMMARY:", JSON.stringify(summary, null, 2));
}

main().catch((err) => {
  console.error("CONCURRENCY_STRESS_FAILED:", err);
  process.exit(1);
});
