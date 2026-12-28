import {
  type CipherEnvelope,
  type ControlWireMessage,
  MAX_HISTORY_MESSAGES,
  type ServerToClientMessage,
} from "@shared/protocol";
import {
  CipherError,
  type DerivedSessionKeys,
  type EphemeralKeyBundle,
  assertValidRoomCode,
  decryptEnvelope,
  deriveRoomHash,
  deriveSessionKeys,
  encryptEnvelope,
  flipOneBitInEnvelope,
  generateEphemeralKeyPair,
  generateRoomCode,
  isWebCryptoAvailable,
  tamperEnvelopeSeq,
} from "@/lib/crypto";
import { RekeyCoordinator } from "@/lib/rekeyCoordinator";
import {
  type ChatMessageItem,
  type CipherSessionSnapshot,
  INITIAL_STATS,
  type MinimalWebSocketLike,
  type SecurityStats,
  SerializedCipherReceiver,
  type SessionPhase,
  SignalingSocketClient,
} from "@/lib/sessionPrimitives";
import { RtcTransportController, makeLocalId } from "@/lib/sessionTransport";

export type { ChatMessageItem, CipherSessionSnapshot, SecurityStats, SessionPhase };
export { SerializedCipherReceiver, SignalingSocketClient };

export interface CipherSessionControllerOptions {
  rekeyTimeoutMs?: number;
  rekeyRetryMs?: number;
  /** Optional control-frame transport override for deterministic packet-drop tests */
  controlFrameSender?: (frame: ControlWireMessage) => void;
  /** Optional WebSocket factory & URL override for real-network loopback proxy tests */
  wsFactory?: (url: string) => MinimalWebSocketLike;
  wsUrlOverride?: string;
}

/**
 * Modular, React-independent session orchestrator composing:
 * - SignalingSocketClient (WSS signaling & blind relay)
 * - RtcTransportController (WebRTC DataChannel P2P + automatic ICE fallback)
 * - SerializedCipherReceiver (per-session atomic anti-replay decryption queue)
 * - RekeyCoordinator (dual-side staged Epoch N+1 commit, retries, receipts & rollback)
 */
export class CipherSessionController {
  private snap: CipherSessionSnapshot = {
    webCryptoSupported: isWebCryptoAvailable(),
    phase: "lobby",
    errorMessage: null,
    roomCode: "",
    roomHash: "",
    urlScrubbedNotice: false,
    peerId: "",
    remotePeerId: "",
    transportMode: "disconnected",
    forceBlindRelay: false,
    epoch: 1,
    safetyNumber: "",
    safetyHashFull: "",
    identiconMatrix: [],
    isLocalPkLow: false,
    verifiedEpoch: null,
    rekeyInProgress: false,
    hasSentAnyMessage: false,
    messages: [],
    wiretapEvents: [],
    relayCiphertextCount: 0,
    stats: INITIAL_STATS,
    autoBlurOnHidden: true,
    curtainActive: false,
  };

  private readonly listeners = new Set<() => void>();
  private readonly wsClient: SignalingSocketClient;
  private readonly receiver = new SerializedCipherReceiver();
  private readonly rtc: RtcTransportController;
  private readonly rekey: RekeyCoordinator;
  private readonly controlFrameSender?: (frame: ControlWireMessage) => void;
  private readonly wsUrlOverride?: string;

  private sessionGen = 0;
  private localKeyBundle: EphemeralKeyBundle | null = null;
  private sessionKeys: DerivedSessionKeys | null = null;
  private sendSeq = 0;
  private lastRecvSeq = 0;
  private lastSentEnvelope: CipherEnvelope | null = null;

