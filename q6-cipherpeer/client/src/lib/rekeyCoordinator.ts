import {
  type CipherEnvelope,
  type ControlWireMessage,
  REKEY_CONFIRM_RETRY_MS,
  REKEY_TIMEOUT_MS,
} from "@shared/protocol";
import {
  CipherError,
  type DerivedSessionKeys,
  type EphemeralKeyBundle,
  decryptEnvelope,
  generateEphemeralKeyPair,
} from "@/lib/crypto";
import {
  type PendingRekeyState,
  type StagedRekeyCommit,
  resolveIdempotentRekeyConfirm,
  resolveIncomingRekeyAck,
  resolveIncomingRekeyCommitted,
  resolveIncomingRekeyConfirm,
  resolveIncomingRekeyPropose,
  signRekeyCommittedFrame,
  signRekeyControlFrame,
} from "@/lib/rekeyProtocol";

export interface RekeySessionContext {
  sessionGen: number;
  isReady: boolean;
  roomCode: string;
  roomHash: string;
  sessionKeys: DerivedSessionKeys | null;
}

export interface RekeyCoordinatorHooks {
  getContext: () => RekeySessionContext;
  sendControlFrame: (frame: ControlWireMessage) => void;
  onInProgressChange: (inProgress: boolean) => void;
  onCommit: (nextBundle: EphemeralKeyBundle, derived: DerivedSessionKeys, note?: string) => void;
  onSystemMessage: (text: string) => void;
  onSecurityAlert: (code: string, text: string) => void;
}

/**
 * Self-contained Rekey state machine owning dual-side Epoch N+1 staging,
 * idempotent `rekey_confirm` retries, domain-separated `rekey_committed` receipts,
 * implicit AEAD commit fallback, and bounded rollback on timeout/tampering.
 */
export class RekeyCoordinator {
  private readonly timeoutMs: number;
  private readonly retryMs: number;
  private timeoutTimer: ReturnType<typeof setTimeout> | null = null;
  private retryTimer: ReturnType<typeof setInterval> | null = null;
  private pending: PendingRekeyState | null = null;
  private staged: StagedRekeyCommit | null = null;
  private lastCommittedReceipt: {
    epoch: number;
    receipt: ControlWireMessage;
    reemittedOnMismatch: boolean;
  } | null = null;

  constructor(
    private readonly hooks: RekeyCoordinatorHooks,
    options: { timeoutMs?: number; retryMs?: number } = {}
  ) {
    this.timeoutMs = options.timeoutMs ?? REKEY_TIMEOUT_MS;
    this.retryMs = options.retryMs ?? REKEY_CONFIRM_RETRY_MS;
  }

  public isBusy(): boolean {
    return this.pending !== null || this.staged !== null;
  }

  public clearTimers(): void {
    if (this.timeoutTimer !== null) {
      globalThis.clearTimeout(this.timeoutTimer);
      this.timeoutTimer = null;
    }
    if (this.retryTimer !== null) {
      globalThis.clearInterval(this.retryTimer);
      this.retryTimer = null;
    }
  }

  public reset(clearReceipt = true): void {
    this.clearTimers();
    this.pending = null;
    this.staged = null;
    if (clearReceipt) this.lastCommittedReceipt = null;
  }

  public rollback(reason: string, alertCode?: string): void {
    this.clearTimers();
    this.pending = null;
    this.staged = null;
    this.hooks.onInProgressChange(false);
    if (alertCode) this.hooks.onSecurityAlert(alertCode, reason);
    else this.hooks.onSystemMessage(reason);
  }

  private armTimeout(
    expectedGen: number,
    targetEpoch: number,
    fallbackEpoch: number,
    label: string
  ): void {
    this.clearTimers();
    this.timeoutTimer = globalThis.setTimeout(() => {
      const ctx = this.hooks.getContext();
      const matches =
        this.pending?.targetEpoch === targetEpoch || this.staged?.targetEpoch === targetEpoch;
      if (ctx.sessionGen === expectedGen && matches) {
        this.rollback(
          `密钥轮换超时（>${(this.timeoutMs / 1000).toFixed(1)}s 未收到${label}），已自动回滚并保留当前 Epoch ${fallbackEpoch} 密钥。`
        );
      }
    }, this.timeoutMs);
  }

  private armConfirmRetry(
    expectedGen: number,
    targetEpoch: number,
    confirmFrame: ControlWireMessage
  ): void {
    if (this.retryTimer !== null) {
      globalThis.clearInterval(this.retryTimer);
      this.retryTimer = null;
    }
    this.retryTimer = globalThis.setInterval(() => {
      const ctx = this.hooks.getContext();
      if (
        ctx.sessionGen !== expectedGen ||
        this.staged?.role !== "initiator" ||
        this.staged.targetEpoch !== targetEpoch
      ) {
        if (this.retryTimer !== null) {
          globalThis.clearInterval(this.retryTimer);
          this.retryTimer = null;
        }
        return;
      }
      this.hooks.sendControlFrame(confirmFrame);
    }, this.retryMs);
  }

