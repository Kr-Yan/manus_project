import {
  type ControlWireMessage,
  type KeyDirection,
  type RekeyConfirmPayload,
  type RekeyControlPayload,
} from "@shared/protocol";
import {
  CipherError,
  type DerivedSessionKeys,
  type EphemeralKeyBundle,
  base64ToBytes,
  bytesToBase64,
  deriveSessionKeys,
  generateEphemeralKeyPair,
  getSubtle,
} from "@/lib/crypto";

const encoder = new TextEncoder();

export interface PendingRekeyState {
  targetEpoch: number;
  keyBundle: EphemeralKeyBundle;
}

/**
 * Staged Epoch N+1 commit held by Responder until explicit `rekey_confirm` arrives.
 * If `rekey_ack` or `rekey_confirm` is lost, Responder rolls back cleanly to Epoch N
 * after REKEY_TIMEOUT_MS, preventing split-brain epoch divergence.
 */
export interface StagedRekeyCommit {
  role: "initiator" | "responder";
  targetEpoch: number;
  nextBundle: EphemeralKeyBundle;
  derived: DerivedSessionKeys;
  tieBreakerNote?: string;
  confirmFrame?: ControlWireMessage;
}

export function buildRekeyTranscript(params: {
  kind: "rekey_propose" | "rekey_ack";
  roomHash: string;
  currentEpoch: number;
  targetEpoch: number;
  senderDir: KeyDirection;
  nextPubKeyB64: string;
}): Uint8Array {
  const canonical =
    `cipherpeer:rekey:v1|k=${params.kind}|r=${params.roomHash}|ce=${params.currentEpoch}` +
    `|te=${params.targetEpoch}|d=${params.senderDir}|pk=${params.nextPubKeyB64}`;
  return encoder.encode(canonical);
}

export function buildRekeyConfirmTranscript(params: {
  stage: "ack" | "confirm" | "committed";
  roomHash: string;
  targetEpoch: number;
  senderDir: KeyDirection;
  safetyHashPrefix: string;
}): Uint8Array {
  const canonical =
    `cipherpeer:rekey-confirm:v2|s=${params.stage}|r=${params.roomHash}|te=${params.targetEpoch}` +
    `|d=${params.senderDir}|sh=${params.safetyHashPrefix}`;
  return encoder.encode(canonical);
}

async function signKeyConfirmationMac(params: {
  stage: "ack" | "confirm" | "committed";
  nextKeys: DerivedSessionKeys;
  roomHash: string;
}): Promise<{ safetyHashPrefix: string; confirmMac: string }> {
  const subtle = getSubtle();
  const safetyHashPrefix = params.nextKeys.safetyHashFull.slice(0, 16);
  const transcript = buildRekeyConfirmTranscript({
    stage: params.stage,
    roomHash: params.roomHash,
    targetEpoch: params.nextKeys.epoch,
    senderDir: params.nextKeys.sendDir,
    safetyHashPrefix,
  });
  const macBuf = await subtle.sign(
    "HMAC",
    params.nextKeys.sendRekeyAuthKey,
    transcript as BufferSource
  );
  return {
    safetyHashPrefix,
    confirmMac: bytesToBase64(new Uint8Array(macBuf)),
  };
}

async function verifyKeyConfirmationMac(params: {
  stage: "ack" | "confirm" | "committed";
  nextKeys: DerivedSessionKeys;
  roomHash: string;
  senderDir: KeyDirection;
  safetyHashPrefix: string;
  confirmMac: unknown;
}): Promise<void> {
  const subtle = getSubtle();
  if (params.senderDir !== params.nextKeys.recvDir) {
    throw new CipherError("TAMPER_DETECTED", "Rekey 密钥确认帧方向不匹配，已拒绝提交");
  }
  const expectedPrefix = params.nextKeys.safetyHashFull.slice(0, 16);
  if (params.safetyHashPrefix !== expectedPrefix) {
    throw new CipherError("TAMPER_DETECTED", "Rekey 密钥确认指纹前缀不一致，已拒绝提交");
  }
  if (typeof params.confirmMac !== "string" || params.confirmMac.length !== 44) {
    throw new CipherError("TAMPER_DETECTED", "Rekey 缺少合法的 Epoch N+1 密钥确认标签 (confirmMac)");
  }
  const macBytes = base64ToBytes(params.confirmMac);
  if (macBytes.byteLength !== 32) {
    throw new CipherError("TAMPER_DETECTED", "Rekey 密钥确认标签长度非法");
  }
  const transcript = buildRekeyConfirmTranscript({
    stage: params.stage,
    roomHash: params.roomHash,
    targetEpoch: params.nextKeys.epoch,
    senderDir: params.nextKeys.recvDir,
    safetyHashPrefix: expectedPrefix,
  });
  const ok = await subtle.verify(
    "HMAC",
    params.nextKeys.recvRekeyAuthKey,
    macBytes as BufferSource,
    transcript as BufferSource
  );
  if (!ok) {
    throw new CipherError(
      "TAMPER_DETECTED",
      "Rekey 显式密钥确认 (Key Confirmation) 验签失败：双方新代际密钥不一致或控制帧被篡改"
    );
  }
}

