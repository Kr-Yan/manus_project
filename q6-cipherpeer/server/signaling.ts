import type { Server as HttpServer, IncomingMessage } from "http";
import type { Duplex } from "stream";
import { pbkdf2Sync, randomBytes, webcrypto } from "crypto";
import { WebSocketServer, WebSocket } from "ws";
import {
  type CipherEnvelope,
  type ClientToServerMessage,
  IDLE_ROOM_TTL_MS,
  MAX_CIPHERTEXT_B64_LENGTH,
  MAX_CIPHERTEXT_BYTES,
  MAX_CLIENTS_PER_IP,
  MAX_WS_BUFFERED_BYTES,
  MAX_WS_PAYLOAD_BYTES,
  PBKDF2_ROOM_HASH_ITERATIONS,
  PROTOCOL_VERSION,
  ROOM_HASH_REGEX,
  type ServerToClientMessage,
  type SignalingKind,
  WS_HEARTBEAT_INTERVAL_MS,
  type WiretapEvent,
} from "../shared/protocol";

interface PeerRecord {
  peerId: string;
  roomHash: string;
  pubKeyB64: string;
  ws: WebSocket;
}

interface RoomState {
  peers: Map<string, PeerRecord>;
  lastActivityAt: number;
}

export interface SignalingServerOptions {
  /** Explicit allowed Origin list. When non-empty, Host fallback is strictly disabled. */
  allowedOrigins?: string[];
  rateWindowMs?: number;
  maxFramesPerWindow?: number;
  maxClientsPerIp?: number;
  heartbeatIntervalMs?: number;
  idleRoomTtlMs?: number;
}

const VALID_SIGNAL_KINDS = new Set<SignalingKind>([
  "sdp_offer",
  "sdp_answer",
  "ice_candidate",
  "rekey_propose",
  "rekey_ack",
  "rekey_confirm",
  "rekey_committed",
]);

const STRICT_BASE64_REGEX = /^[A-Za-z0-9+/]+={0,2}$/;
const MAX_UINT32 = 0xffffffff;
const MAX_ROOMS = 500;
const MAX_CLIENTS = 1000;
const DEFAULT_RATE_WINDOW_MS = 5000;
const DEFAULT_MAX_FRAMES_PER_WINDOW = 150;
const MAX_SOCKET_QUEUE_DEPTH = 128;

/**
 * Zero-knowledge weak-roomHash denylist: server never sees raw roomCode,
 * yet can still reject SHA-256 digests of common trivial weak codes.
 */
const KNOWN_WEAK_ROOM_CODES = [
  "",
  "0000",
  "0042",
  "1234",
  "AAAAAAAAAAAA",
  "aaaaaaaaaaaa",
  "000000000000",
  "111111111111",
  "123456789012",
  "987654321098",
  "abcdefghijkl",
  "ABCDEFGHIJKL",
  "password1234",
  "qwertyuiop12",
];

const WEAK_ROOM_HASH_DENYLIST = new Set<string>(
  KNOWN_WEAK_ROOM_CODES.map(code =>
    pbkdf2Sync(
      code,
      "cipherpeer:room-hash:v2:salt",
      PBKDF2_ROOM_HASH_ITERATIONS,
      32,
      "sha256"
    ).toString("hex")
  )
);

function isStrictBase64(value: unknown, minLen: number, maxLen: number): value is string {
  return (
    typeof value === "string" &&
    value.length >= minLen &&
    value.length <= maxLen &&
    value.length % 4 === 0 &&
    STRICT_BASE64_REGEX.test(value)
  );
}

function parseConfiguredOriginAllowlist(explicit?: string[]): Set<string> | null {
  let rawList: string[];
  if (explicit !== undefined) {
    // Explicit option provided (even empty []) => strictly configured, fail-closed
    rawList = explicit;
  } else {
    const envTrusted = process.env.TRUSTED_ORIGINS?.trim() ?? "";
    const envLegacy = process.env.CIPHERPEER_ALLOWED_ORIGINS?.trim() ?? "";
    const envRaw = envTrusted.length > 0 ? envTrusted : envLegacy;
    if (envRaw.length === 0) return null;
    rawList = envRaw.split(",");
  }

  const normalized = new Set<string>();
  for (const item of rawList) {
    const trimmed = item.trim();
    if (!trimmed) continue;
    try {
      const u = new URL(trimmed);
      if (u.protocol === "http:" || u.protocol === "https:") {
        normalized.add(u.origin.toLowerCase());
      }
    } catch {
      // Ignore malformed env entry
    }
  }
  // Fail-closed: when an explicit allowlist is configured (even empty or all malformed),
  // return the Set so Host fallback is strictly disabled.
  return normalized;
}

