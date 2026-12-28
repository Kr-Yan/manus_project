import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ALLOWED_EMOTES,
  ARENA_H,
  ARENA_W,
  MAX_PADDLE_SPEED,
  type EmoteText,
} from "../shared/constants.js";
import type { GameEvent, Role, RoomSnapshot } from "../shared/protocol.js";
import { arcadeAudio } from "./audio.js";
import { GameNetClient, type ConnectionStatus, type SyncPhase } from "./net.js";
import { ArenaRenderer } from "./renderer.js";

declare global {
  interface Window {
    __NEON_PUCK_DEBUG__?: () => {
      status: ConnectionStatus;
      syncPhase: SyncPhase;
      roomCode: string | null;
      role: Role | null;
      rttMs: number;
      serverClockOffsetMs: number;
      snapshot: RoomSnapshot | null;
    };
  }
}

function getRoomFromQuery(): string {
  try {
    const params = new URLSearchParams(window.location.search);
    return (params.get("room") ?? "").trim().toUpperCase().slice(0, 6);
  } catch {
    return "";
  }
}

export function App() {
  const [status, setStatus] = useState<ConnectionStatus>("connecting");
  const [rttMs, setRttMs] = useState<number>(0);
  const [serverClockOffsetMs, setServerClockOffsetMs] = useState<number>(0);
  const [nickname, setNickname] = useState<string>("");
  const [joinCode, setJoinCode] = useState<string>(() => getRoomFromQuery());
  const [roomCode, setRoomCode] = useState<string | null>(null);
  const [role, setRole] = useState<Role | null>(null);
  const [snapshot, setSnapshot] = useState<RoomSnapshot | null>(null);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const [copied, setCopied] = useState<boolean>(false);
  const [muted, setMuted] = useState<boolean>(false);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const rendererRef = useRef<ArenaRenderer>(new ArenaRenderer());
  const netRef = useRef<GameNetClient | null>(null);

  const roleRef = useRef<Role | null>(null);
  const snapshotRef = useRef<RoomSnapshot | null>(null);
  const statusRef = useRef<ConnectionStatus>("connecting");
  const roomCodeRef = useRef<string | null>(null);
  const rttRef = useRef<number>(0);

  // Input state for keyboard + pointer
  const keysRef = useRef<Set<string>>(new Set());
  const pointerTargetRef = useRef<{ x: number; y: number } | null>(null);
  const lastSentInputAtRef = useRef<number>(0);
  const lastCountdownSecRef = useRef<number>(0);

  useEffect(() => {
    roleRef.current = role;
    rendererRef.current.setRole(role);
  }, [role]);

  useEffect(() => {
    snapshotRef.current = snapshot;
  }, [snapshot]);

  useEffect(() => {
    statusRef.current = status;
  }, [status]);

  useEffect(() => {
    roomCodeRef.current = roomCode;
  }, [roomCode]);

  useEffect(() => {
    rttRef.current = rttMs;
    rendererRef.current.setRtt(rttMs);
  }, [rttMs]);

  // Read-only debug inspector for Playwright E2E synchronization assertions
  useEffect(() => {
    window.__NEON_PUCK_DEBUG__ = () => ({
      status: statusRef.current,
      syncPhase:
        netRef.current?.getSyncPhase() ??
        (statusRef.current === "connected" ? "live" : statusRef.current),
      roomCode: roomCodeRef.current,
      role: roleRef.current,
      rttMs: rttRef.current,
      serverClockOffsetMs: netRef.current?.getServerClockOffsetMs() ?? 0,
      snapshot: snapshotRef.current,
    });
    return () => {
      delete window.__NEON_PUCK_DEBUG__;
    };
  }, []);

  // Periodic UI clock for countdown & disconnect grace seconds
  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 250);
    return () => window.clearInterval(id);
  }, []);

  // Initialize WebSocket client
  useEffect(() => {
    const net = new GameNetClient({
      onStatusChange: (next) => setStatus(next),
      onRttChange: (rtt) => setRttMs(rtt),
      onClockOffsetChange: (offsetMs) => {
        setServerClockOffsetMs(offsetMs);
        rendererRef.current.setServerClockOffset(offsetMs);
      },
      onRoomJoined: (code, assignedRole, _nick, _resumed) => {
        setErrorBanner(null);
        setRoomCode(code);
        setRole(assignedRole);
        // Sync shareable room URL without storing resumeToken in URL
        try {
          const url = new URL(window.location.href);
          url.searchParams.set("room", code);
          window.history.replaceState(null, "", url.toString());
        } catch {
          // ignore
        }
      },
      onRoomLeft: (reason) => {
        setRoomCode(null);
        setRole(null);
        setSnapshot(null);
        rendererRef.current.clearRoom();
        if (reason === "ROOM_IDLE_EXPIRED" || reason === "SERVER_SHUTDOWN") {
          setErrorBanner("房间已超时关闭或服务已重启，已返回大厅");
        }
        try {
          const url = new URL(window.location.href);
          url.searchParams.delete("room");
          window.history.replaceState(null, "", url.toString());
        } catch {
          // ignore
        }
      },
      onSnapshot: (snap) => {
        setSnapshot(snap);
        rendererRef.current.applySnapshot(snap);
        if (snap.phase === "COUNTDOWN" && snap.countdownEndsAt) {
          const serverNow = netRef.current ? netRef.current.getServerNowMs() : Date.now();
          const sec = Math.max(1, Math.ceil((snap.countdownEndsAt - serverNow) / 1000));
          if (sec !== lastCountdownSecRef.current) {
            lastCountdownSecRef.current = sec;
            arcadeAudio.playCountdown(false);
          }
        } else if (snap.phase === "PLAYING" && lastCountdownSecRef.current !== 0) {
          lastCountdownSecRef.current = 0;
          arcadeAudio.playCountdown(true);
        }
      },
      onEvent: (ev: GameEvent) => {
        rendererRef.current.applyEvent(ev);
        if (ev.kind === "paddle_hit") {
          arcadeAudio.playPaddleHit(ev.speed, ev.isDash);
        } else if (ev.kind === "wall_hit") {
          arcadeAudio.playWallHit(ev.speed);
        } else if (ev.kind === "dash") {
          arcadeAudio.playDash();
        } else if (ev.kind === "goal") {
          arcadeAudio.playGoal(ev.scorer === roleRef.current);
        } else if (ev.kind === "emote") {
          arcadeAudio.playEmote();
        }
      },
      onError: (_code, message) => {
        setErrorBanner(message);
      },
    });
    netRef.current = net;
    net.connect();

    return () => {
      net.destroy();
      netRef.current = null;
    };
  }, []);

  const triggerDash = useCallback(() => {
    const r = roleRef.current;
    const snap = snapshotRef.current;
    if ((r !== "p1" && r !== "p2") || !snap || snap.phase !== "PLAYING") return;
    const cur = pointerTargetRef.current ?? { x: snap.paddles[r].x, y: snap.paddles[r].y };
    netRef.current?.sendInput(cur.x, cur.y, true);
  }, []);

  // Keyboard controls (WASD / Arrow keys + Space for Dash + 1-4 for Emotes)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) return;

      const k = e.key.toLowerCase();
      if (["w", "a", "s", "d", "arrowup", "arrowdown", "arrowleft", "arrowright"].includes(k)) {
        e.preventDefault();
        keysRef.current.add(k);
      } else if (e.code === "Space") {
        e.preventDefault();
        triggerDash();
      } else if (k === "1" || k === "2" || k === "3" || k === "4") {
        const idx = Number(k) - 1;
        const emote = ALLOWED_EMOTES[idx];
        if (emote && (roleRef.current === "p1" || roleRef.current === "p2")) {
          netRef.current?.sendEmote(emote);
        }
      }
    };
    const onKeyUp = (e: KeyboardEvent) => {
      keysRef.current.delete(e.key.toLowerCase());
    };
    window.addEventListener("keydown", onKeyDown);
    window.addEventListener("keyup", onKeyUp);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("keyup", onKeyUp);
    };
  }, [triggerDash]);

  // 60 FPS Canvas render + throttled input loop (30-60Hz, immediate on change)
  useEffect(() => {
    let rafId = 0;
    let lastTime = performance.now();

    const frame = (now: number) => {
      const dtSec = Math.min(0.05, Math.max(0.001, (now - lastTime) / 1000));
      lastTime = now;

      // Apply keyboard movement if any directional key is held
      const r = roleRef.current;
      const snap = snapshotRef.current;
      if ((r === "p1" || r === "p2") && snap && (snap.phase === "PLAYING" || snap.phase === "COUNTDOWN")) {
        const keys = keysRef.current;
        let dx = 0;
        let dy = 0;
        if (keys.has("w") || keys.has("arrowup")) dy -= 1;
        if (keys.has("s") || keys.has("arrowdown")) dy += 1;
        if (keys.has("a") || keys.has("arrowleft")) dx -= 1;
        if (keys.has("d") || keys.has("arrowright")) dx += 1;

        if (dx !== 0 || dy !== 0) {
          const len = Math.hypot(dx, dy);
          const base = pointerTargetRef.current ?? { x: snap.paddles[r].x, y: snap.paddles[r].y };
          const nx = Math.max(0, Math.min(ARENA_W, base.x + (dx / len) * MAX_PADDLE_SPEED * dtSec));
          const ny = Math.max(0, Math.min(ARENA_H, base.y + (dy / len) * MAX_PADDLE_SPEED * dtSec));
          pointerTargetRef.current = { x: nx, y: ny };
          rendererRef.current.setLocalTarget(nx, ny);
        }

        if (pointerTargetRef.current && now - lastSentInputAtRef.current >= 22) {
          lastSentInputAtRef.current = now;
          netRef.current?.sendInput(pointerTargetRef.current.x, pointerTargetRef.current.y, false);
        }
      }

      const canvas = canvasRef.current;
      if (canvas) {
        const ctx = canvas.getContext("2d");
        if (ctx) {
          rendererRef.current.render(ctx, dtSec);
        }
      }
      rafId = window.requestAnimationFrame(frame);
    };

    rafId = window.requestAnimationFrame(frame);
    return () => window.cancelAnimationFrame(rafId);
  }, []);

  const mapPointerToArena = (e: React.PointerEvent<HTMLCanvasElement>): { x: number; y: number } => {
    const rect = e.currentTarget.getBoundingClientRect();
    const x = ((e.clientX - rect.left) / Math.max(1, rect.width)) * ARENA_W;
    const y = ((e.clientY - rect.top) / Math.max(1, rect.height)) * ARENA_H;
    return { x, y };
  };

  const onCanvasPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const r = roleRef.current;
    if (r !== "p1" && r !== "p2") return;
    const pos = mapPointerToArena(e);
    pointerTargetRef.current = pos;
    rendererRef.current.setLocalTarget(pos.x, pos.y);
    const now = performance.now();
    if (now - lastSentInputAtRef.current >= 20) {
      lastSentInputAtRef.current = now;
      netRef.current?.sendInput(pos.x, pos.y, false);
    }
  };

  const onCanvasPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const r = roleRef.current;
    if (r !== "p1" && r !== "p2") return;
    const pos = mapPointerToArena(e);
    pointerTargetRef.current = pos;
    rendererRef.current.setLocalTarget(pos.x, pos.y);
    // Mouse primary click triggers Pulse Dash immediately (touch uses dedicated Dash button)
    const isMouseDash = e.pointerType === "mouse" && e.button === 0;
    netRef.current?.sendInput(pos.x, pos.y, isMouseDash);
  };

  const copyInviteLink = async () => {
    if (!roomCode) return;
    const url = `${window.location.origin}/?room=${roomCode}`;
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1800);
    } catch {
      setErrorBanner(`邀请链接：${url}`);
    }
  };

  const handleJoinSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = joinCode.trim().toUpperCase();
    if (cleaned.length !== 6) {
      setErrorBanner("请输入 6 位有效房间码");
      return;
    }
    setErrorBanner(null);
    netRef.current?.joinRoom(cleaned, nickname, true);
  };

  const handleSendEmote = (emote: EmoteText) => {
    netRef.current?.sendEmote(emote);
  };

  const syncPhase: SyncPhase = netRef.current
    ? netRef.current.getSyncPhase(nowMs)
    : status === "connected"
      ? "live"
      : status;
  const statusDotClass =
    syncPhase === "live"
      ? "ok"
      : syncPhase === "connecting" ||
          syncPhase === "reconnecting" ||
          syncPhase === "resuming" ||
          syncPhase === "stale"
        ? "warn"
        : "danger";
  const statusLabel =
    syncPhase === "live"
      ? `${rttMs > 0 ? `${rttMs}ms` : "--"} · 60Hz 权威`
      : syncPhase === "resuming"
        ? "恢复房间中…"
        : syncPhase === "stale"
          ? "快照同步延迟…"
          : syncPhase === "reconnecting"
            ? "重连中…"
            : syncPhase === "connecting"
              ? "连接中…"
              : "已断开";

  const alignedNowMs = nowMs + serverClockOffsetMs;
  const disconnectRemainSec =
    snapshot?.disconnectGraceEndsAt
      ? Math.max(0, Math.ceil((snapshot.disconnectGraceEndsAt - alignedNowMs) / 1000))
      : 0;

  const isPlayer = role === "p1" || role === "p2";
  const selfRematchReady =
    role === "p1"
      ? Boolean(snapshot?.players.p1?.rematchReady)
      : role === "p2"
        ? Boolean(snapshot?.players.p2?.rematchReady)
        : false;
  const oppRematchReady =
    role === "p1"
      ? Boolean(snapshot?.players.p2?.rematchReady)
      : role === "p2"
        ? Boolean(snapshot?.players.p1?.rematchReady)
        : false;
  const oppConnected =
    role === "p1"
      ? Boolean(snapshot?.players.p2?.connected)
      : role === "p2"
        ? Boolean(snapshot?.players.p1?.connected)
        : false;

  const stageElement = (
    <div>
      <div className="stage-wrap" data-testid="arena-stage">
        <canvas
          ref={canvasRef}
          width={ARENA_W}
          height={ARENA_H}
          onPointerMove={onCanvasPointerMove}
          onPointerDown={onCanvasPointerDown}
        />

        {/* Waiting Room Overlay */}
        {roomCode && snapshot?.phase === "WAITING" && (
          <div className="overlay" data-testid="waiting-overlay">
            <div className="overlay-card">
              <div style={{ fontSize: 13, color: "var(--muted)", fontWeight: 600 }}>
                等待真人对手加入 · WAITING FOR OPPONENT
              </div>
              <div className="room-code-big" data-testid="room-code-display">
                {roomCode}
              </div>
              <p className="sub">将上方 6 位房间码或邀请链接发给好友，对方打开即可立即开战。</p>
              <div style={{ display: "flex", gap: 8, justifyContent: "center", flexWrap: "wrap" }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  data-testid="copy-invite-btn"
                  onClick={copyInviteLink}
                >
                  {copied ? "已复制链接 ✓" : "复制邀请链接"}
                </button>
                <button
                  type="button"
                  className="btn btn-ghost"
                  data-testid="cancel-wait-btn"
                  onClick={() => netRef.current?.leaveRoom()}
                >
                  取消等待
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Opponent Disconnect Grace Pause Overlay */}
        {roomCode && snapshot?.phase === "PAUSED_DISCONNECT" && (
          <div className="overlay" data-testid="disconnect-overlay">
            <div className="overlay-card">
              <div style={{ fontSize: 16, fontWeight: 800, color: "var(--warn)" }}>
                对手意外掉线 · 对局暂停
              </div>
              <div style={{ fontSize: 36, fontWeight: 900, fontVariantNumeric: "tabular-nums" }}>
                {disconnectRemainSec}s
              </div>
              <p className="sub">
                已保留对手原位席位，等待其在宽限期内自动重连；超时后将自动判胜。
              </p>
            </div>
          </div>
        )}

        {/* Reconnecting Local Overlay */}
        {roomCode && status === "reconnecting" && (
          <div className="overlay" data-testid="reconnecting-overlay">
            <div className="overlay-card">
              <div style={{ fontSize: 16, fontWeight: 800, color: "var(--warn)" }}>
                网络连接中断，正在恢复席位…
              </div>
              <p className="sub">系统正凭会话令牌自动重连房间 #{roomCode}</p>
            </div>
          </div>
        )}

        {/* Match Finished & Rematch Overlay */}
        {roomCode && snapshot?.phase === "FINISHED" && (
          <div className="overlay" data-testid="finished-overlay">
            <div className="overlay-card">
              <div
                style={{
                  fontSize: 13,
                  fontWeight: 700,
                  letterSpacing: "0.1em",
                  color:
                    snapshot.winner === "p1"
                      ? "var(--p1)"
                      : snapshot.winner === "p2"
                        ? "var(--p2)"
                        : "var(--muted)",
                }}
              >
                {snapshot.winReason === "forfeit" ? "对手离场 / 掉线判胜" : "对局结束 · MATCH COMPLETE"}
              </div>
              <h2 style={{ fontSize: 28, fontWeight: 900 }}>
                {!isPlayer
                  ? `${snapshot.winner === "p1" ? snapshot.players.p1?.name ?? "P1" : snapshot.players.p2?.name ?? "P2"} 获胜`
                  : snapshot.winner === role
                    ? "VICTORY · 你赢了！"
                    : "DEFEAT · 惜败一局"}
              </h2>
              <div style={{ fontSize: 24, fontWeight: 900, fontVariantNumeric: "tabular-nums" }}>
                <span style={{ color: "var(--p1)" }}>{snapshot.score.p1}</span>
                <span style={{ margin: "0 10px", color: "var(--muted)" }}>:</span>
                <span style={{ color: "var(--p2)" }}>{snapshot.score.p2}</span>
              </div>
              <div className="stats-grid">
                <div className="stat-box">
                  <div className="stat-val">{snapshot.stats.maxPuckSpeed}</div>
                  <div className="stat-lbl">最高球速</div>
                </div>
                <div className="stat-box">
                  <div className="stat-val">
                    {snapshot.stats.p1DashHits + snapshot.stats.p2DashHits}
                  </div>
                  <div className="stat-lbl">脉冲命中</div>
                </div>
                <div className="stat-box">
                  <div className="stat-val">{snapshot.stats.rallyCount}</div>
                  <div className="stat-lbl">总撞击数</div>
                </div>
              </div>
              <div style={{ display: "flex", gap: 8, justifyContent: "center", marginTop: 4 }}>
                {isPlayer && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    data-testid="rematch-btn"
                    disabled={!oppConnected || selfRematchReady}
                    onClick={() => netRef.current?.sendRematch()}
                  >
                    {!oppConnected
                      ? "对手已离开"
                      : selfRematchReady
                        ? "已准备 (1/2) 等待对手…"
                        : oppRematchReady
                          ? "对手已邀战 · 再来一局!"
                          : "再来一局 (Rematch)"}
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-ghost"
                  data-testid="back-lobby-btn"
                  onClick={() => netRef.current?.leaveRoom()}
                >
                  返回大厅
                </button>
              </div>
            </div>
          </div>
        )}
      </div>

      <div className="rule-strip">
        <span>操控：鼠标移动 / WASD 控拍 · 左键 / 空格「脉冲急推」(1.8s CD)</span>
        <span>
          {snapshot ? `赛制：先得 ${snapshot.winScore} 分获胜 · 观战 ${snapshot.spectatorCount} 人` : "3 秒上手 · 先得 5 分获胜 · 真人实时物理对抗"}
        </span>
      </div>
    </div>
  );

  return (
    <div className="app-shell">
      {/* Top Bar / Match HUD */}
      <header className="top-bar">
        <div className="brand">
          <span className="brand-title">NEON PUCK</span>
          <span className="badge" data-testid="conn-badge">
            <span className={`dot ${statusDotClass}`} />
            {statusLabel}
          </span>
        </div>

        {roomCode && snapshot && (
          <div className="scoreboard" data-testid="scoreboard">
            <div className="score-side">
              <span className="player-name p1">
                {snapshot.players.p1?.name ?? "等待 P1"}
                {role === "p1" ? " (你)" : ""}
              </span>
              <span className="score-num" style={{ color: "var(--p1)" }} data-testid="score-p1">
                {snapshot.score.p1}
              </span>
            </div>
            <span className="score-sep">VS · FT{snapshot.winScore}</span>
            <div className="score-side">
              <span className="score-num" style={{ color: "var(--p2)" }} data-testid="score-p2">
                {snapshot.score.p2}
              </span>
              <span className="player-name p2">
                {snapshot.players.p2?.name ?? "等待 P2"}
                {role === "p2" ? " (你)" : ""}
              </span>
            </div>
          </div>
        )}

        <div className="hud-actions">
          {roomCode && (
            <button type="button" className="btn btn-ghost" onClick={copyInviteLink} data-testid="hud-room-code">
              #{roomCode} {copied ? "✓" : "复制"}
            </button>
          )}
          {role === "spectator" && (
            <span className="badge" style={{ color: "var(--warn)" }} data-testid="spectator-badge">
              观战模式 · 只读
            </span>
          )}
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => setMuted(arcadeAudio.toggleMute())}
          >
            {muted ? "静音中" : "音效开"}
          </button>
          {roomCode && (
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => netRef.current?.leaveRoom()}
              data-testid="leave-btn"
            >
              离开房间
            </button>
          )}
        </div>
      </header>

      {/* Non-blocking Error Banner */}
      {errorBanner && (
        <div className="error-banner" role="alert" data-testid="error-banner">
          <span>{errorBanner}</span>
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => setErrorBanner(null)}
            style={{ padding: "4px 10px" }}
          >
            关闭
          </button>
        </div>
      )}

      {/* Lobby View vs Active Room View */}
      {!roomCode ? (
        <main className="lobby-grid">
          {stageElement}

          <section className="card" data-testid="lobby-card">
            <div>
              <h2>即时双人霓虹气垫球</h2>
              <p className="sub">
                零登录、真联机、服务端 60Hz 权威物理裁决。一键匹配在线玩家，或创建房间发链接约战好友。
              </p>
            </div>

            <div>
              <label className="field-label" htmlFor="nickname-input">
                你的昵称（可选，最多 16 字）
              </label>
              <input
                id="nickname-input"
                data-testid="nickname-input"
                className="input"
                type="text"
                maxLength={16}
                placeholder="例如：NeonAce（留空自动生成）"
                value={nickname}
                onChange={(e) => setNickname(e.target.value)}
              />
            </div>

            <button
              type="button"
              className="btn btn-primary"
              data-testid="quick-match-btn"
              disabled={status !== "connected"}
              onClick={() => {
                setErrorBanner(null);
                netRef.current?.quickMatch(nickname);
              }}
            >
              一键快速匹配（Quick Match）
            </button>

            <button
              type="button"
              className="btn btn-accent"
              data-testid="create-room-btn"
              disabled={status !== "connected"}
              onClick={() => {
                setErrorBanner(null);
                netRef.current?.createRoom(nickname);
              }}
            >
              创建私密房间（生成邀请码）
            </button>

            <div className="divider">或通过 6 位房间码加入 / 观战</div>

            <form className="join-row" onSubmit={handleJoinSubmit}>
              <input
                data-testid="join-code-input"
                className="input code"
                type="text"
                maxLength={6}
                placeholder="6位码"
                value={joinCode}
                onChange={(e) => setJoinCode(e.target.value.toUpperCase())}
              />
              <button
                type="submit"
                className="btn"
                data-testid="join-room-btn"
                disabled={status !== "connected"}
                style={{ whiteSpace: "nowrap" }}
              >
                加入房间
              </button>
            </form>
          </section>
        </main>
      ) : (
        <main className="match-stage" style={{ display: "flex", flexDirection: "column", gap: 10 }}>
          {stageElement}

          <div className="controls-bar">
            <div className="emote-group">
              <span style={{ fontSize: 12, color: "var(--muted)", marginRight: 4 }}>快捷互动：</span>
              {ALLOWED_EMOTES.map((em, idx) => (
                <button
                  key={em}
                  type="button"
                  className="btn btn-ghost"
                  disabled={!isPlayer}
                  onClick={() => handleSendEmote(em)}
                >
                  [{idx + 1}] {em}
                </button>
              ))}
            </div>

            {isPlayer && (
              <button
                type="button"
                className="btn btn-primary"
                data-testid="dash-btn"
                onClick={triggerDash}
                style={{ padding: "8px 18px" }}
              >
                ⚡ 脉冲急推 (Space)
              </button>
            )}
          </div>
        </main>
      )}
    </div>
  );
}
