import {
  ARENA_H,
  ARENA_W,
  CORNER_BEVEL,
  DASH_COOLDOWN_MS,
  DASH_DURATION_MS,
  GOAL_BOTTOM,
  GOAL_TOP,
  MAX_PADDLE_SPEED,
  PADDLE_RADIUS,
  PUCK_RADIUS,
  type EmoteText,
} from "../shared/constants.js";
import type { GameEvent, Role, RoomSnapshot, SeatId } from "../shared/protocol.js";

const COLOR_BG = "#070B14";
const COLOR_ICE = "#0B1222";
const COLOR_P1 = "#00F0FF";
const COLOR_P2 = "#FF2E88";
const COLOR_PUCK = "#FFFFFF";

interface Spark {
  x: number;
  y: number;
  vx: number;
  vy: number;
  life: number;
  maxLife: number;
  color: string;
  size: number;
}

interface Shockwave {
  x: number;
  y: number;
  radius: number;
  maxRadius: number;
  life: number;
  maxLife: number;
  color: string;
  lineWidth: number;
}

interface FloatingEmote {
  seat: SeatId;
  text: EmoteText;
  life: number;
  maxLife: number;
}

interface TrailPoint {
  x: number;
  y: number;
}

function clampLocalPaddle(seat: SeatId, x: number, y: number): { x: number; y: number } {
  const minX = seat === "p1" ? PADDLE_RADIUS : ARENA_W / 2 + PADDLE_RADIUS;
  const maxX = seat === "p1" ? ARENA_W / 2 - PADDLE_RADIUS : ARENA_W - PADDLE_RADIUS;
  return {
    x: Math.max(minX, Math.min(maxX, x)),
    y: Math.max(PADDLE_RADIUS, Math.min(ARENA_H - PADDLE_RADIUS, y)),
  };
}

export class ArenaRenderer {
  private snapshot: RoomSnapshot | null = null;
  private snapshotReceivedAt = 0;
  private role: Role | null = null;
  private rttMs = 0;
  private serverClockOffsetMs = 0;

  // Predicted / smoothed display coordinates
  private drawPaddles = {
    p1: { x: 170, y: ARENA_H / 2 },
    p2: { x: ARENA_W - 170, y: ARENA_H / 2 },
  };
  private drawPuck = { x: ARENA_W / 2, y: ARENA_H / 2 };
  private puckTrail: TrailPoint[] = [];
  private lastPuckColor = COLOR_PUCK;

  // Local immediate input target for zero-lag own paddle prediction
  private localTarget: { x: number; y: number } | null = null;

  // Arcade micro-feedback (Lens B): 40ms hit-stop flash, directional sparks, 4px shake, shockwaves
  private hitStopFlashMs = 0;
  private hitStopColor = "#FFFFFF";
  private shakeAmp = 0;
  private goalBannerMs = 0;
  private goalBannerColor = COLOR_P1;
  private sparks: Spark[] = [];
  private shockwaves: Shockwave[] = [];
  private emotes: FloatingEmote[] = [];

  private attractTime = 0;

  setRole(role: Role | null): void {
    this.role = role;
    this.localTarget = null;
  }

  setRtt(rttMs: number): void {
    this.rttMs = rttMs;
  }

  setServerClockOffset(offsetMs: number): void {
    this.serverClockOffsetMs = offsetMs;
  }

  setLocalTarget(x: number, y: number): void {
    if (this.role !== "p1" && this.role !== "p2") return;
    this.localTarget = clampLocalPaddle(this.role, x, y);
  }

  applySnapshot(snap: RoomSnapshot): void {
    const prevPhase = this.snapshot?.phase ?? null;
    this.snapshot = snap;
    this.snapshotReceivedAt = performance.now();

    // Snap immediately on phase transitions or resets so there is no sliding across the court
    if (
      prevPhase === null ||
      prevPhase !== snap.phase ||
      snap.phase === "WAITING" ||
      snap.phase === "COUNTDOWN"
    ) {
      this.drawPaddles.p1.x = snap.paddles.p1.x;
      this.drawPaddles.p1.y = snap.paddles.p1.y;
      this.drawPaddles.p2.x = snap.paddles.p2.x;
      this.drawPaddles.p2.y = snap.paddles.p2.y;
      this.drawPuck.x = snap.puck.x;
      this.drawPuck.y = snap.puck.y;
      this.puckTrail = [];
    }
  }

