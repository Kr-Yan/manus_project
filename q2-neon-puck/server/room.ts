import type { WebSocket } from "ws";
import {
  BACKPRESSURE_DROP_BYTES,
  BACKPRESSURE_EVICT_BYTES,
  BACKPRESSURE_EVICT_MS,
  BROADCAST_INTERVAL_TICKS,
  COUNTDOWN_MS,
  EMOTE_COOLDOWN_MS,
  GOAL_PAUSE_MS,
  MAX_SPECTATORS_PER_ROOM,
  TICK_DT,
  TICK_HZ,
  type EmoteText,
} from "../shared/constants.js";
import type {
  GameEvent,
  PlayerInfo,
  Role,
  RoomPhase,
  RoomSnapshot,
  SeatId,
  ServerMessage,
} from "../shared/protocol.js";
import {
  createInitialPhysicsState,
  resetPositionsForServe,
  stepPhysics,
  type InputTarget,
  type PhysicsEvent,
  type PhysicsState,
} from "./physics.js";
import { generateResumeToken, verifyResumeToken } from "./security.js";

export interface SocketMeta {
  id: string;
  ws: WebSocket;
  roomCode: string | null;
  role: Role | null;
  backpressureSince: number | null;
  lastEmoteAt: number;
}

export interface RoomConfig {
  winScore: number;
  disconnectGraceMs: number;
  idleTtlMs: number;
  onTickSample: (elapsedMs: number) => void;
  onDroppedSnapshot: () => void;
  onDisposed: (roomCode: string) => void;
}

interface SeatRecord {
  seat: SeatId;
  name: string;
  socket: SocketMeta | null;
  resumeToken: string;
  rematchReady: boolean;
  lastSeq: number;
}

export class GameRoom {
  readonly code: string;
  isPublic: boolean;
  private readonly cfg: RoomConfig;

  phase: RoomPhase = "WAITING";
  score = { p1: 0, p2: 0 };
  winner: SeatId | null = null;
  winReason: "score" | "forfeit" | null = null;
  countdownEndsAt: number | null = null;
  disconnectGraceEndsAt: number | null = null;
  disconnectedSeat: SeatId | null = null;
  private phaseBeforeDisconnect: RoomPhase | null = null;
  private nextServeToward: SeatId | null = null;

  private seats: { p1: SeatRecord | null; p2: SeatRecord | null } = { p1: null, p2: null };
  private spectators = new Set<SocketMeta>();

  private physics: PhysicsState = createInitialPhysicsState();
  private targets: { p1: InputTarget; p2: InputTarget } = {
    p1: { tx: 170, ty: 300, dashRequested: false },
    p2: { tx: 830, ty: 300, dashRequested: false },
  };

  private tick = 0;
  private eventId = 0;
  private disposed = false;

  // Deterministic TimerRegistry for zero timer leaks (v1.2.1 I4 & S6)
  private tickInterval: NodeJS.Timeout | null = null;
  private lastTickAt = 0;
  private lastStepAt = 0;
  private tickAccumulatorSec = 0;
  private phaseTimer: NodeJS.Timeout | null = null;
  private graceTimer: NodeJS.Timeout | null = null;
  private idleTimer: NodeJS.Timeout | null = null;

  constructor(code: string, isPublic: boolean, cfg: RoomConfig) {
    this.code = code;
    this.isPublic = isPublic;
    this.cfg = cfg;
    this.resetIdleTimer();
  }

  get activeTimerCount(): number {
    let count = 0;
    if (this.tickInterval) count += 1;
    if (this.phaseTimer) count += 1;
    if (this.graceTimer) count += 1;
    if (this.idleTimer) count += 1;
    return count;
  }

  get tickLoopCount(): number {
    return this.tickInterval ? 1 : 0;
  }

  get hasOpenPlayerSeat(): boolean {
    return this.seats.p1 === null || this.seats.p2 === null;
  }