function getClientIp(req: IncomingMessage): string {
  return req.socket.remoteAddress ?? "unknown";
}

function isLoopbackIp(ip: string): boolean {
  return ip === "127.0.0.1" || ip === "::1" || ip === "::ffff:127.0.0.1";
}

const MANUS_DEV_PREVIEW_HOST_REGEX = /^[0-9]{2,5}-[a-z0-9-]+\.[a-z0-9-]+\.manus\.computer$/i;

function isLoopbackHostHeader(rawHost: string): boolean {
  return (
    rawHost === "127.0.0.1" ||
    rawHost.startsWith("127.0.0.1:") ||
    rawHost === "localhost" ||
    rawHost.startsWith("localhost:") ||
    rawHost === "[::1]" ||
    rawHost.startsWith("[::1]:")
  );
}

/**
 * (I2 / A05) Strict Origin verification using standard URL parser (browser CSWSH mitigation,
 * not an authentication mechanism).
 * - NEVER trusts unverified X-Forwarded-Host / X-Original-Host headers.
 * - When TRUSTED_ORIGINS / CIPHERPEER_ALLOWED_ORIGINS (or explicit allowedOrigins) is set,
 *   ONLY allows exact allowlisted origins with ZERO fallback to req.headers.host (fail-closed);
 *   missing Origin is permitted only from loopback addresses.
 * - Only in unconfigured local dev mode does it fall back to exact Origin.host === Host.
 */
export function isAllowedUpgradeOrigin(
  req: IncomingMessage,
  allowlist: Set<string> | null
): boolean {
  const originHeader = req.headers.origin;
  if (!originHeader) {
    return allowlist === null ? true : isLoopbackIp(getClientIp(req));
  }
  if (typeof originHeader !== "string") return false;

  let parsedOrigin: URL;
  try {
    parsedOrigin = new URL(originHeader);
  } catch {
    return false;
  }
  if (parsedOrigin.protocol !== "http:" && parsedOrigin.protocol !== "https:") {
    return false;
  }

  if (allowlist !== null) {
    return allowlist.has(parsedOrigin.origin.toLowerCase());
  }

  const rawHost = typeof req.headers.host === "string" ? req.headers.host.trim().toLowerCase() : "";
  if (!rawHost) return false;
  if (parsedOrigin.host.toLowerCase() === rawHost) return true;

  // Development preview compatibility: Manus sandbox-runtime proxies HTTPS preview origins
  // (https://<port>-<sandbox>.<region>.manus.computer) over loopback to 127.0.0.1:3000 while
  // rewriting Host to loopback. Only active when NODE_ENV==="development", allowlist is unset,
  // socket peer is loopback, and Origin strictly matches the Manus HTTPS preview host format.
  // Never reads X-Forwarded-Host and never applies in production or explicit allowlist modes.
  if (
    process.env.NODE_ENV === "development" &&
    isLoopbackIp(getClientIp(req)) &&
    isLoopbackHostHeader(rawHost) &&
    parsedOrigin.protocol === "https:" &&
    MANUS_DEV_PREVIEW_HOST_REGEX.test(parsedOrigin.hostname)
  ) {
    return true;
  }
  return false;
}

/**
 * (I2 / B01, B02) Real P-256 on-curve public key verification via Node Web Crypto API.
 */
async function isValidP256PublicKeyB64(value: unknown): Promise<boolean> {
  if (!isStrictBase64(value, 80, 120)) {
    return false;
  }
  let buf: Buffer;
  try {
    buf = Buffer.from(value, "base64");
  } catch {
    return false;
  }
  if (buf.byteLength !== 65 || buf[0] !== 0x04) {
    return false;
  }
  try {
    await webcrypto.subtle.importKey(
      "raw",
      buf,
      { name: "ECDH", namedCurve: "P-256" },
      true,
      []
    );
    return true;
  } catch {
    return false;
  }
}

