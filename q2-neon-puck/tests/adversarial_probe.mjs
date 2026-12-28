#!/usr/bin/env node
// Independent acceptance probe. No production files are changed.
// Run: node tests/adversarial_probe.mjs
// External isolated server: ADV_PORT=3104 node tests/adversarial_probe.mjs
// PROBE_PORT is a compatibility alias; ADV_PORT takes precedence.
import assert from 'node:assert/strict';
import net from 'node:net';
import http from 'node:http';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import WebSocket from 'ws';
import { build } from 'esbuild';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
let port = Number(process.env.ADV_PORT || process.env.PROBE_PORT || 0);
const external = Boolean(port);
let child = null;
let serverLog = '';
const sockets = new Set();
const cases = [];
const sleep = ms => new Promise(r => setTimeout(r, ms));
const grace = Number(process.env.ADV_GRACE_MS || (external ? 15000 : 900));
function request(target, method = 'GET') {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path: target, method, timeout: 2500 }, res => {
      let body = ''; res.on('data', x => body += x); res.on('end', () => resolve({ status: res.statusCode, body }));
    });
    req.on('error', reject); req.on('timeout', () => req.destroy(new Error('HTTP timeout'))); req.end();
  });
}
async function health() { return JSON.parse((await request('/health')).body); }
function raw(text) {
  return new Promise((resolve, reject) => {
    const s = net.connect(port, '127.0.0.1', () => s.end(text));
    let data = ''; s.setTimeout(2500);
    s.on('data', x => data += x); s.on('end', () => resolve(data));
    s.on('timeout', () => { s.destroy(); resolve(data); }); s.on('error', reject);
  });
}
async function connect() {
  const ws = new WebSocket(`ws://127.0.0.1:${port}/ws`);
  sockets.add(ws);
  const inbox = [], listeners = new Set();
  ws.on('error', () => {});
  ws.on('message', x => {
    const m = JSON.parse(x.toString()); inbox.push(m);
    if (inbox.length > 2000) inbox.shift();
    for (const notify of listeners) notify();
  });
  await Promise.race([once(ws, 'open'), sleep(2500).then(() => { throw new Error('WS open timeout'); })]);
  ws.sendMsg = m => ws.send(JSON.stringify(m));
  ws.next = (pred, timeout = 3500) => new Promise((resolve, reject) => {
    let timer;
    const check = () => {
      const i = inbox.findIndex(pred);
      if (i >= 0) { clearTimeout(timer); listeners.delete(check); resolve(inbox.splice(i, 1)[0]); }
    };
    timer = setTimeout(() => { listeners.delete(check); reject(new Error('WS message timeout')); }, timeout);
    listeners.add(check); check();
  });
  ws.clearInbox = () => { inbox.length = 0; };
  return ws;
}
async function close(ws) {
  if (ws.readyState === WebSocket.CLOSED) { sockets.delete(ws); return; }
  const done = once(ws, 'close').catch(() => {}); ws.terminate();
  await Promise.race([done, sleep(500)]); sockets.delete(ws);
}
async function settle() { await sleep(100); }
async function makePair() {
  const a = await connect(), b = await connect();
  a.sendMsg({ type: 'create_room', nickname: 'Audit-A' });
  const ja = await a.next(m => m.type === 'room_joined');
  b.sendMsg({ type: 'join_room', roomCode: ja.roomCode, nickname: 'Audit-B' });
  const jb = await b.next(m => m.type === 'room_joined');
  await a.next(m => m.type === 'snapshot' && m.phase === 'PLAYING', 5500);
  a.clearInbox(); b.clearInbox();
  return { a, b, ja, jb };
}
async function run(name, fn) {
  const ownedBefore = new Set(sockets);
  try { const evidence = await fn(); cases.push({ name, pass: true, evidence }); console.log('PASS', name, JSON.stringify(evidence ?? null)); }
  catch (e) { cases.push({ name, pass: false, error: e.message }); console.error('FAIL', name, e.stack); }
  finally { for (const s of [...sockets]) if (!ownedBefore.has(s)) await close(s); await settle(); }
}
async function upgradeStatus(headers = '', target = '/ws') {
  const response = await raw(`GET ${target} HTTP/1.1\r\nHost: 127.0.0.1:${port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n${headers}\r\n`);
  return Number(response.match(/^HTTP\/1.1 (\d+)/)?.[1]);
}
async function cleanup() {
  for (const s of [...sockets]) await close(s);
  if (child && child.exitCode === null) {
    const done = once(child, 'exit'); child.kill('SIGTERM');
    await Promise.race([done, sleep(3000)]);
    if (child.exitCode === null) { child.kill('SIGKILL'); await done; }
  }
}
async function withRealNet(fn) {
  // Browser-independent harness for the exact client/net.ts, using actual ws transport.
  const output = await build({ entryPoints: [path.join(root, 'client/net.ts')], bundle: true, platform: 'node', format: 'esm', write: false });
  const { GameNetClient } = await import('data:text/javascript;base64,' + Buffer.from(output.outputFiles[0].text).toString('base64'));
  const oldWindow = globalThis.window, oldWS = globalThis.WebSocket;
  const storage = new Map();
  globalThis.window = { location: { protocol: 'http:', host: `127.0.0.1:${port}` }, sessionStorage: { getItem: k => storage.get(k) ?? null, setItem: (k,v) => storage.set(k,v), removeItem: k => storage.delete(k) }, setTimeout, clearTimeout, setInterval, clearInterval };
  globalThis.WebSocket = WebSocket;
  const observed = { status: null, joined: null, snapshot: null, left: [], errors: [] };
  const client = new GameNetClient({ onStatusChange: v => observed.status = v, onRttChange: () => {}, onRoomJoined: (code,role) => observed.joined = { code,role }, onRoomLeft: v => observed.left.push(v), onSnapshot: v => observed.snapshot = v, onEvent: () => {}, onError: (code,message) => observed.errors.push({code,message}) });
  const until = async (pred, ms = 4000) => { const end = Date.now() + ms; while (Date.now() < end) { if (pred()) return; await sleep(20); } throw new Error('Client condition timeout'); };
  try { client.connect(); await until(() => observed.status === 'connected'); return await fn(client, observed, until); }
  finally { client.destroy(); globalThis.window = oldWindow; globalThis.WebSocket = oldWS; await settle(); }
}
for (const sig of ['SIGINT', 'SIGTERM']) process.once(sig, () => { cleanup().finally(() => process.exit(130)); });

