import {
  ARENA_H,
  ARENA_W,
  CORNER_BEVEL,
  DASH_COOLDOWN_MS,
  DASH_DURATION_MS,
  DASH_PADDLE_SPEED,
  GOAL_BOTTOM,
  GOAL_TOP,
  MAX_PADDLE_SPEED,
  MAX_PUCK_SPEED,
  MIN_SERVE_SPEED,
  PADDLE_RADIUS,
  PADDLE_RESTITUTION,
  PHYSICS_SUBSTEPS,
  PUCK_FRICTION_PER_SEC,
  PUCK_RADIUS,
  STALL_SPEED_THRESHOLD,
  STALL_TIMEOUT_MS,
  WALL_RESTITUTION,
} from "../shared/constants.js";
import type { MatchStats, PaddleState, PuckState, SeatId } from "../shared/protocol.js";

export interface InputTarget {
  tx: number;
  ty: number;
  dashRequested: boolean;
}

export interface PhysicsState {
  paddles: { p1: PaddleState; p2: PaddleState };
  puck: PuckState;
  stallMs: number;
  stallParity: number;
  stats: MatchStats;
}

export type PhysicsEvent =
  | {
      kind: "paddle_hit";
      seat: SeatId;
      x: number;
      y: number;
      nx: number;
      ny: number;
      speed: number;
      isDash: boolean;
    }
  | { kind: "wall_hit"; x: number; y: number; speed: number }
  | { kind: "dash"; seat: SeatId; x: number; y: number }
  | { kind: "goal"; scorer: SeatId; x: number; y: number }
  | { kind: "stall_nudge"; x: number; y: number };

const INV_SQRT2 = Math.SQRT1_2;
const BEVEL_OFFSET = CORNER_BEVEL + PUCK_RADIUS * Math.SQRT2;

const GOAL_POSTS: ReadonlyArray<{ x: number; y: number }> = [
  { x: 0, y: GOAL_TOP },
  { x: 0, y: GOAL_BOTTOM },
  { x: ARENA_W, y: GOAL_TOP },
  { x: ARENA_W, y: GOAL_BOTTOM },
];

export function clampPaddlePosition(seat: SeatId, x: number, y: number): { x: number; y: number } {
  const minX = seat === "p1" ? PADDLE_RADIUS : ARENA_W / 2 + PADDLE_RADIUS;
  const maxX = seat === "p1" ? ARENA_W / 2 - PADDLE_RADIUS : ARENA_W - PADDLE_RADIUS;
  const minY = PADDLE_RADIUS;
  const maxY = ARENA_H - PADDLE_RADIUS;
  return {
    x: Math.max(minX, Math.min(maxX, x)),
    y: Math.max(minY, Math.min(maxY, y)),
  };
}

export function createInitialPhysicsState(): PhysicsState {
  return {
    paddles: {
      p1: { x: 170, y: ARENA_H / 2, vx: 0, vy: 0, dashActiveUntil: 0, dashReadyAt: 0 },
      p2: { x: ARENA_W - 170, y: ARENA_H / 2, vx: 0, vy: 0, dashActiveUntil: 0, dashReadyAt: 0 },
    },
    puck: { x: ARENA_W / 2, y: ARENA_H / 2, vx: 0, vy: 0 },
    stallMs: 0,
    stallParity: 0,
    stats: {
      maxPuckSpeed: 0,
      p1DashHits: 0,
      p2DashHits: 0,
      rallyCount: 0,
    },
  };
}

/**
 * Resets paddles and serves the puck fairly toward the conceding side after a goal
 * (or centers cleanly at match start with serveToward = null).
 */
export function resetPositionsForServe(
  state: PhysicsState,
  serveToward: SeatId | null,
): void {
  state.paddles.p1.x = 170;
  state.paddles.p1.y = ARENA_H / 2;
  state.paddles.p1.vx = 0;
  state.paddles.p1.vy = 0;
  state.paddles.p1.dashActiveUntil = 0;
  state.paddles.p1.dashReadyAt = 0;

  state.paddles.p2.x = ARENA_W - 170;
  state.paddles.p2.y = ARENA_H / 2;
  state.paddles.p2.vx = 0;
  state.paddles.p2.vy = 0;
  state.paddles.p2.dashActiveUntil = 0;
  state.paddles.p2.dashReadyAt = 0;

  state.puck.x = ARENA_W / 2;
  state.puck.y = ARENA_H / 2;
  state.stallMs = 0;

  if (serveToward === null) {
    state.puck.vx = 0;
    state.puck.vy = 0;
  } else {
    const dirX = serveToward === "p1" ? -1 : 1;
    // Slight vertical angle alternating by parity so serves feel lively without randomness drift
    const angleSign = state.stallParity % 2 === 0 ? 1 : -1;
    state.stallParity += 1;
    state.puck.vx = dirX * MIN_SERVE_SPEED;
    state.puck.vy = angleSign * 85;
  }
}

