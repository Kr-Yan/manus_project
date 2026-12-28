import assert from "node:assert/strict";
import http from "node:http";
import net from "node:net";
import WebSocket from "ws";

const PORT = Number(process.env.PROBE_PORT || 3101);
const BASE_HTTP = `http://127.0.0.1:${PORT}`;
const BASE_WS = `ws://127.0.0.1:${PORT}/ws`;

function rawHttpRequest(rawLines) {
  return new Promise((resolve, reject) => {
    const sock = net.createConnection({ host: "127.0.0.1", port: PORT }, () => {
      sock.write(rawLines);
    });
    let buf = "";
    sock.setTimeout(3000);
    sock.on("data", (d) => {
      buf += d.toString("utf8");
    });
    sock.on("end", () => resolve(buf));
    sock.on("timeout", () => {
      sock.destroy();
      resolve(buf);
    });
    sock.on("error", reject);
  });
}

function httpReq(path, method = "GET", headers = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: "127.0.0.1", port: PORT, path, method, headers }, (res) => {
      let body = "";
      res.on("data", (c) => (body += c.toString("utf8")));
      res.on("end", () => resolve({ status: res.statusCode, body }));
    });
    req.on("error", reject);
    req.end();
  });
}

function expectWsUpgradeRejected(headers, expectedStatus = 403) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(BASE_WS, { headers });
    let done = false;
    ws.on("open", () => {
      done = true;
      ws.close();
      reject(new Error(`Expected rejection ${expectedStatus}, but WS opened for ${JSON.stringify(headers)}`));
    });
    ws.on("unexpected-response", (_req, res) => {
      done = true;
      res.resume();
      assert.equal(res.statusCode, expectedStatus, `Expected ${expectedStatus}, got ${res.statusCode}`);
      resolve();
    });
    ws.on("error", (err) => {
      if (!done) reject(err);
    });
  });
}

function connectWs(headers = {}) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(BASE_WS, { headers });
    const inbox = [];
    const waiters = [];
    ws.on("message", (d) => {
      const msg = JSON.parse(d.toString("utf8"));
      for (let i = 0; i < waiters.length; i++) {
        if (waiters[i].pred(msg)) {
          const w = waiters.splice(i, 1)[0];
          clearTimeout(w.timer);
          w.resolve(msg);
          return;
        }
      }
      inbox.push(msg);
    });
    ws.nextMsg = (pred = () => true, timeoutMs = 3000) => {
      const idx = inbox.findIndex(pred);
      if (idx !== -1) return Promise.resolve(inbox.splice(idx, 1)[0]);
      return new Promise((res, rej) => {
        const timer = setTimeout(() => rej(new Error("Timed out waiting for WS message")), timeoutMs);
        waiters.push({ pred, resolve: res, timer });
      });
    };
    ws.on("open", () => resolve(ws));
    ws.on("error", reject);
  });
}