  clearRoom(): void {
    this.snapshot = null;
    this.role = null;
    this.localTarget = null;
    this.puckTrail = [];
    this.sparks = [];
    this.shockwaves = [];
    this.emotes = [];
  }

  applyEvent(ev: GameEvent): void {
    switch (ev.kind) {
      case "paddle_hit": {
        const color = ev.seat === "p1" ? COLOR_P1 : COLOR_P2;
        this.lastPuckColor = color;
        const sparkCount = ev.isDash ? 26 : ev.speed > 550 ? 18 : 11;
        this.spawnDirectionalSparks(ev.x, ev.y, ev.nx, ev.ny, color, sparkCount, ev.isDash ? 540 : 340);
        this.shockwaves.push({
          x: ev.x,
          y: ev.y,
          radius: 14,
          maxRadius: ev.isDash ? 110 : 62,
          life: ev.isDash ? 0.28 : 0.18,
          maxLife: ev.isDash ? 0.28 : 0.18,
          color,
          lineWidth: ev.isDash ? 4 : 2.5,
        });
        if (ev.isDash || ev.speed > 620) {
          // Lens B: crisp 40ms hit-stop flash + 4px decaying micro screen shake
          this.hitStopFlashMs = 40;
          this.hitStopColor = color;
          this.shakeAmp = Math.max(this.shakeAmp, ev.isDash ? 4.5 : 3.2);
        }
        return;
      }
      case "wall_hit": {
        this.spawnDirectionalSparks(ev.x, ev.y, 0, 0, "#94A3B8", 8, 220);
        if (ev.speed > 750) {
          this.shakeAmp = Math.max(this.shakeAmp, 2.0);
        }
        return;
      }
      case "dash": {
        const color = ev.seat === "p1" ? COLOR_P1 : COLOR_P2;
        this.shockwaves.push({
          x: ev.x,
          y: ev.y,
          radius: PADDLE_RADIUS,
          maxRadius: PADDLE_RADIUS + 68,
          life: 0.26,
          maxLife: 0.26,
          color,
          lineWidth: 3.5,
        });
        return;
      }
      case "goal": {
        const color = ev.scorer === "p1" ? COLOR_P1 : COLOR_P2;
        this.goalBannerMs = 1100;
        this.goalBannerColor = color;
        this.hitStopFlashMs = 45;
        this.hitStopColor = color;
        this.shakeAmp = 7.5;
        this.spawnDirectionalSparks(ev.x, ev.y, ev.scorer === "p1" ? -1 : 1, 0, color, 38, 620);
        this.shockwaves.push({
          x: ev.x,
          y: ev.y,
          radius: 16,
          maxRadius: 280,
          life: 0.65,
          maxLife: 0.65,
          color,
          lineWidth: 6,
        });
        return;
      }
      case "stall_nudge": {
        this.shockwaves.push({
          x: ev.x,
          y: ev.y,
          radius: PUCK_RADIUS,
          maxRadius: 88,
          life: 0.35,
          maxLife: 0.35,
          color: "#FACC15",
          lineWidth: 3,
        });
        return;
      }
      case "emote": {
        this.emotes.push({
          seat: ev.seat,
          text: ev.emote,
          life: 2.1,
          maxLife: 2.1,
        });
        return;
      }
    }
  }

  private spawnDirectionalSparks(
    x: number,
    y: number,
    nx: number,
    ny: number,
    color: string,
    count: number,
    baseSpeed: number,
  ): void {
    const hasDir = Math.hypot(nx, ny) > 0.1;
    const baseAngle = hasDir ? Math.atan2(ny, nx) : 0;
    for (let i = 0; i < count; i++) {
      const spread = hasDir ? (Math.random() - 0.5) * 1.4 : Math.random() * Math.PI * 2;
      const angle = baseAngle + spread;
      const spd = baseSpeed * (0.45 + Math.random() * 0.75);
      const maxLife = 0.18 + Math.random() * 0.22;
      this.sparks.push({
        x,
        y,
        vx: Math.cos(angle) * spd,
        vy: Math.sin(angle) * spd,
        life: maxLife,
        maxLife,
        color: i % 3 === 0 ? "#FFFFFF" : color,
        size: 2 + Math.random() * 2.4,
      });
    }
  }