/**
 * Signs an outgoing Rekey control frame with the current active Epoch's directional
 * HMAC-SHA-256 authentication key, binding roomHash, epochs, sender direction, and nextPubKeyB64.
 */
export async function signRekeyControlFrame(params: {
  currentKeys: DerivedSessionKeys;
  roomHash: string;
  kind: "rekey_propose" | "rekey_ack";
  targetEpoch: number;
  nextPubKeyB64: string;
  confirmMac?: string;
}): Promise<ControlWireMessage> {
  const subtle = getSubtle();
  const transcript = buildRekeyTranscript({
    kind: params.kind,
    roomHash: params.roomHash,
    currentEpoch: params.currentKeys.epoch,
    targetEpoch: params.targetEpoch,
    senderDir: params.currentKeys.sendDir,
    nextPubKeyB64: params.nextPubKeyB64,
  });
  const macBuf = await subtle.sign(
    "HMAC",
    params.currentKeys.sendRekeyAuthKey,
    transcript as BufferSource
  );
  const base = {
    targetEpoch: params.targetEpoch,
    nextPubKeyB64: params.nextPubKeyB64,
    senderDir: params.currentKeys.sendDir,
    authMac: bytesToBase64(new Uint8Array(macBuf)),
    ...(params.confirmMac ? { confirmMac: params.confirmMac } : {}),
  };
  return params.kind === "rekey_propose"
    ? { kind: "rekey_propose", ...base }
    : { kind: "rekey_ack", ...base };
}

/**
 * Verifies an incoming Rekey control frame's HMAC-SHA-256 transcript tag before any
 * ECDH key derivation or state transition occurs. Rejects tampered/forged/unsigned frames.
 */
export async function verifyRekeyControlFrame(params: {
  currentKeys: DerivedSessionKeys;
  roomHash: string;
  kind: "rekey_propose" | "rekey_ack";
  payload: unknown;
}): Promise<RekeyControlPayload> {
  const subtle = getSubtle();
  if (!params.payload || typeof params.payload !== "object" || Array.isArray(params.payload)) {
    throw new CipherError("INVALID_FRAME", "Rekey 控制帧结构缺失或非法");
  }
  const p = params.payload as Record<string, unknown>;
  const targetEpoch = p.targetEpoch;
  const nextPubKeyB64 = p.nextPubKeyB64;
  const senderDir = p.senderDir;
  const authMac = p.authMac;
  const confirmMac = typeof p.confirmMac === "string" ? p.confirmMac : undefined;

  if (
    typeof targetEpoch !== "number" ||
    !Number.isInteger(targetEpoch) ||
    targetEpoch !== params.currentKeys.epoch + 1
  ) {
    throw new CipherError(
      "EPOCH_MISMATCH",
      `Rekey 目标代际非法（当前 Epoch ${params.currentKeys.epoch}，收到 ${String(targetEpoch)}）`
    );
  }
  if (typeof nextPubKeyB64 !== "string" || nextPubKeyB64.length > 120) {
    throw new CipherError("INVALID_FRAME", "Rekey 公钥字段缺失或超长");
  }
  if (senderDir !== params.currentKeys.recvDir) {
    throw new CipherError(
      "TAMPER_DETECTED",
      "Rekey 控制帧方向标识不匹配，疑似主动篡改或伪造控制信令"
    );
  }
  const verifiedDir: KeyDirection = params.currentKeys.recvDir;
  if (typeof authMac !== "string" || authMac.length !== 44) {
    throw new CipherError(
      "TAMPER_DETECTED",
      "Rekey 控制帧缺少合法 HMAC-SHA-256 认证标签，已拦截未认证控制信令"
    );
  }

  const macBytes = base64ToBytes(authMac);
  if (macBytes.byteLength !== 32) {
    throw new CipherError("TAMPER_DETECTED", "Rekey 认证标签长度非法");
  }

  const transcript = buildRekeyTranscript({
    kind: params.kind,
    roomHash: params.roomHash,
    currentEpoch: params.currentKeys.epoch,
    targetEpoch,
    senderDir: verifiedDir,
    nextPubKeyB64,
  });

  const ok = await subtle.verify(
    "HMAC",
    params.currentKeys.recvRekeyAuthKey,
    macBytes as BufferSource,
    transcript as BufferSource
  );
  if (!ok) {
    throw new CipherError(
      "TAMPER_DETECTED",
      "Rekey 控制帧 HMAC-SHA-256 认证失败：信令已被主动篡改，已拒绝轮换并保留当前密钥"
    );
  }

  return {
    targetEpoch,
    nextPubKeyB64,
    senderDir: verifiedDir,
    authMac,
    confirmMac,
  };
}