function isValidCipherEnvelope(value: unknown, expectedRoomHash: string): value is CipherEnvelope {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const obj = value as Record<string, unknown>;
  const allowedKeys = new Set([
    "v",
    "roomHash",
    "dir",
    "epoch",
    "seq",
    "msgType",
    "iv",
    "ct",
    "aadDigest",
  ]);
  for (const key of Object.keys(obj)) {
    if (!allowedKeys.has(key)) return false;
  }
  if (
    obj.v !== PROTOCOL_VERSION ||
    obj.roomHash !== expectedRoomHash ||
    (obj.dir !== "L2H" && obj.dir !== "H2L") ||
    typeof obj.epoch !== "number" ||
    !Number.isInteger(obj.epoch) ||
    obj.epoch < 1 ||
    obj.epoch > MAX_UINT32 ||
    typeof obj.seq !== "number" ||
    !Number.isInteger(obj.seq) ||
    obj.seq < 1 ||
    obj.seq > MAX_UINT32 ||
    obj.msgType !== "chat" ||
    !isStrictBase64(obj.iv, 16, 20) ||
    !isStrictBase64(obj.ct, 24, MAX_CIPHERTEXT_B64_LENGTH) ||
    typeof obj.aadDigest !== "string" ||
    !/^[0-9a-f]{8,64}$/i.test(obj.aadDigest)
  ) {
    return false;
  }

  const ivLen = Buffer.from(obj.iv, "base64").byteLength;
  const ctLen = Buffer.from(obj.ct, "base64").byteLength;
  return ivLen === 12 && ctLen >= 17 && ctLen <= MAX_CIPHERTEXT_BYTES;
}

function sendJson(ws: WebSocket, msg: ServerToClientMessage): void {
  if (ws.readyState !== WebSocket.OPEN) return;
  if (ws.bufferedAmount > MAX_WS_BUFFERED_BYTES) {
    ws.terminate();
    return;
  }
  ws.send(JSON.stringify(msg));
}

function createId(prefix: string): string {
  return `${prefix}_${randomBytes(4).toString("hex")}`;
}

export interface SignalingServerHandle {
  wss: WebSocketServer;
  getRoomCount: () => number;
  getPeerCount: (roomHash: string) => number;
  close: () => Promise<void>;
}

/**
 * Attaches the zero-knowledge signaling & blind-relay WebSocket server at /api/ws.
 * Zero persistence, zero database, zero plaintext logging.
 */