  get connectedPlayerCount(): number {
    let n = 0;
    if (this.seats.p1?.socket) n += 1;
    if (this.seats.p2?.socket) n += 1;
    return n;
  }

  get totalConnectedSockets(): number {
    return this.connectedPlayerCount + this.spectators.size;
  }

  get isDisposed(): boolean {
    return this.disposed;
  }

  private clearPhaseTimer(): void {
    if (this.phaseTimer) {
      clearTimeout(this.phaseTimer);
      this.phaseTimer = null;
    }
  }

  private clearGraceTimer(): void {
    if (this.graceTimer) {
      clearTimeout(this.graceTimer);
      this.graceTimer = null;
    }
  }

  private clearIdleTimer(): void {
    if (this.idleTimer) {
      clearTimeout(this.idleTimer);
      this.idleTimer = null;
    }
  }

  private stopTickLoop(): void {
    if (this.tickInterval) {
      clearInterval(this.tickInterval);
      this.tickInterval = null;
    }
    this.tickAccumulatorSec = 0;
  }

  private startTickLoop(): void {
    if (this.tickInterval || this.disposed) return;
    this.lastTickAt = performance.now();
    this.lastStepAt = this.lastTickAt;
    this.tickAccumulatorSec = 0;
    // Oversample at 8ms so strict fixed-timestep accumulation advances exact 60.00Hz without 16ms rounding speedup
    this.tickInterval = setInterval(() => this.onTick(), Math.max(4, Math.floor(1000 / (TICK_HZ * 2))));
  }

  private resetIdleTimer(): void {
    this.clearIdleTimer();
    if (this.disposed) return;
    this.idleTimer = setTimeout(() => {
      this.idleTimer = null;
      if (this.phase === "WAITING" || this.totalConnectedSockets === 0) {
        this.dispose("ROOM_IDLE_EXPIRED");
      }
    }, this.cfg.idleTtlMs);
  }

  /**
   * Pure side-effect-free preflight check for atomic room-switch transactions (I1 / P1-1).
   */
  canJoin(spectateIfFull: boolean): { ok: true; role: Role } | { ok: false; code: string; message: string } {
    if (this.disposed) {
      return { ok: false, code: "ROOM_NOT_FOUND", message: "房间不存在或已关闭" };
    }
    if (this.seats.p1 === null) {
      return { ok: true, role: "p1" };
    }
    if (this.seats.p2 === null) {
      return { ok: true, role: "p2" };
    }
    if (spectateIfFull) {
      if (this.spectators.size >= MAX_SPECTATORS_PER_ROOM) {
        return { ok: false, code: "ROOM_FULL", message: "房间及观战席已满" };
      }
      return { ok: true, role: "spectator" };
    }
    return { ok: false, code: "ROOM_FULL", message: "房间已满（2/2）" };
  }

  /**
   * Pure side-effect-free check: would removing this client immediately dispose the room (freeing 1 global room slot)?
   */
  wouldDisposeOnLeave(client: SocketMeta): boolean {
    if (this.disposed || client.roomCode !== this.code) return false;
    if (client.role === "spectator") {
      return this.phase === "WAITING" && this.connectedPlayerCount === 0 && this.spectators.size <= 1;
    }
    if (client.role === "p1" || client.role === "p2") {
      const otherSeat: SeatId = client.role === "p1" ? "p2" : "p1";
      const otherConnected = Boolean(this.seats[otherSeat]?.socket);
      return !otherConnected;
    }
    return false;
  }

