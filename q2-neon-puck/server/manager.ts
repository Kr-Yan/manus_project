import crypto from "node:crypto";
import type { WebSocket } from "ws";
import {
  ARENA_H,
  ARENA_W,
  CONTROL_RATE_PER_5S,
  INPUT_BURST,
  INPUT_RATE_PER_SEC,
  MAX_ROOMS,
  MAX_RATE_VIOLATIONS_PER_SEC,
  PROTOCOL_VERSION,
} from "../shared/constants.js";
import {
  parseClientMessage,
  sanitizeNickname,
  type ClientMessage,
  type ServerMessage,
} from "../shared/protocol.js";
import { GameRoom, type SocketMeta } from "./room.js";
import { generateRoomCode, TokenBucket, ViolationWindow } from "./security.js";

export interface ManagerOptions {
  winScore: number;
  disconnectGraceMs: number;
  idleTtlMs: number;
}

interface ManagedSocket extends SocketMeta {
  ingressFrameBucket: TokenBucket;
  ingressByteBucket: TokenBucket;
  inputBucket: TokenBucket;
  controlBucket: TokenBucket;
  violations: ViolationWindow;
  alive: boolean;
}

export class RoomManager {
  private readonly rooms = new Map<string, GameRoom>();
  private readonly sockets = new Map<WebSocket, ManagedSocket>();
  private readonly quickMatchQueue: string[] = [];
  private readonly opts: ManagerOptions;

  private readonly tickSamples: number[] = [];
  private droppedSnapshots = 0;

  constructor(opts: ManagerOptions) {
    this.opts = opts;
  }

  get activeRoomCount(): number {
    return this.rooms.size;
  }

  get activeConnectionCount(): number {
    return this.sockets.size;
  }

  get activeTimerCount(): number {
    let total = 0;
    for (const room of this.rooms.values()) {
      total += room.activeTimerCount;
    }
    return total;
  }

  get matchmakingQueueSize(): number {
    return this.quickMatchQueue.length;
  }