export type RekeyProposeResolution =
  | { action: "ignore_stale_epoch" }
  | { action: "await_peer_ack_as_pklow"; targetEpoch: number }
  | {
      action: "stage_commit";
      staged: StagedRekeyCommit;
      ackFrame: ControlWireMessage;
    };

/**
 * Phase 2 (Responder): validates `rekey_propose` HMAC, derives candidate Epoch N+1 keys,
 * signs `rekey_ack` (Epoch N authMac + Epoch N+1 confirmMac), and STAGES the new keys
 * without discarding Epoch N until explicit `rekey_confirm` completes two-phase commit.
 */
export async function resolveIncomingRekeyPropose(params: {
  currentKeys: DerivedSessionKeys;
  pending: PendingRekeyState | null;
  roomCode: string;
  roomHash: string;
  payload: unknown;
}): Promise<RekeyProposeResolution> {
  const raw = params.payload as Record<string, unknown> | null;
  if (
    raw &&
    typeof raw.targetEpoch === "number" &&
    raw.targetEpoch !== params.currentKeys.epoch + 1
  ) {
    return { action: "ignore_stale_epoch" };
  }

  const verified = await verifyRekeyControlFrame({
    currentKeys: params.currentKeys,
    roomHash: params.roomHash,
    kind: "rekey_propose",
    payload: params.payload,
  });

  if (params.pending && params.pending.targetEpoch === verified.targetEpoch) {
    if (params.currentKeys.isLocalPkLow) {
      return { action: "await_peer_ack_as_pklow", targetEpoch: verified.targetEpoch };
    }
    const derived = await deriveSessionKeys({
      localPrivateKey: params.pending.keyBundle.keyPair.privateKey,
      localPublicKeyRaw: params.pending.keyBundle.publicKeyRaw,
      remotePublicKeyB64: verified.nextPubKeyB64,
      roomCode: params.roomCode,
      roomHash: params.roomHash,
      epoch: verified.targetEpoch,
    });
    const { confirmMac } = await signKeyConfirmationMac({
      stage: "ack",
      nextKeys: derived,
      roomHash: params.roomHash,
    });
    const ackFrame = await signRekeyControlFrame({
      currentKeys: params.currentKeys,
      roomHash: params.roomHash,
      kind: "rekey_ack",
      targetEpoch: verified.targetEpoch,
      nextPubKeyB64: params.pending.keyBundle.publicKeyB64,
      confirmMac,
    });
    return {
      action: "stage_commit",
      staged: {
        role: "responder",
        targetEpoch: verified.targetEpoch,
        nextBundle: params.pending.keyBundle,
        derived,
        tieBreakerNote: "（并发轮换已由 pkLow/pkHigh 字节序与 3-Phase 密钥确认自动仲裁完成，无死锁）",
      },
      ackFrame,
    };
  }

  const nextBundle = await generateEphemeralKeyPair();
  const derived = await deriveSessionKeys({
    localPrivateKey: nextBundle.keyPair.privateKey,
    localPublicKeyRaw: nextBundle.publicKeyRaw,
    remotePublicKeyB64: verified.nextPubKeyB64,
    roomCode: params.roomCode,
    roomHash: params.roomHash,
    epoch: verified.targetEpoch,
  });
  const { confirmMac } = await signKeyConfirmationMac({
    stage: "ack",
    nextKeys: derived,
    roomHash: params.roomHash,
  });
  const ackFrame = await signRekeyControlFrame({
    currentKeys: params.currentKeys,
    roomHash: params.roomHash,
    kind: "rekey_ack",
    targetEpoch: verified.targetEpoch,
    nextPubKeyB64: nextBundle.publicKeyB64,
    confirmMac,
  });
  return {
    action: "stage_commit",
    staged: {
      role: "responder",
      targetEpoch: verified.targetEpoch,
      nextBundle,
      derived,
    },
    ackFrame,
  };
}