try {
  if (!external) {
    const reserv = net.createServer(); reserv.listen(0, '127.0.0.1'); await once(reserv, 'listening');
    port = reserv.address().port; await new Promise(r => reserv.close(r));
    child = spawn(process.execPath, ['dist/server/index.mjs'], { cwd: root, env: { ...process.env, HOST: '127.0.0.1', PORT: String(port), TEST_DISCONNECT_GRACE_MS: String(grace), TEST_ROOM_IDLE_TTL_MS: '120000' }, stdio: ['ignore', 'pipe', 'pipe'] });
    child.stdout.on('data', x => { serverLog += x; }); child.stderr.on('data', x => { serverLog += x; });
    let ready = false;
    for (let i = 0; i < 60; i++) { try { ready = (await request('/health')).status === 200; } catch {} if (ready) break; await sleep(50); }
    assert.ok(ready, `Temporary server not ready: ${serverLog}`);
  }
  console.log('ADVERSARIAL_TARGET', JSON.stringify({ port, external, grace }));
  await run('HTTP malformed URL / encoding / long query / HEAD', async () => {
    const evidence = {};
    for (const target of ['http://[broken', '/%ZZ', '/%E0%A4%A', '/health?q=%ZZ', '/health?q=' + 'a'.repeat(20000)]) {
      const response = await raw(`GET ${target} HTTP/1.1\r\nHost: 127.0.0.1:${port}\r\nConnection: close\r\n\r\n`);
      const status = Number(response.match(/^HTTP\/1.1 (\d+)/)?.[1]);
      assert.ok(status >= 200 && status < 500, `Unsafe HTTP status ${status} for ${target.slice(0, 40)}`);
      if (target === '/%ZZ' || target === '/%E0%A4%A' || target === 'http://[broken') assert.equal(status, 400);
      evidence[target.slice(0, 35)] = status;
    }
    for (const target of ['/', '/health', '/missing']) {
      const r = await request(target, 'HEAD'); assert.equal(r.body, ''); evidence['HEAD ' + target] = r.status;
    }
    assert.equal((await request('/health')).status, 200); return evidence;
  });
  await run('WS duplicate / nonstandard Origin rejected', async () => {
    for (const headers of [`Origin: http://127.0.0.1:${port}\r\nOrigin: https://evil.test\r\n`, `Origin: ftp://127.0.0.1:${port}\r\n`, 'Origin: javascript:alert(1)\r\n']) assert.equal(await upgradeStatus(headers), 403);
    return { rejected: 3 };
  });
  await run('Invalid numeric schema and deeply nested JSON', async () => {
    const ws = await connect();
    const invalid = [
      [{ type: 'input', seq: -1, tx: 100, ty: 100 }, 'INVALID_INPUT'],
      [{ type: 'input', seq: 1.5, tx: 100, ty: 100 }, 'INVALID_INPUT'],
      [{ type: 'input', seq: 1, tx: '100', ty: 100 }, 'INVALID_INPUT'],
      [{ type: 'ping', clientTime: -5 }, 'INVALID_PING'],
    ];
    for (const [m, code] of invalid) { ws.sendMsg(m); assert.equal((await ws.next(m => m.type === 'error')).code, code); }
    ws.send('{"type":"input","seq":1,"tx":1e999,"ty":100}');
    assert.equal((await ws.next(m => m.type === 'error')).code, 'INVALID_INPUT');
    ws.send('{"type":"ping","clientTime":' + '['.repeat(700) + '0' + ']'.repeat(700) + '}');
    assert.equal((await ws.next(m => m.type === 'error')).code, 'INVALID_PING');
    ws.sendMsg({ type: 'ping', clientTime: 1 }); assert.equal((await ws.next(m => m.type === 'pong')).clientTime, 1);
    return { invalidRejected: 6, survived: true };
  });
  await run('WAITING rematch / input / emote phase observations', async () => {
    const a = await connect(); a.sendMsg({ type: 'create_room' }); await a.next(m => m.type === 'room_joined');
    const before = await a.next(m => m.type === 'snapshot'); a.clearInbox();
    a.sendMsg({ type: 'rematch' }); assert.equal((await a.next(m => m.type === 'error')).code, 'INVALID_PHASE');
    a.sendMsg({ type: 'input', seq: 999, tx: 450, ty: 100, dash: true });
    a.sendMsg({ type: 'emote', emote: 'GG' }); const emote = await a.next(m => m.kind === 'emote');
    const b = await connect(); b.sendMsg({ type: 'join_room', roomCode: before.roomCode }); await b.next(m => m.type === 'room_joined');
    const after = await a.next(m => m.type === 'snapshot' && m.phase === 'COUNTDOWN');
    assert.deepEqual(after.score, before.score); assert.equal(after.paddles.p1.x, before.paddles.p1.x);
    return { phase: after.phase, waitingEmoteAllowed: emote.kind, waitingInputAck: after.lastAckSeq.p1, physicsUnchanged: true };
  });
  await run('Same Socket repeated create / switch has no ghost rooms', async () => {
    const baseline = (await health()).activeRooms;
    const a = await connect();
    for (let i = 0; i < 6; i++) { a.sendMsg({ type: 'create_room', isPublic: true }); await a.next(m => m.type === 'room_joined'); }
    const h = await health(); assert.equal(h.activeRooms, baseline + 1); assert.equal(h.matchmakingQueue, 1);
    a.sendMsg({ type: 'leave_room' }); await a.next(m => m.type === 'room_left'); assert.equal((await health()).activeRooms, baseline);
    return { repeatedCreates: 6, ghostRooms: 0 };
  });
  await run('Both disconnect then staggered reconnect resumes exactly once', async () => {
    const { a, b, ja, jb } = await makePair(); await close(a); await close(b); await settle();
    const r1 = await connect(); r1.sendMsg({ type: 'resume_seat', roomCode: ja.roomCode, resumeToken: ja.resumeToken }); await r1.next(m => m.type === 'room_joined');
    const paused = await r1.next(m => m.type === 'snapshot'); assert.equal(paused.phase, 'PAUSED_DISCONNECT');
    const r2 = await connect(); r2.sendMsg({ type: 'resume_seat', roomCode: jb.roomCode, resumeToken: jb.resumeToken }); await r2.next(m => m.type === 'room_joined');
    const playing = await r1.next(m => m.type === 'snapshot' && m.phase === 'PLAYING', 4500);
    assert.ok(playing.players.p1.connected && playing.players.p2.connected); assert.equal((await health()).activeTimers, 1);
    return { firstPhase: paused.phase, recoveredPhase: playing.phase };
  });
  await run('Both disconnect / only first returns / grace awards first', async () => {
    const { a, b, ja } = await makePair(); await close(a); await close(b); await settle();
    const r = await connect(); r.sendMsg({ type: 'resume_seat', roomCode: ja.roomCode, resumeToken: ja.resumeToken }); await r.next(m => m.type === 'room_joined');
    const result = await r.next(m => m.type === 'snapshot' && m.phase === 'FINISHED', grace + 3000);
    assert.equal(result.winner, 'p1'); assert.equal(result.winReason, 'forfeit'); return { winner: result.winner };
  });
  await run('Failed join of full room must preserve original seat (atomicity)', async () => {
    const { a, b, ja } = await makePair();
    const x = await connect(), y = await connect(); x.sendMsg({ type: 'create_room' }); const jx = await x.next(m => m.type === 'room_joined');
    y.sendMsg({ type: 'join_room', roomCode: jx.roomCode }); await y.next(m => m.type === 'room_joined');
    b.clearInbox();
    a.sendMsg({ type: 'join_room', roomCode: jx.roomCode, spectateIfFull: false });
    assert.equal((await a.next(m => m.type === 'error')).code, 'ROOM_FULL');
    await settle();
    const other = await b.next(m => m.type === 'snapshot' && (m.phase === 'FINISHED' || m.tick > 2));
    assert.notEqual(other.phase, 'FINISHED', `Failed ROOM_FULL join forfeited original room ${ja.roomCode}: phase=${other.phase}, winner=${other.winner}`);
  });
  await run('One socket cannot occupy both seats via same-room resume', async () => {
    const { a, b, ja, jb } = await makePair();
    const observer = await connect(); observer.sendMsg({ type: 'join_room', roomCode: ja.roomCode });
    await observer.next(m => m.type === 'room_joined' && m.role === 'spectator');
    a.sendMsg({ type: 'resume_seat', roomCode: ja.roomCode, resumeToken: jb.resumeToken });
    await a.next(m => m.type === 'room_joined' && m.role === 'p2'); await close(b); await settle(); observer.clearInbox();
    await close(a);
    const snap = await observer.next(m => m.type === 'snapshot' && m.phase === 'PAUSED_DISCONNECT');
    assert.equal(snap.players.p1.connected, false, `P1 falsely connected after sole owner Socket closed (seat alias / ghost Socket): ${JSON.stringify(snap.players)}`);
    return { phase: snap.phase, p1Connected: snap.players.p1.connected };
  });
  await run('200 global connections: 201st 503, existing match unaffected', async () => {
    // Wait for previous disconnected rooms to expire before measuring isolation.
    await sleep(grace + 100);
    const { a, b } = await makePair();
    let h = await health();
    const count = 200 - h.activeConnections;
    assert.ok(count >= 0, 'External server already exceeds cap');
    await Promise.all(Array.from({ length: count }, () => connect()));
    h = await health(); assert.equal(h.activeConnections, 200);
    const status = await upgradeStatus(); assert.equal(status, 503);
    a.clearInbox(); b.clearInbox();
    const sa = await a.next(m => m.type === 'snapshot'), sb = await b.next(m => m.type === 'snapshot');
    assert.equal(sa.roomCode, sb.roomCode); assert.equal(sa.phase, 'PLAYING');
    assert.equal((await health()).activeConnections, 200); return { connections: 200, rejectedStatus: status, existingMatch: sa.phase };
  });
  await run('Room flood / rapid emote: no state split, offender isolated', async () => {
    const { a, b } = await makePair();
    for (let i = 0; i < 6; i++) b.sendMsg({ type: 'emote', emote: 'GG' });
    assert.equal((await a.next(m => m.kind === 'emote')).emote, 'GG');
    assert.equal((await b.next(m => m.type === 'error')).code, 'EMOTE_COOLDOWN');
    for (let i = 1; i <= 150; i++) a.sendMsg({ type: 'input', seq: i, tx: 450, ty: 300 });
    const err = await a.next(m => m.type === 'error' && m.code === 'RATE_LIMITED');
    const paused = await b.next(m => m.type === 'snapshot' && m.phase === 'PAUSED_DISCONNECT');
    assert.equal(paused.players.p1.connected, false); assert.equal(paused.players.p2.connected, true);
    assert.equal((await request('/health')).status, 200); return { offenderError: err.code, survivorPhase: paused.phase };
  });
  await run('Spectator transport reconnect must resubscribe to live room', async () => {
    const { ja } = await makePair();
    return withRealNet(async (client, state, until) => {
      client.joinRoom(ja.roomCode, 'Audit-Spectator'); await until(() => state.snapshot?.phase === 'PLAYING');
      const old = client.ws; old.terminate(); await until(() => client.ws !== old && state.status === 'connected');
      await settle(); const tick = state.snapshot.tick; await sleep(500);
      assert.ok(state.snapshot.tick > tick, `Spectator shows connected but snapshot frozen at tick=${tick} after transport reconnect`);
    });
  });
  await run('Expired active room reconnect must clear stale view / session', async () => {
    return withRealNet(async (client, state, until) => {
      client.createRoom('Audit-Client'); await until(() => state.joined);
      const b = await connect(); b.sendMsg({ type: 'join_room', roomCode: state.joined.code }); await b.next(m => m.type === 'room_joined');
      await until(() => state.snapshot?.phase === 'PLAYING', 6000);
      const old = client.ws; old.terminate(); await close(b);
      await until(() => state.status === 'reconnecting');
      // Deliberately stay offline beyond grace by cancelling only this test client's retry timer.
      clearTimeout(client.reconnectTimer); client.reconnectTimer = null;
      await sleep(grace + 200); client.connect();
      await until(() => state.errors.some(e => e.code === 'ROOM_NOT_FOUND'));
      assert.ok(state.left.length > 0 && client.getSavedSession() === null, `Expired room received ROOM_NOT_FOUND but no onRoomLeft and session retained: left=${JSON.stringify(state.left)}, sessionRetained=${client.getSavedSession() !== null}`);
    });
  });
  await run('Physics seeded maximum-speed angles / four bevels / posts', async () => {
    const result = await build({ entryPoints: [path.join(root, 'server/physics.ts')], bundle: true, platform: 'node', format: 'esm', write: false });
    const physics = await import('data:text/javascript;base64,' + Buffer.from(result.outputFiles[0].text).toString('base64'));
    let runs = 0, steps = 0, goals = 0;
    const starts = [[80,80],[920,80],[80,520],[920,520],[50,180],[50,420],[950,180],[950,420],[500,300]];
    for (const [x,y] of starts) for (let angle = 0; angle < 360; angle += 7) {
      const st = physics.createInitialPhysicsState(); const r = angle * Math.PI / 180;
      st.puck = { x, y, vx: 1280 * Math.cos(r), vy: 1280 * Math.sin(r) };
      const targets = { p1: { tx: 170, ty: 300, dashRequested: false }, p2: { tx: 830, ty: 300, dashRequested: false } };
      for (let i = 0; i < 360; i++) {
        const events = physics.stepPhysics(st, targets, 1/60, 10000 + i * 1000/60, { p1:0,p2:0 }); steps++;
        assert.ok(Object.values(st.puck).every(Number.isFinite), `NaN at start=${x},${y}, angle=${angle}, step=${i}`);
        if (events.some(e => e.kind === 'goal')) { goals++; break; }
        assert.ok(st.puck.x >= -7.21 && st.puck.x <= 1007.21 && st.puck.y >= 17.99 && st.puck.y <= 582.01, `Escaped bounds start=${x},${y} angle=${angle} step=${i}: ${JSON.stringify(st.puck)}`);
      }
      runs++;
    }
    return { runs, steps, goals, nan: 0, escaped: 0 };
  });
} catch (e) { cases.push({ name: 'Harness startup / fatal', pass: false, error: e.stack }); console.error(e); }
finally {
  await cleanup();
  console.log('ADVERSARIAL_PROBE_SUMMARY', JSON.stringify({ passed: cases.filter(x => x.pass).length, failed: cases.filter(x => !x.pass).length, cases, childExited: !child || child.exitCode !== null, serverLog }, null, 2));
  process.exitCode = cases.some(x => !x.pass) ? 1 : 0;
}