  render(ctx: CanvasRenderingContext2D, dtSec: number): void {
    const clampedDt = Math.min(0.05, Math.max(0.001, dtSec));
    this.attractTime += clampedDt;

    // Update FX timers
    if (this.hitStopFlashMs > 0) this.hitStopFlashMs = Math.max(0, this.hitStopFlashMs - clampedDt * 1000);
    if (this.goalBannerMs > 0) this.goalBannerMs = Math.max(0, this.goalBannerMs - clampedDt * 1000);
    if (this.shakeAmp > 0.05) {
      this.shakeAmp *= Math.exp(-clampedDt / 0.075);
    } else {
      this.shakeAmp = 0;
    }

    // Update sparks, shockwaves & emotes
    for (let i = this.sparks.length - 1; i >= 0; i--) {
      const s = this.sparks[i];
      s.life -= clampedDt;
      if (s.life <= 0) {
        this.sparks.splice(i, 1);
        continue;
      }
      s.x += s.vx * clampedDt;
      s.y += s.vy * clampedDt;
      s.vx *= Math.exp(-clampedDt * 5);
      s.vy *= Math.exp(-clampedDt * 5);
    }

    for (let i = this.shockwaves.length - 1; i >= 0; i--) {
      const sw = this.shockwaves[i];
      sw.life -= clampedDt;
      if (sw.life <= 0) {
        this.shockwaves.splice(i, 1);
        continue;
      }
      const p = 1 - sw.life / sw.maxLife;
      sw.radius = sw.maxRadius * (0.15 + 0.85 * (1 - Math.pow(1 - p, 2)));
    }

    for (let i = this.emotes.length - 1; i >= 0; i--) {
      this.emotes[i].life -= clampedDt;
      if (this.emotes[i].life <= 0) this.emotes.splice(i, 1);
    }

    this.updatePredictedEntities(clampedDt);

    // Draw frame
    ctx.save();
    ctx.fillStyle = COLOR_BG;
    ctx.fillRect(0, 0, ARENA_W, ARENA_H);

    if (this.shakeAmp > 0) {
      const sx = (Math.random() - 0.5) * 2 * this.shakeAmp;
      const sy = (Math.random() - 0.5) * 2 * this.shakeAmp;
      ctx.translate(sx, sy);
    }

    this.drawRink(ctx);
    this.drawHalfCourtCountdownGlow(ctx);
    this.drawShockwaves(ctx);
    this.drawPuckTrail(ctx);
    this.drawPaddle(ctx, "p1");
    this.drawPaddle(ctx, "p2");
    this.drawPuckEntity(ctx);
    this.drawSparks(ctx);
    this.drawCountdownAndAnchors(ctx);
    this.drawGoalBanner(ctx);
    this.drawEmotes(ctx);

    // 40ms subtle hit-stop flash overlay
    if (this.hitStopFlashMs > 0) {
      const alpha = (this.hitStopFlashMs / 45) * 0.16;
      ctx.fillStyle = this.hitStopColor;
      ctx.globalAlpha = alpha;
      ctx.fillRect(0, 0, ARENA_W, ARENA_H);
      ctx.globalAlpha = 1;
    }

    ctx.restore();
  }

