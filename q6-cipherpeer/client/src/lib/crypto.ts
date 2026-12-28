import {
  type CipherEnvelope,
  type EnvelopeMsgType,
  type KeyDirection,
  MAX_CIPHERTEXT_B64_LENGTH,
  MAX_CIPHERTEXT_BYTES,
  MAX_IV_B64_LENGTH,
  MAX_MESSAGE_BYTES,
  MAX_ROOM_CODE_BYTES,
  MIN_ROOM_CODE_LENGTH,
  PBKDF2_PSK_ITERATIONS,
  PBKDF2_ROOM_HASH_ITERATIONS,
  PROTOCOL_VERSION,
} from "@shared/protocol";

export type CipherErrorCode =
  | "INSECURE_CONTEXT"
  | "INVALID_ROOM_CODE"
  | "MESSAGE_EMPTY"
  | "MESSAGE_TOO_LARGE"
  | "IDENTICAL_PUBLIC_KEYS"
  | "INVALID_FRAME"
  | "ROOM_MISMATCH"
  | "DIRECTION_MISMATCH"
  | "EPOCH_MISMATCH"
  | "REPLAY_REJECTED"
  | "TAMPER_DETECTED";

export class CipherError extends Error {
  public readonly code: CipherErrorCode;

  constructor(code: CipherErrorCode, message: string) {
    super(message);
    this.name = "CipherError";
    this.code = code;
  }
}

export function getSubtle(): SubtleCrypto {
  const c = globalThis.crypto;
  if (!c || !c.subtle) {
    throw new CipherError(
      "INSECURE_CONTEXT",
      "当前环境不支持 Web Crypto API（需要 HTTPS 或 localhost 安全上下文），已阻止明文降级。"
    );
  }
  return c.subtle;
}

export function isWebCryptoAvailable(): boolean {
  return Boolean(globalThis.crypto && globalThis.crypto.subtle);
}

const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", { fatal: true });

export function utf8ByteLength(text: string): number {
  return encoder.encode(text).byteLength;
}

/**
 * Truncates a string on valid Unicode code-point boundaries so its UTF-8
 * encoding never exceeds `maxBytes`.
 */
export function truncateUtf8Bytes(text: string, maxBytes: number): string {
  if (utf8ByteLength(text) <= maxBytes) return text;
  let out = "";
  let used = 0;
  for (const ch of Array.from(text)) {
    const len = encoder.encode(ch).byteLength;
    if (used + len > maxBytes) break;
    out += ch;
    used += len;
  }
  return out;
}

export function bytesToBase64(bytes: Uint8Array): string {
  if (typeof Buffer !== "undefined") {
    return Buffer.from(bytes).toString("base64");
  }
  let binary = "";
  for (let i = 0; i < bytes.length; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary);
}

const STRICT_BASE64_REGEX = /^[A-Za-z0-9+/]+={0,2}$/;
const MAX_UINT32 = 0xffffffff;

export function base64ToBytes(b64: string): Uint8Array {
  if (
    typeof b64 !== "string" ||
    b64.length === 0 ||
    b64.length % 4 !== 0 ||
    !STRICT_BASE64_REGEX.test(b64)
  ) {
    throw new CipherError("INVALID_FRAME", "Base64 字段为空或非法");
  }
  try {
    if (typeof Buffer !== "undefined") {
      const buf = Buffer.from(b64, "base64");
      return new Uint8Array(buf.buffer, buf.byteOffset, buf.byteLength);
    }
    const binary = atob(b64);
    const out = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) {
      out[i] = binary.charCodeAt(i);
    }
    return out;
  } catch {
    throw new CipherError("INVALID_FRAME", "Base64 编码格式无效");
  }
}

export function bytesToHex(bytes: Uint8Array): string {
  let out = "";
  for (let i = 0; i < bytes.length; i++) {
    out += bytes[i].toString(16).padStart(2, "0");
  }
  return out;
}

function concatBytes(...arrays: Uint8Array[]): Uint8Array {
  const total = arrays.reduce((sum, arr) => sum + arr.byteLength, 0);
  const out = new Uint8Array(total);
  let offset = 0;
  for (const arr of arrays) {
    out.set(arr, offset);
    offset += arr.byteLength;
  }
  return out;
}

function uint32BE(n: number): Uint8Array {
  const buf = new ArrayBuffer(4);
  new DataView(buf).setUint32(0, n >>> 0, false);
  return new Uint8Array(buf);
}

