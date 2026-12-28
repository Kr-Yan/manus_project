import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { WebSocketServer } from "ws";
import {
  DEFAULT_DISCONNECT_GRACE_MS,
  DEFAULT_HEARTBEAT_INTERVAL_MS,
  DEFAULT_ROOM_IDLE_TTL_MS,
  DEFAULT_WIN_SCORE,
  MAX_CONNECTIONS,
  MAX_WS_PAYLOAD,
  PROTOCOL_VERSION,
} from "../shared/constants.js";
import { RoomManager } from "./manager.js";
import {
  parseEnvInt,
  parseHostHeader,
  parseOriginHeader,
  resolveStaticFile,
  verifyWebSocketOrigin,
} from "./security.js";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const STATIC_ROOT = path.resolve(__dirname, "../client");

const PORT = parseEnvInt("PORT", 3000, 1, 65535);
const HOST = process.env.HOST || "0.0.0.0";
// Restricted server-only env override for deterministic E2E (Lens A / I6)
const WIN_SCORE = parseEnvInt("MATCH_WIN_SCORE", DEFAULT_WIN_SCORE, 1, 20);
const DISCONNECT_GRACE_MS = parseEnvInt(
  "TEST_DISCONNECT_GRACE_MS",
  DEFAULT_DISCONNECT_GRACE_MS,
  100,
  60000,
);
const ROOM_IDLE_TTL_MS = parseEnvInt(
  "TEST_ROOM_IDLE_TTL_MS",
  DEFAULT_ROOM_IDLE_TTL_MS,
  200,
  600000,
);
const HEARTBEAT_INTERVAL_MS = parseEnvInt(
  "TEST_HEARTBEAT_MS",
  DEFAULT_HEARTBEAT_INTERVAL_MS,
  100,
  30000,
);

const extraAllowedOrigins = new Set<string>();
if (process.env.ALLOWED_ORIGINS) {
  for (const raw of process.env.ALLOWED_ORIGINS.split(",")) {
    const parsed = parseOriginHeader(raw.trim());
    if (parsed) extraAllowedOrigins.add(parsed.exact);
  }
}

const MIME_TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".mjs": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".json": "application/json; charset=utf-8",
  ".woff2": "font/woff2",
};

const manager = new RoomManager({
  winScore: WIN_SCORE,
  disconnectGraceMs: DISCONNECT_GRACE_MS,
  idleTtlMs: ROOM_IDLE_TTL_MS,
});

const startedAt = Date.now();

function sendJson(res: http.ServerResponse, status: number, payload: unknown): void {
  const body = JSON.stringify(payload);
  res.writeHead(status, {
    "Content-Type": "application/json; charset=utf-8",
    "Content-Length": Buffer.byteLength(body),
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
  });
  res.end(body);
}

const server = http.createServer((req, res) => {
  try {
    // Reject malformed Host headers safely with 400 (I2)
    const parsedHost = parseHostHeader(req.headers.host);
    if (!parsedHost) {
      sendJson(res, 400, { ok: false, code: "INVALID_HOST", message: "Invalid Host header" });
      return;
    }

    const method = req.method ?? "GET";
    if (method !== "GET" && method !== "HEAD") {
      sendJson(res, 405, { ok: false, code: "METHOD_NOT_ALLOWED", message: "Only GET/HEAD allowed" });
      return;
    }

    let reqUrl: URL;
    try {
      reqUrl = new URL(req.url ?? "/", `http://${parsedHost.hostname}${parsedHost.port ? `:${parsedHost.port}` : ""}`);
    } catch {
      sendJson(res, 400, { ok: false, code: "INVALID_URL", message: "Malformed request URL" });
      return;
    }

    // Check raw undecoded path before WHATWG URL dot-segment normalization (I2)
    const rawPathOnly = (req.url ?? "/").split("?")[0];
    if (rawPathOnly.includes("\0") || /%00/i.test(rawPathOnly)) {
      sendJson(res, 400, { ok: false, code: "BAD_PATH", message: "Invalid path encoding" });
      return;
    }
    let rawDecoded: string;
    try {
      rawDecoded = decodeURIComponent(rawPathOnly);
    } catch {
      sendJson(res, 400, { ok: false, code: "BAD_PATH", message: "Invalid percent encoding" });
      return;
    }
    if (rawDecoded.split("/").some((seg) => seg === "..")) {
      sendJson(res, 403, { ok: false, code: "FORBIDDEN", message: "Path traversal blocked" });
      return;
    }

    // Minimal exposed surface (I5): only /health and static client assets
    if (reqUrl.pathname === "/health") {
      const metrics = manager.getMetrics();
      sendJson(res, 200, {
        ok: true,
        protocolVersion: PROTOCOL_VERSION,
        winScore: WIN_SCORE,
        uptimeSec: Math.floor((Date.now() - startedAt) / 1000),
        ...metrics,
      });
      return;
    }

    if (reqUrl.pathname === "/ws") {
      sendJson(res, 426, { ok: false, code: "UPGRADE_REQUIRED", message: "WebSocket upgrade required" });
      return;
    }

    const resolved = resolveStaticFile(STATIC_ROOT, reqUrl.pathname);
    if (!resolved.ok) {
      sendJson(res, resolved.status, {
        ok: false,
        code: resolved.status === 400 ? "BAD_PATH" : resolved.status === 403 ? "FORBIDDEN" : "NOT_FOUND",
        message: "Resource unavailable",
      });
      return;
    }

    const ext = path.extname(resolved.filePath).toLowerCase();
    const contentType = MIME_TYPES[ext] ?? "application/octet-stream";
    const data = fs.readFileSync(resolved.filePath);
    res.writeHead(200, {
      "Content-Type": contentType,
      "Content-Length": data.length,
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
      "Cache-Control": ext === ".html" ? "no-cache" : "public, max-age=3600",
    });
    if (method === "HEAD") {
      res.end();
    } else {
      res.end(data);
    }
  } catch {
    if (!res.headersSent) {
      sendJson(res, 400, { ok: false, code: "BAD_REQUEST", message: "Request could not be processed" });
    }
  }
});