  private updatePredictedEntities(dtSec: number): void {
    const snap = this.snapshot;
    if (!snap) {
      // Attract mode gentle idle animation in lobby
      const t = this.attractTime;
      this.drawPaddles.p1.x = 175 + Math.sin(t * 1.4) * 38;
      this.drawPaddles.p1.y = ARENA_H / 2 + Math.cos(t * 1.9) * 110;
      this.drawPaddles.p2.x = ARENA_W - 175 - Math.sin(t * 1.2) * 38;
      this.drawPaddles.p2.y = ARENA_H / 2 + Math.sin(t * 1.6) * 110;
      this.drawPuck.x = ARENA_W / 2 + Math.sin(t * 2.2) * 230;
      this.drawPuck.y = ARENA_H / 2 + Math.cos(t * 2.9) * 145;
      this.pushTrail(this.drawPuck.x, this.drawPuck.y);
      return;
    }

    const ageSec = Math.min(0.12, (performance.now() - this.snapshotReceivedAt) / 1000 + this.rttMs / 2000);
    const blend = 1 - Math.exp(-dtSec / 0.045);

    for (const seat of ["p1", "p2"] as const) {
      const sp = snap.paddles[seat];
      const dp = this.drawPaddles[seat];

      if (this.role === seat && this.localTarget && snap.phase === "PLAYING") {
        // Immediate local movement toward pointer/keys + gentle server reconciliation
        const dx = this.localTarget.x - dp.x;
        const dy = this.localTarget.y - dp.y;
        const dist = Math.hypot(dx, dy);
        const step = MAX_PADDLE_SPEED * 1.25 * dtSec;
        if (dist > step && dist > 1e-4) {
          dp.x += (dx / dist) * step;
          dp.y += (dy / dist) * step;
        } else {
          dp.x = this.localTarget.x;
          dp.y = this.localTarget.y;
        }
        // Reconcile toward server pose
        const err = Math.hypot(sp.x - dp.x, sp.y - dp.y);
        if (err > PADDLE_RADIUS * 2.1) {
          dp.x = sp.x;
          dp.y = sp.y;
        } else if (err > 4) {
          const corr = 1 - Math.exp(-dtSec / 0.1);
          dp.x += (sp.x - dp.x) * corr;
          dp.y += (sp.y - dp.y) * corr;
        }
      } else {
        // Remote paddle: project forward slightly & smooth
        const projX = sp.x + sp.vx * Math.min(0.06, ageSec);
        const projY = sp.y + sp.vy * Math.min(0.06, ageSec);
        const clamped = clampLocalPaddle(seat, projX, projY);
        const err = Math.hypot(clamped.x - dp.x, clamped.y - dp.y);
        if (err > PADDLE_RADIUS * 2.5) {
          dp.x = clamped.x;
          dp.y = clamped.y;
        } else {
          dp.x += (clamped.x - dp.x) * blend;
          dp.y += (clamped.y - dp.y) * blend;
        }
      }
    }

    // Shared puck: project forward slightly during PLAYING and smooth
    if (snap.phase === "PLAYING") {
      const lead = Math.min(0.045, ageSec);
      const targetX = Math.max(PUCK_RADIUS, Math.min(ARENA_W - PUCK_RADIUS, snap.puck.x + snap.puck.vx * lead));
      const targetY = Math.max(PUCK_RADIUS, Math.min(ARENA_H - PUCK_RADIUS, snap.puck.y + snap.puck.vy * lead));
      const err = Math.hypot(targetX - this.drawPuck.x, targetY - this.drawPuck.y);
      if (err > 120) {
        this.drawPuck.x = targetX;
        this.drawPuck.y = targetY;
      } else {
        const puckBlend = 1 - Math.exp(-dtSec / 0.032);
        this.drawPuck.x += (targetX - this.drawPuck.x) * puckBlend;
        this.drawPuck.y += (targetY - this.drawPuck.y) * puckBlend;
      }
      this.pushTrail(this.drawPuck.x, this.drawPuck.y);
    } else {
      this.drawPuck.x = snap.puck.x;
      this.drawPuck.y = snap.puck.y;
    }
  }

  private pushTrail(x: number, y: number): void {
    this.puckTrail.push({ x, y });
    if (this.puckTrail.length > 14) {
      this.puckTrail.shift();
    }
  }

  private drawRink(ctx: CanvasRenderingContext2D): void {
    // Ice floor gradient
    const grad = ctx.createRadialGradient(ARENA_W / 2, ARENA_H / 2, 40, ARENA_W / 2, ARENA_H / 2, ARENA_W * 0.65);
    grad.addColorStop(0, "#101B33");
    grad.addColorStop(1, COLOR_ICE);

    ctx.beginPath();
    ctx.moveTo(CORNER_BEVEL, 2);
    ctx.lineTo(ARENA_W - CORNER_BEVEL, 2);
    ctx.lineTo(ARENA_W - 2, CORNER_BEVEL);
    ctx.lineTo(ARENA_W - 2, ARENA_H - CORNER_BEVEL);
    ctx.lineTo(ARENA_W - CORNER_BEVEL, ARENA_H - 2);
    ctx.lineTo(CORNER_BEVEL, ARENA_H - 2);
    ctx.lineTo(2, ARENA_H - CORNER_BEVEL);
    ctx.lineTo(2, CORNER_BEVEL);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    // Subtle grid lines
    ctx.save();
    ctx.clip();
    ctx.strokeStyle = "rgba(148, 163, 184, 0.05)";
    ctx.lineWidth = 1;
    for (let x = 100; x < ARENA_W; x += 100) {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, ARENA_H);
      ctx.stroke();
    }
    for (let y = 100; y < ARENA_H; y += 100) {
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(ARENA_W, y);
      ctx.stroke();
    }
    ctx.restore();