  /**
   * Atomically assigns an incoming socket to P1, P2, or read-only Spectator (I1).
   */
  join(
    client: SocketMeta,
    nickname: string,
    spectateIfFull: boolean,
  ): { ok: true; role: Role; resumeToken: string | null } | { ok: false; code: string; message: string } {
    // Validate before any side-effect (I1)
    const pre = this.canJoin(spectateIfFull);
    if (!pre.ok) return pre;
    const assignedRole = pre.role;

    // Commit state atomically
    this.clearIdleTimer();
    client.roomCode = this.code;
    client.role = assignedRole;

    if (assignedRole === "spectator") {
      this.spectators.add(client);
      this.sendToClient(client, {
        type: "room_joined",
        roomCode: this.code,
        role: "spectator",
        resumeToken: null,
        nickname,
        resumed: false,
      });
      this.broadcastSnapshot();
      return { ok: true, role: "spectator", resumeToken: null };
    }

    const token = generateResumeToken();
    this.seats[assignedRole] = {
      seat: assignedRole,
      name: nickname,
      socket: client,
      resumeToken: token,
      rematchReady: false,
      lastSeq: 0,
    };

    this.sendToClient(client, {
      type: "room_joined",
      roomCode: this.code,
      role: assignedRole,
      resumeToken: token,
      nickname,
      resumed: false,
    });

    // If both seats are now filled and connected, begin synchronized countdown!
    if (this.seats.p1?.socket && this.seats.p2?.socket && this.phase === "WAITING") {
      this.isPublic = false; // No longer open for quick match
      this.startCountdown(null);
    } else {
      this.resetIdleTimer();
      this.broadcastSnapshot();
    }

    return { ok: true, role: assignedRole, resumeToken: token };
  }

  /**
   * Side-effect-free token check used before detaching a client from another room (I1).
   */
  hasValidResumeToken(candidateToken: string): boolean {
    if (this.disposed) return false;
    for (const seat of ["p1", "p2"] as const) {
      const rec = this.seats[seat];
      if (rec && verifyResumeToken(rec.resumeToken, candidateToken)) {
        return true;
      }
    }
    return false;
  }