export function attachSignalingServer(
  httpServer: HttpServer,
  options: SignalingServerOptions = {}
): SignalingServerHandle {
  const rateWindowMs = options.rateWindowMs ?? DEFAULT_RATE_WINDOW_MS;
  const maxFramesPerWindow = options.maxFramesPerWindow ?? DEFAULT_MAX_FRAMES_PER_WINDOW;
  const maxClientsPerIp = options.maxClientsPerIp ?? MAX_CLIENTS_PER_IP;
  const heartbeatIntervalMs = options.heartbeatIntervalMs ?? WS_HEARTBEAT_INTERVAL_MS;
  const idleRoomTtlMs = options.idleRoomTtlMs ?? IDLE_ROOM_TTL_MS;

  const wss = new WebSocketServer({
    noServer: true,
    maxPayload: MAX_WS_PAYLOAD_BYTES,
  });

  // Ephemeral in-memory routing table & per-IP active connection counter
  const rooms = new Map<string, RoomState>();
  const ipConnectionCounts = new Map<string, number>();
  const aliveSockets = new WeakMap<WebSocket, boolean>();

  const emitWiretapToRoom = (roomHash: string, event: WiretapEvent) => {
    const room = rooms.get(roomHash);
    if (!room) return;
    const msg: ServerToClientMessage = { type: "wiretap_event", event };
    for (const peer of Array.from(room.peers.values())) {
      sendJson(peer.ws, msg);
    }
  };

  const getOtherPeer = (roomHash: string, selfPeerId: string): PeerRecord | undefined => {
    const room = rooms.get(roomHash);
    if (!room) return undefined;
    for (const peer of Array.from(room.peers.values())) {
      if (peer.peerId !== selfPeerId) return peer;
    }
    return undefined;
  };

  const touchRoom = (roomHash: string) => {
    const room = rooms.get(roomHash);
    if (room) room.lastActivityAt = Date.now();
  };

  const removePeer = (peer: PeerRecord | null, reason: string) => {
    if (!peer) return;
    const room = rooms.get(peer.roomHash);
    if (!room) return;
    if (!room.peers.delete(peer.peerId)) return;

    const other = getOtherPeer(peer.roomHash, peer.peerId);
    if (other) {
      sendJson(other.ws, {
        type: "peer_left",
        peerId: peer.peerId,
        reason,
      });
    }
    if (room.peers.size === 0) {
      rooms.delete(peer.roomHash);
    }
  };

  // 30s WebSocket ping/pong heartbeat & idle room TTL sweep
  const heartbeatTimer = setInterval(() => {
    for (const client of Array.from(wss.clients)) {
      if (aliveSockets.get(client) === false) {
        client.terminate();
        continue;
      }
      aliveSockets.set(client, false);
      try {
        client.ping();
      } catch {
        client.terminate();
      }
    }
  }, heartbeatIntervalMs);
  heartbeatTimer.unref();

  const ttlSweepInterval = Math.min(Math.max(Math.floor(idleRoomTtlMs / 2), 50), 60_000);
  const idleRoomTimer = setInterval(() => {
    const cutoff = Date.now() - idleRoomTtlMs;
    for (const [roomHash, room] of Array.from(rooms.entries())) {
      if (room.lastActivityAt < cutoff) {
        for (const peer of Array.from(room.peers.values())) {
          sendJson(peer.ws, {
            type: "error",
            code: "SERVER_BUSY",
            message: "房间空闲超时，服务端已自动回收临时路由状态",
          });
          peer.ws.close(4002, "ROOM_IDLE_TIMEOUT");
        }
        rooms.delete(roomHash);
      }
    }
  }, ttlSweepInterval);
  idleRoomTimer.unref();

  const onUpgrade = (req: IncomingMessage, socket: Duplex, head: Buffer) => {
    let pathname = "";
    try {
      pathname = new URL(req.url ?? "/", "http://localhost").pathname;
    } catch {
      socket.write("HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }
    if (pathname !== "/api/ws") {
      return;
    }
    const allowlist = parseConfiguredOriginAllowlist(options.allowedOrigins);
    if (!isAllowedUpgradeOrigin(req, allowlist)) {
      socket.write("HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }
    if (wss.clients.size >= MAX_CLIENTS) {
      socket.write("HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }
    const ip = getClientIp(req);
    const currentIpCount = ipConnectionCounts.get(ip) ?? 0;
    if (currentIpCount >= maxClientsPerIp) {
      socket.write("HTTP/1.1 429 Too Many Requests\r\nConnection: close\r\n\r\n");
      socket.destroy();
      return;
    }
    wss.handleUpgrade(req, socket, head, ws => {
      wss.emit("connection", ws, req);
    });
  };

  httpServer.on("upgrade", onUpgrade);

  wss.on("connection", (ws, req) => {
    const clientIp = getClientIp(req);
    ipConnectionCounts.set(clientIp, (ipConnectionCounts.get(clientIp) ?? 0) + 1);
    aliveSockets.set(ws, true);
    ws.on("pong", () => {
      aliveSockets.set(ws, true);
    });

    let currentPeer: PeerRecord | null = null;
    let windowStart = Date.now();
    let windowCount = 0;
    let pendingQueueDepth = 0;
    let socketQueue: Promise<void> = Promise.resolve();
    let ipReleased = false;

    const releaseIpSlot = () => {
      if (ipReleased) return;
      ipReleased = true;
      const next = (ipConnectionCounts.get(clientIp) ?? 1) - 1;
      if (next <= 0) ipConnectionCounts.delete(clientIp);
      else ipConnectionCounts.set(clientIp, next);
    };

    const processMessage = async (rawData: WebSocket.RawData, isBinary: boolean) => {
      if (isBinary) {
        sendJson(ws, {
          type: "error",
          code: "INVALID_FRAME",
          message: "协议仅接受 UTF-8 JSON 文本帧，已拒绝二进制帧",
        });
        return;
      }

      const rawBuf = Buffer.isBuffer(rawData)
        ? rawData
        : Array.isArray(rawData)
          ? Buffer.concat(rawData)
          : Buffer.from(rawData);

      if (rawBuf.byteLength > MAX_WS_PAYLOAD_BYTES) {
        sendJson(ws, {
          type: "error",
          code: "PAYLOAD_TOO_LARGE",
          message: "消息帧体积超过服务端安全上限",
        });
        return;
      }

      let parsed: ClientToServerMessage;
      try {
        parsed = JSON.parse(rawBuf.toString("utf-8")) as ClientToServerMessage;
      } catch {
        sendJson(ws, {
          type: "error",
          code: "INVALID_FRAME",
          message: "JSON 信令帧格式非法",
        });
        return;
      }

      if (
        !parsed ||
        typeof parsed !== "object" ||
        Array.isArray(parsed) ||
        typeof parsed.type !== "string"
      ) {
        sendJson(ws, {
          type: "error",
          code: "INVALID_FRAME",
          message: "缺少有效的消息类型",
        });
        return;
      }

      if (parsed.type === "join") {
        // (I1) Validate ALL inputs (including P-256 curve point & weak-hash denylist) BEFORE state mutation
        const validKey = await isValidP256PublicKeyB64(parsed.pubKeyB64);
        if (
          typeof parsed.roomHash !== "string" ||
          !ROOM_HASH_REGEX.test(parsed.roomHash) ||
          !validKey
        ) {
          sendJson(ws, {
            type: "error",
            code: "INVALID_FRAME",
            message: "roomHash 必须为 64 位 SHA-256 十六进制且携带合法 P-256 曲线公钥点",
          });
          return;
        }
        if (WEAK_ROOM_HASH_DENYLIST.has(parsed.roomHash)) {
          sendJson(ws, {
            type: "error",
            code: "INVALID_FRAME",
            message: "房间路由哈希命中已知低熵弱口令黑名单，请更换高熵随机口令",
          });
          return;
        }

        if (ws.readyState !== WebSocket.OPEN) return;

        const existingRoom = rooms.get(parsed.roomHash);
        const isSameRoomRejoin = currentPeer !== null && currentPeer.roomHash === parsed.roomHash;
        if (!existingRoom && rooms.size >= MAX_ROOMS) {
          sendJson(ws, {
            type: "error",
            code: "SERVER_BUSY",
            message: "当前活跃房间数已达服务端上限，请稍后重试",
          });
          return;
        }
        if (existingRoom && existingRoom.peers.size >= 2 && !isSameRoomRejoin) {
          sendJson(ws, {
            type: "error",
            code: "ROOM_FULL",
            message: "该 1v1 加密房间已满（最多 2 人），已拒绝接入以防止窃听。",
          });
          if (!currentPeer) {
            ws.close(4001, "ROOM_FULL");
          }
          return;
        }

        if (currentPeer) {
          removePeer(currentPeer, "rejoin");
          currentPeer = null;
        }

        let room = rooms.get(parsed.roomHash);
        if (!room) {
          room = { peers: new Map(), lastActivityAt: Date.now() };
          rooms.set(parsed.roomHash, room);
        }
        room.lastActivityAt = Date.now();

        const existingPeer = Array.from(room.peers.values())[0];
        const peerId = createId("peer");
        const peer: PeerRecord = {
          peerId,
          roomHash: parsed.roomHash,
          pubKeyB64: parsed.pubKeyB64,
          ws,
        };
        room.peers.set(peerId, peer);
        currentPeer = peer;

        sendJson(ws, {
          type: "joined",
          peerId,
          roomHash: parsed.roomHash,
          peerCount: room.peers.size,
          remotePeer: existingPeer
            ? { peerId: existingPeer.peerId, pubKeyB64: existingPeer.pubKeyB64 }
            : undefined,
        });

        if (existingPeer) {
          sendJson(existingPeer.ws, {
            type: "peer_joined",
            peerId,
            pubKeyB64: parsed.pubKeyB64,
          });
        }

        emitWiretapToRoom(parsed.roomHash, {
          id: createId("wt"),
          timestamp: Date.now(),
          category: "signaling",
          frameType: "JOIN + ECDH_PUBKEY",
          roomHashPrefix: parsed.roomHash.slice(0, 12),
          byteLength: rawBuf.byteLength,
          summary: `成员 ${peerId} 以单向 roomHash 入房并提交 65B 临时 ECDH 公钥（服务端未见原始口令）`,
        });
        return;
      }

      if (!currentPeer) {
        sendJson(ws, {
          type: "error",
          code: "NOT_IN_ROOM",
          message: "请先完成房间加入握手",
        });
        return;
      }

      touchRoom(currentPeer.roomHash);

      if (parsed.type === "leave") {
        const leaving = currentPeer;
        currentPeer = null;
        removePeer(leaving, "peer_left");
        return;
      }

      if (parsed.type === "signal") {
        if (!VALID_SIGNAL_KINDS.has(parsed.kind)) {
          sendJson(ws, {
            type: "error",
            code: "INVALID_FRAME",
            message: "未知信令类型",
          });
          return;
        }
        if (parsed.payload === null || typeof parsed.payload !== "object" || Array.isArray(parsed.payload)) {
          sendJson(ws, {
            type: "error",
            code: "INVALID_FRAME",
            message: "信令载荷缺失或格式非法",
          });
          return;
        }
        if (parsed.kind === "rekey_propose" || parsed.kind === "rekey_ack") {
          const p = parsed.payload as Record<string, unknown>;
          const validRekeyKey = await isValidP256PublicKeyB64(p.nextPubKeyB64);
          if (
            typeof p.targetEpoch !== "number" ||
            !Number.isInteger(p.targetEpoch) ||
            p.targetEpoch < 2 ||
            p.targetEpoch > MAX_UINT32 ||
            !validRekeyKey
          ) {
            sendJson(ws, {
              type: "error",
              code: "INVALID_FRAME",
              message: "密钥轮换信令参数或 P-256 公钥点非法",
            });
            if (parsed.kind === "rekey_ack" && currentPeer) {
              const counterpart = getOtherPeer(currentPeer.roomHash, currentPeer.peerId);
              if (counterpart) {
                sendJson(counterpart.ws, {
                  type: "error",
                  code: "INVALID_FRAME",
                  message: "对端发送了非法 Rekey ACK 公钥点，已被服务端拦截并中止本次轮换",
                });
              }
            }
            return;
          }
        }
        if (parsed.kind === "rekey_confirm" || parsed.kind === "rekey_committed") {
          const p = parsed.payload as Record<string, unknown>;
          if (
            typeof p.targetEpoch !== "number" ||
            !Number.isInteger(p.targetEpoch) ||
            p.targetEpoch < 2 ||
            p.targetEpoch > MAX_UINT32 ||
            (p.senderDir !== "L2H" && p.senderDir !== "H2L") ||
            typeof p.safetyHashPrefix !== "string" ||
            !/^[0-9A-F]{16}$/i.test(p.safetyHashPrefix) ||
            !isStrictBase64(p.confirmMac, 44, 44)
          ) {
            sendJson(ws, {
              type: "error",
              code: "INVALID_FRAME",
              message: "密钥轮换确认帧格式非法",
            });
            return;
          }
        }
        if (!currentPeer || ws.readyState !== WebSocket.OPEN) return;
        const other = getOtherPeer(currentPeer.roomHash, currentPeer.peerId);
        if (!other) return;

        sendJson(other.ws, {
          type: "signal",
          fromPeerId: currentPeer.peerId,
          kind: parsed.kind,
          payload: parsed.payload,
        });

        const labelMap: Record<SignalingKind, string> = {
          sdp_offer: "WEBRTC_SDP_OFFER",
          sdp_answer: "WEBRTC_SDP_ANSWER",
          ice_candidate: "WEBRTC_ICE_CANDIDATE",
          rekey_propose: "REKEY_PROPOSE (ECDH + HMAC)",
          rekey_ack: "REKEY_ACK (ECDH + HMAC)",
          rekey_confirm: "REKEY_CONFIRM (KEY_CONFIRMATION)",
          rekey_committed: "REKEY_COMMITTED (COMMIT_RECEIPT)",
        };

        emitWiretapToRoom(currentPeer.roomHash, {
          id: createId("wt"),
          timestamp: Date.now(),
          category: "signaling",
          frameType: labelMap[parsed.kind],
          roomHashPrefix: currentPeer.roomHash.slice(0, 12),
          byteLength: rawBuf.byteLength,
          summary:
            parsed.kind === "ice_candidate"
              ? `转发 WebRTC ICE 候选地址（用于 P2P 穿透，不含聊天内容）`
              : parsed.kind.startsWith("rekey")
                ? `转发带 HMAC 认证的密钥轮换临时公钥帧（服务端未接触私钥与高熵原始口令）`
                : `转发 WebRTC SDP 媒体/DataChannel 协商参数（不含聊天内容）`,
        });
        return;
      }

      if (parsed.type === "relay_envelope") {
        if (!isValidCipherEnvelope(parsed.envelope, currentPeer.roomHash)) {
          sendJson(ws, {
            type: "error",
            code: "INVALID_FRAME",
            message: "盲中继仅接受标准长度范围内的 AES-256-GCM 密文封包，拒绝越界或明文字段",
          });
          return;
        }
        const other = getOtherPeer(currentPeer.roomHash, currentPeer.peerId);
        if (!other) return;

        sendJson(other.ws, {
          type: "relay_envelope",
          fromPeerId: currentPeer.peerId,
          envelope: parsed.envelope,
        });

        emitWiretapToRoom(currentPeer.roomHash, {
          id: createId("wt"),
          timestamp: Date.now(),
          category: "blind_relay_ciphertext",
          frameType: `BLIND_RELAY_CIPHERTEXT (Epoch ${parsed.envelope.epoch} #${parsed.envelope.seq})`,
          roomHashPrefix: currentPeer.roomHash.slice(0, 12),
          byteLength: rawBuf.byteLength,
          summary: `盲中继转发不透明密文包（${rawBuf.byteLength} B）— 服务端可见时间戳、连接元数据与密文长度，零明文`,
          envelopePreview: {
            epoch: parsed.envelope.epoch,
            seq: parsed.envelope.seq,
            dir: parsed.envelope.dir,
            iv: parsed.envelope.iv,
            aadDigest: parsed.envelope.aadDigest,
            ct: parsed.envelope.ct,
          },
        });
        return;
      }

      sendJson(ws, {
        type: "error",
        code: "INVALID_FRAME",
        message: "未识别的协议帧类型",
      });
    };

    ws.on("message", (rawData, isBinary) => {
      // (P1 / Pre-Queue Resource Budget) Rate-limit ALL frames (including binary) BEFORE enqueuing
      const now = Date.now();
      if (now - windowStart >= rateWindowMs) {
        windowStart = now;
        windowCount = 0;
      }
      windowCount += 1;
      if (windowCount > maxFramesPerWindow || pendingQueueDepth >= MAX_SOCKET_QUEUE_DEPTH) {
        sendJson(ws, {
          type: "error",
          code: "RATE_LIMITED",
          message: "信令发送速率或队列深度超出安全上限，已拒绝该帧",
        });
        return;
      }

      pendingQueueDepth += 1;
      socketQueue = socketQueue
        .then(() => processMessage(rawData, isBinary))
        .catch(() => {
          sendJson(ws, {
            type: "error",
            code: "INVALID_FRAME",
            message: "服务端安全拦截了异常信令帧",
          });
        })
        .finally(() => {
          pendingQueueDepth = Math.max(0, pendingQueueDepth - 1);
        });
    });

    ws.on("close", () => {
      releaseIpSlot();
      const closing = currentPeer;
      currentPeer = null;
      removePeer(closing, "disconnected");
    });

    ws.on("error", () => {
      releaseIpSlot();
      const errored = currentPeer;
      currentPeer = null;
      removePeer(errored, "error");
    });
  });

  return {
    wss,
    getRoomCount: () => rooms.size,
    getPeerCount: (roomHash: string) => rooms.get(roomHash)?.peers.size ?? 0,
    close: async () => {
      clearInterval(heartbeatTimer);
      clearInterval(idleRoomTimer);
      httpServer.off("upgrade", onUpgrade);
      for (const client of Array.from(wss.clients)) {
        client.terminate();
      }
      rooms.clear();
      ipConnectionCounts.clear();
      await new Promise<void>(resolve => wss.close(() => resolve()));
    },
  };
}