/**
 * Generates a high-entropy, human-readable 16-char room code (~80 bits entropy)
 * using unambiguous Base32 alphabet. Never sent in raw form to the server.
 */
const ROOM_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ";

export function generateRoomCode(): string {
  const rand = new Uint8Array(16);
  globalThis.crypto.getRandomValues(rand);
  let raw = "";
  for (let i = 0; i < 16; i++) {
    raw += ROOM_ALPHABET[rand[i] % ROOM_ALPHABET.length];
  }
  return `${raw.slice(0, 4)}-${raw.slice(4, 8)}-${raw.slice(8, 12)}-${raw.slice(12, 16)}`;
}

export function normalizeRoomCode(code: string): string {
  return code.trim();
}

export interface RoomCodeEntropyCheck {
  valid: boolean;
  reason?: string;
  byteLength: number;
  codePointCount: number;
  uniqueCount: number;
  charClasses: number;
  totalEntropyBits: number;
}

function hasLongSequentialRun(chars: string[], runThreshold = 6): boolean {
  let asc = 1;
  let desc = 1;
  for (let i = 1; i < chars.length; i++) {
    const prev = chars[i - 1].toLowerCase().codePointAt(0) ?? 0;
    const curr = chars[i].toLowerCase().codePointAt(0) ?? 0;
    const isAsciiAlphaNum =
      ((prev >= 48 && prev <= 57) || (prev >= 97 && prev <= 122)) &&
      ((curr >= 48 && curr <= 57) || (curr >= 97 && curr <= 122));
    if (isAsciiAlphaNum && curr === prev + 1) {
      asc += 1;
      desc = 1;
    } else if (isAsciiAlphaNum && curr === prev - 1) {
      desc += 1;
      asc = 1;
    } else {
      asc = 1;
      desc = 1;
    }
    if (asc >= runThreshold || desc >= runThreshold) return true;
  }
  const lower = chars.join("").toLowerCase();
  const keyboardWalks = ["qwertyuiop", "asdfghjkl", "zxcvbnm", "poiuytrewq", "lkjhgfdsa"];
  return keyboardWalks.some(w => lower.includes(w.slice(0, 6)));
}

/**
 * (P1 / B12) Real entropy & character-complexity evaluation for room codes.
 * Rejects short codes, single-character repeats ("AAAAAAAAAAAA"), sequential runs
 * ("123456789012"), and narrow-alphabet low-entropy strings.
 */
export function evaluateRoomCodeEntropy(roomCode: string): RoomCodeEntropyCheck {
  const normalized = normalizeRoomCode(roomCode);
  const chars = Array.from(normalized);
  const codePointCount = chars.length;
  const byteLength = utf8ByteLength(normalized);

  if (codePointCount < MIN_ROOM_CODE_LENGTH) {
    return {
      valid: false,
      reason: `房间口令至少需要 ${MIN_ROOM_CODE_LENGTH} 个字符且满足复杂度与香农熵要求`,
      byteLength,
      codePointCount,
      uniqueCount: new Set(chars).size,
      charClasses: 0,
      totalEntropyBits: 0,
    };
  }
  if (byteLength > MAX_ROOM_CODE_BYTES) {
    return {
      valid: false,
      reason: `房间口令 UTF-8 编码不能超过 ${MAX_ROOM_CODE_BYTES} 字节（当前 ${byteLength} 字节）`,
      byteLength,
      codePointCount,
      uniqueCount: new Set(chars).size,
      charClasses: 0,
      totalEntropyBits: 0,
    };
  }

  const freq = new Map<string, number>();
  let hasLower = false;
  let hasUpper = false;
  let hasDigit = false;
  let hasSymbol = false;
  let hasUnicode = false;

  for (const ch of chars) {
    freq.set(ch, (freq.get(ch) ?? 0) + 1);
    const cp = ch.codePointAt(0) ?? 0;
    if (cp >= 97 && cp <= 122) hasLower = true;
    else if (cp >= 65 && cp <= 90) hasUpper = true;
    else if (cp >= 48 && cp <= 57) hasDigit = true;
    else if (cp > 127) hasUnicode = true;
    else hasSymbol = true;
  }

  const uniqueCount = freq.size;
  const charClasses =
    Number(hasLower) + Number(hasUpper) + Number(hasDigit) + Number(hasSymbol) + Number(hasUnicode);

  let shannonPerSymbol = 0;
  for (const count of Array.from(freq.values())) {
    const p = count / codePointCount;
    shannonPerSymbol -= p * Math.log2(p);
  }
  const totalEntropyBits = shannonPerSymbol * codePointCount;

  if (hasLongSequentialRun(chars)) {
    return {
      valid: false,
      reason: "检测到连续递增/递减或键盘序列（低熵弱口令），请使用随机高熵口令",
      byteLength,
      codePointCount,
      uniqueCount,
      charClasses,
      totalEntropyBits,
    };
  }

  if (uniqueCount < 6) {
    return {
      valid: false,
      reason: "口令独立字符过少（疑似重复字符弱口令），请使用随机高熵口令",
      byteLength,
      codePointCount,
      uniqueCount,
      charClasses,
      totalEntropyBits,
    };
  }

  const passesThreeClass = charClasses >= 3 && uniqueCount >= 6 && totalEntropyBits >= 36;
  const passesTwoClass = charClasses >= 2 && uniqueCount >= 8 && totalEntropyBits >= 42;

  if (!passesThreeClass && !passesTwoClass) {
    return {
      valid: false,
      reason:
        "口令复杂度或香农熵不足（需至少 3 类字符，或 2 类字符且含 ≥8 个独立字符及足够熵值；建议点击右上角随机生成）",
      byteLength,
      codePointCount,
      uniqueCount,
      charClasses,
      totalEntropyBits,
    };
  }

  return {
    valid: true,
    byteLength,
    codePointCount,
    uniqueCount,
    charClasses,
    totalEntropyBits,
  };
}