  /**
   * Atomically resumes a seat using constant-time token verification + immediate Token Rotation (S4).
   */
  resumeSeat(
    client: SocketMeta,
    candidateToken: string,
  ): { ok: true; seat: SeatId; newToken: string } | { ok: false; code: string; message: string } {
    if (this.disposed) {
      return { ok: false, code: "ROOM_NOT_FOUND", message: "房间不存在或已过期" };
    }

    let matched: SeatRecord | null = null;
    for (const seat of ["p1", "p2"] as const) {
      const rec = this.seats[seat];
      if (rec && verifyResumeToken(rec.resumeToken, candidateToken)) {
        matched = rec;
        break;
      }
    }

    // Reject invalid token with zero side-effects (I1/I2/S4)
    if (!matched) {
      return { ok: false, code: "INVALID_RESUME_TOKEN", message: "重连令牌无效或已失效" };
    }

    // Rotate token immediately so concurrent duplicate resumes using the old token fail cleanly (S4)
    const rotatedToken = generateResumeToken();
    matched.resumeToken = rotatedToken;

    // Evict any superseded old socket immediately so it loses all input authority at once
    const oldSocket = matched.socket;
    if (oldSocket && oldSocket !== client) {
      oldSocket.roomCode = null;
      oldSocket.role = null;
      try {
        oldSocket.ws.close(4002, "SEAT_TAKEN");
      } catch {
        // ignore already-closed socket errors
      }
    }

    // Enforce strict 1 Socket <-> <= 1 Seat invariant on same-room role/seat swap (P1-2)
    let vacatedSeat: SeatId | null = null;
    if (this.spectators.has(client)) {
      this.spectators.delete(client);
    }
    if ((client.role === "p1" || client.role === "p2") && client.role !== matched.seat) {
      const prevRec = this.seats[client.role];
      if (prevRec && prevRec.socket === client) {
        prevRec.socket = null;
        prevRec.rematchReady = false;
        vacatedSeat = client.role;
      }
    }

    matched.socket = client;
    matched.lastSeq = 0; // Fresh sequence epoch for resumed connection
    client.roomCode = this.code;
    client.role = matched.seat;

    this.sendToClient(client, {
      type: "room_joined",
      roomCode: this.code,
      role: matched.seat,
      resumeToken: rotatedToken,
      nickname: matched.name,
      resumed: true,
    });

    // If same-room seat swap vacated the other seat during an active match, enter disconnect grace cleanly
    if (
      vacatedSeat !== null &&
      (this.phase === "PLAYING" || this.phase === "COUNTDOWN" || this.phase === "GOAL_PAUSE")
    ) {
      this.stopTickLoop();
      this.clearPhaseTimer();
      this.phaseBeforeDisconnect = this.phase;
      this.phase = "PAUSED_DISCONNECT";
      this.disconnectedSeat = vacatedSeat;
      this.disconnectGraceEndsAt = Date.now() + this.cfg.disconnectGraceMs;
      this.clearGraceTimer();
      this.graceTimer = setTimeout(() => {
        this.graceTimer = null;
        if (this.disposed || this.phase !== "PAUSED_DISCONNECT") return;
        const p1Up = Boolean(this.seats.p1?.socket);
        const p2Up = Boolean(this.seats.p2?.socket);
        if (!p1Up && !p2Up) {
          this.dispose("ALL_PLAYERS_DISCONNECTED");
        } else if (p1Up && !p2Up) {
          this.finishMatch("p1", "forfeit");
        } else if (p2Up && !p1Up) {
          this.finishMatch("p2", "forfeit");
        }
      }, this.cfg.disconnectGraceMs);
      this.broadcastSnapshot();
      return { ok: true, seat: matched.seat, newToken: rotatedToken };
    }

    // If this seat was the disconnected seat causing PAUSED_DISCONNECT, resume match cleanly
    if (this.phase === "PAUSED_DISCONNECT") {
      const bothConnected = Boolean(this.seats.p1?.socket && this.seats.p2?.socket);
      if (bothConnected) {
        this.clearGraceTimer();
        this.disconnectGraceEndsAt = null;
        this.disconnectedSeat = null;
        const resumePhase = this.phaseBeforeDisconnect;
        this.phaseBeforeDisconnect = null;

        if (resumePhase === "PLAYING" || resumePhase === "COUNTDOWN" || resumePhase === "GOAL_PAUSE") {
          this.startCountdown(this.nextServeToward, 1500);
        } else {
          this.phase = resumePhase ?? "WAITING";
          this.broadcastSnapshot();
        }
      } else {
        // Only one player reconnected while the other is still offline: keep grace running for the missing seat
        this.disconnectedSeat = this.seats.p1?.socket ? "p2" : "p1";
        this.broadcastSnapshot();
      }
    } else {
      this.broadcastSnapshot();
    }

    return { ok: true, seat: matched.seat, newToken: rotatedToken };
  }

  /**
   * Handles player input; strictly rejects spectators, non-playing phases, and stale seq (I1/I3).
   */
  handleInput(client: SocketMeta, seq: number, tx: number, ty: number, dash: boolean): boolean {
    if (this.disposed) return false;
    if (client.role !== "p1" && client.role !== "p2") {
      this.sendToClient(client, {
        type: "error",
        code: "SPECTATOR_READ_ONLY",
        message: "观战者为只读权限，不可发送操作指令",
      });
      return false;
    }

    const rec = this.seats[client.role];
    if (!rec || rec.socket !== client) {
      return false;
    }

    // Ignore out-of-order / replayed frames silently
    if (seq <= rec.lastSeq) {
      return true;
    }
    rec.lastSeq = seq;

    if (this.phase !== "PLAYING" && this.phase !== "COUNTDOWN" && this.phase !== "GOAL_PAUSE") {
      return true;
    }

    const target = this.targets[client.role];
    target.tx = tx;
    target.ty = ty;
    if (dash && this.phase === "PLAYING") {
      target.dashRequested = true;
    }
    return true;
  }

