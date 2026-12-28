import {
  type DataChannelFrame,
  ICE_FALLBACK_TIMEOUT_MS,
  MAX_DC_FRAME_BYTES,
  MAX_PENDING_ICE,
} from "@shared/protocol";
import { CipherError, utf8ByteLength } from "@/lib/crypto";

export const RTC_CONFIG: RTCConfiguration = {
  iceServers: [
    { urls: "stun:stun.l.google.com:19302" },
    { urls: "stun:stun1.l.google.com:19302" },
  ],
};

export function makeLocalId(prefix: string): string {
  const bytes = new Uint8Array(4);
  globalThis.crypto.getRandomValues(bytes);
  let hex = "";
  for (let i = 0; i < bytes.length; i++) hex += bytes[i].toString(16).padStart(2, "0");
  return `${prefix}_${hex}`;
}

/**
 * (P1 / B11) Validates raw DataChannel frame UTF-8 byte length (<= 16384B)
 * strictly BEFORE calling JSON.parse, preventing oversized frame allocation DoS.
 */
export function parseDataChannelFrame(raw: unknown): DataChannelFrame {
  if (typeof raw !== "string") {
    throw new CipherError(
      "INVALID_FRAME",
      "DataChannel 仅接受 UTF-8 JSON 文本帧，已拒绝二进制或非文本帧"
    );
  }
  const byteLen = utf8ByteLength(raw);
  if (byteLen === 0 || byteLen > MAX_DC_FRAME_BYTES) {
    throw new CipherError(
      "MESSAGE_TOO_LARGE",
      `DataChannel 原始帧体积超过安全上限（最大 ${MAX_DC_FRAME_BYTES} 字节，收到 ${byteLen} 字节），已在 JSON 解析前拦截`
    );
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    throw new CipherError("INVALID_FRAME", "收到畸形 DataChannel JSON 帧，已丢弃");
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new CipherError("INVALID_FRAME", "DataChannel 帧结构无效，已丢弃");
  }
  return parsed as DataChannelFrame;
}

export interface RtcControllerCallbacks {
  sendSignal: (kind: "sdp_offer" | "sdp_answer" | "ice_candidate", payload: unknown) => void;
  isForceBlindRelay: () => boolean;
  isSessionReady: () => boolean;
  onDirectOpen: () => void;
  onDirectClosed: () => void;
  onFallback: (reason: string) => void;
  onFrame: (frame: DataChannelFrame) => void;
  onFrameError: (code: string, message: string) => void;
}

/**
 * Encapsulates WebRTC RTCPeerConnection, DataChannel binding, bounded ICE candidate queue,
 * and automatic ICE fallback timer outside the React hook.
 */
export class RtcTransportController {
  private pc: RTCPeerConnection | null = null;
  private dc: RTCDataChannel | null = null;
  private pendingIce: RTCIceCandidateInit[] = [];
  private fallbackTimer: number | null = null;

  constructor(private readonly cb: RtcControllerCallbacks) {}

  public isDirectOpen(): boolean {
    return !this.cb.isForceBlindRelay() && this.dc?.readyState === "open";
  }

  public sendDirect(frame: DataChannelFrame): boolean {
    if (!this.isDirectOpen() || !this.dc) return false;
    this.dc.send(JSON.stringify(frame));
    return true;
  }

  public teardown(): void {
    this.clearTimer();
    this.pendingIce = [];
    if (this.dc) {
      this.dc.onopen = this.dc.onclose = this.dc.onerror = this.dc.onmessage = null;
      try {
        this.dc.close();
      } catch {
        // ignore close error
      }
      this.dc = null;
    }
    if (this.pc) {
      this.pc.onicecandidate = this.pc.oniceconnectionstatechange = this.pc.ondatachannel = null;
      try {
        this.pc.close();
      } catch {
        // ignore close error
      }
      this.pc = null;
    }
  }

  public async startNegotiation(localIsLow: boolean): Promise<void> {
    if (this.cb.isForceBlindRelay() || typeof RTCPeerConnection === "undefined") {
      this.teardown();
      this.cb.onFallback(
        this.cb.isForceBlindRelay()
          ? "已启用“模拟 NAT 受限”开关，当前走 WSS 盲中继模式"
          : "当前浏览器不支持 WebRTC"
      );
      return;
    }
    const pc = this.ensurePeerConnection();
    if (localIsLow) {
      this.bindDataChannel(pc.createDataChannel("cipherpeer-e2ee", { ordered: true }));
      try {
        const offer = await pc.createOffer();
        await pc.setLocalDescription(offer);
        this.cb.sendSignal("sdp_offer", offer);
      } catch {
        this.teardown();
        this.cb.onFallback("创建 WebRTC Offer 失败");
      }
    }
  }