  constructor(options: CipherSessionControllerOptions = {}) {
    this.controlFrameSender = options.controlFrameSender;
    this.wsUrlOverride = options.wsUrlOverride;
    this.wsClient = new SignalingSocketClient(options.wsFactory);

    this.rekey = new RekeyCoordinator(
      {
        getContext: () => ({
          sessionGen: this.sessionGen,
          isReady: this.snap.phase === "ready",
          roomCode: this.snap.roomCode,
          roomHash: this.snap.roomHash,
          sessionKeys: this.sessionKeys,
        }),
        sendControlFrame: frame => this.sendControlFrame(frame),
        onInProgressChange: inProgress => this.patch({ rekeyInProgress: inProgress }),
        onCommit: (nextBundle, derived, note) => {
          this.localKeyBundle = nextBundle;
          this.applyDerivedKeys(derived, true, note);
        },
        onSystemMessage: text => this.appendMessage({ sender: "system", text }),
        onSecurityAlert: (code, text) => {
          this.patch({ stats: { ...this.snap.stats, tamperBlocked: this.snap.stats.tamperBlocked + 1 } });
          this.appendMessage({ sender: "security_alert", alertCode: code, text });
        },
      },
      { timeoutMs: options.rekeyTimeoutMs, retryMs: options.rekeyRetryMs }
    );

    this.rtc = new RtcTransportController({
      sendSignal: (kind, payload) => this.wsClient.send({ type: "signal", kind, payload }),
      isForceBlindRelay: () => this.snap.forceBlindRelay,
      isSessionReady: () => this.snap.phase === "ready",
      onDirectOpen: () => {
        this.patch({ transportMode: "p2p_direct" });
        this.appendMessage({
          sender: "system",
          text: "WebRTC DataChannel P2P 直连已建立（DTLS + 应用层 AES-256-GCM 双重加密）。此后 P2P 阶段聊天密文直接点对点传输，不经过服务器。",
        });
      },
      onDirectClosed: () => this.patch({ transportMode: "blind_relay" }),
      onFallback: reason => {
        if (this.snap.phase !== "ready") return;
        this.patch({ transportMode: "blind_relay" });
        this.appendMessage({
          sender: "system",
          text: `已切换至 WSS 盲中继模式（${reason}）。应用层 AES-256-GCM 端到端加密格式不变，服务端仅转发不可读密文。`,
        });
      },
      onFrame: frame => {
        if (frame.kind === "cipher_envelope") this.enqueueCipherEnvelope(frame.envelope, "p2p_direct");
        else if (frame.kind === "rekey_propose") void this.rekey.handlePropose(frame);
        else if (frame.kind === "rekey_ack") void this.rekey.handleAck(frame);
        else if (frame.kind === "rekey_confirm") void this.rekey.handleConfirm(frame);
        else if (frame.kind === "rekey_committed") void this.rekey.handleCommitted(frame);
      },
      onFrameError: (code, message) => {
        this.patch({ stats: { ...this.snap.stats, tamperBlocked: this.snap.stats.tamperBlocked + 1 } });
        this.appendMessage({ sender: "security_alert", alertCode: code, text: `[${code}] ${message}` });
      },
    });
  }

  public getSnapshot = (): CipherSessionSnapshot => this.snap;

  public subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  private patch(partial: Partial<CipherSessionSnapshot>): void {
    this.snap = { ...this.snap, ...partial };
    this.listeners.forEach(fn => fn());
  }

  private appendMessage(item: Omit<ChatMessageItem, "id" | "timestamp">): void {
    const next = [...this.snap.messages, { ...item, id: makeLocalId("msg"), timestamp: Date.now() }];
    this.patch({
      messages: next.length > MAX_HISTORY_MESSAGES ? next.slice(-MAX_HISTORY_MESSAGES) : next,
    });
  }

  private applyDerivedKeys(derived: DerivedSessionKeys, isRekey: boolean, note?: string): void {
    this.sessionKeys = derived;
    this.sendSeq = 0;
    this.lastRecvSeq = 0;
    this.lastSentEnvelope = null;
    this.patch({
      hasSentAnyMessage: false,
      epoch: derived.epoch,
      safetyNumber: derived.safetyNumber,
      safetyHashFull: derived.safetyHashFull,
      identiconMatrix: derived.identiconMatrix,
      isLocalPkLow: derived.isLocalPkLow,
      verifiedEpoch: null,
      rekeyInProgress: false,
      stats: isRekey ? { ...this.snap.stats, rekeyCount: this.snap.stats.rekeyCount + 1 } : this.snap.stats,
    });
    if (isRekey) {
      this.appendMessage({
        sender: "system",
        text:
          `已完成双端认证密钥轮换与提交 → Epoch ${derived.epoch}（旧密钥句柄已销毁，收发序号已重置为 #0，Safety Number 已更新）。` +
          (note ? ` ${note}` : ""),
        epoch: derived.epoch,
      });
    }
  }