  handleEmote(client: SocketMeta, emote: EmoteText, nowMs: number): void {
    if (this.disposed) return;
    if (client.role !== "p1" && client.role !== "p2") {
      this.sendToClient(client, {
        type: "error",
        code: "SPECTATOR_READ_ONLY",
        message: "观战者不可发送快捷表情",
      });
      return;
    }
    const rec = this.seats[client.role];
    if (!rec || rec.socket !== client) return;

    if (nowMs - client.lastEmoteAt < EMOTE_COOLDOWN_MS) {
      this.sendToClient(client, {
        type: "error",
        code: "EMOTE_COOLDOWN",
        message: "表情发送过于频繁，请稍候",
      });
      return;
    }
    client.lastEmoteAt = nowMs;

    this.broadcastEvent({
      type: "event",
      eventId: ++this.eventId,
      kind: "emote",
      seat: client.role,
      emote,
    });
  }

  /**
   * Idempotent two-party Rematch confirmation (S5).
   */
  handleRematch(client: SocketMeta): void {
    if (this.disposed) return;
    if (client.role !== "p1" && client.role !== "p2") {
      this.sendToClient(client, {
        type: "error",
        code: "SPECTATOR_READ_ONLY",
        message: "观战者不可发起再来一局",
      });
      return;
    }
    const rec = this.seats[client.role];
    if (!rec || rec.socket !== client) return;

    if (this.phase !== "FINISHED") {
      this.sendToClient(client, {
        type: "error",
        code: "INVALID_PHASE",
        message: "当前阶段不可发起再来一局",
      });
      return;
    }

    // Both players must still be connected
    if (!this.seats.p1?.socket || !this.seats.p2?.socket) {
      this.sendToClient(client, {
        type: "error",
        code: "OPPONENT_LEFT",
        message: "对手已离开房间，无法开始新一局",
      });
      return;
    }

    if (rec.rematchReady) {
      // Idempotent no-op if already confirmed
      return;
    }
    rec.rematchReady = true;

    if (this.seats.p1.rematchReady && this.seats.p2.rematchReady) {
      // Atomic reset for a fresh match (I1/S5)
      this.seats.p1.rematchReady = false;
      this.seats.p2.rematchReady = false;
      this.score = { p1: 0, p2: 0 };
      this.winner = null;
      this.winReason = null;
      this.physics = createInitialPhysicsState();
      this.targets.p1 = { tx: 170, ty: 300, dashRequested: false };
      this.targets.p2 = { tx: 830, ty: 300, dashRequested: false };
      this.startCountdown(null);
    } else {
      this.broadcastSnapshot();
    }
  }

