import { PROTOCOL_VERSION, type EmoteText } from "../shared/constants.js";
import type {
  ClientMessage,
  GameEvent,
  Role,
  RoomSnapshot,
  ServerMessage,
} from "../shared/protocol.js";

const SESSION_KEY = "neon_puck_seat_session_v1";

export interface SavedSession {
  roomCode: string;
  resumeToken: string;
  role: Role;
}

export type ConnectionStatus = "connecting" | "connected" | "reconnecting" | "disconnected";
export type SyncPhase = "connecting" | "reconnecting" | "resuming" | "live" | "stale" | "disconnected";

export interface NetCallbacks {
  onStatusChange: (status: ConnectionStatus) => void;
  onRttChange: (rttMs: number) => void;
  onClockOffsetChange?: (offsetMs: number) => void;
  onRoomJoined: (roomCode: string, role: Role, nickname: string, resumed: boolean) => void;
  onRoomLeft: (reason: string) => void;
  onSnapshot: (snapshot: RoomSnapshot) => void;
  onEvent: (event: GameEvent) => void;
  onError: (code: string, message: string) => void;
}

function loadSavedSession(): SavedSession | null {
  try {
    const raw = window.sessionStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<SavedSession>;
    if (
      typeof parsed.roomCode === "string" &&
      typeof parsed.resumeToken === "string" &&
      (parsed.role === "p1" || parsed.role === "p2")
    ) {
      return {
        roomCode: parsed.roomCode,
        resumeToken: parsed.resumeToken,
        role: parsed.role,
      };
    }
  } catch {
    // sessionStorage unavailable
  }
  return null;
}

function saveSession(session: SavedSession | null): void {
  try {
    if (!session) {
      window.sessionStorage.removeItem(SESSION_KEY);
    } else {
      window.sessionStorage.setItem(SESSION_KEY, JSON.stringify(session));
    }
  } catch {
    // ignore
  }
}

export class GameNetClient {
  private ws: WebSocket | null = null;
  private status: ConnectionStatus = "disconnected";
  private reconnectAttempt = 0;
  private reconnectTimer: number | null = null;
  private pingTimer: number | null = null;
  private destroyed = false;
  private seq = 0;
  private rttMs = 0;
  private serverClockOffsetMs = 0;
  private hasClockSample = false;
  private lastSnapshotAtMs = 0;
  private lastSnapshotPhase: RoomSnapshot["phase"] | null = null;
  private pendingAction: ClientMessage | null = null;
  private activeSession: SavedSession | null = loadSavedSession();
  private spectatorRoom: { roomCode: string; nickname: string } | null = null;
  private inRoomCode: string | null = null;
  private awaitingRecovery = false;

  constructor(private readonly cb: NetCallbacks) {}

  getRttMs(): number {
    return this.rttMs;
  }

  getServerClockOffsetMs(): number {
    return this.serverClockOffsetMs;
  }

  getServerNowMs(): number {
    return Date.now() + this.serverClockOffsetMs;
  }

  /**
   * Distinguishes raw WebSocket transport state from room subscription recovery and snapshot freshness.
   */
  getSyncPhase(nowMs = Date.now()): SyncPhase {
    if (this.status !== "connected") return this.status;
    if (this.awaitingRecovery) return "resuming";
    if (
      this.inRoomCode &&
      this.lastSnapshotAtMs > 0 &&
      this.lastSnapshotPhase === "PLAYING" &&
      nowMs - this.lastSnapshotAtMs > 1500
    ) {
      return "stale";
    }
    return "live";
  }

  getSavedSession(): SavedSession | null {
    return this.activeSession;
  }