  private sendControlFrame(frame: ControlWireMessage): void {
    if (this.controlFrameSender) {
      this.controlFrameSender(frame);
      return;
    }
    if (!this.rtc.sendDirect(frame)) {
      const { kind, ...payload } = frame;
      this.wsClient.send({ type: "signal", kind, payload });
    }
  }

  private dispatchEnvelope(envelope: CipherEnvelope): "p2p_direct" | "blind_relay" {
    if (this.rtc.sendDirect({ kind: "cipher_envelope", envelope })) return "p2p_direct";
    this.patch({ transportMode: "blind_relay" });
    this.wsClient.send({ type: "relay_envelope", envelope });
    return "blind_relay";
  }

  private recordDecryptedPeerMessage(
    envelope: CipherEnvelope,
    plaintext: string,
    nextRecvSeq: number,
    via: "p2p_direct" | "blind_relay"
  ): void {
    this.lastRecvSeq = nextRecvSeq;
    this.patch({
      stats: { ...this.snap.stats, messagesRecvDecrypted: this.snap.stats.messagesRecvDecrypted + 1 },
    });
    this.appendMessage({
      sender: "peer",
      text: plaintext,
      epoch: envelope.epoch,
      seq: envelope.seq,
      transport: via,
      aadDigest: envelope.aadDigest,
      cipherBytes: envelope.ct.length,
    });
  }

  private enqueueCipherEnvelope(envelope: CipherEnvelope, via: "p2p_direct" | "blind_relay"): void {
    const expectedGen = this.sessionGen;
    void this.receiver.enqueue(async () => {
      if (expectedGen !== this.sessionGen) return;
      const keys = this.sessionKeys;
      if (!keys || this.snap.phase !== "ready") return;
      try {
        const implicit = await this.rekey.tryImplicitAeadCommit(envelope, expectedGen);
        if (implicit) {
          this.recordDecryptedPeerMessage(envelope, implicit.plaintext, implicit.nextRecvSeq, via);
          return;
        }
        const result = await decryptEnvelope({
          recvKey: keys.recvKey,
          expectedRecvDir: keys.recvDir,
          expectedRoomHash: this.snap.roomHash,
          expectedEpoch: keys.epoch,
          lastRecvSeq: this.lastRecvSeq,
          envelope,
        });
        if (expectedGen !== this.sessionGen || this.sessionKeys?.epoch !== keys.epoch) return;
        this.recordDecryptedPeerMessage(envelope, result.plaintext, result.nextRecvSeq, via);
      } catch (err) {
        if (expectedGen !== this.sessionGen) return;
        const cipherErr =
          err instanceof CipherError
            ? err
            : new CipherError("TAMPER_DETECTED", "未知解密错误，已拒绝该帧");
        if (cipherErr.code === "EPOCH_MISMATCH" && typeof envelope?.epoch === "number") {
          this.rekey.maybeHealLaggingPeer(envelope.epoch);
        }
        this.patch({
          stats: {
            ...this.snap.stats,
            tamperBlocked:
              cipherErr.code !== "REPLAY_REJECTED" && cipherErr.code !== "EPOCH_MISMATCH"
                ? this.snap.stats.tamperBlocked + 1
                : this.snap.stats.tamperBlocked,
            replayBlocked:
              cipherErr.code === "REPLAY_REJECTED"
                ? this.snap.stats.replayBlocked + 1
                : this.snap.stats.replayBlocked,
            epochMismatchBlocked:
              cipherErr.code === "EPOCH_MISMATCH"
                ? this.snap.stats.epochMismatchBlocked + 1
                : this.snap.stats.epochMismatchBlocked,
          },
        });
        this.appendMessage({
          sender: "security_alert",
          alertCode: cipherErr.code,
          text: `[${cipherErr.code}] ${cipherErr.message}（来源：${via === "p2p_direct" ? "P2P DataChannel" : "盲中继"} · Epoch ${envelope?.epoch ?? "?"} · 序号 #${envelope?.seq ?? "?"}）`,
          epoch: envelope?.epoch,
          seq: envelope?.seq,
          aadDigest: envelope?.aadDigest,
        });
      }
    });
  }

