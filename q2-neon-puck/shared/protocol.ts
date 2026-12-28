import {
  ALLOWED_EMOTES,
  ARENA_H,
  ARENA_W,
  MAX_NICKNAME_CHARS,
  PROTOCOL_VERSION,
  ROOM_CODE_ALPHABET,
  ROOM_CODE_LENGTH,
  type EmoteText,
} from "./constants.js";

export type SeatId = "p1" | "p2";
export type Role = SeatId | "spectator";
export type RoomPhase =
  | "WAITING"
  | "COUNTDOWN"
  | "PLAYING"
  | "GOAL_PAUSE"
  | "PAUSED_DISCONNECT"
  | "FINISHED";

export interface PaddleState {
  x: number;
  y: number;
  vx: number;
  vy: number;
  dashActiveUntil: number;
  dashReadyAt: number;
}

export interface PuckState {
  x: number;
  y: number;
  vx: number;
  vy: number;
}

export interface PlayerInfo {
  seat: SeatId;
  name: string;
  connected: boolean;
  rematchReady: boolean;
}

export interface MatchStats {
  maxPuckSpeed: number;
  p1DashHits: number;
  p2DashHits: number;
  rallyCount: number;
}

export interface RoomSnapshot {
  type: "snapshot";
  serverTime: number;
  tick: number;
  roomCode: string;
  phase: RoomPhase;
  winScore: number;
  score: { p1: number; p2: number };
  paddles: { p1: PaddleState; p2: PaddleState };
  puck: PuckState;
  players: { p1: PlayerInfo | null; p2: PlayerInfo | null };
  spectatorCount: number;
  countdownEndsAt: number | null;
  disconnectGraceEndsAt: number | null;
  disconnectedSeat: SeatId | null;
  winner: SeatId | null;
  winReason: "score" | "forfeit" | null;
  stats: MatchStats;
  lastAckSeq: { p1: number; p2: number };
}

export type GameEvent =
  | {
      type: "event";
      eventId: number;
      kind: "paddle_hit";
      seat: SeatId;
      x: number;
      y: number;
      nx: number;
      ny: number;
      speed: number;
      isDash: boolean;
    }
  | {
      type: "event";
      eventId: number;
      kind: "wall_hit";
      x: number;
      y: number;
      speed: number;
    }
  | {
      type: "event";
      eventId: number;
      kind: "dash";
      seat: SeatId;
      x: number;
      y: number;
    }
  | {
      type: "event";
      eventId: number;
      kind: "goal";
      scorer: SeatId;
      score: { p1: number; p2: number };
      x: number;
      y: number;
    }
  | {
      type: "event";
      eventId: number;
      kind: "emote";
      seat: SeatId;
      emote: EmoteText;
    }
  | {
      type: "event";
      eventId: number;
      kind: "stall_nudge";
      x: number;
      y: number;
    };

export type ServerMessage =
  | {
      type: "hello_ack";
      protocolVersion: string;
      serverTime: number;
      winScore: number;
      arena: { w: number; h: number };
    }
  | {
      type: "room_joined";
      roomCode: string;
      role: Role;
      resumeToken: string | null;
      nickname: string;
      resumed: boolean;
    }
  | {
      type: "room_left";
      reason: string;
    }
  | {
      type: "pong";
      clientTime: number;
      serverTime: number;
    }
  | {
      type: "error";
      code: string;
      message: string;
    }
  | RoomSnapshot
  | GameEvent;

export type ClientMessage =
  | { type: "hello"; protocolVersion: string }
  | { type: "create_room"; nickname?: string; isPublic?: boolean }
  | { type: "join_room"; roomCode: string; nickname?: string; spectateIfFull?: boolean }
  | { type: "quick_match"; nickname?: string }
  | { type: "resume_seat"; roomCode: string; resumeToken: string }
  | { type: "input"; seq: number; tx: number; ty: number; dash?: boolean }
  | { type: "emote"; emote: EmoteText }
  | { type: "rematch" }
  | { type: "leave_room" }
  | { type: "ping"; clientTime: number };

const ROOM_CODE_SET = new Set(ROOM_CODE_ALPHABET.split(""));
const EMOTE_SET = new Set<string>(ALLOWED_EMOTES);
const FORBIDDEN_KEYS = new Set(["__proto__", "constructor", "prototype"]);

export function hasForbiddenKeys(obj: Record<string, unknown>): boolean {
  for (const key of Object.keys(obj)) {
    if (FORBIDDEN_KEYS.has(key)) return true;
  }
  return false;
}

export function sanitizeNickname(raw: unknown, fallbackSuffix: string): string {
  if (typeof raw !== "string") {
    return `Player-${fallbackSuffix}`;
  }
  // Strip ASCII/C1 control chars and trim whitespace
  const cleaned = raw.replace(/[\u0000-\u001F\u007F-\u009F]/g, "").trim();
  if (!cleaned) {
    return `Player-${fallbackSuffix}`;
  }
  const codepoints = Array.from(cleaned);
  return codepoints.slice(0, MAX_NICKNAME_CHARS).join("");
}

export function normalizeRoomCode(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const upper = raw.trim().toUpperCase();
  if (upper.length !== ROOM_CODE_LENGTH) return null;
  for (const ch of upper) {
    if (!ROOM_CODE_SET.has(ch)) return null;
  }
  return upper;
}

export interface ParseResult<T> {
  ok: true;
  value: T;
}
export interface ParseError {
  ok: false;
  code: string;
  message: string;
}