  connect(): void {
    if (this.destroyed) return;
    if (this.ws && (this.ws.readyState === WebSocket.OPEN || this.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }

    const wsProtocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${wsProtocol}//${window.location.host}/ws`;
    this.setStatus(this.reconnectAttempt > 0 ? "reconnecting" : "connecting");

    let ws: WebSocket;
    try {
      ws = new WebSocket(wsUrl);
    } catch {
      this.scheduleReconnect();
      return;
    }
    this.ws = ws;

    ws.onopen = () => {
      if (this.ws !== ws || this.destroyed) return;
      this.reconnectAttempt = 0;
      this.setStatus("connected");
      this.sendRaw({ type: "hello", protocolVersion: PROTOCOL_VERSION });

      // Start 1s RTT ping loop
      this.clearPingTimer();
      this.sendPing();
      this.pingTimer = window.setInterval(() => this.sendPing(), 1000);

      // Priority 1: auto-resume active tab session if present
      if (this.activeSession) {
        this.awaitingRecovery = true;
        this.sendRaw({
          type: "resume_seat",
          roomCode: this.activeSession.roomCode,
          resumeToken: this.activeSession.resumeToken,
        });
      } else if (this.spectatorRoom) {
        // Priority 2: auto-resubscribe spectator to live room on transport reconnect (P1-3)
        this.awaitingRecovery = true;
        this.sendRaw({
          type: "join_room",
          roomCode: this.spectatorRoom.roomCode,
          nickname: this.spectatorRoom.nickname,
          spectateIfFull: true,
        });
      } else if (this.pendingAction) {
        const act = this.pendingAction;
        this.pendingAction = null;
        this.sendRaw(act);
      }
    };

    ws.onmessage = (ev) => {
      if (this.ws !== ws || this.destroyed) return;
      if (typeof ev.data !== "string") return;
      let msg: ServerMessage;
      try {
        msg = JSON.parse(ev.data) as ServerMessage;
      } catch {
        return;
      }
      this.handleServerMessage(msg);
    };

    ws.onclose = (ev) => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.clearPingTimer();
      if (this.destroyed) return;

      // Do not auto-reconnect loop if superseded by another tab or protocol mismatch
      if (ev.code === 4002) {
        this.clearSession();
        this.inRoomCode = null;
        this.cb.onError("SEAT_TAKEN", "你的席位已在另一连接恢复");
        this.cb.onRoomLeft("SEAT_TAKEN");
        this.setStatus("disconnected");
        return;
      }
      if (ev.code === 4003) {
        this.cb.onError("PROTOCOL_MISMATCH", "客户端版本与服务端不一致，请刷新页面");
        this.setStatus("disconnected");
        return;
      }

      this.scheduleReconnect();
    };

    ws.onerror = () => {
      // onclose handles reconnect cleanly
    };
  }

  private handleServerMessage(msg: ServerMessage): void {
    switch (msg.type) {
      case "hello_ack": {
        this.updateClockOffset(msg.serverTime, 0);
        return;
      }
      case "pong": {
        const sample = Math.max(1, Math.round(performance.now() - msg.clientTime));
        this.rttMs = this.rttMs === 0 ? sample : Math.round(this.rttMs * 0.7 + sample * 0.3);
        this.updateClockOffset(msg.serverTime, sample / 2);
        this.cb.onRttChange(this.rttMs);
        return;
      }
      case "room_joined": {
        this.awaitingRecovery = false;
        this.inRoomCode = msg.roomCode;
        this.lastSnapshotAtMs = Date.now();
        this.seq = 0;
        if (msg.resumeToken && (msg.role === "p1" || msg.role === "p2")) {
          this.spectatorRoom = null;
          this.activeSession = {
            roomCode: msg.roomCode,
            resumeToken: msg.resumeToken,
            role: msg.role,
          };
          saveSession(this.activeSession);
        } else if (msg.role === "spectator") {
          this.clearSession();
          this.spectatorRoom = { roomCode: msg.roomCode, nickname: msg.nickname };
        } else {
          this.clearSession();
          this.spectatorRoom = null;
        }
        this.cb.onRoomJoined(msg.roomCode, msg.role, msg.nickname, msg.resumed);
        return;
      }
      case "room_left": {
        this.awaitingRecovery = false;
        this.inRoomCode = null;
        this.spectatorRoom = null;
        this.lastSnapshotAtMs = 0;
        this.lastSnapshotPhase = null;
        this.clearSession();
        this.cb.onRoomLeft(msg.reason);
        return;
      }
      case "snapshot": {
        this.lastSnapshotAtMs = Date.now();
        this.lastSnapshotPhase = msg.phase;
        this.updateClockOffset(msg.serverTime, this.rttMs / 2);
        this.cb.onSnapshot(msg);
        return;
      }
      case "event": {
        this.cb.onEvent(msg);
        return;
      }
      case "error": {
        const isTerminalRecoveryError =
          msg.code === "ROOM_NOT_FOUND" ||
          msg.code === "INVALID_RESUME_TOKEN" ||
          msg.code === "ROOM_FULL";

        if (this.awaitingRecovery && isTerminalRecoveryError) {
          // Terminal recovery failure (expired room / rotated token / full room): clear stale session & exit room (P1-4)
          this.awaitingRecovery = false;
          this.clearSession();
          this.spectatorRoom = null;
          const hadRoom = this.inRoomCode !== null;
          this.inRoomCode = null;
          this.cb.onError(msg.code, msg.message);
          if (hadRoom) {
            this.cb.onRoomLeft(msg.code);
          }
          return;
        }
        this.cb.onError(msg.code, msg.message);
        return;
      }
    }
  }