    // Center line & face-off circle
    ctx.strokeStyle = "rgba(148, 163, 184, 0.22)";
    ctx.lineWidth = 2;
    ctx.setLineDash([10, 10]);
    ctx.beginPath();
    ctx.moveTo(ARENA_W / 2, 6);
    ctx.lineTo(ARENA_W / 2, ARENA_H - 6);
    ctx.stroke();
    ctx.setLineDash([]);

    ctx.beginPath();
    ctx.arc(ARENA_W / 2, ARENA_H / 2, 74, 0, Math.PI * 2);
    ctx.strokeStyle = "rgba(148, 163, 184, 0.22)";
    ctx.lineWidth = 2;
    ctx.stroke();

    // Goal creases (left P1 cyan, right P2 magenta)
    ctx.strokeStyle = "rgba(0, 240, 255, 0.28)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(0, ARENA_H / 2, GOAL_BOTTOM - ARENA_H / 2, -Math.PI / 2, Math.PI / 2);
    ctx.stroke();

    ctx.strokeStyle = "rgba(255, 46, 136, 0.28)";
    ctx.beginPath();
    ctx.arc(ARENA_W, ARENA_H / 2, GOAL_BOTTOM - ARENA_H / 2, Math.PI / 2, (Math.PI * 3) / 2);
    ctx.stroke();

    // Outer perimeter border with beveled corners
    ctx.strokeStyle = "rgba(148, 163, 184, 0.45)";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(CORNER_BEVEL, 2);
    ctx.lineTo(ARENA_W - CORNER_BEVEL, 2);
    ctx.lineTo(ARENA_W - 2, CORNER_BEVEL);
    ctx.lineTo(ARENA_W - 2, GOAL_TOP);
    ctx.moveTo(ARENA_W - 2, GOAL_BOTTOM);
    ctx.lineTo(ARENA_W - 2, ARENA_H - CORNER_BEVEL);
    ctx.lineTo(ARENA_W - CORNER_BEVEL, ARENA_H - 2);
    ctx.lineTo(CORNER_BEVEL, ARENA_H - 2);
    ctx.lineTo(2, ARENA_H - CORNER_BEVEL);
    ctx.lineTo(2, GOAL_BOTTOM);
    ctx.moveTo(2, GOAL_TOP);
    ctx.lineTo(2, CORNER_BEVEL);
    ctx.closePath();
    ctx.stroke();

    // Highlighted corner bevel bumpers
    ctx.strokeStyle = "rgba(226, 232, 240, 0.72)";
    ctx.lineWidth = 4;
    const drawBevel = (x1: number, y1: number, x2: number, y2: number) => {
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();
    };
    drawBevel(CORNER_BEVEL, 2, 2, CORNER_BEVEL);
    drawBevel(ARENA_W - CORNER_BEVEL, 2, ARENA_W - 2, CORNER_BEVEL);
    drawBevel(2, ARENA_H - CORNER_BEVEL, CORNER_BEVEL, ARENA_H - 2);
    drawBevel(ARENA_W - 2, ARENA_H - CORNER_BEVEL, ARENA_W - CORNER_BEVEL, ARENA_H - 2);

    // Neon goal mouths
    ctx.save();
    ctx.shadowBlur = 18;
    ctx.lineWidth = 7;

    ctx.strokeStyle = COLOR_P1;
    ctx.shadowColor = COLOR_P1;
    ctx.beginPath();
    ctx.moveTo(3, GOAL_TOP);
    ctx.lineTo(3, GOAL_BOTTOM);
    ctx.stroke();