async function main() {
  const results = {};

  // 1. Malformed HTTP Host / URL / Path Traversal / Method checks (I2/I5)
  const badHostResp = await rawHttpRequest("GET /health HTTP/1.1\r\nHost: http://[localhost\r\nConnection: close\r\n\r\n");
  assert.ok(badHostResp.startsWith("HTTP/1.1 400"), `Expected 400 for malformed Host, got: ${badHostResp.slice(0, 40)}`);

  const trav1 = await httpReq("/../package.json");
  assert.ok(trav1.status === 403 || trav1.status === 404, `Traversal must be 403/404, got ${trav1.status}`);
  const trav2 = await httpReq("/%2e%2e/package.json");
  assert.equal(trav2.status, 403, `Encoded traversal must be 403, got ${trav2.status}`);
  const nullByte = await httpReq("/index.html%00.js");
  assert.equal(nullByte.status, 400, `Null byte path must be 400, got ${nullByte.status}`);
  const badMethod = await httpReq("/health", "POST");
  assert.equal(badMethod.status, 405, `POST /health must be 405, got ${badMethod.status}`);
  results.http_malformed_and_traversal = "PASS";

  // 2. Origin security probes (prefix bypass, null, malformed, wrong port, XFH spoof)
  await expectWsUpgradeRejected({ Origin: "https://evil.test" }, 403);
  await expectWsUpgradeRejected({ Origin: `http://127.0.0.1:${PORT}.evil.test` }, 403);
  await expectWsUpgradeRejected({ Origin: "null" }, 403);
  await expectWsUpgradeRejected({ Origin: "" }, 403);
  await expectWsUpgradeRejected({ Origin: "http://[localhost" }, 403);
  await expectWsUpgradeRejected({ Origin: "http://127.0.0.1:9999" }, 403);
  await expectWsUpgradeRejected({ Origin: "https://evil.test", "X-Forwarded-Host": "evil.test" }, 403);

  // TLS-terminated reverse proxy compatible Origin check (Host without port + https Origin)
  const proxyWs = await connectWs({
    Host: "3000-sandbox.manus.computer",
    Origin: "https://3000-sandbox.manus.computer",
  });
  proxyWs.send(JSON.stringify({ type: "hello", protocolVersion: "1.0.0" }));
  const ack = await proxyWs.nextMsg((m) => m.type === "hello_ack");
  assert.equal(ack.protocolVersion, "1.0.0");
  proxyWs.close();
  results.origin_and_tls_proxy = "PASS";

  // 3. Malformed WS frames, JSON scalars, prototype pollution, binary frame, oversized payload (I2/I3)
  const ws = await connectWs({ Origin: BASE_HTTP });
  for (const raw of [
    "{broken-json",
    "null",
    "123",
    '"scalar-string"',
    "[]",
    '{"type":"create_room","__proto__":{"polluted":true}}',
    '{"type":"input","seq":1,"tx":9999999,"ty":100}',
    '{"type":"emote","emote":"HACK"}',
    '{"type":"join_room","roomCode":"BAD"}',
  ]) {
    ws.send(raw);
    const err = await ws.nextMsg((m) => m.type === "error");
    assert.ok(typeof err.code === "string" && err.code.length > 0);
  }
  // Binary frame rejected cleanly
  ws.send(Buffer.from([0xde, 0xad, 0xbe, 0xef]), { binary: true });
  const binErr = await ws.nextMsg((m) => m.type === "error");
  assert.equal(binErr.code, "BINARY_NOT_SUPPORTED");
  ws.close();

  // Oversized payload (> 2048B) must terminate with 1009
  const bigWs = await connectWs({ Origin: BASE_HTTP });
  const bigClosed = new Promise((resolve) => bigWs.on("close", (code) => resolve(code)));
  bigWs.send(JSON.stringify({ type: "create_room", nickname: "X".repeat(3000) }));
  const closeCode = await bigClosed;
  assert.equal(closeCode, 1009, `Oversized WS payload must close with 1009, got ${closeCode}`);

  // Protocol version mismatch closes with 4003
  const verWs = await connectWs({ Origin: BASE_HTTP });
  const verClosed = new Promise((resolve) => verWs.on("close", (code) => resolve(code)));
  verWs.send(JSON.stringify({ type: "hello", protocolVersion: "9.9.9" }));
  assert.equal(await verClosed, 4003);
  results.ws_malformed_and_oversized = "PASS";

  // 4. Empty string, 1-byte UTF-8, multibyte CJK+Emoji nickname, Spectator read-only isolation (I1/I3)
  const p1 = await connectWs({ Origin: BASE_HTTP });
  p1.send(JSON.stringify({ type: "create_room", nickname: "" }));
  const j1 = await p1.nextMsg((m) => m.type === "room_joined");
  assert.ok(j1.nickname.startsWith("Player-"));

  const p2 = await connectWs({ Origin: BASE_HTTP });
  p2.send(JSON.stringify({ type: "join_room", roomCode: j1.roomCode, nickname: "霓虹⚡王🚀一二三四五六七八九十甲乙" }));
  const j2 = await p2.nextMsg((m) => m.type === "room_joined");
  assert.equal(Array.from(j2.nickname).length, 16);

  const spec = await connectWs({ Origin: BASE_HTTP });
  spec.send(JSON.stringify({ type: "join_room", roomCode: j1.roomCode, nickname: "A", spectateIfFull: true }));
  const js = await spec.nextMsg((m) => m.type === "room_joined");
  assert.equal(js.role, "spectator");
  assert.equal(js.resumeToken, null);
  assert.equal(js.nickname, "A");

  // Spectator attempts input / emote / rematch -> all rejected
  spec.send(JSON.stringify({ type: "input", seq: 1, tx: 300, ty: 300, dash: true }));
  assert.equal((await spec.nextMsg((m) => m.type === "error")).code, "SPECTATOR_READ_ONLY");
  spec.send(JSON.stringify({ type: "emote", emote: "NICE!" }));
  assert.equal((await spec.nextMsg((m) => m.type === "error")).code, "SPECTATOR_READ_ONLY");
  spec.send(JSON.stringify({ type: "rematch" }));
  assert.equal((await spec.nextMsg((m) => m.type === "error")).code, "SPECTATOR_READ_ONLY");

  p1.close();
  p2.close();
  spec.close();
  results.utf8_and_spectator_isolation = "PASS";

  // 5. Unified full-path ingress rate limit: malformed JSON + ping + binary frame flood -> RATE_LIMITED & 4008
  const floodCases = [
    { label: "malformed_json", send: (ws) => ws.send("{bad-json") },
    { label: "ping_flood", send: (ws) => ws.send(JSON.stringify({ type: "ping", clientTime: 1 })) },
    { label: "binary_flood", send: (ws) => ws.send(Buffer.from([0xde, 0xad, 0xbe, 0xef])) },
  ];
  for (const fc of floodCases) {
    const attacker = await connectWs({ Origin: BASE_HTTP });
    let sawRateLimited = false;
    const closedCodePromise = new Promise((resolve) => attacker.on("close", (code) => resolve(code)));
    attacker.on("message", (buf) => {
      try {
        const m = JSON.parse(buf.toString("utf8"));
        if (m.type === "error" && m.code === "RATE_LIMITED") sawRateLimited = true;
      } catch {
        // ignore
      }
    });
    for (let i = 0; i < 180; i++) {
      if (attacker.readyState !== 1) break;
      fc.send(attacker);
    }
    const closeCode = await Promise.race([
      closedCodePromise,
      new Promise((_, reject) => setTimeout(() => reject(new Error(`${fc.label} did not close with 4008`)), 3000)),
    ]);
    assert.equal(sawRateLimited, true, `${fc.label} must emit RATE_LIMITED`);
    assert.equal(closeCode, 4008, `${fc.label} must close with 4008, got ${closeCode}`);
  }
  results.full_path_ingress_flood_protection = "PASS";

  // Server still alive and healthy
  const health = await httpReq("/health");
  assert.equal(health.status, 200);
  const hJson = JSON.parse(health.body);
  assert.equal(hJson.ok, true);
  results.server_survived_healthy = "PASS";

  console.log("BOUNDARY_PROBE_RESULT:", JSON.stringify(results));
}

main().catch((err) => {
  console.error("BOUNDARY_PROBE_FAILED:", err);
  process.exit(1);
});