/**
 * Phase 3a (Initiator): verifies `rekey_ack` Epoch N authMac, derives Epoch N+1 keys,
 * verifies Responder's Epoch N+1 `confirmMac` (explicit Key Confirmation), and produces
 * Initiator's signed `rekey_confirm` frame before atomic local commit.
 */
export async function resolveIncomingRekeyAck(params: {
  currentKeys: DerivedSessionKeys;
  pending: PendingRekeyState;
  roomCode: string;
  roomHash: string;
  payload: unknown;
}): Promise<{
  nextBundle: EphemeralKeyBundle;
  derived: DerivedSessionKeys;
  confirmFrame: ControlWireMessage;
}> {
  const verified = await verifyRekeyControlFrame({
    currentKeys: params.currentKeys,
    roomHash: params.roomHash,
    kind: "rekey_ack",
    payload: params.payload,
  });
  if (verified.targetEpoch !== params.pending.targetEpoch) {
    throw new CipherError("EPOCH_MISMATCH", "Rekey ACK 代际与待确认状态不一致");
  }
  const derived = await deriveSessionKeys({
    localPrivateKey: params.pending.keyBundle.keyPair.privateKey,
    localPublicKeyRaw: params.pending.keyBundle.publicKeyRaw,
    remotePublicKeyB64: verified.nextPubKeyB64,
    roomCode: params.roomCode,
    roomHash: params.roomHash,
    epoch: verified.targetEpoch,
  });

  // Explicit post-ACK Key Confirmation using NEW Epoch N+1 directional key
  await verifyKeyConfirmationMac({
    stage: "ack",
    nextKeys: derived,
    roomHash: params.roomHash,
    senderDir: derived.recvDir,
    safetyHashPrefix: derived.safetyHashFull.slice(0, 16),
    confirmMac: verified.confirmMac,
  });

  const { safetyHashPrefix, confirmMac } = await signKeyConfirmationMac({
    stage: "confirm",
    nextKeys: derived,
    roomHash: params.roomHash,
  });
  const confirmPayload: RekeyConfirmPayload = {
    targetEpoch: derived.epoch,
    senderDir: derived.sendDir,
    safetyHashPrefix,
    confirmMac,
  };
  return {
    nextBundle: params.pending.keyBundle,
    derived,
    confirmFrame: { kind: "rekey_confirm", ...confirmPayload },
  };
}

/**
 * Phase 3b (Responder): verifies Initiator's `rekey_confirm` HMAC under staged Epoch N+1
 * key before atomically committing the staged keys.
 */
export async function resolveIncomingRekeyConfirm(params: {
  staged: StagedRekeyCommit;
  roomHash: string;
  payload: unknown;
}): Promise<StagedRekeyCommit> {
  if (!params.payload || typeof params.payload !== "object" || Array.isArray(params.payload)) {
    throw new CipherError("INVALID_FRAME", "Rekey 确认帧结构缺失或非法");
  }
  const p = params.payload as Record<string, unknown>;
  if (p.targetEpoch !== params.staged.targetEpoch) {
    throw new CipherError("EPOCH_MISMATCH", "Rekey 确认帧代际与暂存代际不一致");
  }
  if (p.senderDir !== "L2H" && p.senderDir !== "H2L") {
    throw new CipherError("TAMPER_DETECTED", "Rekey 确认帧方向非法");
  }
  if (typeof p.safetyHashPrefix !== "string") {
    throw new CipherError("INVALID_FRAME", "Rekey 确认帧指纹前缀缺失");
  }
  await verifyKeyConfirmationMac({
    stage: "confirm",
    nextKeys: params.staged.derived,
    roomHash: params.roomHash,
    senderDir: p.senderDir,
    safetyHashPrefix: p.safetyHashPrefix,
    confirmMac: p.confirmMac,
  });
  return params.staged;
}