export function assertValidRoomCode(roomCode: string): string {
  const normalized = normalizeRoomCode(roomCode);
  const check = evaluateRoomCodeEntropy(normalized);
  if (!check.valid) {
    throw new CipherError("INVALID_ROOM_CODE", check.reason ?? "房间口令熵值不足");
  }
  return normalized;
}

export async function sha256(data: Uint8Array): Promise<Uint8Array> {
  const subtle = getSubtle();
  const digest = await subtle.digest("SHA-256", data as BufferSource);
  return new Uint8Array(digest);
}

/**
 * Native Web Crypto PBKDF2-SHA-256 slow KDF stretching (zero external dependencies).
 * Raises offline dictionary cost for both roomHash routing digests and HKDF PSK material.
 */
export async function pbkdf2Sha256(
  secret: string,
  saltDomain: string,
  iterations: number
): Promise<Uint8Array> {
  const subtle = getSubtle();
  const keyMaterial = await subtle.importKey(
    "raw",
    encoder.encode(secret) as BufferSource,
    "PBKDF2",
    false,
    ["deriveBits"]
  );
  const bits = await subtle.deriveBits(
    {
      name: "PBKDF2",
      hash: "SHA-256",
      salt: encoder.encode(saltDomain) as BufferSource,
      iterations,
    },
    keyMaterial,
    256
  );
  return new Uint8Array(bits);
}

/**
 * One-way PBKDF2-SHA-256 room routing hash sent to the signaling server.
 * The server NEVER receives raw roomCode.
 * Enforces non-empty + exact UTF-8 byte cap (<= 128 bytes).
 */
export async function deriveRoomHash(roomCode: string): Promise<string> {
  const normalized = normalizeRoomCode(roomCode);
  const byteLen = utf8ByteLength(normalized);
  if (byteLen === 0) {
    throw new CipherError("INVALID_ROOM_CODE", "房间口令不能为空");
  }
  if (byteLen > MAX_ROOM_CODE_BYTES) {
    throw new CipherError(
      "INVALID_ROOM_CODE",
      `房间口令 UTF-8 编码不能超过 ${MAX_ROOM_CODE_BYTES} 字节`
    );
  }
  const digest = await pbkdf2Sha256(
    normalized,
    "cipherpeer:room-hash:v2:salt",
    PBKDF2_ROOM_HASH_ITERATIONS
  );
  return bytesToHex(digest);
}

export interface EphemeralKeyBundle {
  keyPair: CryptoKeyPair;
  publicKeyRaw: Uint8Array;
  publicKeyB64: string;
}

/**
 * Generates a non-extractable ephemeral ECDH P-256 keypair.
 * Private key never leaves the Web Crypto internal handle.
 */