  private async completeInitialHandshake(rPeerId: string, remotePubKeyB64: string): Promise<void> {
    const expectedGen = this.sessionGen;
    const localBundle = this.localKeyBundle;
    if (!localBundle) return;
    try {
      const derived = await deriveSessionKeys({
        localPrivateKey: localBundle.keyPair.privateKey,
        localPublicKeyRaw: localBundle.publicKeyRaw,
        remotePublicKeyB64: remotePubKeyB64,
        roomCode: this.snap.roomCode,
        roomHash: this.snap.roomHash,
        epoch: 1,
      });
      if (expectedGen !== this.sessionGen) return;
      this.rekey.reset();
      this.patch({ remotePeerId: rPeerId, phase: "ready", transportMode: "connecting" });
      this.applyDerivedKeys(derived, false);
      this.appendMessage({
        sender: "system",
        text: "端到端握手完成（Epoch 1）。ECDH P-256 共享密钥已与 PBKDF2 慢拉伸的本地高熵 roomCode 混入 HKDF-SHA-256，派生双向 AES-256-GCM 加密密钥与 Rekey HMAC 认证密钥。请核对主界面或右侧 Safety Number 指纹。",
        epoch: 1,
      });
      await this.rtc.startNegotiation(derived.isLocalPkLow);
    } catch (err) {
      if (expectedGen !== this.sessionGen) return;
      const msg = err instanceof Error ? err.message : "对端 ECDH P-256 公钥点无效";
      this.appendMessage({
        sender: "security_alert",
        alertCode: "INVALID_FRAME",
        text: `[INVALID_FRAME] 端到端初始握手失败（${msg}），已拒绝建立不安全会话。`,
      });
    }
  }

  private async handleServerMessage(joinGen: number, msg: ServerToClientMessage): Promise<void> {
    if (joinGen !== this.sessionGen) return;
    if (msg.type === "wiretap_event") {
      this.patch({
        wiretapEvents: [msg.event, ...this.snap.wiretapEvents].slice(0, 80),
        relayCiphertextCount:
          this.snap.relayCiphertextCount + (msg.event.category === "blind_relay_ciphertext" ? 1 : 0),
      });
      return;
    }
    if (msg.type === "error") {
      this.patch({ errorMessage: msg.message });
      if (msg.code === "ROOM_FULL" || msg.code === "SERVER_BUSY") {
        this.rtc.teardown();
        this.patch({ transportMode: "disconnected", phase: "error" });
      } else if (this.rekey.isBusy()) {
        this.rekey.rollback(`[${msg.code}] ${msg.message}`, msg.code);
      } else {
        this.appendMessage({ sender: "security_alert", alertCode: msg.code, text: `[${msg.code}] ${msg.message}` });
      }
      return;
    }
    if (msg.type === "joined") {
      this.patch({ peerId: msg.peerId });
      if (msg.remotePeer) await this.completeInitialHandshake(msg.remotePeer.peerId, msg.remotePeer.pubKeyB64);
      else this.patch({ phase: "waiting_peer", transportMode: "connecting" });
      return;
    }
    if (msg.type === "peer_joined") {
      await this.completeInitialHandshake(msg.peerId, msg.pubKeyB64);
      return;
    }
    if (msg.type === "peer_left") {
      this.sessionGen += 1;
      this.rekey.reset();
      this.rtc.teardown();
      this.sessionKeys = null;
      this.patch({
        rekeyInProgress: false,
        remotePeerId: "",
        transportMode: "disconnected",
        phase: "peer_left",
      });
      this.appendMessage({
        sender: "system",
        text: "对端已断开或离开房间。本次临时会话密钥已失效，已锁定消息发送；重新连接将执行全新 ECDH 握手。",
      });
      return;
    }
    if (msg.type === "signal") {
      if (msg.kind === "sdp_offer") await this.rtc.handleOffer(msg.payload as RTCSessionDescriptionInit);
      else if (msg.kind === "sdp_answer") await this.rtc.handleAnswer(msg.payload as RTCSessionDescriptionInit);
      else if (msg.kind === "ice_candidate") await this.rtc.handleIceCandidate(msg.payload as RTCIceCandidateInit);
      else if (msg.kind === "rekey_propose") await this.rekey.handlePropose(msg.payload);
      else if (msg.kind === "rekey_ack") await this.rekey.handleAck(msg.payload);
      else if (msg.kind === "rekey_confirm") await this.rekey.handleConfirm(msg.payload);
      else if (msg.kind === "rekey_committed") await this.rekey.handleCommitted(msg.payload);
      return;
    }
    if (msg.type === "relay_envelope") this.enqueueCipherEnvelope(msg.envelope, "blind_relay");
  }