/**
 * Phase 3c (Responder → Initiator): signs an explicit Epoch N+1 commit receipt
 * (`rekey_committed`) proving Responder has atomically switched to Epoch N+1.
 */
export async function signRekeyCommittedFrame(params: {
  nextKeys: DerivedSessionKeys;
  roomHash: string;
}): Promise<ControlWireMessage> {
  const { safetyHashPrefix, confirmMac } = await signKeyConfirmationMac({
    stage: "committed",
    nextKeys: params.nextKeys,
    roomHash: params.roomHash,
  });
  return {
    kind: "rekey_committed",
    targetEpoch: params.nextKeys.epoch,
    senderDir: params.nextKeys.sendDir,
    safetyHashPrefix,
    confirmMac,
  };
}

/**
 * Phase 3d (Initiator): verifies Responder's `rekey_committed` receipt before
 * finalizing local commit from staged Epoch N+1.
 */
export async function resolveIncomingRekeyCommitted(params: {
  staged: StagedRekeyCommit;
  roomHash: string;
  payload: unknown;
}): Promise<StagedRekeyCommit> {
  if (!params.payload || typeof params.payload !== "object" || Array.isArray(params.payload)) {
    throw new CipherError("INVALID_FRAME", "Rekey 提交回执结构缺失或非法");
  }
  const p = params.payload as Record<string, unknown>;
  if (p.targetEpoch !== params.staged.targetEpoch) {
    throw new CipherError("EPOCH_MISMATCH", "Rekey 提交回执代际与暂存代际不一致");
  }
  if (p.senderDir !== "L2H" && p.senderDir !== "H2L") {
    throw new CipherError("TAMPER_DETECTED", "Rekey 提交回执方向非法");
  }
  if (typeof p.safetyHashPrefix !== "string") {
    throw new CipherError("INVALID_FRAME", "Rekey 提交回执指纹前缀缺失");
  }
  await verifyKeyConfirmationMac({
    stage: "committed",
    nextKeys: params.staged.derived,
    roomHash: params.roomHash,
    senderDir: p.senderDir,
    safetyHashPrefix: p.safetyHashPrefix,
    confirmMac: p.confirmMac,
  });
  return params.staged;
}

/**
 * Idempotent Responder recovery: if `rekey_committed` was dropped on the wire and
 * Initiator retransmits `rekey_confirm` for the already-active Epoch N+1, verify
 * the confirm MAC under active keys and re-emit a fresh `rekey_committed` receipt.
 */
export async function resolveIdempotentRekeyConfirm(params: {
  activeKeys: DerivedSessionKeys;
  roomHash: string;
  payload: unknown;
}): Promise<ControlWireMessage> {
  if (!params.payload || typeof params.payload !== "object" || Array.isArray(params.payload)) {
    throw new CipherError("INVALID_FRAME", "Rekey 重传确认帧结构缺失或非法");
  }
  const p = params.payload as Record<string, unknown>;
  if (p.targetEpoch !== params.activeKeys.epoch) {
    throw new CipherError("EPOCH_MISMATCH", "Rekey 重传确认帧代际与当前活跃代际不匹配");
  }
  if (p.senderDir !== "L2H" && p.senderDir !== "H2L") {
    throw new CipherError("TAMPER_DETECTED", "Rekey 重传确认帧方向非法");
  }
  if (typeof p.safetyHashPrefix !== "string") {
    throw new CipherError("INVALID_FRAME", "Rekey 重传确认帧指纹前缀缺失");
  }
  await verifyKeyConfirmationMac({
    stage: "confirm",
    nextKeys: params.activeKeys,
    roomHash: params.roomHash,
    senderDir: p.senderDir,
    safetyHashPrefix: p.safetyHashPrefix,
    confirmMac: p.confirmMac,
  });
  return signRekeyCommittedFrame({
    nextKeys: params.activeKeys,
    roomHash: params.roomHash,
  });
}