export async function generateEphemeralKeyPair(): Promise<EphemeralKeyBundle> {
  const subtle = getSubtle();
  const keyPair = await subtle.generateKey(
    { name: "ECDH", namedCurve: "P-256" },
    false,
    ["deriveBits"]
  );
  const rawBuf = await subtle.exportKey("raw", keyPair.publicKey);
  const publicKeyRaw = new Uint8Array(rawBuf);
  return {
    keyPair,
    publicKeyRaw,
    publicKeyB64: bytesToBase64(publicKeyRaw),
  };
}

export async function importRemotePublicKey(publicKeyB64: string): Promise<{
  publicKey: CryptoKey;
  publicKeyRaw: Uint8Array;
}> {
  const subtle = getSubtle();
  if (typeof publicKeyB64 !== "string" || publicKeyB64.length > 120) {
    throw new CipherError("INVALID_FRAME", "对端 ECDH P-256 公钥长度非法");
  }
  const publicKeyRaw = base64ToBytes(publicKeyB64);
  if (publicKeyRaw.byteLength !== 65 || publicKeyRaw[0] !== 0x04) {
    throw new CipherError("INVALID_FRAME", "对端 ECDH P-256 公钥格式非法");
  }
  try {
    const publicKey = await subtle.importKey(
      "raw",
      publicKeyRaw as BufferSource,
      { name: "ECDH", namedCurve: "P-256" },
      true,
      []
    );
    return { publicKey, publicKeyRaw };
  } catch {
    throw new CipherError("INVALID_FRAME", "对端 ECDH P-256 公钥点无效");
  }
}

/**
 * Canonical lexicographical byte comparison for deterministic key ordering
 * and concurrent Rekey tie-breaking, independent of join order or socketId.
 */
export function comparePublicKeyBytes(a: Uint8Array, b: Uint8Array): -1 | 0 | 1 {
  const len = Math.min(a.byteLength, b.byteLength);
  for (let i = 0; i < len; i++) {
    if (a[i] < b[i]) return -1;
    if (a[i] > b[i]) return 1;
  }
  if (a.byteLength < b.byteLength) return -1;
  if (a.byteLength > b.byteLength) return 1;
  return 0;
}

export interface DerivedSessionKeys {
  epoch: number;
  sendKey: CryptoKey;
  recvKey: CryptoKey;
  sendRekeyAuthKey: CryptoKey;
  recvRekeyAuthKey: CryptoKey;
  sendDir: KeyDirection;
  recvDir: KeyDirection;
  isLocalPkLow: boolean;
  safetyNumber: string; // 6 groups of 4 hex chars
  safetyHashFull: string; // Full 64-char SHA-256 hex
  identiconMatrix: boolean[][]; // 5x5 symmetric visual grid
}

/**
 * Derives canonically ordered directional AES-256-GCM chat keys AND
 * directional HMAC-SHA-256 Rekey control-plane authentication keys via HKDF-SHA-256.
 */