  createRoom(nickname: string): void {
    this.clearSession();
    this.spectatorRoom = null;
    this.awaitingRecovery = false;
    this.sendOrQueue({ type: "create_room", nickname, isPublic: false });
  }

  joinRoom(roomCode: string, nickname: string, spectateIfFull = true): void {
    this.clearSession();
    this.spectatorRoom = null;
    this.awaitingRecovery = false;
    this.sendOrQueue({ type: "join_room", roomCode, nickname, spectateIfFull });
  }

  quickMatch(nickname: string): void {
    this.clearSession();
    this.spectatorRoom = null;
    this.awaitingRecovery = false;
    this.sendOrQueue({ type: "quick_match", nickname });
  }

  sendInput(tx: number, ty: number, dash = false): void {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    this.seq += 1;
    this.sendRaw({
      type: "input",
      seq: this.seq,
      tx: Math.round(tx * 10) / 10,
      ty: Math.round(ty * 10) / 10,
      dash,
    });
  }

  sendEmote(emote: EmoteText): void {
    this.sendRaw({ type: "emote", emote });
  }

  sendRematch(): void {
    this.sendRaw({ type: "rematch" });
  }

  leaveRoom(): void {
    this.clearSession();
    this.spectatorRoom = null;
    this.awaitingRecovery = false;
    this.inRoomCode = null;
    this.sendRaw({ type: "leave_room" });
  }

  clearSession(): void {
    this.activeSession = null;
    saveSession(null);
  }

  destroy(): void {
    this.destroyed = true;
    this.clearPingTimer();
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.ws) {
      try {
        this.ws.close();
      } catch {
        // ignore
      }
      this.ws = null;
    }
  }

  private sendOrQueue(msg: ClientMessage): void {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.sendRaw(msg);
    } else {
      this.pendingAction = msg;
      this.connect();
    }
  }

  private sendPing(): void {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    this.sendRaw({ type: "ping", clientTime: performance.now() });
  }

  private sendRaw(msg: ClientMessage): void {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    try {
      this.ws.send(JSON.stringify(msg));
    } catch {
      // ignore
    }
  }

  private setStatus(next: ConnectionStatus): void {
    if (this.status !== next) {
      this.status = next;
      this.cb.onStatusChange(next);
    }
  }

  private clearPingTimer(): void {
    if (this.pingTimer !== null) {
      window.clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }

  private scheduleReconnect(): void {
    if (this.destroyed || this.reconnectTimer !== null) return;
    this.reconnectAttempt += 1;
    this.setStatus("reconnecting");
    const delay = Math.min(4000, 400 * Math.pow(1.7, this.reconnectAttempt - 1));
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delay);
  }

  private updateClockOffset(serverTimeMs: number, oneWayLatencyMs: number): void {
    if (!Number.isFinite(serverTimeMs)) return;
    const sampleOffset = Math.round(serverTimeMs + oneWayLatencyMs - Date.now());
    if (!this.hasClockSample) {
      this.serverClockOffsetMs = sampleOffset;
      this.hasClockSample = true;
    } else {
      // Smooth EMA to suppress jitter while tracking real local clock skew
      this.serverClockOffsetMs = Math.round(this.serverClockOffsetMs * 0.8 + sampleOffset * 0.2);
    }
    this.cb.onClockOffsetChange?.(this.serverClockOffsetMs);
  }
}