    ctx.strokeStyle = COLOR_P2;
    ctx.shadowColor = COLOR_P2;
    ctx.beginPath();
    ctx.moveTo(ARENA_W - 3, GOAL_TOP);
    ctx.lineTo(ARENA_W - 3, GOAL_BOTTOM);
    ctx.stroke();
    ctx.restore();
  }

  /**
   * Lens B: During 3-2-1 countdown, softly glow the player's own half-court for instant spatial anchoring.
   */
  private drawHalfCourtCountdownGlow(ctx: CanvasRenderingContext2D): void {
    const snap = this.snapshot;
    if (!snap || snap.phase !== "COUNTDOWN") return;
    if (this.role !== "p1" && this.role !== "p2") return;

    const pulse = 0.08 + 0.06 * Math.sin(this.attractTime * 8);
    ctx.save();
    ctx.fillStyle = this.role === "p1" ? `rgba(0, 240, 255, ${pulse})` : `rgba(255, 46, 136, ${pulse})`;
    const x = this.role === "p1" ? 4 : ARENA_W / 2;
    ctx.fillRect(x, 4, ARENA_W / 2 - 4, ARENA_H - 8);
    ctx.restore();
  }

  private drawPuckTrail(ctx: CanvasRenderingContext2D): void {
    const len = this.puckTrail.length;
    if (len < 2) return;
    for (let i = 0; i < len - 1; i++) {
      const p = this.puckTrail[i];
      const ratio = (i + 1) / len;
      ctx.beginPath();
      ctx.arc(p.x, p.y, PUCK_RADIUS * ratio * 0.85, 0, Math.PI * 2);
      ctx.fillStyle = this.lastPuckColor;
      ctx.globalAlpha = ratio * 0.22;
      ctx.fill();
    }
    ctx.globalAlpha = 1;
  }

  private drawPaddle(ctx: CanvasRenderingContext2D, seat: SeatId): void {
    const pos = this.drawPaddles[seat];
    const color = seat === "p1" ? COLOR_P1 : COLOR_P2;
    const sp = this.snapshot?.paddles[seat];
    const now = this.snapshot?.serverTime ?? Date.now();

    const isDashing = sp ? now < sp.dashActiveUntil : false;
    const cdRemain = sp ? Math.max(0, sp.dashReadyAt - now) : 0;
    const charge = sp ? Math.max(0, Math.min(1, 1 - cdRemain / DASH_COOLDOWN_MS)) : 1;

    ctx.save();

    // Outer Pulse Dash charge arc
    ctx.beginPath();
    ctx.arc(pos.x, pos.y, PADDLE_RADIUS + 8, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * charge);
    ctx.strokeStyle = isDashing ? "#FFFFFF" : color;
    ctx.globalAlpha = charge >= 0.99 ? 0.88 : 0.45;
    ctx.lineWidth = isDashing ? 4.5 : 3;
    ctx.stroke();
    ctx.globalAlpha = 1;

    // Paddle body glow
    ctx.shadowColor = color;
    ctx.shadowBlur = isDashing ? 28 : 16;

    const bodyGrad = ctx.createRadialGradient(pos.x - 8, pos.y - 8, 4, pos.x, pos.y, PADDLE_RADIUS);
    bodyGrad.addColorStop(0, isDashing ? "#FFFFFF" : "#1E293B");
    bodyGrad.addColorStop(0.7, "#0F172A");
    bodyGrad.addColorStop(1, color);

    ctx.beginPath();
    ctx.arc(pos.x, pos.y, PADDLE_RADIUS, 0, Math.PI * 2);
    ctx.fillStyle = bodyGrad;
    ctx.fill();
    ctx.lineWidth = 3.5;
    ctx.strokeStyle = isDashing ? "#FFFFFF" : color;
    ctx.stroke();

    // Inner tactile striker ring
    ctx.shadowBlur = 0;
    ctx.beginPath();
    ctx.arc(pos.x, pos.y, PADDLE_RADIUS * 0.45, 0, Math.PI * 2);
    ctx.strokeStyle = color;
    ctx.globalAlpha = 0.85;
    ctx.lineWidth = 2.5;
    ctx.stroke();

    // Subtle dash pulse ring when fully charged
    if (charge >= 0.99 && !isDashing && this.snapshot?.phase === "PLAYING") {
      const pulseR = PADDLE_RADIUS + 11 + Math.sin(this.attractTime * 6) * 2;
      ctx.beginPath();
      ctx.arc(pos.x, pos.y, pulseR, 0, Math.PI * 2);
      ctx.strokeStyle = color;
      ctx.globalAlpha = 0.25;
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }

    ctx.restore();
  }

  private drawPuckEntity(ctx: CanvasRenderingContext2D): void {
    const { x, y } = this.drawPuck;
    ctx.save();
    ctx.shadowColor = COLOR_PUCK;
    ctx.shadowBlur = 18;
    ctx.beginPath();
    ctx.arc(x, y, PUCK_RADIUS, 0, Math.PI * 2);
    ctx.fillStyle = COLOR_PUCK;
    ctx.fill();

    ctx.shadowBlur = 0;
    ctx.beginPath();
    ctx.arc(x, y, PUCK_RADIUS * 0.52, 0, Math.PI * 2);
    ctx.strokeStyle = this.lastPuckColor;
    ctx.lineWidth = 2.5;
    ctx.stroke();
    ctx.restore();
  }

  private drawSparks(ctx: CanvasRenderingContext2D): void {
    for (const s of this.sparks) {
      const alpha = Math.max(0, s.life / s.maxLife);
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.fillStyle = s.color;
      ctx.beginPath();
      ctx.arc(s.x, s.y, s.size, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
  }

  private drawShockwaves(ctx: CanvasRenderingContext2D): void {
    for (const sw of this.shockwaves) {
      const alpha = Math.max(0, sw.life / sw.maxLife);
      ctx.save();
      ctx.globalAlpha = alpha * 0.85;
      ctx.strokeStyle = sw.color;
      ctx.lineWidth = sw.lineWidth * alpha;
      ctx.beginPath();
      ctx.arc(sw.x, sw.y, sw.radius, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }
  }

  /**
   * Lens B: Render 3-2-1 synchronized countdown + pulsing "YOU (P1/P2)" anchor badge above own paddle.
   */
  private drawCountdownAndAnchors(ctx: CanvasRenderingContext2D): void {
    const snap = this.snapshot;
    if (!snap || snap.phase !== "COUNTDOWN" || !snap.countdownEndsAt) return;

    const remainMs = Math.max(0, snap.countdownEndsAt - (Date.now() + this.serverClockOffsetMs));
    const num = Math.max(1, Math.ceil(remainMs / 1000));

    // Big central countdown numeral
    ctx.save();
    ctx.font = "900 104px Inter, system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.shadowColor = "#00F0FF";
    ctx.shadowBlur = 24;
    ctx.fillStyle = "#F8FAFC";
    ctx.fillText(String(num), ARENA_W / 2, ARENA_H / 2 - 12);

    ctx.shadowBlur = 0;
    ctx.font = "600 18px Inter, system-ui, sans-serif";
    ctx.fillStyle = "#94A3B8";
    ctx.fillText("准备开球 · GET READY", ARENA_W / 2, ARENA_H / 2 + 54);

    // Pulsing YOU (P1/P2) badge above player's own paddle
    if (this.role === "p1" || this.role === "p2") {
      const p = this.drawPaddles[this.role];
      const color = this.role === "p1" ? COLOR_P1 : COLOR_P2;
      const bob = Math.sin(this.attractTime * 10) * 5;
      const label = this.role === "p1" ? "YOU (P1)" : "YOU (P2)";
      const badgeY = p.y - PADDLE_RADIUS - 34 + bob;

      ctx.fillStyle = "rgba(7, 11, 20, 0.88)";
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.roundRect(p.x - 54, badgeY - 16, 108, 30, 999);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = color;
      ctx.font = "800 14px Inter, system-ui, sans-serif";
      ctx.fillText(label, p.x, badgeY - 1);
    }
    ctx.restore();
  }

  private drawGoalBanner(ctx: CanvasRenderingContext2D): void {
    if (this.goalBannerMs <= 0) return;
    const alpha = Math.min(1, this.goalBannerMs / 350);
    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.font = "900 72px Inter, system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.shadowColor = this.goalBannerColor;
    ctx.shadowBlur = 28;
    ctx.fillStyle = "#FFFFFF";
    ctx.fillText("GOAL!", ARENA_W / 2, ARENA_H / 2);
    ctx.restore();
  }

  private drawEmotes(ctx: CanvasRenderingContext2D): void {
    for (const em of this.emotes) {
      const progress = 1 - em.life / em.maxLife;
      const alpha = progress < 0.15 ? progress / 0.15 : Math.max(0, 1 - (progress - 0.65) / 0.35);
      const x = em.seat === "p1" ? 165 : ARENA_W - 165;
      const y = 92 - progress * 42;
      const color = em.seat === "p1" ? COLOR_P1 : COLOR_P2;

      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.fillStyle = "rgba(15, 23, 42, 0.9)";
      ctx.strokeStyle = color;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.roundRect(x - 46, y - 18, 92, 34, 999);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = "#F8FAFC";
      ctx.font = "700 15px Inter, system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(em.text, x, y - 1);
      ctx.restore();
    }
  }
}

export { DASH_DURATION_MS };
