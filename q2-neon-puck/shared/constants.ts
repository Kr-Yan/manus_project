export const PROTOCOL_VERSION = "1.0.0";

// Logical arena dimensions
export const ARENA_W = 1000;
export const ARENA_H = 600;
export const PADDLE_RADIUS = 36;
export const PUCK_RADIUS = 18;
export const GOAL_HEIGHT = 210;
export const GOAL_TOP = (ARENA_H - GOAL_HEIGHT) / 2;
export const GOAL_BOTTOM = GOAL_TOP + GOAL_HEIGHT;
export const CORNER_BEVEL = 54;

// Simulation & network cadence
export const TICK_HZ = 60;
export const TICK_DT = 1 / TICK_HZ;
export const PHYSICS_SUBSTEPS = 2;
export const BROADCAST_HZ = 30;
export const BROADCAST_INTERVAL_TICKS = Math.max(1, Math.round(TICK_HZ / BROADCAST_HZ));

// Movement & physics limits
export const MAX_PADDLE_SPEED = 940;
export const DASH_PADDLE_SPEED = 1720;
export const DASH_DURATION_MS = 180;
export const DASH_COOLDOWN_MS = 1800;
export const MAX_PUCK_SPEED = 1280; // 1280 / (60 * 2) = 10.67 < PUCK_RADIUS (18): prevents tunneling
export const MIN_SERVE_SPEED = 340;
export const PUCK_FRICTION_PER_SEC = 0.24; // gentle air-table drag
export const WALL_RESTITUTION = 0.94;
export const PADDLE_RESTITUTION = 0.96;
export const STALL_SPEED_THRESHOLD = 20;
export const STALL_TIMEOUT_MS = 3000;

// Match lifecycle defaults
export const DEFAULT_WIN_SCORE = 5;
export const COUNTDOWN_MS = 3000;
export const GOAL_PAUSE_MS = 1200;
export const DEFAULT_DISCONNECT_GRACE_MS = 15000;
export const DEFAULT_ROOM_IDLE_TTL_MS = 120000;
export const DEFAULT_HEARTBEAT_INTERVAL_MS = 5000;
export const DEFAULT_HEARTBEAT_TIMEOUT_MS = 15000;

// Capacity, payload & rate limits (v1.2.1 I1/I3)
export const MAX_WS_PAYLOAD = 2048;
export const MAX_ROOMS = 64;
export const MAX_CONNECTIONS = 200;
export const MAX_SPECTATORS_PER_ROOM = 6;
export const INPUT_RATE_PER_SEC = 90;
export const INPUT_BURST = 25;
export const CONTROL_RATE_PER_5S = 10;
export const EMOTE_COOLDOWN_MS = 2000;
export const MAX_RATE_VIOLATIONS_PER_SEC = 5;
export const BACKPRESSURE_DROP_BYTES = 64 * 1024;
export const BACKPRESSURE_EVICT_BYTES = 256 * 1024;
export const BACKPRESSURE_EVICT_MS = 3000;

// Room code & nickname rules
export const ROOM_CODE_LENGTH = 6;
export const ROOM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";
export const MAX_NICKNAME_CHARS = 16;

export const ALLOWED_EMOTES = ["NICE!", "WOW", "⚡", "GG"] as const;
export type EmoteText = (typeof ALLOWED_EMOTES)[number];