  /**
   * Handles explicit leave vs unexpected disconnect.
   */
  handleDisconnect(client: SocketMeta, explicitLeave: boolean): void {
    if (this.disposed) return;

    if (client.role === "spectator") {
      this.spectators.delete(client);
      client.roomCode = null;
      client.role = null;
      if (this.totalConnectedSockets === 0 && this.phase === "WAITING") {
        this.dispose("ROOM_EMPTY");
      } else {
        this.broadcastSnapshot();
      }
      return;
    }

    if (client.role !== "p1" && client.role !== "p2") {
      return;
    }
    const seat = client.role;
    const rec = this.seats[seat];
    client.roomCode = null;
    client.role = null;

    if (!rec || rec.socket !== client) {
      return;
    }
    rec.socket = null;
    rec.rematchReady = false;

    const otherSeat: SeatId = seat === "p1" ? "p2" : "p1";
    const otherRec = this.seats[otherSeat];

    // If waiting in lobby before match started: remove seat immediately; if room empty, dispose synchronously (Lens A)
    if (this.phase === "WAITING") {
      this.seats[seat] = null;
      if (this.connectedPlayerCount === 0) {
        this.dispose("WAITING_PLAYER_LEFT");
        return;
      }
      this.resetIdleTimer();
      this.broadcastSnapshot();
      return;
    }

    // If match already finished: notify remaining player, dispose if no players left
    if (this.phase === "FINISHED") {
      if (!otherRec?.socket) {
        this.dispose("MATCH_ENDED_EMPTY");
        return;
      }
      this.sendToClient(otherRec.socket, {
        type: "error",
        code: "OPPONENT_LEFT",
        message: "对手已离开房间",
      });
      this.resetIdleTimer();
      this.broadcastSnapshot();
      return;
    }

    // Active match (COUNTDOWN / PLAYING / GOAL_PAUSE / PAUSED_DISCONNECT)
    if (explicitLeave) {
      this.finishMatch(otherSeat, "forfeit");
      if (!otherRec?.socket) {
        this.dispose("BOTH_PLAYERS_GONE");
      }
      return;
    }

    // If BOTH players are now disconnected, start short grace or dispose when expired
    if (!otherRec?.socket) {
      this.stopTickLoop();
      this.clearPhaseTimer();
      this.phase = "PAUSED_DISCONNECT";
      this.disconnectedSeat = seat;
      this.disconnectGraceEndsAt = Date.now() + this.cfg.disconnectGraceMs;
      this.clearGraceTimer();
      this.graceTimer = setTimeout(() => {
        this.graceTimer = null;
        if (this.disposed || this.phase !== "PAUSED_DISCONNECT") return;
        const p1Up = Boolean(this.seats.p1?.socket);
        const p2Up = Boolean(this.seats.p2?.socket);
        if (!p1Up && !p2Up) {
          this.dispose("ALL_PLAYERS_DISCONNECTED");
        } else if (p1Up && !p2Up) {
          this.finishMatch("p1", "forfeit");
        } else if (p2Up && !p1Up) {
          this.finishMatch("p2", "forfeit");
        }
      }, this.cfg.disconnectGraceMs);
      this.broadcastSnapshot();
      return;
    }

    // Single player dropped during active match: enter PAUSED_DISCONNECT grace window
    this.stopTickLoop();
    this.clearPhaseTimer();
    if (this.phase !== "PAUSED_DISCONNECT") {
      this.phaseBeforeDisconnect = this.phase;
    }
    this.phase = "PAUSED_DISCONNECT";
    this.disconnectedSeat = seat;
    this.disconnectGraceEndsAt = Date.now() + this.cfg.disconnectGraceMs;
    this.clearGraceTimer();

    this.graceTimer = setTimeout(() => {
      this.graceTimer = null;
      if (this.disposed || this.phase !== "PAUSED_DISCONNECT") return;
      this.disconnectGraceEndsAt = null;
      this.disconnectedSeat = null;
      this.phaseBeforeDisconnect = null;
      this.finishMatch(otherSeat, "forfeit");
    }, this.cfg.disconnectGraceMs);

    this.broadcastSnapshot();
  }

  private startCountdown(serveToward: SeatId | null, durationMs = COUNTDOWN_MS): void {
    this.clearPhaseTimer();
    this.clearGraceTimer();
    this.clearIdleTimer();
    this.stopTickLoop();

    this.nextServeToward = serveToward;
    resetPositionsForServe(this.physics, null);
    this.targets.p1 = { tx: 170, ty: 300, dashRequested: false };
    this.targets.p2 = { tx: 830, ty: 300, dashRequested: false };

    this.phase = "COUNTDOWN";
    this.countdownEndsAt = Date.now() + durationMs;
    this.broadcastSnapshot();

    this.phaseTimer = setTimeout(() => {
      this.phaseTimer = null;
      if (this.disposed || this.phase !== "COUNTDOWN") return;
      this.countdownEndsAt = null;
      this.phase = "PLAYING";
      resetPositionsForServe(this.physics, this.nextServeToward);
      this.nextServeToward = null;
      this.startTickLoop();
      this.broadcastSnapshot();
    }, durationMs);
  }