export async function deriveSessionKeys(params: {
  localPrivateKey: CryptoKey;
  localPublicKeyRaw: Uint8Array;
  remotePublicKeyB64: string;
  roomCode: string;
  roomHash: string;
  epoch: number;
}): Promise<DerivedSessionKeys> {
  const subtle = getSubtle();
  const { localPrivateKey, localPublicKeyRaw, remotePublicKeyB64, roomCode, roomHash, epoch } =
    params;
  const validatedRoomCode = assertValidRoomCode(roomCode);

  const { publicKey: remotePublicKey, publicKeyRaw: remotePublicKeyRaw } =
    await importRemotePublicKey(remotePublicKeyB64);

  const cmp = comparePublicKeyBytes(localPublicKeyRaw, remotePublicKeyRaw);
  if (cmp === 0) {
    throw new CipherError("IDENTICAL_PUBLIC_KEYS", "本地与对端临时公钥异常一致，已终止握手");
  }

  const isLocalPkLow = cmp < 0;
  const pkLow = isLocalPkLow ? localPublicKeyRaw : remotePublicKeyRaw;
  const pkHigh = isLocalPkLow ? remotePublicKeyRaw : localPublicKeyRaw;

  // 1. Ephemeral ECDH shared secret (32 bytes)
  let sharedBitsBuf: ArrayBuffer;
  try {
    sharedBitsBuf = await subtle.deriveBits(
      { name: "ECDH", public: remotePublicKey },
      localPrivateKey,
      256
    );
  } catch {
    throw new CipherError("INVALID_FRAME", "ECDH P-256 共享密钥派生失败，对端公钥点可能无效");
  }
  const sharedSecret = new Uint8Array(sharedBitsBuf);

  // 2. Mix original high-entropy roomCode PSK (never sent to server) into HKDF IKM
  // Stretched via Web Crypto PBKDF2-SHA-256 (100,000 iterations) to slow offline guessing
  const roomPsk = await pbkdf2Sha256(
    validatedRoomCode,
    `cipherpeer:psk:v2:salt:${roomHash}`,
    PBKDF2_PSK_ITERATIONS
  );
  const ikm = concatBytes(sharedSecret, roomPsk);

  const hkdfBaseKey = await subtle.importKey("raw", ikm as BufferSource, "HKDF", false, [
    "deriveKey",
  ]);

  // 3. Domain-separated Salt bound to canonical keys, roomHash, and epoch
  const salt = await sha256(
    concatBytes(
      encoder.encode("cipherpeer:v1:salt:"),
      pkLow,
      pkHigh,
      encoder.encode(roomHash),
      uint32BE(epoch)
    )
  );

  // 4. Derive least-privilege directional AES-256-GCM keys & HMAC-SHA-256 Rekey auth keys
  const lowToHighInfo = encoder.encode(`cipherpeer:v1:aes256gcm:L2H:epoch:${epoch}`);
  const highToLowInfo = encoder.encode(`cipherpeer:v1:aes256gcm:H2L:epoch:${epoch}`);
  const rekeyL2HInfo = encoder.encode(`cipherpeer:v1:rekey-auth:L2H:epoch:${epoch}`);
  const rekeyH2LInfo = encoder.encode(`cipherpeer:v1:rekey-auth:H2L:epoch:${epoch}`);

  const sendInfo = isLocalPkLow ? lowToHighInfo : highToLowInfo;
  const recvInfo = isLocalPkLow ? highToLowInfo : lowToHighInfo;
  const sendRekeyInfo = isLocalPkLow ? rekeyL2HInfo : rekeyH2LInfo;
  const recvRekeyInfo = isLocalPkLow ? rekeyH2LInfo : rekeyL2HInfo;

  const [sendKey, recvKey, sendRekeyAuthKey, recvRekeyAuthKey] = await Promise.all([
    subtle.deriveKey(
      { name: "HKDF", hash: "SHA-256", salt: salt as BufferSource, info: sendInfo },
      hkdfBaseKey,
      { name: "AES-GCM", length: 256 },
      false,
      ["encrypt"]
    ),
    subtle.deriveKey(
      { name: "HKDF", hash: "SHA-256", salt: salt as BufferSource, info: recvInfo },
      hkdfBaseKey,
      { name: "AES-GCM", length: 256 },
      false,
      ["decrypt"]
    ),
    subtle.deriveKey(
      { name: "HKDF", hash: "SHA-256", salt: salt as BufferSource, info: sendRekeyInfo },
      hkdfBaseKey,
      { name: "HMAC", hash: "SHA-256", length: 256 },
      false,
      ["sign"]
    ),
    subtle.deriveKey(
      { name: "HKDF", hash: "SHA-256", salt: salt as BufferSource, info: recvRekeyInfo },
      hkdfBaseKey,
      { name: "HMAC", hash: "SHA-256", length: 256 },
      false,
      ["verify"]
    ),
  ]);

  // 5. Compute Safety Number & 5x5 symmetric geometric identicon bound to canonical pubkeys + epoch
  const safetyBytes = await sha256(
    concatBytes(
      encoder.encode("cipherpeer:v1:safety:"),
      pkLow,
      pkHigh,
      encoder.encode(roomHash),
      uint32BE(epoch)
    )
  );
  const safetyHashFull = bytesToHex(safetyBytes).toUpperCase();
  const safetyNumber = [
    safetyHashFull.slice(0, 4),
    safetyHashFull.slice(4, 8),
    safetyHashFull.slice(8, 12),
    safetyHashFull.slice(12, 16),
    safetyHashFull.slice(16, 20),
    safetyHashFull.slice(20, 24),
  ].join(" ");

  const identiconMatrix: boolean[][] = [];
  let bitCursor = 0;
  for (let row = 0; row < 5; row++) {
    const r: boolean[] = [false, false, false, false, false];
    for (let col = 0; col < 3; col++) {
      const byteVal = safetyBytes[12 + Math.floor(bitCursor / 8)];
      const bit = ((byteVal >> (bitCursor % 8)) & 1) === 1;
      r[col] = bit;
      r[4 - col] = bit;
      bitCursor++;
    }
    identiconMatrix.push(r);
  }

  return {
    epoch,
    sendKey,
    recvKey,
    sendRekeyAuthKey,
    recvRekeyAuthKey,
    sendDir: isLocalPkLow ? "L2H" : "H2L",
    recvDir: isLocalPkLow ? "H2L" : "L2H",
    isLocalPkLow,
    safetyNumber,
    safetyHashFull,
    identiconMatrix,
  };
}