  public async initiate(): Promise<void> {
    const ctx = this.hooks.getContext();
    if (!ctx.sessionKeys || !ctx.isReady || this.isBusy()) return;
    const expectedGen = ctx.sessionGen;
    const targetEpoch = ctx.sessionKeys.epoch + 1;
    this.hooks.onInProgressChange(true);
    try {
      const nextBundle = await generateEphemeralKeyPair();
      const signedFrame = await signRekeyControlFrame({
        currentKeys: ctx.sessionKeys,
        roomHash: ctx.roomHash,
        kind: "rekey_propose",
        targetEpoch,
        nextPubKeyB64: nextBundle.publicKeyB64,
      });
      if (this.hooks.getContext().sessionGen !== expectedGen) return;
      this.pending = { targetEpoch, keyBundle: nextBundle };
      this.armTimeout(expectedGen, targetEpoch, ctx.sessionKeys.epoch, "合法 ACK");
      this.hooks.sendControlFrame(signedFrame);
    } catch {
      this.rollback("本地生成或签名轮换密钥失败，已取消本次轮换。");
    }
  }

  public async handlePropose(payload: unknown): Promise<void> {
    const ctx = this.hooks.getContext();
    if (!ctx.sessionKeys) return;
    const expectedGen = ctx.sessionGen;
    const currentKeys = ctx.sessionKeys;
    try {
      const res = await resolveIncomingRekeyPropose({
        currentKeys,
        pending: this.pending,
        roomCode: ctx.roomCode,
        roomHash: ctx.roomHash,
        payload,
      });
      if (this.hooks.getContext().sessionGen !== expectedGen || res.action === "ignore_stale_epoch") {
        return;
      }
      if (res.action === "await_peer_ack_as_pklow") {
        this.hooks.onSystemMessage(
          `检测到双方并发发起 Epoch ${res.targetEpoch} 密钥轮换：本端为规范公钥低序方 (pkLow)，自动作为仲裁发起方等待对端确认。`
        );
        return;
      }
      this.pending = null;
      this.staged = res.staged;
      this.hooks.onInProgressChange(true);
      this.armTimeout(expectedGen, res.staged.targetEpoch, currentKeys.epoch, "显式密钥确认帧 (rekey_confirm)");
      this.hooks.sendControlFrame(res.ackFrame);
    } catch (err) {
      if (this.hooks.getContext().sessionGen !== expectedGen) return;
      const code = err instanceof CipherError ? err.code : "INVALID_FRAME";
      const msg = err instanceof Error ? err.message : "对端轮换控制帧非法";
      if (this.isBusy()) {
        this.rollback(`[${code}] ${msg}，已回滚并保留当前 Epoch ${currentKeys.epoch} 密钥。`, code);
      } else {
        this.hooks.onSecurityAlert(
          code,
          `[${code}] 已拒绝非法或被篡改的 Rekey 提案（${msg}），当前 Epoch ${currentKeys.epoch} 密钥保持不变。`
        );
      }
    }
  }

  public async handleAck(payload: unknown): Promise<void> {
    const ctx = this.hooks.getContext();
    if (!this.pending || !ctx.sessionKeys) return;
    const expectedGen = ctx.sessionGen;
    const currentKeys = ctx.sessionKeys;
    try {
      const res = await resolveIncomingRekeyAck({
        currentKeys,
        pending: this.pending,
        roomCode: ctx.roomCode,
        roomHash: ctx.roomHash,
        payload,
      });
      if (this.hooks.getContext().sessionGen !== expectedGen) return;
      this.pending = null;
      this.staged = {
        role: "initiator",
        targetEpoch: res.derived.epoch,
        nextBundle: res.nextBundle,
        derived: res.derived,
        confirmFrame: res.confirmFrame,
      };
      this.armTimeout(expectedGen, res.derived.epoch, currentKeys.epoch, "提交回执 (rekey_committed)");
      this.armConfirmRetry(expectedGen, res.derived.epoch, res.confirmFrame);
      this.hooks.sendControlFrame(res.confirmFrame);
    } catch (err) {
      if (this.hooks.getContext().sessionGen !== expectedGen) return;
      const code = err instanceof CipherError ? err.code : "INVALID_FRAME";
      const msg = err instanceof Error ? err.message : "对端 Rekey ACK 认证或密钥确认无效";
      this.rollback(
        `[${code}] 收到非法或被篡改的 Rekey ACK（${msg}），已自动回滚并保留当前 Epoch ${currentKeys.epoch} 密钥。`,
        code
      );
    }
  }