  private finishMatch(winner: SeatId, reason: "score" | "forfeit"): void {
    this.stopTickLoop();
    this.clearPhaseTimer();
    this.clearGraceTimer();
    this.phase = "FINISHED";
    this.winner = winner;
    this.winReason = reason;
    this.countdownEndsAt = null;
    this.disconnectGraceEndsAt = null;
    this.disconnectedSeat = null;
    if (this.seats.p1) this.seats.p1.rematchReady = false;
    if (this.seats.p2) this.seats.p2.rematchReady = false;
    this.resetIdleTimer();
    this.broadcastSnapshot();
  }

  private onTick(): void {
    if (this.disposed || this.phase !== "PLAYING") {
      this.stopTickLoop();
      return;
    }

    const perfNow = performance.now();
    const elapsed = Math.max(0, perfNow - this.lastTickAt);
    this.lastTickAt = perfNow;

    // Strict fixed-timestep accumulator clamped to 50ms (max 3 sub-ticks) to prevent spiral of death or speedup drift
    this.tickAccumulatorSec = Math.min(0.05, this.tickAccumulatorSec + Math.min(0.05, elapsed / 1000));
    if (this.tickAccumulatorSec < TICK_DT) {
      return;
    }

    const nowMs = Date.now();
    let stepsRun = 0;
    let hadImmediateEvent = false;

    while (this.tickAccumulatorSec >= TICK_DT && stepsRun < 3) {
      this.tickAccumulatorSec -= TICK_DT;
      stepsRun += 1;
      this.tick += 1;
      const stepNow = performance.now();
      this.cfg.onTickSample(stepNow - this.lastStepAt);
      this.lastStepAt = stepNow;

      const physEvents = stepPhysics(this.physics, this.targets, TICK_DT, nowMs, this.score);

      let scoredGoal: Extract<PhysicsEvent, { kind: "goal" }> | null = null;
      for (const ev of physEvents) {
        if (ev.kind === "goal") {
          scoredGoal = ev;
          break;
        }
        hadImmediateEvent = true;
        this.broadcastEvent({
          type: "event",
          eventId: ++this.eventId,
          ...ev,
        } as GameEvent);
      }

      if (scoredGoal) {
        this.score[scoredGoal.scorer] += 1;
        const conceding: SeatId = scoredGoal.scorer === "p1" ? "p2" : "p1";

        this.broadcastEvent({
          type: "event",
          eventId: ++this.eventId,
          kind: "goal",
          scorer: scoredGoal.scorer,
          score: { ...this.score },
          x: scoredGoal.x,
          y: scoredGoal.y,
        });

        if (this.score[scoredGoal.scorer] >= this.cfg.winScore) {
          this.finishMatch(scoredGoal.scorer, "score");
          return;
        }

        // Brief GOAL_PAUSE before serving toward conceding player (Lens A)
        this.stopTickLoop();
        this.phase = "GOAL_PAUSE";
        this.broadcastSnapshot();

        this.clearPhaseTimer();
        this.phaseTimer = setTimeout(() => {
          this.phaseTimer = null;
          if (this.disposed || this.phase !== "GOAL_PAUSE") return;
          this.phase = "PLAYING";
          resetPositionsForServe(this.physics, conceding);
          this.targets.p1 = { tx: 170, ty: 300, dashRequested: false };
          this.targets.p2 = { tx: 830, ty: 300, dashRequested: false };
          this.startTickLoop();
          this.broadcastSnapshot();
        }, GOAL_PAUSE_MS);
        return;
      }
    }

    // Broadcast snapshots at 30Hz (or immediately on paddle hit / dash)
    if (stepsRun > 0 && (this.tick % BROADCAST_INTERVAL_TICKS === 0 || hadImmediateEvent)) {
      this.broadcastSnapshot();
    }
  }