function clampPuckSpeed(puck: PuckState): number {
  const speed = Math.hypot(puck.vx, puck.vy);
  if (speed > MAX_PUCK_SPEED) {
    const scale = MAX_PUCK_SPEED / speed;
    puck.vx *= scale;
    puck.vy *= scale;
    return MAX_PUCK_SPEED;
  }
  return speed;
}

/**
 * Advances the authoritative simulation by one 60Hz tick (using 2 sub-steps to prevent tunneling).
 */
export function stepPhysics(
  state: PhysicsState,
  targets: { p1: InputTarget; p2: InputTarget },
  dtSec: number,
  nowMs: number,
  score: { p1: number; p2: number },
): PhysicsEvent[] {
  const events: PhysicsEvent[] = [];

  // Process authoritative Dash requests before sub-stepping
  for (const seat of ["p1", "p2"] as const) {
    const target = targets[seat];
    const paddle = state.paddles[seat];
    if (target.dashRequested) {
      target.dashRequested = false;
      if (nowMs >= paddle.dashReadyAt) {
        paddle.dashActiveUntil = nowMs + DASH_DURATION_MS;
        paddle.dashReadyAt = nowMs + DASH_COOLDOWN_MS;
        events.push({ kind: "dash", seat, x: paddle.x, y: paddle.y });
      }
    }
  }

  const subDt = dtSec / PHYSICS_SUBSTEPS;
  let emittedPaddleHitThisTick = { p1: false, p2: false };
  let emittedWallHitThisTick = false;

  for (let step = 0; step < PHYSICS_SUBSTEPS; step++) {
    // 1. Advance paddles with authoritative half-court & speed clamping
    for (const seat of ["p1", "p2"] as const) {
      const paddle = state.paddles[seat];
      const clampedTarget = clampPaddlePosition(seat, targets[seat].tx, targets[seat].ty);
      const dx = clampedTarget.x - paddle.x;
      const dy = clampedTarget.y - paddle.y;
      const dist = Math.hypot(dx, dy);
      const speedCap = nowMs < paddle.dashActiveUntil ? DASH_PADDLE_SPEED : MAX_PADDLE_SPEED;
      const maxMove = speedCap * subDt;

      let nxPos = clampedTarget.x;
      let nyPos = clampedTarget.y;
      if (dist > maxMove && dist > 1e-6) {
        const ratio = maxMove / dist;
        nxPos = paddle.x + dx * ratio;
        nyPos = paddle.y + dy * ratio;
      }

      const finalPos = clampPaddlePosition(seat, nxPos, nyPos);
      paddle.vx = (finalPos.x - paddle.x) / subDt;
      paddle.vy = (finalPos.y - paddle.y) / subDt;
      paddle.x = finalPos.x;
      paddle.y = finalPos.y;
    }

    // 2. Advance puck with gentle air-hockey drag
    const drag = Math.exp(-PUCK_FRICTION_PER_SEC * subDt);
    state.puck.vx *= drag;
    state.puck.vy *= drag;
    state.puck.x += state.puck.vx * subDt;
    state.puck.y += state.puck.vy * subDt;

    // 3. Paddle-Puck circle collisions
    for (const seat of ["p1", "p2"] as const) {
      const paddle = state.paddles[seat];
      const dx = state.puck.x - paddle.x;
      const dy = state.puck.y - paddle.y;
      const dist = Math.hypot(dx, dy);
      const minDist = PADDLE_RADIUS + PUCK_RADIUS;

      if (dist < minDist) {
        const nx = dist > 1e-5 ? dx / dist : seat === "p1" ? 1 : -1;
        const ny = dist > 1e-5 ? dy / dist : 0;

        // Push puck cleanly out of overlap
        const overlap = minDist - dist + 0.5;
        state.puck.x += nx * overlap;
        state.puck.y += ny * overlap;

        const rvx = state.puck.vx - paddle.vx;
        const rvy = state.puck.vy - paddle.vy;
        const velAlongNormal = rvx * nx + rvy * ny;

        const isDash = nowMs < paddle.dashActiveUntil;

        if (velAlongNormal < 0) {
          const restitution = isDash ? 1.15 : PADDLE_RESTITUTION;
          const j = -(1 + restitution) * velAlongNormal;
          state.puck.vx += j * nx + paddle.vx * (isDash ? 0.42 : 0.22);
          state.puck.vy += j * ny + paddle.vy * (isDash ? 0.42 : 0.22);
        } else {
          // Ensure gentle separation impulse even on grazing contact
          const push = isDash ? 620 : 220;
          state.puck.vx += nx * push + paddle.vx * 0.25;
          state.puck.vy += ny * push + paddle.vy * 0.25;
        }

        const newSpeed = clampPuckSpeed(state.puck);
        if (newSpeed > state.stats.maxPuckSpeed) {
          state.stats.maxPuckSpeed = Math.round(newSpeed);
        }
        state.stats.rallyCount += 1;
        if (isDash) {
          if (seat === "p1") state.stats.p1DashHits += 1;
          else state.stats.p2DashHits += 1;
        }

        if (!emittedPaddleHitThisTick[seat]) {
          emittedPaddleHitThisTick[seat] = true;
          events.push({
            kind: "paddle_hit",
            seat,
            x: paddle.x + nx * PADDLE_RADIUS,
            y: paddle.y + ny * PADDLE_RADIUS,
            nx,
            ny,
            speed: Math.round(newSpeed),
            isDash,
          });
        }
      }
    }

    // 4. Four 45-degree beveled corner ramps (anti-corner-trap, Lens A)
    const corners: ReadonlyArray<{ dist: number; nx: number; ny: number }> = [
      { dist: state.puck.x + state.puck.y, nx: INV_SQRT2, ny: INV_SQRT2 }, // top-left
      { dist: ARENA_W - state.puck.x + state.puck.y, nx: -INV_SQRT2, ny: INV_SQRT2 }, // top-right
      { dist: state.puck.x + (ARENA_H - state.puck.y), nx: INV_SQRT2, ny: -INV_SQRT2 }, // bottom-left
      {
        dist: ARENA_W - state.puck.x + (ARENA_H - state.puck.y),
        nx: -INV_SQRT2,
        ny: -INV_SQRT2,
      }, // bottom-right
    ];
    for (const c of corners) {
      if (c.dist < BEVEL_OFFSET) {
        const push = (BEVEL_OFFSET - c.dist) * INV_SQRT2 + 0.5;
        state.puck.x += c.nx * push;
        state.puck.y += c.ny * push;
        const vn = state.puck.vx * c.nx + state.puck.vy * c.ny;
        if (vn < 0) {
          state.puck.vx -= (1 + WALL_RESTITUTION) * vn * c.nx;
          state.puck.vy -= (1 + WALL_RESTITUTION) * vn * c.ny;
          if (!emittedWallHitThisTick) {
            emittedWallHitThisTick = true;
            events.push({
              kind: "wall_hit",
              x: state.puck.x,
              y: state.puck.y,
              speed: Math.round(Math.hypot(state.puck.vx, state.puck.vy)),
            });
          }
        }
      }
    }

    // 5. Top and bottom walls
    if (state.puck.y < PUCK_RADIUS) {
      state.puck.y = PUCK_RADIUS;
      if (state.puck.vy < 0) {
        state.puck.vy = -state.puck.vy * WALL_RESTITUTION;
        if (!emittedWallHitThisTick) {
          emittedWallHitThisTick = true;
          events.push({
            kind: "wall_hit",
            x: state.puck.x,
            y: PUCK_RADIUS,
            speed: Math.round(Math.hypot(state.puck.vx, state.puck.vy)),
          });
        }
      }
    } else if (state.puck.y > ARENA_H - PUCK_RADIUS) {
      state.puck.y = ARENA_H - PUCK_RADIUS;
      if (state.puck.vy > 0) {
        state.puck.vy = -state.puck.vy * WALL_RESTITUTION;
        if (!emittedWallHitThisTick) {
          emittedWallHitThisTick = true;
          events.push({
            kind: "wall_hit",
            x: state.puck.x,
            y: ARENA_H - PUCK_RADIUS,
            speed: Math.round(Math.hypot(state.puck.vx, state.puck.vy)),
          });
        }
      }
    }

    // 6. Goal post corner circles
    for (const post of GOAL_POSTS) {
      const dx = state.puck.x - post.x;
      const dy = state.puck.y - post.y;
      const dist = Math.hypot(dx, dy);
      if (dist < PUCK_RADIUS + 4 && dist > 1e-5) {
        const nx = dx / dist;
        const ny = dy / dist;
        state.puck.x = post.x + nx * (PUCK_RADIUS + 4.5);
        state.puck.y = post.y + ny * (PUCK_RADIUS + 4.5);
        const vn = state.puck.vx * nx + state.puck.vy * ny;
        if (vn < 0) {
          state.puck.vx -= (1 + WALL_RESTITUTION) * vn * nx;
          state.puck.vy -= (1 + WALL_RESTITUTION) * vn * ny;
        }
      }
    }

    // 7. Left & right walls (outside goal opening) + Goal detection
    const inGoalMouth = state.puck.y >= GOAL_TOP && state.puck.y <= GOAL_BOTTOM;
    if (!inGoalMouth) {
      if (state.puck.x < PUCK_RADIUS) {
        state.puck.x = PUCK_RADIUS;
        if (state.puck.vx < 0) {
          state.puck.vx = -state.puck.vx * WALL_RESTITUTION;
          if (!emittedWallHitThisTick) {
            emittedWallHitThisTick = true;
            events.push({
              kind: "wall_hit",
              x: PUCK_RADIUS,
              y: state.puck.y,
              speed: Math.round(Math.hypot(state.puck.vx, state.puck.vy)),
            });
          }
        }
      } else if (state.puck.x > ARENA_W - PUCK_RADIUS) {
        state.puck.x = ARENA_W - PUCK_RADIUS;
        if (state.puck.vx > 0) {
          state.puck.vx = -state.puck.vx * WALL_RESTITUTION;
          if (!emittedWallHitThisTick) {
            emittedWallHitThisTick = true;
            events.push({
              kind: "wall_hit",
              x: ARENA_W - PUCK_RADIUS,
              y: state.puck.y,
              speed: Math.round(Math.hypot(state.puck.vx, state.puck.vy)),
            });
          }
        }
      }
    } else {
      // Check full goal crossing
      if (state.puck.x < -PUCK_RADIUS * 0.4) {
        events.push({ kind: "goal", scorer: "p2", x: 0, y: state.puck.y });
        return events;
      }
      if (state.puck.x > ARENA_W + PUCK_RADIUS * 0.4) {
        events.push({ kind: "goal", scorer: "p1", x: ARENA_W, y: state.puck.y });
        return events;
      }
    }
  }

  // 8. Anti-stall auto-nudge (>3s near-zero speed, Lens A)
  const puckSpeed = clampPuckSpeed(state.puck);
  if (puckSpeed < STALL_SPEED_THRESHOLD) {
    state.stallMs += dtSec * 1000;
    if (state.stallMs >= STALL_TIMEOUT_MS) {
      state.stallMs = 0;
      let dirX: number;
      if (state.puck.x < 120) dirX = 1;
      else if (state.puck.x > ARENA_W - 120) dirX = -1;
      else if (score.p1 < score.p2) dirX = -1;
      else if (score.p2 < score.p1) dirX = 1;
      else dirX = state.stallParity % 2 === 0 ? -1 : 1;

      let dirY: number;
      if (state.puck.y < 100) dirY = 1;
      else if (state.puck.y > ARENA_H - 100) dirY = -1;
      else dirY = state.stallParity % 2 === 0 ? 1 : -1;

      state.stallParity += 1;
      state.puck.vx = dirX * MIN_SERVE_SPEED;
      state.puck.vy = dirY * 115;
      events.push({ kind: "stall_nudge", x: state.puck.x, y: state.puck.y });
    }
  } else {
    state.stallMs = 0;
  }

  return events;
}