  public setRoomCode = (code: string): void => this.patch({ roomCode: code });
  public setUrlScrubbedNotice = (v: boolean): void => this.patch({ urlScrubbedNotice: v });
  public setAutoBlurOnHidden = (v: boolean): void => this.patch({ autoBlurOnHidden: v });
  public setCurtainActive = (v: boolean): void => this.patch({ curtainActive: v });
  public toggleVerifyCurrentEpoch = (): void =>
    this.patch({ verifiedEpoch: this.snap.verifiedEpoch === this.snap.epoch ? null : this.snap.epoch });

  public generateFreshRoomCode = (): string => {
    const code = generateRoomCode();
    this.patch({ roomCode: code, errorMessage: null });
    return code;
  };

  public buildInviteUrl = (): string =>
    `${window.location.origin}${window.location.pathname}#room=${encodeURIComponent(this.snap.roomCode)}`;

  public joinRoom = async (inputCode?: string): Promise<void> => {
    if (!isWebCryptoAvailable()) {
      this.patch({
        errorMessage: "当前环境非安全上下文（缺少 window.crypto.subtle），无法执行端到端加密。",
        phase: "error",
      });
      return;
    }
    let rawCode: string;
    try {
      rawCode = assertValidRoomCode(inputCode ?? this.snap.roomCode);
    } catch (err) {
      this.patch({ errorMessage: err instanceof Error ? err.message : "房间口令熵值不足" });
      return;
    }
    if (typeof window !== "undefined" && window.location?.hash) {
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    }

    this.sessionGen += 1;
    const joinGen = this.sessionGen;
    this.receiver.reset();
    this.rekey.reset();
    this.rtc.teardown();

    this.patch({
      errorMessage: null,
      roomCode: rawCode,
      messages: [],
      wiretapEvents: [],
      relayCiphertextCount: 0,
      stats: INITIAL_STATS,
      verifiedEpoch: null,
      rekeyInProgress: false,
      phase: "connecting_ws",
      transportMode: "connecting",
    });

    try {
      const [hash, bundle] = await Promise.all([deriveRoomHash(rawCode), generateEphemeralKeyPair()]);
      if (joinGen !== this.sessionGen) return;
      this.localKeyBundle = bundle;
      this.patch({ roomHash: hash });

      const wsUrl =
        this.wsUrlOverride ??
        `${window.location.protocol === "https:" ? "wss:" : "ws:"}//${window.location.host}/api/ws`;
      this.wsClient.connect({
        url: wsUrl,
        onOpen: () => {
          if (joinGen !== this.sessionGen) {
            this.wsClient.closeSilent();
            return;
          }
          this.wsClient.send({ type: "join", roomHash: hash, pubKeyB64: bundle.publicKeyB64 });
        },
        onMessage: msg => this.handleServerMessage(joinGen, msg),
        onError: () => {
          if (joinGen === this.sessionGen && this.snap.phase === "connecting_ws") {
            this.patch({ errorMessage: "无法连接到信令服务器，请检查网络或服务状态。", phase: "error" });
          }
        },
        onClose: () => {
          if (
            joinGen === this.sessionGen &&
            (this.snap.phase === "ready" || this.snap.phase === "waiting_peer")
          ) {
            this.sessionGen += 1;
            this.rekey.reset();
            this.rtc.teardown();
            this.sessionKeys = null;
            this.patch({ rekeyInProgress: false, transportMode: "disconnected", phase: "peer_left" });
            this.appendMessage({ sender: "system", text: "与信令服务器的连接已断开，会话已终止。" });
          }
        },
      });
    } catch (err) {
      this.patch({ errorMessage: err instanceof Error ? err.message : "房间初始化失败", phase: "error" });
    }
  };