  getMetrics() {
    const sorted = [...this.tickSamples].sort((a, b) => a - b);
    const p95 = sorted.length > 0 ? sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.95))] : 0;
    const p99 = sorted.length > 0 ? sorted[Math.min(sorted.length - 1, Math.floor(sorted.length * 0.99))] : 0;
    return {
      activeRooms: this.rooms.size,
      activeConnections: this.sockets.size,
      activeTimers: this.activeTimerCount,
      matchmakingQueue: this.quickMatchQueue.length,
      droppedSnapshots: this.droppedSnapshots,
      tickP95Ms: Number(p95.toFixed(2)),
      tickP99Ms: Number(p99.toFixed(2)),
    };
  }

  registerSocket(ws: WebSocket): ManagedSocket {
    const now = Date.now();
    const meta: ManagedSocket = {
      id: crypto.randomBytes(6).toString("hex"),
      ws,
      roomCode: null,
      role: null,
      backpressureSince: null,
      lastEmoteAt: 0,
      // Unified pre-parse ingress budgets covering ALL frames (binary, malformed JSON, ping, hello, actions)
      ingressFrameBucket: new TokenBucket(140, 140 / 1000, now),
      ingressByteBucket: new TokenBucket(32768, 32768 / 1000, now),
      inputBucket: new TokenBucket(INPUT_BURST, INPUT_RATE_PER_SEC / 1000, now),
      controlBucket: new TokenBucket(CONTROL_RATE_PER_5S, CONTROL_RATE_PER_5S / 5000, now),
      violations: new ViolationWindow(),
      alive: true,
    };
    this.sockets.set(ws, meta);
    return meta;
  }

  markPong(ws: WebSocket): void {
    const meta = this.sockets.get(ws);
    if (meta) meta.alive = true;
  }

  sweepHeartbeats(): void {
    for (const [ws, meta] of this.sockets.entries()) {
      if (!meta.alive) {
        try {
          ws.terminate();
        } catch {
          // ignore
        }
        this.handleSocketClose(ws);
        continue;
      }
      meta.alive = false;
      try {
        if (ws.readyState === 1) ws.ping();
      } catch {
        // ignore
      }
    }
  }

  /**
   * Unified pre-parse ingress budget (frames/sec + bytes/sec) enforced on EVERY incoming WS frame,
   * including binary frames, malformed JSON, ping, hello, and gameplay actions.
   */
  consumeIngress(ws: WebSocket, byteLength: number): boolean {
    const client = this.sockets.get(ws);
    if (!client) return false;
    const now = Date.now();
    const costBytes = Math.max(1, byteLength);
    const frameOk = client.ingressFrameBucket.consume(now, 1);
    const byteOk = client.ingressByteBucket.consume(now, costBytes);
    if (!frameOk || !byteOk) {
      this.recordRateViolation(client, now);
      return false;
    }
    return true;
  }

  handleMessage(ws: WebSocket, rawText: string): void {
    const client = this.sockets.get(ws);
    if (!client) return;

    const now = Date.now();
    const parsed = parseClientMessage(rawText);
    if (!parsed.ok) {
      this.send(ws, { type: "error", code: parsed.code, message: parsed.message });
      if (parsed.code === "PROTOCOL_MISMATCH") {
        try {
          ws.close(4003, "PROTOCOL_MISMATCH");
        } catch {
          // ignore
        }
      }
      return;
    }

    const msg = parsed.value;

    // Rate limiting before any state mutation (I1/I3/S2)
    if (msg.type === "input") {
      if (!client.inputBucket.consume(now)) {
        this.recordRateViolation(client, now);
        return;
      }
    } else if (msg.type !== "ping" && msg.type !== "hello") {
      if (!client.controlBucket.consume(now)) {
        this.recordRateViolation(client, now);
        return;
      }
    }

    this.dispatch(client, msg, now);
  }

  private recordRateViolation(client: ManagedSocket, now: number): void {
    const count = client.violations.record(now);
    this.send(client.ws, {
      type: "error",
      code: "RATE_LIMITED",
      message: "请求频率超出上限，请降低发送速率",
    });
    if (count >= MAX_RATE_VIOLATIONS_PER_SEC) {
      try {
        client.ws.close(4008, "RATE_LIMIT_EXCEEDED");
      } catch {
        // ignore
      }
    }
  }

  private dispatch(client: ManagedSocket, msg: ClientMessage, now: number): void {
    switch (msg.type) {
      case "hello": {
        // Optional protocol-version negotiation & server-clock probe (version mismatch closes 4003 in parseClientMessage)
        this.send(client.ws, {
          type: "hello_ack",
          protocolVersion: PROTOCOL_VERSION,
          serverTime: now,
          winScore: this.opts.winScore,
          arena: { w: ARENA_W, h: ARENA_H },
        });
        return;
      }
      case "ping": {
        this.send(client.ws, {
          type: "pong",
          clientTime: msg.clientTime,
          serverTime: now,
        });
        return;
      }
      case "create_room": {
        // Validate global capacity BEFORE leaving current room (atomic switch transaction, I1/P1-1)
        const willFree = this.wouldLeavingFreeRoom(client);
        if (this.rooms.size >= MAX_ROOMS && !willFree) {
          this.send(client.ws, {
            type: "error",
            code: "SERVER_ROOM_LIMIT",
            message: `服务器房间数已达上限（${MAX_ROOMS}），请稍后再试`,
          });
          return;
        }
        this.leaveCurrentRoomIfAny(client, true);
        const nick = sanitizeNickname(msg.nickname, client.id.slice(0, 4).toUpperCase());
        const room = this.createRoomInternal(Boolean(msg.isPublic));
        const res = room.join(client, nick, false);
        if (!res.ok) {
          room.dispose("CREATE_JOIN_FAILED");
          this.send(client.ws, { type: "error", code: res.code, message: res.message });
          return;
        }
        if (room.isPublic && room.hasOpenPlayerSeat) {
          this.quickMatchQueue.push(room.code);
        }
        return;
      }
      case "join_room": {
        if (client.roomCode === msg.roomCode) {
          this.send(client.ws, {
            type: "error",
            code: "ALREADY_IN_ROOM",
            message: "你已在该房间内",
          });
          return;
        }
        const room = this.rooms.get(msg.roomCode);
        if (!room || room.isDisposed) {
          this.send(client.ws, {
            type: "error",
            code: "ROOM_NOT_FOUND",
            message: "未找到该房间或房间已失效",
          });
          return;
        }
        // Preflight check BEFORE detaching from current room so ROOM_FULL has zero side-effects (I1/P1-1)
        const spectateIfFull = msg.spectateIfFull ?? true;
        const preflight = room.canJoin(spectateIfFull);
        if (!preflight.ok) {
          this.send(client.ws, { type: "error", code: preflight.code, message: preflight.message });
          return;
        }
        this.leaveCurrentRoomIfAny(client, true);
        const nick = sanitizeNickname(msg.nickname, client.id.slice(0, 4).toUpperCase());
        const res = room.join(client, nick, spectateIfFull);
        if (!res.ok) {
          this.send(client.ws, { type: "error", code: res.code, message: res.message });
          return;
        }
        if (!room.hasOpenPlayerSeat) {
          this.removeFromQuickMatchQueue(room.code);
        }
        return;
      }
      case "quick_match": {
        const nick = sanitizeNickname(msg.nickname, client.id.slice(0, 4).toUpperCase());

        // Phase 1 (Validate): Find first live public waiting room (not client's own room) BEFORE leaving old room
        let matchedRoom: GameRoom | null = null;
        while (this.quickMatchQueue.length > 0) {
          const candidateCode = this.quickMatchQueue[0];
          const candidate = this.rooms.get(candidateCode);
          if (
            !candidate ||
            candidate.isDisposed ||
            !candidate.isPublic ||
            candidate.phase !== "WAITING" ||
            !candidate.hasOpenPlayerSeat ||
            candidate.connectedPlayerCount === 0
          ) {
            this.quickMatchQueue.shift();
            continue;
          }
          if (candidate.code === client.roomCode) {
            // Client is already waiting in this exact public room; no-op with zero disruption
            return;
          }
          if (candidate.canJoin(false).ok) {
            matchedRoom = candidate;
            break;
          }
          this.quickMatchQueue.shift();
        }

        if (matchedRoom) {
          // Phase 2 (Commit join existing public room)
          this.leaveCurrentRoomIfAny(client, true);
          const joined = matchedRoom.join(client, nick, false);
          if (joined.ok && !matchedRoom.hasOpenPlayerSeat) {
            this.removeFromQuickMatchQueue(matchedRoom.code);
          } else if (!joined.ok) {
            this.send(client.ws, { type: "error", code: joined.code, message: joined.message });
          }
          return;
        }

        // No waiting room found -> validate global room cap BEFORE leaving old room (I1/P1-1)
        const willFree = this.wouldLeavingFreeRoom(client);
        if (this.rooms.size >= MAX_ROOMS && !willFree) {
          this.send(client.ws, {
            type: "error",
            code: "SERVER_ROOM_LIMIT",
            message: `服务器房间数已达上限（${MAX_ROOMS}），请稍后再试`,
          });
          return;
        }

        // Phase 2 (Commit create new public waiting room)
        this.leaveCurrentRoomIfAny(client, true);
        const room = this.createRoomInternal(true);
        const res = room.join(client, nick, false);
        if (!res.ok) {
          room.dispose("QUICK_MATCH_CREATE_FAILED");
          this.send(client.ws, { type: "error", code: res.code, message: res.message });
          return;
        }
        this.quickMatchQueue.push(room.code);
        return;
      }
      case "resume_seat": {
        const room = this.rooms.get(msg.roomCode);
        if (!room || room.isDisposed) {
          this.send(client.ws, {
            type: "error",
            code: "ROOM_NOT_FOUND",
            message: "原房间已过期或服务器已重启",
          });
          return;
        }
        // Validate token before detaching client from any other room (I1)
        if (!room.hasValidResumeToken(msg.resumeToken)) {
          this.send(client.ws, {
            type: "error",
            code: "INVALID_RESUME_TOKEN",
            message: "重连令牌无效或已失效",
          });
          return;
        }
        if (client.roomCode && client.roomCode !== msg.roomCode) {
          this.leaveCurrentRoomIfAny(client, true);
        }
        // Validate & resume before touching current state (I1)
        const res = room.resumeSeat(client, msg.resumeToken);
        if (!res.ok) {
          this.send(client.ws, { type: "error", code: res.code, message: res.message });
        }
        return;
      }
      case "input": {
        if (!client.roomCode) return;
        const room = this.rooms.get(client.roomCode);
        if (!room) return;
        room.handleInput(client, msg.seq, msg.tx, msg.ty, Boolean(msg.dash));
        return;
      }
      case "emote": {
        if (!client.roomCode) return;
        const room = this.rooms.get(client.roomCode);
        if (!room) return;
        room.handleEmote(client, msg.emote, now);
        return;
      }
      case "rematch": {
        if (!client.roomCode) return;
        const room = this.rooms.get(client.roomCode);
        if (!room) return;
        room.handleRematch(client);
        return;
      }
      case "leave_room": {
        this.leaveCurrentRoomIfAny(client, true);
        this.send(client.ws, { type: "room_left", reason: "USER_LEFT" });
        return;
      }
    }
  }

  /**
   * Synchronously cleans up waiting ghost rooms from quickMatchQueue on disconnect (Lens A / I1).
   */
  handleSocketClose(ws: WebSocket): void {
    const client = this.sockets.get(ws);
    if (!client) return;
    this.sockets.delete(ws);

    const roomCode = client.roomCode;
    if (roomCode) {
      const room = this.rooms.get(roomCode);
      if (room) {
        room.handleDisconnect(client, false);
        if (room.isDisposed || room.connectedPlayerCount === 0) {
          this.removeFromQuickMatchQueue(roomCode);
        }
      }
    }
  }

  disposeAll(reason: string): void {
    for (const room of [...this.rooms.values()]) {
      room.dispose(reason);
    }
    this.rooms.clear();
    this.quickMatchQueue.length = 0;
    for (const ws of [...this.sockets.keys()]) {
      try {
        ws.close(1001, "SERVER_SHUTDOWN");
      } catch {
        // ignore
      }
    }
    this.sockets.clear();
  }

  private leaveCurrentRoomIfAny(client: ManagedSocket, explicit: boolean): void {
    if (!client.roomCode) return;
    const oldCode = client.roomCode;
    const oldRoom = this.rooms.get(oldCode);
    if (oldRoom) {
      oldRoom.handleDisconnect(client, explicit);
      if (oldRoom.isDisposed || oldRoom.connectedPlayerCount === 0) {
        this.removeFromQuickMatchQueue(oldCode);
      }
    } else {
      client.roomCode = null;
      client.role = null;
    }
  }

  private createRoomInternal(isPublic: boolean): GameRoom {
    const code = generateRoomCode(new Set(this.rooms.keys()));
    const room = new GameRoom(code, isPublic, {
      winScore: this.opts.winScore,
      disconnectGraceMs: this.opts.disconnectGraceMs,
      idleTtlMs: this.opts.idleTtlMs,
      onTickSample: (ms) => {
        this.tickSamples.push(ms);
        if (this.tickSamples.length > 240) {
          this.tickSamples.shift();
        }
      },
      onDroppedSnapshot: () => {
        this.droppedSnapshots += 1;
      },
      onDisposed: (disposedCode) => {
        this.rooms.delete(disposedCode);
        this.removeFromQuickMatchQueue(disposedCode);
      },
    });
    this.rooms.set(code, room);
    return room;
  }

  private removeFromQuickMatchQueue(code: string): void {
    for (let i = this.quickMatchQueue.length - 1; i >= 0; i--) {
      if (this.quickMatchQueue[i] === code) {
        this.quickMatchQueue.splice(i, 1);
      }
    }
  }

  private send(ws: WebSocket, msg: ServerMessage): void {
    if (ws.readyState !== 1) return;
    try {
      ws.send(JSON.stringify(msg));
    } catch {
      // ignore
    }
  }

  private wouldLeavingFreeRoom(client: ManagedSocket): boolean {
    if (!client.roomCode) return false;
    const cur = this.rooms.get(client.roomCode);
    return cur ? cur.wouldDisposeOnLeave(client) : false;
  }
}