function isPlainObject(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function isFiniteNumber(v: unknown): v is number {
  return typeof v === "number" && Number.isFinite(v);
}

export function parseClientMessage(rawText: string): ParseResult<ClientMessage> | ParseError {
  let parsed: unknown;
  try {
    parsed = JSON.parse(rawText);
  } catch {
    return { ok: false, code: "INVALID_JSON", message: "消息格式非合法 JSON" };
  }

  if (!isPlainObject(parsed)) {
    return { ok: false, code: "INVALID_SCHEMA", message: "消息体必须为 JSON 对象" };
  }
  if (hasForbiddenKeys(parsed)) {
    return { ok: false, code: "FORBIDDEN_KEY", message: "消息包含非法字段键" };
  }

  const type = parsed.type;
  if (typeof type !== "string") {
    return { ok: false, code: "MISSING_TYPE", message: "缺少合法的 type 字段" };
  }

  switch (type) {
    case "hello": {
      if (typeof parsed.protocolVersion !== "string") {
        return { ok: false, code: "INVALID_PROTOCOL", message: "缺少 protocolVersion" };
      }
      if (parsed.protocolVersion !== PROTOCOL_VERSION) {
        return {
          ok: false,
          code: "PROTOCOL_MISMATCH",
          message: `协议版本不匹配（需要 ${PROTOCOL_VERSION}）`,
        };
      }
      return { ok: true, value: { type: "hello", protocolVersion: parsed.protocolVersion } };
    }
    case "create_room": {
      if (parsed.nickname !== undefined && typeof parsed.nickname !== "string") {
        return { ok: false, code: "INVALID_NICKNAME", message: "昵称必须为字符串" };
      }
      if (parsed.isPublic !== undefined && typeof parsed.isPublic !== "boolean") {
        return { ok: false, code: "INVALID_SCHEMA", message: "isPublic 必须为布尔值" };
      }
      return {
        ok: true,
        value: {
          type: "create_room",
          nickname: parsed.nickname,
          isPublic: parsed.isPublic,
        },
      };
    }
    case "join_room": {
      const code = normalizeRoomCode(parsed.roomCode);
      if (!code) {
        return { ok: false, code: "INVALID_ROOM_CODE", message: "房间码必须为 6 位有效字母数字" };
      }
      if (parsed.nickname !== undefined && typeof parsed.nickname !== "string") {
        return { ok: false, code: "INVALID_NICKNAME", message: "昵称必须为字符串" };
      }
      if (parsed.spectateIfFull !== undefined && typeof parsed.spectateIfFull !== "boolean") {
        return { ok: false, code: "INVALID_SCHEMA", message: "spectateIfFull 必须为布尔值" };
      }
      return {
        ok: true,
        value: {
          type: "join_room",
          roomCode: code,
          nickname: parsed.nickname,
          spectateIfFull: parsed.spectateIfFull ?? true,
        },
      };
    }
    case "quick_match": {
      if (parsed.nickname !== undefined && typeof parsed.nickname !== "string") {
        return { ok: false, code: "INVALID_NICKNAME", message: "昵称必须为字符串" };
      }
      return { ok: true, value: { type: "quick_match", nickname: parsed.nickname } };
    }
    case "resume_seat": {
      const code = normalizeRoomCode(parsed.roomCode);
      if (!code) {
        return { ok: false, code: "INVALID_ROOM_CODE", message: "房间码格式无效" };
      }
      if (typeof parsed.resumeToken !== "string" || parsed.resumeToken.length < 16 || parsed.resumeToken.length > 128) {
        return { ok: false, code: "INVALID_RESUME_TOKEN", message: "重连令牌格式无效" };
      }
      return {
        ok: true,
        value: { type: "resume_seat", roomCode: code, resumeToken: parsed.resumeToken },
      };
    }
    case "input": {
      if (
        !isFiniteNumber(parsed.seq) ||
        !Number.isInteger(parsed.seq) ||
        parsed.seq < 0 ||
        parsed.seq > 2_000_000_000
      ) {
        return { ok: false, code: "INVALID_INPUT", message: "输入序列号 seq 无效" };
      }
      if (!isFiniteNumber(parsed.tx) || !isFiniteNumber(parsed.ty)) {
        return { ok: false, code: "INVALID_INPUT", message: "输入坐标必须为有限数值" };
      }
      // Reject extreme out-of-range coordinates (prevent NaN/overflow abuse)
      if (parsed.tx < -ARENA_W || parsed.tx > ARENA_W * 2 || parsed.ty < -ARENA_H || parsed.ty > ARENA_H * 2) {
        return { ok: false, code: "OUT_OF_BOUNDS_INPUT", message: "输入坐标超出合法范围" };
      }
      if (parsed.dash !== undefined && typeof parsed.dash !== "boolean") {
        return { ok: false, code: "INVALID_INPUT", message: "dash 必须为布尔值" };
      }
      return {
        ok: true,
        value: {
          type: "input",
          seq: parsed.seq,
          tx: parsed.tx,
          ty: parsed.ty,
          dash: parsed.dash ?? false,
        },
      };
    }
    case "emote": {
      if (typeof parsed.emote !== "string" || !EMOTE_SET.has(parsed.emote)) {
        return { ok: false, code: "INVALID_EMOTE", message: "表情不在允许白名单内" };
      }
      return { ok: true, value: { type: "emote", emote: parsed.emote as EmoteText } };
    }
    case "rematch":
      return { ok: true, value: { type: "rematch" } };
    case "leave_room":
      return { ok: true, value: { type: "leave_room" } };
    case "ping": {
      if (!isFiniteNumber(parsed.clientTime) || parsed.clientTime < 0) {
        return { ok: false, code: "INVALID_PING", message: "ping 时间戳无效" };
      }
      return { ok: true, value: { type: "ping", clientTime: parsed.clientTime } };
    }
    default:
      return { ok: false, code: "UNKNOWN_TYPE", message: "不支持的消息类型" };
  }
}