  public async handleOffer(offer: RTCSessionDescriptionInit): Promise<void> {
    if (this.cb.isForceBlindRelay()) return;
    const pc = this.pc ?? this.ensurePeerConnection();
    try {
      await pc.setRemoteDescription(new RTCSessionDescription(offer));
      await this.flushPendingIce(pc);
      const answer = await pc.createAnswer();
      await pc.setLocalDescription(answer);
      this.cb.sendSignal("sdp_answer", answer);
    } catch {
      this.teardown();
      this.cb.onFallback("处理 WebRTC SDP Offer 失败");
    }
  }

  public async handleAnswer(answer: RTCSessionDescriptionInit): Promise<void> {
    if (!this.pc) return;
    try {
      await this.pc.setRemoteDescription(new RTCSessionDescription(answer));
      await this.flushPendingIce(this.pc);
    } catch {
      this.teardown();
      this.cb.onFallback("处理 WebRTC SDP Answer 失败");
    }
  }

  public async handleIceCandidate(candidate: RTCIceCandidateInit): Promise<void> {
    if (this.cb.isForceBlindRelay()) return;
    if (this.pc && this.pc.remoteDescription) {
      try {
        await this.pc.addIceCandidate(candidate);
      } catch {
        // ignore stale candidate
      }
    } else if (this.pendingIce.length < MAX_PENDING_ICE) {
      this.pendingIce.push(candidate);
    }
  }

  private clearTimer(): void {
    if (this.fallbackTimer !== null) {
      window.clearTimeout(this.fallbackTimer);
      this.fallbackTimer = null;
    }
  }

  private ensurePeerConnection(): RTCPeerConnection {
    this.teardown();
    const pc = new RTCPeerConnection(RTC_CONFIG);
    this.pc = pc;

    pc.onicecandidate = ev => {
      if (ev.candidate) this.cb.sendSignal("ice_candidate", ev.candidate.toJSON());
    };
    pc.oniceconnectionstatechange = () => {
      if (pc.iceConnectionState === "failed") {
        this.teardown();
        this.cb.onFallback("WebRTC ICE 穿透失败");
      }
    };
    pc.ondatachannel = ev => this.bindDataChannel(ev.channel);

    this.fallbackTimer = window.setTimeout(() => {
      if (this.dc?.readyState !== "open" && this.cb.isSessionReady()) {
        this.teardown();
        this.cb.onFallback(`ICE 穿透超过 ${ICE_FALLBACK_TIMEOUT_MS / 1000}s 未连通`);
      }
    }, ICE_FALLBACK_TIMEOUT_MS);

    return pc;
  }

  private bindDataChannel(dc: RTCDataChannel): void {
    this.dc = dc;
    dc.onopen = () => {
      this.clearTimer();
      if (this.cb.isForceBlindRelay()) {
        this.teardown();
        this.cb.onDirectClosed();
        return;
      }
      this.cb.onDirectOpen();
    };
    dc.onmessage = ev => {
      try {
        this.cb.onFrame(parseDataChannelFrame(ev.data));
      } catch (err) {
        const code = err instanceof CipherError ? err.code : "INVALID_FRAME";
        const msg = err instanceof Error ? err.message : "收到畸形 DataChannel 帧，已丢弃";
        this.cb.onFrameError(code, msg);
      }
    };
    dc.onclose = () => {
      if (this.cb.isSessionReady()) this.cb.onDirectClosed();
    };
    dc.onerror = () => {
      if (this.cb.isSessionReady()) {
        this.teardown();
        this.cb.onFallback("DataChannel 连接异常");
      }
    };
  }

  private async flushPendingIce(pc: RTCPeerConnection): Promise<void> {
    const queued = this.pendingIce;
    this.pendingIce = [];
    for (const candidate of queued) {
      try {
        await pc.addIceCandidate(candidate);
      } catch {
        // ignore stale candidate
      }
    }
  }
}