const wss = new WebSocketServer({
  noServer: true,
  maxPayload: MAX_WS_PAYLOAD,
});

server.on("upgrade", (req, socket, head) => {
  try {
    const parsedHost = parseHostHeader(req.headers.host);
    if (!parsedHost) {
      socket.write("HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }

    let reqUrl: URL;
    try {
      reqUrl = new URL(req.url ?? "/", `http://${parsedHost.hostname}${parsedHost.port ? `:${parsedHost.port}` : ""}`);
    } catch {
      socket.write("HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }

    if (reqUrl.pathname !== "/ws") {
      socket.write("HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }

    // Strict Origin verification compatible with TLS-terminating reverse proxy (Lens A / I2)
    const originCheck = verifyWebSocketOrigin(req, extraAllowedOrigins);
    if (!originCheck.ok) {
      socket.write(`HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n`);
      socket.destroy();
      return;
    }

    // Global concurrent connection cap (I3 / S6)
    if (manager.activeConnectionCount >= MAX_CONNECTIONS) {
      socket.write("HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }

    wss.handleUpgrade(req, socket, head, (ws) => {
      wss.emit("connection", ws, req);
    });
  } catch {
    try {
      socket.write("HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n");
      socket.destroy();
    } catch {
      // ignore
    }
  }
});

wss.on("connection", (ws) => {
  manager.registerSocket(ws);

  ws.on("pong", () => {
    manager.markPong(ws);
  });

  ws.on("message", (data, isBinary) => {
    const byteLen =
      typeof data === "string"
        ? Buffer.byteLength(data, "utf8")
        : Buffer.isBuffer(data)
          ? data.byteLength
          : Array.isArray(data)
            ? data.reduce((sum, buf) => sum + buf.byteLength, 0)
            : (data as ArrayBuffer).byteLength;
    if (!manager.consumeIngress(ws, byteLen)) {
      return;
    }

    if (isBinary) {
      try {
        ws.send(
          JSON.stringify({
            type: "error",
            code: "BINARY_NOT_SUPPORTED",
            message: "仅支持 UTF-8 JSON 文本帧",
          }),
        );
      } catch {
        // ignore
      }
      return;
    }
    try {
      const text = typeof data === "string" ? data : Buffer.isBuffer(data) ? data.toString("utf8") : Buffer.concat(data as Buffer[]).toString("utf8");
      manager.handleMessage(ws, text);
    } catch {
      try {
        ws.send(
          JSON.stringify({
            type: "error",
            code: "DECODE_ERROR",
            message: "消息解码失败",
          }),
        );
      } catch {
        // ignore
      }
    }
  });

  ws.on("close", () => {
    manager.handleSocketClose(ws);
  });

  ws.on("error", () => {
    manager.handleSocketClose(ws);
  });
});

const heartbeatTimer = setInterval(() => {
  manager.sweepHeartbeats();
}, HEARTBEAT_INTERVAL_MS);

// Graceful shutdown for zero resource/process leaks (I4)
let shuttingDown = false;
function shutdown(): void {
  if (shuttingDown) return;
  shuttingDown = true;
  clearInterval(heartbeatTimer);
  manager.disposeAll("SERVER_SHUTDOWN");
  wss.close(() => {
    server.close(() => {
      process.exit(0);
    });
  });
  setTimeout(() => process.exit(0), 2000).unref();
}

process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);

server.listen(PORT, HOST, () => {
  console.log(
    JSON.stringify({
      event: "server_started",
      host: HOST,
      port: PORT,
      protocolVersion: PROTOCOL_VERSION,
      winScore: WIN_SCORE,
    }),
  );
});