  public async handleConfirm(payload: unknown): Promise<void> {
    const ctx = this.hooks.getContext();
    if (!ctx.sessionKeys) return;
    const expectedGen = ctx.sessionGen;
    const currentKeys = ctx.sessionKeys;
    const staged = this.staged;
    if (!staged || staged.role !== "responder") {
      const raw = payload as Record<string, unknown> | null;
      if (raw && raw.targetEpoch === currentKeys.epoch) {
        try {
          const receipt = await resolveIdempotentRekeyConfirm({
            activeKeys: currentKeys,
            roomHash: ctx.roomHash,
            payload,
          });
          if (this.hooks.getContext().sessionGen !== expectedGen) return;
          this.hooks.sendControlFrame(receipt);
        } catch {
          // Ignore invalid late confirm without disturbing active session
        }
      }
      return;
    }
    try {
      const committed = await resolveIncomingRekeyConfirm({
        staged,
        roomHash: ctx.roomHash,
        payload,
      });
      if (this.hooks.getContext().sessionGen !== expectedGen) return;
      const receipt = await signRekeyCommittedFrame({
        nextKeys: committed.derived,
        roomHash: ctx.roomHash,
      });
      if (this.hooks.getContext().sessionGen !== expectedGen) return;
      this.clearTimers();
      this.pending = null;
      this.staged = null;
      this.lastCommittedReceipt = {
        epoch: committed.derived.epoch,
        receipt,
        reemittedOnMismatch: false,
      };
      this.hooks.onCommit(committed.nextBundle, committed.derived, committed.tieBreakerNote);
      this.hooks.sendControlFrame(receipt);
    } catch (err) {
      if (this.hooks.getContext().sessionGen !== expectedGen) return;
      const code = err instanceof CipherError ? err.code : "TAMPER_DETECTED";
      const msg = err instanceof Error ? err.message : "Rekey 密钥确认验签失败";
      this.rollback(
        `[${code}] Rekey 确认帧校验失败（${msg}），已安全回滚至 Epoch ${currentKeys.epoch}。`,
        code
      );
    }
  }

  public async handleCommitted(payload: unknown): Promise<void> {
    const ctx = this.hooks.getContext();
    const staged = this.staged;
    if (!staged || staged.role !== "initiator" || !ctx.sessionKeys) return;
    const expectedGen = ctx.sessionGen;
    const currentKeys = ctx.sessionKeys;
    try {
      const committed = await resolveIncomingRekeyCommitted({
        staged,
        roomHash: ctx.roomHash,
        payload,
      });
      if (this.hooks.getContext().sessionGen !== expectedGen) return;
      this.clearTimers();
      this.pending = null;
      this.staged = null;
      this.hooks.onCommit(committed.nextBundle, committed.derived);
    } catch (err) {
      if (this.hooks.getContext().sessionGen !== expectedGen) return;
      const code = err instanceof CipherError ? err.code : "TAMPER_DETECTED";
      const msg = err instanceof Error ? err.message : "Rekey 提交回执验签失败";
      this.rollback(
        `[${code}] Rekey 提交回执校验失败（${msg}），已安全回滚至 Epoch ${currentKeys.epoch}。`,
        code
      );
    }
  }

  /**
   * Implicit AEAD commit fallback: if `rekey_committed` was dropped but Responder already
   * switched and transmitted an authenticated Epoch N+1 ciphertext, finalize commit atomically.
   */
  public async tryImplicitAeadCommit(
    envelope: CipherEnvelope,
    expectedGen: number
  ): Promise<{ plaintext: string; nextRecvSeq: number } | null> {
    const staged =
      this.staged?.role === "initiator" && envelope.epoch === this.staged.targetEpoch
        ? this.staged
        : null;
    if (!staged) return null;
    const ctx = this.hooks.getContext();
    const result = await decryptEnvelope({
      recvKey: staged.derived.recvKey,
      expectedRecvDir: staged.derived.recvDir,
      expectedRoomHash: ctx.roomHash,
      expectedEpoch: staged.derived.epoch,
      lastRecvSeq: 0,
      envelope,
    });
    if (this.hooks.getContext().sessionGen !== expectedGen || this.staged?.targetEpoch !== staged.targetEpoch) {
      return null;
    }
    this.clearTimers();
    this.pending = null;
    this.staged = null;
    this.hooks.onCommit(
      staged.nextBundle,
      staged.derived,
      "（由对端首条新代际 AEAD 密文隐式完成最终提交）"
    );
    return result;
  }

  /**
   * Bounded single-shot healing: if a peer still sends an Epoch N-1 ciphertext right after
   * Responder committed Epoch N, re-emit the authenticated `rekey_committed` receipt once.
   */
  public maybeHealLaggingPeer(envelopeEpoch: number): void {
    const rec = this.lastCommittedReceipt;
    if (rec && !rec.reemittedOnMismatch && envelopeEpoch === rec.epoch - 1) {
      rec.reemittedOnMismatch = true;
      this.hooks.sendControlFrame(rec.receipt);
    }
  }
}