export function buildCanonicalAad(params: {
  version: number;
  roomHash: string;
  dir: KeyDirection;
  epoch: number;
  seq: number;
  msgType: EnvelopeMsgType;
}): Uint8Array {
  const canonical = `v=${params.version}|r=${params.roomHash}|d=${params.dir}|e=${params.epoch}|s=${params.seq}|t=${params.msgType}`;
  return encoder.encode(canonical);
}

export async function encryptEnvelope(params: {
  sendKey: CryptoKey;
  sendDir: KeyDirection;
  roomHash: string;
  epoch: number;
  seq: number;
  plaintext: string;
  msgType?: EnvelopeMsgType;
}): Promise<CipherEnvelope> {
  const subtle = getSubtle();
  const msgType = params.msgType ?? "chat";
  if (
    !Number.isInteger(params.epoch) ||
    params.epoch < 1 ||
    params.epoch > MAX_UINT32 ||
    !Number.isInteger(params.seq) ||
    params.seq < 1 ||
    params.seq > MAX_UINT32
  ) {
    throw new CipherError("INVALID_FRAME", "Epoch 或消息序号超出 32 位正整数安全范围");
  }
  if (typeof params.plaintext !== "string") {
    throw new CipherError("INVALID_FRAME", "明文必须为字符串");
  }
  const plainBytes = encoder.encode(params.plaintext);

  if (plainBytes.byteLength === 0) {
    throw new CipherError("MESSAGE_EMPTY", "不能发送空消息");
  }
  if (plainBytes.byteLength > MAX_MESSAGE_BYTES) {
    throw new CipherError(
      "MESSAGE_TOO_LARGE",
      `消息超过上限（最大 ${MAX_MESSAGE_BYTES} 字节，当前 ${plainBytes.byteLength} 字节）`
    );
  }

  // Unique 96-bit IV: [32-bit epoch || 32-bit seq || 32-bit CSPRNG random]
  const randTail = new Uint8Array(4);
  globalThis.crypto.getRandomValues(randTail);
  const ivBytes = concatBytes(uint32BE(params.epoch), uint32BE(params.seq), randTail);

  const aadBytes = buildCanonicalAad({
    version: PROTOCOL_VERSION,
    roomHash: params.roomHash,
    dir: params.sendDir,
    epoch: params.epoch,
    seq: params.seq,
    msgType,
  });
  const aadDigestBytes = await sha256(aadBytes);
  const aadDigest = bytesToHex(aadDigestBytes).slice(0, 16);

  const ctBuf = await subtle.encrypt(
    {
      name: "AES-GCM",
      iv: ivBytes as BufferSource,
      additionalData: aadBytes as BufferSource,
      tagLength: 128,
    },
    params.sendKey,
    plainBytes as BufferSource
  );

  return {
    v: PROTOCOL_VERSION,
    roomHash: params.roomHash,
    dir: params.sendDir,
    epoch: params.epoch,
    seq: params.seq,
    msgType,
    iv: bytesToBase64(ivBytes),
    ct: bytesToBase64(new Uint8Array(ctBuf)),
    aadDigest,
  };
}