  public sendMessage = async (rawText: string): Promise<void> => {
    const keys = this.sessionKeys;
    if (!keys || this.snap.phase !== "ready") throw new CipherError("INVALID_FRAME", "加密会话尚未就绪");
    const nextSeq = this.sendSeq + 1;
    const envelope = await encryptEnvelope({
      sendKey: keys.sendKey,
      sendDir: keys.sendDir,
      roomHash: this.snap.roomHash,
      epoch: keys.epoch,
      seq: nextSeq,
      plaintext: rawText,
    });
    this.sendSeq = nextSeq;
    this.lastSentEnvelope = envelope;
    const usedTransport = this.dispatchEnvelope(envelope);
    this.patch({
      hasSentAnyMessage: true,
      stats: {
        ...this.snap.stats,
        messagesSentP2P: this.snap.stats.messagesSentP2P + (usedTransport === "p2p_direct" ? 1 : 0),
        messagesSentRelay:
          this.snap.stats.messagesSentRelay + (usedTransport === "blind_relay" ? 1 : 0),
      },
    });
    this.appendMessage({
      sender: "self",
      text: rawText,
      epoch: envelope.epoch,
      seq: envelope.seq,
      transport: usedTransport,
      aadDigest: envelope.aadDigest,
      cipherBytes: envelope.ct.length,
    });
  };

  public initiateRekey = async (): Promise<void> => this.rekey.initiate();

  public setForceBlindRelay = (enabled: boolean): void => {
    this.patch({ forceBlindRelay: enabled });
    if (this.snap.phase !== "ready") return;
    if (enabled) {
      this.rtc.teardown();
      this.patch({ transportMode: "blind_relay" });
      this.appendMessage({
        sender: "system",
        text: "已切换至 WSS 盲中继模式（用户开启“模拟 NAT 受限”强制切换；无法收回此前 P2P 阶段已交换的 ICE IP）。",
      });
    } else if (this.sessionKeys) {
      this.appendMessage({ sender: "system", text: "已关闭“模拟 NAT 受限”，正在尝试重新建立 WebRTC P2P 直连..." });
      this.patch({ transportMode: "connecting" });
      void this.rtc.startNegotiation(this.sessionKeys.isLocalPkLow);
    }
  };

  public injectTamperedCiphertext = async (): Promise<void> => {
    const keys = this.sessionKeys;
    if (!keys || this.snap.phase !== "ready") return;
    const valid = await encryptEnvelope({
      sendKey: keys.sendKey,
      sendDir: keys.sendDir,
      roomHash: this.snap.roomHash,
      epoch: keys.epoch,
      seq: this.sendSeq + 1,
      plaintext: "TAMPER_PROBE_PAYLOAD",
    });
    const tampered = flipOneBitInEnvelope(valid);
    this.dispatchEnvelope(tampered);
    this.appendMessage({
      sender: "system",
      text: `[安全实验] 已向对端注入 1-bit 密文篡改包（Epoch ${tampered.epoch} #${tampered.seq}）。对端应触发 AES-256-GCM 验签拒绝且绝不展示内容。`,
    });
  };