  buildSnapshot(): RoomSnapshot {
    const toInfo = (rec: SeatRecord | null): PlayerInfo | null =>
      rec
        ? {
            seat: rec.seat,
            name: rec.name,
            connected: rec.socket !== null,
            rematchReady: rec.rematchReady,
          }
        : null;

    return {
      type: "snapshot",
      serverTime: Date.now(),
      tick: this.tick,
      roomCode: this.code,
      phase: this.phase,
      winScore: this.cfg.winScore,
      score: { ...this.score },
      paddles: {
        p1: { ...this.physics.paddles.p1 },
        p2: { ...this.physics.paddles.p2 },
      },
      puck: { ...this.physics.puck },
      players: {
        p1: toInfo(this.seats.p1),
        p2: toInfo(this.seats.p2),
      },
      spectatorCount: this.spectators.size,
      countdownEndsAt: this.countdownEndsAt,
      disconnectGraceEndsAt: this.disconnectGraceEndsAt,
      disconnectedSeat: this.disconnectedSeat,
      winner: this.winner,
      winReason: this.winReason,
      stats: { ...this.physics.stats },
      lastAckSeq: {
        p1: this.seats.p1?.lastSeq ?? 0,
        p2: this.seats.p2?.lastSeq ?? 0,
      },
    };
  }

  private getAllConnectedClients(): SocketMeta[] {
    const list: SocketMeta[] = [];
    if (this.seats.p1?.socket) list.push(this.seats.p1.socket);
    if (this.seats.p2?.socket) list.push(this.seats.p2.socket);
    for (const s of this.spectators) {
      list.push(s);
    }
    return list;
  }

  private sendToClient(client: SocketMeta, msg: ServerMessage, droppable = false): void {
    const ws = client.ws;
    if (ws.readyState !== 1) return; // WebSocket.OPEN === 1

    const buffered = ws.bufferedAmount;
    const now = Date.now();

    // Slow-consumer backpressure guard (v1.2.1 I3 & S3)
    if (buffered > BACKPRESSURE_EVICT_BYTES) {
      try {
        ws.close(4009, "SLOW_CONSUMER");
      } catch {
        // ignore
      }
      return;
    }

    if (buffered > BACKPRESSURE_DROP_BYTES) {
      if (client.backpressureSince === null) {
        client.backpressureSince = now;
      } else if (now - client.backpressureSince >= BACKPRESSURE_EVICT_MS) {
        try {
          ws.close(4009, "SLOW_CONSUMER");
        } catch {
          // ignore
        }
        return;
      }
      if (droppable) {
        this.cfg.onDroppedSnapshot();
        return;
      }
    } else {
      client.backpressureSince = null;
    }

    try {
      ws.send(JSON.stringify(msg));
    } catch {
      // Ignore send errors on closing sockets
    }
  }

  private broadcastSnapshot(): void {
    const snap = this.buildSnapshot();
    const droppable = this.phase === "PLAYING";
    for (const client of this.getAllConnectedClients()) {
      this.sendToClient(client, snap, droppable);
    }
  }

  private broadcastEvent(event: GameEvent): void {
    for (const client of this.getAllConnectedClients()) {
      this.sendToClient(client, event, false);
    }
  }

  /**
   * Deterministic full cleanup of all timers and client bindings (I4 / S6).
   */
  dispose(reason: string): void {
    if (this.disposed) return;
    this.disposed = true;
    this.stopTickLoop();
    this.clearPhaseTimer();
    this.clearGraceTimer();
    this.clearIdleTimer();

    for (const client of this.getAllConnectedClients()) {
      this.sendToClient(client, { type: "room_left", reason }, false);
      client.roomCode = null;
      client.role = null;
    }
    this.seats.p1 = null;
    this.seats.p2 = null;
    this.spectators.clear();
    this.cfg.onDisposed(this.code);
  }
}