export async function decryptEnvelope(params: {
  recvKey: CryptoKey;
  expectedRecvDir: KeyDirection;
  expectedRoomHash: string;
  expectedEpoch: number;
  lastRecvSeq: number;
  envelope: CipherEnvelope;
}): Promise<{ plaintext: string; nextRecvSeq: number }> {
  const subtle = getSubtle();
  const { envelope } = params;

  if (
    !envelope ||
    typeof envelope !== "object" ||
    envelope.v !== PROTOCOL_VERSION ||
    typeof envelope.iv !== "string" ||
    typeof envelope.ct !== "string" ||
    !Number.isInteger(envelope.seq) ||
    envelope.seq < 1 ||
    envelope.seq > MAX_UINT32 ||
    !Number.isInteger(envelope.epoch) ||
    envelope.epoch < 1 ||
    envelope.epoch > MAX_UINT32 ||
    envelope.msgType !== "chat"
  ) {
    throw new CipherError("INVALID_FRAME", "密文封包结构损坏或协议版本不兼容");
  }

  // (P1 / B11) Pre-decode Base64 string length budget BEFORE allocating decoded buffers
  if (envelope.iv.length > MAX_IV_B64_LENGTH || envelope.ct.length > MAX_CIPHERTEXT_B64_LENGTH) {
    throw new CipherError(
      "MESSAGE_TOO_LARGE",
      `密文 Base64 长度超出接收端安全预算（上限 ${MAX_CIPHERTEXT_B64_LENGTH} 字符），已在解码前丢弃`
    );
  }

  if (envelope.roomHash !== params.expectedRoomHash) {
    throw new CipherError("ROOM_MISMATCH", "封包房间哈希不匹配，疑似跨房注入");
  }

  if (envelope.dir !== params.expectedRecvDir) {
    throw new CipherError("DIRECTION_MISMATCH", "密钥方向标识异常，已拒绝解密");
  }

  if (envelope.epoch !== params.expectedEpoch) {
    throw new CipherError(
      "EPOCH_MISMATCH",
      `密钥代际不匹配（期望 Epoch ${params.expectedEpoch}，收到 Epoch ${envelope.epoch}）`
    );
  }

  if (envelope.seq <= params.lastRecvSeq) {
    throw new CipherError(
      "REPLAY_REJECTED",
      `检测到重放或乱序包（序号 #${envelope.seq} <= 已接收 #${params.lastRecvSeq}），已拦截`
    );
  }

  const ivBytes = base64ToBytes(envelope.iv);
  const ctBytes = base64ToBytes(envelope.ct);
  if (ivBytes.byteLength !== 12 || ctBytes.byteLength < 17 || ctBytes.byteLength > MAX_CIPHERTEXT_BYTES) {
    throw new CipherError("INVALID_FRAME", "IV 或密文认证标签长度非法");
  }

  const aadBytes = buildCanonicalAad({
    version: envelope.v,
    roomHash: envelope.roomHash,
    dir: envelope.dir,
    epoch: envelope.epoch,
    seq: envelope.seq,
    msgType: envelope.msgType,
  });

  try {
    const plainBuf = await subtle.decrypt(
      {
        name: "AES-GCM",
        iv: ivBytes as BufferSource,
        additionalData: aadBytes as BufferSource,
        tagLength: 128,
      },
      params.recvKey,
      ctBytes as BufferSource
    );
    const plainBytes = new Uint8Array(plainBuf);
    if (plainBytes.byteLength === 0 || plainBytes.byteLength > MAX_MESSAGE_BYTES) {
      throw new CipherError(
        "MESSAGE_TOO_LARGE",
        `解密后明文超出接收端上限（最大 ${MAX_MESSAGE_BYTES} 字节，收到 ${plainBytes.byteLength} 字节），已拒绝渲染`
      );
    }
    const plaintext = decoder.decode(plainBytes);
    return {
      plaintext,
      nextRecvSeq: envelope.seq,
    };
  } catch (err) {
    if (err instanceof CipherError) throw err;
    throw new CipherError(
      "TAMPER_DETECTED",
      "AES-256-GCM 认证标签或 AAD 校验失败：密文已被篡改或密钥不匹配，已安全拒绝。"
    );
  }
}

export function flipOneBitInEnvelope(envelope: CipherEnvelope): CipherEnvelope {
  const bytes = base64ToBytes(envelope.ct);
  const mutated = new Uint8Array(bytes);
  mutated[0] ^= 0x01;
  return {
    ...envelope,
    ct: bytesToBase64(mutated),
  };
}

export function tamperEnvelopeSeq(envelope: CipherEnvelope): CipherEnvelope {
  return {
    ...envelope,
    seq: envelope.seq + 1,
  };
}