  public injectTamperedAad = async (): Promise<void> => {
    const keys = this.sessionKeys;
    if (!keys || this.snap.phase !== "ready") return;
    const valid = await encryptEnvelope({
      sendKey: keys.sendKey,
      sendDir: keys.sendDir,
      roomHash: this.snap.roomHash,
      epoch: keys.epoch,
      seq: this.sendSeq + 1,
      plaintext: "AAD_TAMPER_PROBE",
    });
    const tampered = tamperEnvelopeSeq(valid);
    this.dispatchEnvelope(tampered);
    this.appendMessage({
      sender: "system",
      text: `[安全实验] 已向对端注入 AAD 序号篡改包（原 #${valid.seq} 被改写为 #${tampered.seq}）。对端应因 AAD 认证失败拦截。`,
    });
  };

  public injectReplayAttack = (): void => {
    const lastEnv = this.lastSentEnvelope;
    if (!lastEnv || this.snap.phase !== "ready") return;
    this.dispatchEnvelope(lastEnv);
    this.appendMessage({
      sender: "system",
      text: `[安全实验] 已原样重放上一条合法密文包（Epoch ${lastEnv.epoch} #${lastEnv.seq}）。对端单调序号窗口应立即拦截重放。`,
    });
  };

  public panicWipe = (): void => {
    this.sessionGen += 1;
    this.receiver.reset();
    this.rekey.reset();
    this.rtc.teardown();
    this.wsClient.leaveAndClose();
    this.localKeyBundle = null;
    this.sessionKeys = null;
    this.lastSentEnvelope = null;
    this.sendSeq = 0;
    this.lastRecvSeq = 0;
    this.patch({
      roomCode: "",
      roomHash: "",
      peerId: "",
      remotePeerId: "",
      epoch: 1,
      safetyNumber: "",
      safetyHashFull: "",
      identiconMatrix: [],
      verifiedEpoch: null,
      rekeyInProgress: false,
      hasSentAnyMessage: false,
      messages: [],
      wiretapEvents: [],
      relayCiphertextCount: 0,
      errorMessage: null,
      curtainActive: false,
      transportMode: "disconnected",
      phase: "lobby",
    });
    if (typeof window !== "undefined" && window.location?.hash) {
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    }
  };

  public dispose(): void {
    this.sessionGen += 1;
    this.rekey.reset();
    this.rtc.teardown();
    this.wsClient.closeSilent();
  }

  /** Deterministic Node test helpers for zero-mock controller packet-drop tests. */
  public hydrateEstablishedSessionForTest(params: {
    roomCode: string;
    roomHash: string;
    localKeyBundle: EphemeralKeyBundle;
    sessionKeys: DerivedSessionKeys;
  }): void {
    this.sessionGen += 1;
    this.rekey.reset();
    this.localKeyBundle = params.localKeyBundle;
    this.patch({
      phase: "ready",
      transportMode: "p2p_direct",
      roomCode: params.roomCode,
      roomHash: params.roomHash,
    });
    this.applyDerivedKeys(params.sessionKeys, false);
  }

  public async receiveControlFrameForTest(frame: ControlWireMessage): Promise<void> {
    if (frame.kind === "rekey_propose") await this.rekey.handlePropose(frame);
    else if (frame.kind === "rekey_ack") await this.rekey.handleAck(frame);
    else if (frame.kind === "rekey_confirm") await this.rekey.handleConfirm(frame);
    else if (frame.kind === "rekey_committed") await this.rekey.handleCommitted(frame);
  }

  public async receiveCipherEnvelopeForTest(
    envelope: CipherEnvelope,
    via: "p2p_direct" | "blind_relay" = "p2p_direct"
  ): Promise<void> {
    this.enqueueCipherEnvelope(envelope, via);
    await this.receiver.enqueue(async () => {});
  }

  public async encryptMessageForTest(plaintext: string): Promise<CipherEnvelope> {
    const keys = this.sessionKeys;
    if (!keys) throw new CipherError("INVALID_FRAME", "会话密钥尚未初始化");
    const nextSeq = this.sendSeq + 1;
    const env = await encryptEnvelope({
      sendKey: keys.sendKey,
      sendDir: keys.sendDir,
      roomHash: this.snap.roomHash,
      epoch: keys.epoch,
      seq: nextSeq,
      plaintext,
    });
    this.sendSeq = nextSeq;
    return env;
  }
}
