import { spawn } from "child_process";
import { existsSync } from "fs";
import { createServer } from "http";
import { createDecipheriv, createHash, hkdfSync, pbkdf2Sync } from "crypto";
import type { IncomingMessage } from "http";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import WebSocket, { WebSocketServer } from "ws";
import {
  CipherError,
  assertValidRoomCode,
  decryptEnvelope,
  deriveRoomHash,
  deriveSessionKeys,
  encryptEnvelope,
  evaluateRoomCodeEntropy,
  flipOneBitInEnvelope,
  generateEphemeralKeyPair,
  generateRoomCode,
  pbkdf2Sha256,
  tamperEnvelopeSeq,
  truncateUtf8Bytes,
} from "../client/src/lib/crypto";
import {
  resolveIncomingRekeyAck,
  resolveIncomingRekeyConfirm,
  resolveIncomingRekeyPropose,
  signRekeyControlFrame,
} from "../client/src/lib/rekeyProtocol";
import { CipherSessionController } from "../client/src/lib/sessionEngine";
import { parseDataChannelFrame } from "../client/src/lib/sessionTransport";
import { buildSecurityHeaders } from "./_core/securityHeaders";
import {
  attachSignalingServer,
  isAllowedUpgradeOrigin,
  type SignalingServerHandle,
} from "./signaling";
import {
  MAX_DC_FRAME_BYTES,
  PBKDF2_PSK_ITERATIONS,
  PBKDF2_ROOM_HASH_ITERATIONS,
  type ControlWireMessage,
  type ServerToClientMessage,
} from "../shared/protocol";

describe("CipherPeer Web Crypto E2EE Protocol", () => {
  it("derives identical canonical directional keys and Safety Number regardless of join order", async () => {
    const roomCode = generateRoomCode();
    const roomHash = await deriveRoomHash(roomCode);
    const kpA = await generateEphemeralKeyPair();
    const kpB = await generateEphemeralKeyPair();

    const keysA = await deriveSessionKeys({
      localPrivateKey: kpA.keyPair.privateKey,
      localPublicKeyRaw: kpA.publicKeyRaw,
      remotePublicKeyB64: kpB.publicKeyB64,
      roomCode,
      roomHash,
      epoch: 1,
    });
    const keysB = await deriveSessionKeys({
      localPrivateKey: kpB.keyPair.privateKey,
      localPublicKeyRaw: kpB.publicKeyRaw,
      remotePublicKeyB64: kpA.publicKeyB64,
      roomCode,
      roomHash,
      epoch: 1,
    });

    // Exactly one side is pkLow and directions are complementary
    expect(keysA.isLocalPkLow).toBe(!keysB.isLocalPkLow);
    expect(keysA.sendDir).toBe(keysB.recvDir);
    expect(keysB.sendDir).toBe(keysA.recvDir);
    expect(keysA.safetyNumber).toBe(keysB.safetyNumber);

    // Bidirectional encryption/decryption works cleanly
    const envA2B = await encryptEnvelope({
      sendKey: keysA.sendKey,
      sendDir: keysA.sendDir,
      roomHash,
      epoch: 1,
      seq: 1,
      plaintext: "你好，CipherPeer 端到端加密消息 #1",
    });
    const decB = await decryptEnvelope({
      recvKey: keysB.recvKey,
      expectedRecvDir: keysB.recvDir,
      expectedRoomHash: roomHash,
      expectedEpoch: 1,
      lastRecvSeq: 0,
      envelope: envA2B,
    });
    expect(decB.plaintext).toBe("你好，CipherPeer 端到端加密消息 #1");
    expect(decB.nextRecvSeq).toBe(1);

    const envB2A = await encryptEnvelope({
      sendKey: keysB.sendKey,
      sendDir: keysB.sendDir,
      roomHash,
      epoch: 1,
      seq: 1,
      plaintext: "Reply from Peer B — verified!",
    });
    const decA = await decryptEnvelope({
      recvKey: keysA.recvKey,
      expectedRecvDir: keysA.recvDir,
      expectedRoomHash: roomHash,
      expectedEpoch: 1,
      lastRecvSeq: 0,
      envelope: envB2A,
    });
    expect(decA.plaintext).toBe("Reply from Peer B — verified!");
  });

  it("blocks signaling MITM via BOTH raw roomCode HKDF binding AND Safety Number mismatch", async () => {
    const realRoomCode = "K7M9-P4X2-R8V5-T3N6";
    const roomHash = await deriveRoomHash(realRoomCode);
    const kpAlice = await generateEphemeralKeyPair();
    const kpBob = await generateEphemeralKeyPair();
    const kpMallory = await generateEphemeralKeyPair();

    // Malicious signaling server substitutes Mallory's pubkey to both Alice and Bob,
    // without knowing realRoomCode (server only saw roomHash!)
    const keysAlice = await deriveSessionKeys({
      localPrivateKey: kpAlice.keyPair.privateKey,
      localPublicKeyRaw: kpAlice.publicKeyRaw,
      remotePublicKeyB64: kpMallory.publicKeyB64,
      roomCode: realRoomCode,
      roomHash,
      epoch: 1,
    });
    const keysBob = await deriveSessionKeys({
      localPrivateKey: kpBob.keyPair.privateKey,
      localPublicKeyRaw: kpBob.publicKeyRaw,
      remotePublicKeyB64: kpMallory.publicKeyB64,
      roomCode: realRoomCode,
      roomHash,
      epoch: 1,
    });

    // 1. Out-of-band Safety Number MUST mismatch between Alice and Bob
    expect(keysAlice.safetyNumber).not.toBe(keysBob.safetyNumber);

    // 2. Even if Mallory guesses a wrong roomCode, Mallory CANNOT decrypt Alice's ciphertext
    const keysMalloryGuess = await deriveSessionKeys({
      localPrivateKey: kpMallory.keyPair.privateKey,
      localPublicKeyRaw: kpMallory.publicKeyRaw,
      remotePublicKeyB64: kpAlice.publicKeyB64,
      roomCode: "WRONG-GUESS-0000",
      roomHash,
      epoch: 1,
    });

    const aliceEnv = await encryptEnvelope({
      sendKey: keysAlice.sendKey,
      sendDir: keysAlice.sendDir,
      roomHash,
      epoch: 1,
      seq: 1,
      plaintext: "TOP_SECRET_MITM_TEST",
    });

    await expect(
      decryptEnvelope({
        recvKey: keysMalloryGuess.recvKey,
        expectedRecvDir: keysMalloryGuess.recvDir,
        expectedRoomHash: roomHash,
        expectedEpoch: 1,
        lastRecvSeq: 0,
        envelope: aliceEnv,
      })
    ).rejects.toMatchObject({ code: "TAMPER_DETECTED" });
  });

  it("rejects 1-bit ciphertext tamper, AAD sequence tamper, and replay attacks", async () => {
    const roomCode = "TEST-ROOM-4096-SAFE";
    const roomHash = await deriveRoomHash(roomCode);
    const kpA = await generateEphemeralKeyPair();
    const kpB = await generateEphemeralKeyPair();

    const keysA = await deriveSessionKeys({
      localPrivateKey: kpA.keyPair.privateKey,
      localPublicKeyRaw: kpA.publicKeyRaw,
      remotePublicKeyB64: kpB.publicKeyB64,
      roomCode,
      roomHash,
      epoch: 1,
    });
    const keysB = await deriveSessionKeys({
      localPrivateKey: kpB.keyPair.privateKey,
      localPublicKeyRaw: kpB.publicKeyRaw,
      remotePublicKeyB64: kpA.publicKeyB64,
      roomCode,
      roomHash,
      epoch: 1,
    });

    const validEnv = await encryptEnvelope({
      sendKey: keysA.sendKey,
      sendDir: keysA.sendDir,
      roomHash,
      epoch: 1,
      seq: 1,
      plaintext: "Authentic payload",
    });

    // 1. 1-bit ciphertext tamper -> TAMPER_DETECTED
    await expect(
      decryptEnvelope({
        recvKey: keysB.recvKey,
        expectedRecvDir: keysB.recvDir,
        expectedRoomHash: roomHash,
        expectedEpoch: 1,
        lastRecvSeq: 0,
        envelope: flipOneBitInEnvelope(validEnv),
      })
    ).rejects.toMatchObject({ code: "TAMPER_DETECTED" });

    // 2. AAD sequence tamper -> TAMPER_DETECTED
    await expect(
      decryptEnvelope({
        recvKey: keysB.recvKey,
        expectedRecvDir: keysB.recvDir,
        expectedRoomHash: roomHash,
        expectedEpoch: 1,
        lastRecvSeq: 0,
        envelope: tamperEnvelopeSeq(validEnv),
      })
    ).rejects.toMatchObject({ code: "TAMPER_DETECTED" });

    // 3. Valid decrypt succeeds and advances lastRecvSeq to 1
    const ok = await decryptEnvelope({
      recvKey: keysB.recvKey,
      expectedRecvDir: keysB.recvDir,
      expectedRoomHash: roomHash,
      expectedEpoch: 1,
      lastRecvSeq: 0,
      envelope: validEnv,
    });
    expect(ok.nextRecvSeq).toBe(1);

    // 4. Replaying the exact same valid envelope -> REPLAY_REJECTED
    await expect(
      decryptEnvelope({
        recvKey: keysB.recvKey,
        expectedRecvDir: keysB.recvDir,
        expectedRoomHash: roomHash,
        expectedEpoch: 1,
        lastRecvSeq: ok.nextRecvSeq,
        envelope: validEnv,
      })
    ).rejects.toMatchObject({ code: "REPLAY_REJECTED" });
  });

  it("isolates old epoch keys after Rekey (Epoch 1 -> Epoch 2) and rejects empty/oversized messages", async () => {
    const roomCode = "REKEY-EPOCH-ROOM-99";
    const roomHash = await deriveRoomHash(roomCode);
    const kpA1 = await generateEphemeralKeyPair();
    const kpB1 = await generateEphemeralKeyPair();

    const keysB1 = await deriveSessionKeys({
      localPrivateKey: kpB1.keyPair.privateKey,
      localPublicKeyRaw: kpB1.publicKeyRaw,
      remotePublicKeyB64: kpA1.publicKeyB64,
      roomCode,
      roomHash,
      epoch: 1,
    });

    // Rekey to Epoch 2 with fresh ephemeral ECDH pairs
    const kpA2 = await generateEphemeralKeyPair();
    const kpB2 = await generateEphemeralKeyPair();
    const keysA2 = await deriveSessionKeys({
      localPrivateKey: kpA2.keyPair.privateKey,
      localPublicKeyRaw: kpA2.publicKeyRaw,
      remotePublicKeyB64: kpB2.publicKeyB64,
      roomCode,
      roomHash,
      epoch: 2,
    });
    const keysB2 = await deriveSessionKeys({
      localPrivateKey: kpB2.keyPair.privateKey,
      localPublicKeyRaw: kpB2.publicKeyRaw,
      remotePublicKeyB64: kpA2.publicKeyB64,
      roomCode,
      roomHash,
      epoch: 2,
    });

    expect(keysA2.safetyNumber).toBe(keysB2.safetyNumber);
    expect(keysA2.safetyNumber).not.toBe(keysB1.safetyNumber);

    const envEpoch2 = await encryptEnvelope({
      sendKey: keysA2.sendKey,
      sendDir: keysA2.sendDir,
      roomHash,
      epoch: 2,
      seq: 1,
      plaintext: "Post-rekey message",
    });

    // Epoch 1 key cannot decrypt Epoch 2 envelope
    await expect(
      decryptEnvelope({
        recvKey: keysB1.recvKey,
        expectedRecvDir: keysB1.recvDir,
        expectedRoomHash: roomHash,
        expectedEpoch: 1,
        lastRecvSeq: 0,
        envelope: envEpoch2,
      })
    ).rejects.toBeInstanceOf(CipherError);

    // Epoch 2 key decrypts cleanly with seq reset to 1
    const dec2 = await decryptEnvelope({
      recvKey: keysB2.recvKey,
      expectedRecvDir: keysB2.recvDir,
      expectedRoomHash: roomHash,
      expectedEpoch: 2,
      lastRecvSeq: 0,
      envelope: envEpoch2,
    });
    expect(dec2.plaintext).toBe("Post-rekey message");

    // Empty & >4KB messages rejected before encryption
    await expect(
      encryptEnvelope({
        sendKey: keysA2.sendKey,
        sendDir: keysA2.sendDir,
        roomHash,
        epoch: 2,
        seq: 2,
        plaintext: "",
      })
    ).rejects.toMatchObject({ code: "MESSAGE_EMPTY" });

    await expect(
      encryptEnvelope({
        sendKey: keysA2.sendKey,
        sendDir: keysA2.sendDir,
        roomHash,
        epoch: 2,
        seq: 2,
        plaintext: "A".repeat(4097),
      })
    ).rejects.toMatchObject({ code: "MESSAGE_TOO_LARGE" });
  });

  it("(I3) handles multi-byte UTF-8 Emoji/CJK boundaries, uint32 extremes, and strict Base64 rejection", async () => {
    // Unicode multi-byte roomCode works cleanly
    const unicodeRoom = "端到端加密密室🔐2026!!";
    const roomHash = await deriveRoomHash(unicodeRoom);

    // Low-entropy short roomCode (<12 chars) & >128 chars MUST be rejected
    expect(() => assertValidRoomCode("0042")).toThrowError(CipherError);
    await expect(deriveRoomHash("A".repeat(129))).rejects.toMatchObject({ code: "INVALID_ROOM_CODE" });
    const kpA = await generateEphemeralKeyPair();
    const kpB = await generateEphemeralKeyPair();
    await expect(
      deriveSessionKeys({
        localPrivateKey: kpA.keyPair.privateKey,
        localPublicKeyRaw: kpA.publicKeyRaw,
        remotePublicKeyB64: kpB.publicKeyB64,
        roomCode: "0042",
        roomHash: await deriveRoomHash("0042"),
        epoch: 1,
      })
    ).rejects.toMatchObject({ code: "INVALID_ROOM_CODE" });

    const keysA = await deriveSessionKeys({
      localPrivateKey: kpA.keyPair.privateKey,
      localPublicKeyRaw: kpA.publicKeyRaw,
      remotePublicKeyB64: kpB.publicKeyB64,
      roomCode: unicodeRoom,
      roomHash,
      epoch: 1,
    });
    const keysB = await deriveSessionKeys({
      localPrivateKey: kpB.keyPair.privateKey,
      localPublicKeyRaw: kpB.publicKeyRaw,
      remotePublicKeyB64: kpA.publicKeyB64,
      roomCode: unicodeRoom,
      roomHash,
      epoch: 1,
    });

    // Exact 4096 bytes of 4-byte UTF-8 emoji (1024 * 4 = 4096B) MUST succeed
    const exact4096Emoji = "🔐".repeat(1024);
    const envExact = await encryptEnvelope({
      sendKey: keysA.sendKey,
      sendDir: keysA.sendDir,
      roomHash,
      epoch: 1,
      seq: 1,
      plaintext: exact4096Emoji,
    });
    const decExact = await decryptEnvelope({
      recvKey: keysB.recvKey,
      expectedRecvDir: keysB.recvDir,
      expectedRoomHash: roomHash,
      expectedEpoch: 1,
      lastRecvSeq: 0,
      envelope: envExact,
    });
    expect(decExact.plaintext).toBe(exact4096Emoji);

    // 4093 ASCII + 1 four-byte emoji = 4097 bytes MUST fail
    await expect(
      encryptEnvelope({
        sendKey: keysA.sendKey,
        sendDir: keysA.sendDir,
        roomHash,
        epoch: 1,
        seq: 2,
        plaintext: "a".repeat(4093) + "🔐",
      })
    ).rejects.toMatchObject({ code: "MESSAGE_TOO_LARGE" });

    // Negative / zero / >uint32 seq & epoch MUST fail cleanly
    for (const badSeq of [-1, 0, 1.5, 0x100000000]) {
      await expect(
        encryptEnvelope({
          sendKey: keysA.sendKey,
          sendDir: keysA.sendDir,
          roomHash,
          epoch: 1,
          seq: badSeq,
          plaintext: "x",
        })
      ).rejects.toMatchObject({ code: "INVALID_FRAME" });
    }

    // Malformed Base64 ciphertext MUST be rejected with INVALID_FRAME
    await expect(
      decryptEnvelope({
        recvKey: keysB.recvKey,
        expectedRecvDir: keysB.recvDir,
        expectedRoomHash: roomHash,
        expectedEpoch: 1,
        lastRecvSeq: 1,
        envelope: { ...envExact, seq: 2, ct: "!!!not-valid-base64$$$" },
      })
    ).rejects.toMatchObject({ code: "INVALID_FRAME" });
  });
});

describe("Zero-Knowledge Signaling & Blind Relay Server", () => {
  let httpServer: ReturnType<typeof createServer>;
  let handle: SignalingServerHandle;
  let wsUrl: string;

  beforeAll(async () => {
    httpServer = createServer();
    handle = attachSignalingServer(httpServer);
    await new Promise<void>(resolve => {
      httpServer.listen(0, "127.0.0.1", () => resolve());
    });
    const addr = httpServer.address();
    if (!addr || typeof addr === "string") throw new Error("Failed to bind test server");
    wsUrl = `ws://127.0.0.1:${addr.port}/api/ws`;
  });

  afterAll(async () => {
    await handle.close();
    await new Promise<void>(resolve => httpServer.close(() => resolve()));
  });

  function openClient(): Promise<{
    ws: WebSocket;
    nextMsg: (predicate?: (m: ServerToClientMessage) => boolean) => Promise<ServerToClientMessage>;
  }> {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(wsUrl);
      const queue: ServerToClientMessage[] = [];
      const waiters: Array<{
        predicate: (m: ServerToClientMessage) => boolean;
        resolve: (m: ServerToClientMessage) => void;
      }> = [];

      ws.on("message", data => {
        const msg = JSON.parse(data.toString("utf-8")) as ServerToClientMessage;
        const idx = waiters.findIndex(w => w.predicate(msg));
        if (idx >= 0) {
          const [w] = waiters.splice(idx, 1);
          w.resolve(msg);
        } else {
          queue.push(msg);
        }
      });

      ws.on("open", () => {
        resolve({
          ws,
          nextMsg: (predicate = () => true) => {
            const qIdx = queue.findIndex(predicate);
            if (qIdx >= 0) {
              const [m] = queue.splice(qIdx, 1);
              return Promise.resolve(m);
            }
            return new Promise<ServerToClientMessage>((res, rej) => {
              const timer = setTimeout(() => rej(new Error("WS message timeout")), 4000);
              waiters.push({
                predicate,
                resolve: m => {
                  clearTimeout(timer);
                  res(m);
                },
              });
            });
          },
        });
      });
      ws.on("error", reject);
    });
  }

  it("enforces 2-peer room cap (ROOM_FULL), rejects plaintext relay fields, and relays zero-plaintext ciphertext", async () => {
    const rawRoomCode = "SECRET-ROOM-CODE-8821";
    const roomHash = await deriveRoomHash(rawRoomCode);
    const kpA = await generateEphemeralKeyPair();
    const kpB = await generateEphemeralKeyPair();
    const kpC = await generateEphemeralKeyPair();

    const cA = await openClient();
    const cB = await openClient();
    const cC = await openClient();

    // Peer A joins
    cA.ws.send(JSON.stringify({ type: "join", roomHash, pubKeyB64: kpA.publicKeyB64 }));
    const joinedA = await cA.nextMsg(m => m.type === "joined");
    expect(joinedA.type === "joined" && joinedA.peerCount).toBe(1);

    // Peer B joins
    cB.ws.send(JSON.stringify({ type: "join", roomHash, pubKeyB64: kpB.publicKeyB64 }));
    const joinedB = await cB.nextMsg(m => m.type === "joined");
    expect(joinedB.type === "joined" && joinedB.peerCount).toBe(2);
    await cA.nextMsg(m => m.type === "peer_joined");

    // 3rd peer C MUST be rejected with ROOM_FULL
    cC.ws.send(JSON.stringify({ type: "join", roomHash, pubKeyB64: kpC.publicKeyB64 }));
    const errC = await cC.nextMsg(m => m.type === "error");
    expect(errC.type === "error" && errC.code).toBe("ROOM_FULL");

    // Server rejects relay frame containing unexpected plaintext field
    cA.ws.send(
      JSON.stringify({
        type: "relay_envelope",
        envelope: { plaintext: "SHOULD_BE_REJECTED", roomHash },
      })
    );
    const errPlain = await cA.nextMsg(m => m.type === "error");
    expect(errPlain.type === "error" && errPlain.code).toBe("INVALID_FRAME");

    // Valid blind relay carries zero plaintext & zero raw roomCode in wiretap event
    const keysA = await deriveSessionKeys({
      localPrivateKey: kpA.keyPair.privateKey,
      localPublicKeyRaw: kpA.publicKeyRaw,
      remotePublicKeyB64: kpB.publicKeyB64,
      roomCode: rawRoomCode,
      roomHash,
      epoch: 1,
    });
    const keysB = await deriveSessionKeys({
      localPrivateKey: kpB.keyPair.privateKey,
      localPublicKeyRaw: kpB.publicKeyRaw,
      remotePublicKeyB64: kpA.publicKeyB64,
      roomCode: rawRoomCode,
      roomHash,
      epoch: 1,
    });

    const secretMarker = "TOP_SECRET_MARKER_9421";
    const env = await encryptEnvelope({
      sendKey: keysA.sendKey,
      sendDir: keysA.sendDir,
      roomHash,
      epoch: 1,
      seq: 1,
      plaintext: secretMarker,
    });

    cA.ws.send(JSON.stringify({ type: "relay_envelope", envelope: env }));
    const relayed = await cB.nextMsg(m => m.type === "relay_envelope");
    const wiretap = await cA.nextMsg(
      m => m.type === "wiretap_event" && m.event.category === "blind_relay_ciphertext"
    );

    const wiretapJson = JSON.stringify(wiretap);
    expect(wiretapJson).not.toContain(secretMarker);
    expect(wiretapJson).not.toContain(rawRoomCode);

    if (relayed.type !== "relay_envelope") throw new Error("Expected relay_envelope");
    const dec = await decryptEnvelope({
      recvKey: keysB.recvKey,
      expectedRecvDir: keysB.recvDir,
      expectedRoomHash: roomHash,
      expectedEpoch: 1,
      lastRecvSeq: 0,
      envelope: relayed.envelope,
    });
    expect(dec.plaintext).toBe(secretMarker);

    cA.ws.close();
    cB.ws.close();
    cC.ws.close();
  });

  it("(I1/I2/I4) blocks cross-origin CSWSH upgrades, preserves room state on invalid join, and cleans up rooms on disconnect", async () => {
    const expectWsHttpReject = (
      targetUrl: string,
      headers: Record<string, string>,
      expectedStatus: number
    ) =>
      new Promise<void>((resolve, reject) => {
        let settled = false;
        const w = new WebSocket(targetUrl, { headers });
        w.on("open", () => {
          settled = true;
          w.close();
          reject(new Error(`Expected HTTP ${expectedStatus}, but WebSocket opened`));
        });
        w.on("unexpected-response", (_req, res) => {
          settled = true;
          try {
            expect(res.statusCode).toBe(expectedStatus);
            resolve();
          } catch (err) {
            reject(err);
          }
        });
        w.on("error", err => {
          if (!settled) reject(err);
        });
      });

    // Unconfigured dev mode: exact matching Host Origin MUST succeed
    const localOrigin = wsUrl.replace(/^ws:/, "http:").replace(/\/api\/ws$/, "");
    const okSameHost = await new Promise<WebSocket>((resolve, reject) => {
      const w = new WebSocket(wsUrl, { headers: { origin: localOrigin } });
      w.on("open", () => resolve(w));
      w.on("error", reject);
    });
    okSameHost.close();

    // (I2) Cross-origin CSWSH attempt (prefix-spoofing evil host!) MUST fail with HTTP 403
    await expectWsHttpReject(wsUrl, { origin: "http://127.0.0.1.evil.example" }, 403);

    // (I2) Forged X-Forwarded-Host Origin bypass MUST fail with strict HTTP 403
    await expectWsHttpReject(
      wsUrl,
      { origin: "https://evil.example", "x-forwarded-host": "evil.example" },
      403
    );

    // (I1) Already-joined peer sending an invalid join frame MUST keep its existing room membership (zero side effects)
    const roomHash = await deriveRoomHash("ZERO-SIDE-EFFECT-ROOM");
    const kpA = await generateEphemeralKeyPair();
    const cA = await openClient();

    // (A02) Binary WS frame MUST be rejected
    cA.ws.send(Buffer.from(JSON.stringify({ type: "join", roomHash, pubKeyB64: kpA.publicKeyB64 })));
    const errBin = await cA.nextMsg(m => m.type === "error");
    expect(errBin.type === "error" && errBin.code).toBe("INVALID_FRAME");

    // (B01) Off-curve P-256 point (0,0) MUST be rejected by server
    cA.ws.send(JSON.stringify({ type: "join", roomHash, pubKeyB64: "BA" + "A".repeat(85) + "=" }));
    const errCurve = await cA.nextMsg(m => m.type === "error");
    expect(errCurve.type === "error" && errCurve.code).toBe("INVALID_FRAME");

    cA.ws.send(JSON.stringify({ type: "join", roomHash, pubKeyB64: kpA.publicKeyB64 }));
    await cA.nextMsg(m => m.type === "joined");
    expect(handle.getPeerCount(roomHash)).toBe(1);

    cA.ws.send(JSON.stringify({ type: "join", roomHash: "not-a-hash", pubKeyB64: "bad" }));
    const errInvalid = await cA.nextMsg(m => m.type === "error");
    expect(errInvalid.type === "error" && errInvalid.code).toBe("INVALID_FRAME");
    expect(handle.getPeerCount(roomHash)).toBe(1);

    // Malformed JSON / array frames handled without crash
    cA.ws.send("{broken-json");
    const errJson = await cA.nextMsg(m => m.type === "error");
    expect(errJson.type === "error" && errJson.code).toBe("INVALID_FRAME");

    cA.ws.send("[1,2,3]");
    const errArr = await cA.nextMsg(m => m.type === "error");
    expect(errArr.type === "error" && errArr.code).toBe("INVALID_FRAME");

    // (I4) Closing socket cleans up in-memory room completely (zero leak)
    await new Promise<void>(resolve => {
      cA.ws.on("close", () => resolve());
      cA.ws.close();
    });
    await new Promise(r => setTimeout(r, 30));
    expect(handle.getPeerCount(roomHash)).toBe(0);
    expect(handle.getRoomCount()).toBe(0);
  });

  it("(Round 2 / B12) rejects low-entropy repeated/sequential codes & >128 UTF-8 byte codes, and blocks known weak hashes on server", async () => {
    for (const weak of ["AAAAAAAAAAAA", "123456789012", "987654321098", "abababababab", "qwertyuiop12"]) {
      expect(evaluateRoomCodeEntropy(weak).valid).toBe(false);
      expect(() => assertValidRoomCode(weak)).toThrowError(CipherError);
    }

    // 43 CJK chars = 129 UTF-8 bytes (> 128 byte cap despite .length === 43)
    const overUtf8 = "密".repeat(43);
    expect(overUtf8.length).toBe(43);
    expect(() => assertValidRoomCode(overUtf8)).toThrowError(CipherError);
    await expect(deriveRoomHash(overUtf8)).rejects.toMatchObject({ code: "INVALID_ROOM_CODE" });
    const truncated = truncateUtf8Bytes(overUtf8, 128);
    expect(new TextEncoder().encode(truncated).byteLength).toBeLessThanOrEqual(128);
    // Exact 128 UTF-8 byte boundary MUST be accepted by deriveRoomHash
    const exact128 = "A".repeat(128);
    expect((await deriveRoomHash(exact128)).length).toBe(64);

    // High-entropy generated code passes
    const strong = generateRoomCode();
    expect(evaluateRoomCodeEntropy(strong).valid).toBe(true);
    expect(assertValidRoomCode(strong)).toBe(strong);

    // Server zero-knowledge weak-hash denylist rejects SHA-256("AAAAAAAAAAAA")
    const weakHash = await deriveRoomHash("AAAAAAAAAAAA");
    const kp = await generateEphemeralKeyPair();
    const c = await openClient();
    c.ws.send(JSON.stringify({ type: "join", roomHash: weakHash, pubKeyB64: kp.publicKeyB64 }));
    const err = await c.nextMsg(m => m.type === "error");
    expect(err.type === "error" && err.code).toBe("INVALID_FRAME");
    c.ws.close();
  });

  it("(Round 2 / B11) enforces pre-decode Base64 budget in decryptEnvelope and pre-JSON.parse 16KB DataChannel budget", async () => {
    const roomCode = generateRoomCode();
    const roomHash = await deriveRoomHash(roomCode);
    const kpA = await generateEphemeralKeyPair();
    const kpB = await generateEphemeralKeyPair();
    const keysB = await deriveSessionKeys({
      localPrivateKey: kpB.keyPair.privateKey,
      localPublicKeyRaw: kpB.publicKeyRaw,
      remotePublicKeyB64: kpA.publicKeyB64,
      roomCode,
      roomHash,
      epoch: 1,
    });

    // Non-Base64 oversized string rejected BEFORE Base64 decode as MESSAGE_TOO_LARGE
    await expect(
      decryptEnvelope({
        recvKey: keysB.recvKey,
        expectedRecvDir: keysB.recvDir,
        expectedRoomHash: roomHash,
        expectedEpoch: 1,
        lastRecvSeq: 0,
        envelope: {
          v: 1,
          roomHash,
          dir: keysB.recvDir,
          epoch: 1,
          seq: 1,
          msgType: "chat",
          iv: "AAAAAAAAAAAAAAAA",
          ct: "!".repeat(6000),
          aadDigest: "abcdef0123456789",
        },
      })
    ).rejects.toMatchObject({ code: "MESSAGE_TOO_LARGE" });

    // DataChannel raw frame > 16384B rejected BEFORE JSON.parse
    expect(() => parseDataChannelFrame("x".repeat(MAX_DC_FRAME_BYTES + 1))).toThrowError(
      expect.objectContaining({ code: "MESSAGE_TOO_LARGE" })
    );
    // Exact 16384B valid JSON DataChannel frame MUST be accepted
    const padLen = MAX_DC_FRAME_BYTES - '{"kind":"x","p":""}'.length;
    const exactDc = `{"kind":"x","p":"${"a".repeat(padLen)}"}`;
    expect(new TextEncoder().encode(exactDc).byteLength).toBe(MAX_DC_FRAME_BYTES);
    expect(parseDataChannelFrame(exactDc)).toMatchObject({ kind: "x" });
    expect(() => parseDataChannelFrame(new Uint8Array([1, 2, 3]))).toThrowError(
      expect.objectContaining({ code: "INVALID_FRAME" })
    );
  });

  it("(Round 2 / D3) authenticates Rekey control frames with HMAC-SHA-256 and rejects active tampering", async () => {
    const roomCode = generateRoomCode();
    const roomHash = await deriveRoomHash(roomCode);
    const kpA1 = await generateEphemeralKeyPair();
    const kpB1 = await generateEphemeralKeyPair();
    const keysA1 = await deriveSessionKeys({
      localPrivateKey: kpA1.keyPair.privateKey,
      localPublicKeyRaw: kpA1.publicKeyRaw,
      remotePublicKeyB64: kpB1.publicKeyB64,
      roomCode,
      roomHash,
      epoch: 1,
    });
    const keysB1 = await deriveSessionKeys({
      localPrivateKey: kpB1.keyPair.privateKey,
      localPublicKeyRaw: kpB1.publicKeyRaw,
      remotePublicKeyB64: kpA1.publicKeyB64,
      roomCode,
      roomHash,
      epoch: 1,
    });

    const kpA2 = await generateEphemeralKeyPair();
    const propose = await signRekeyControlFrame({
      currentKeys: keysA1,
      roomHash,
      kind: "rekey_propose",
      targetEpoch: 2,
      nextPubKeyB64: kpA2.publicKeyB64,
    });

    // 1. Active MITM substitutes nextPubKeyB64 -> MUST fail HMAC verification
    const kpMallory = await generateEphemeralKeyPair();
    await expect(
      resolveIncomingRekeyPropose({
        currentKeys: keysB1,
        pending: null,
        roomCode,
        roomHash,
        payload: { ...propose, nextPubKeyB64: kpMallory.publicKeyB64 },
      })
    ).rejects.toMatchObject({ code: "TAMPER_DETECTED" });

    // 2. Unsigned Rekey propose -> MUST fail HMAC verification
    await expect(
      resolveIncomingRekeyPropose({
        currentKeys: keysB1,
        pending: null,
        roomCode,
        roomHash,
        payload: { targetEpoch: 2, nextPubKeyB64: kpA2.publicKeyB64 },
      })
    ).rejects.toMatchObject({ code: "TAMPER_DETECTED" });

    // 3. Authentic propose & authentic ACK derive matching Epoch 2 keys
    const bRes = await resolveIncomingRekeyPropose({
      currentKeys: keysB1,
      pending: null,
      roomCode,
      roomHash,
      payload: propose,
    });
    expect(bRes.action).toBe("stage_commit");
    if (bRes.action !== "stage_commit") throw new Error("Expected stage_commit");

    // Tampered ACK MUST be rejected on initiator
    await expect(
      resolveIncomingRekeyAck({
        currentKeys: keysA1,
        pending: { targetEpoch: 2, keyBundle: kpA2 },
        roomCode,
        roomHash,
        payload: { ...bRes.ackFrame, nextPubKeyB64: kpMallory.publicKeyB64 },
      })
    ).rejects.toMatchObject({ code: "TAMPER_DETECTED" });

    // Forged confirmMac on ACK MUST fail explicit Key Confirmation
    await expect(
      resolveIncomingRekeyAck({
        currentKeys: keysA1,
        pending: { targetEpoch: 2, keyBundle: kpA2 },
        roomCode,
        roomHash,
        payload: { ...bRes.ackFrame, confirmMac: "A".repeat(43) + "=" },
      })
    ).rejects.toMatchObject({ code: "TAMPER_DETECTED" });

    const aRes = await resolveIncomingRekeyAck({
      currentKeys: keysA1,
      pending: { targetEpoch: 2, keyBundle: kpA2 },
      roomCode,
      roomHash,
      payload: bRes.ackFrame,
    });
    expect(aRes.derived.epoch).toBe(2);
    expect(aRes.derived.safetyNumber).toBe(bRes.staged.derived.safetyNumber);

    // Phase 3b: Tampered rekey_confirm MUST be rejected on Responder (staged keys NOT committed)
    await expect(
      resolveIncomingRekeyConfirm({
        staged: bRes.staged,
        roomHash,
        payload: { ...aRes.confirmFrame, confirmMac: "B".repeat(43) + "=" },
      })
    ).rejects.toMatchObject({ code: "TAMPER_DETECTED" });

    // Valid rekey_confirm completes two-phase commit on Responder with identical Safety Number
    const bCommitted = await resolveIncomingRekeyConfirm({
      staged: bRes.staged,
      roomHash,
      payload: aRes.confirmFrame,
    });
    expect(bCommitted.derived.epoch).toBe(2);
    expect(bCommitted.derived.safetyNumber).toBe(aRes.derived.safetyNumber);
  });

  it("(Option B / D6) uses PBKDF2-SHA-256 slow KDF, enforces strict production CSP, and rejects non-loopback missing Origin under allowlist", async () => {
    // 1. deriveRoomHash uses PBKDF2-SHA-256 (10,000 iters), NOT fast single SHA-256
    const sampleCode = "K9XM-7P2Q-4VRN-8WTC";
    const actualHash = await deriveRoomHash(sampleCode);
    const expectedPbkdf2 = pbkdf2Sync(
      sampleCode,
      "cipherpeer:room-hash:v2:salt",
      PBKDF2_ROOM_HASH_ITERATIONS,
      32,
      "sha256"
    ).toString("hex");
    const fastSha256 = createHash("sha256").update(`cipherpeer:room:v1:${sampleCode}`).digest("hex");
    expect(actualHash).toBe(expectedPbkdf2);
    expect(actualHash).not.toBe(fastSha256);

    // 2. Production CSP strictly removes 'unsafe-inline' and 'unsafe-eval' from script-src & style-src
    const prodHeaders = buildSecurityHeaders(true);
    const devHeaders = buildSecurityHeaders(false);
    expect(prodHeaders["Content-Security-Policy"]).toContain("script-src 'self';");
    expect(prodHeaders["Content-Security-Policy"]).toContain("connect-src 'self';");
    expect(prodHeaders["Content-Security-Policy"]).not.toContain("'unsafe-eval'");
    expect(prodHeaders["Content-Security-Policy"]).not.toContain("'unsafe-inline'");
    expect(prodHeaders["Content-Security-Policy"]).not.toContain("ws:");
    expect(devHeaders["Content-Security-Policy"]).toContain("'unsafe-eval'");

    // 2b. 100,000-iteration PBKDF2 PSK cross-verification against Node pbkdf2Sync + hkdfSync
    const pskSalt = `cipherpeer:psk:v2:salt:${actualHash}`;
    const webCryptoPsk = await pbkdf2Sha256(sampleCode, pskSalt, PBKDF2_PSK_ITERATIONS);
    const nodeRefPsk = pbkdf2Sync(sampleCode, pskSalt, PBKDF2_PSK_ITERATIONS, 32, "sha256");
    expect(Buffer.from(webCryptoPsk).toString("hex")).toBe(nodeRefPsk.toString("hex"));
    // Independent HKDF cross-check: encrypt with deriveSessionKeys, decrypt with Node hkdfSync(ecdh || nodeRefPsk)
    const kp1 = await globalThis.crypto.subtle.generateKey(
      { name: "ECDH", namedCurve: "P-256" },
      true,
      ["deriveBits"]
    );
    const kp2 = await globalThis.crypto.subtle.generateKey(
      { name: "ECDH", namedCurve: "P-256" },
      true,
      ["deriveBits"]
    );
    const pub1Raw = new Uint8Array(await globalThis.crypto.subtle.exportKey("raw", kp1.publicKey));
    const pub2Raw = new Uint8Array(await globalThis.crypto.subtle.exportKey("raw", kp2.publicKey));
    const pub2B64 = Buffer.from(pub2Raw).toString("base64");
    const derived1 = await deriveSessionKeys({
      localPrivateKey: kp1.privateKey,
      localPublicKeyRaw: pub1Raw,
      remotePublicKeyB64: pub2B64,
      roomCode: sampleCode,
      roomHash: actualHash,
      epoch: 1,
    });
    const sharedBits = new Uint8Array(
      await globalThis.crypto.subtle.deriveBits({ name: "ECDH", public: kp2.publicKey }, kp1.privateKey, 256)
    );
    const pkOrderCmp = Buffer.compare(Buffer.from(pub1Raw), Buffer.from(pub2Raw));
    const pkLow = pkOrderCmp <= 0 ? pub1Raw : pub2Raw;
    const pkHigh = pkOrderCmp <= 0 ? pub2Raw : pub1Raw;
    const epochBe = Buffer.alloc(4);
    epochBe.writeUInt32BE(1, 0);
    const refSalt = createHash("sha256")
      .update(Buffer.concat([Buffer.from("cipherpeer:v1:salt:"), pkLow, pkHigh, Buffer.from(actualHash), epochBe]))
      .digest();
    const refIkm = Buffer.concat([Buffer.from(sharedBits), nodeRefPsk]);
    const refSendInfo = Buffer.from(`cipherpeer:v1:aes256gcm:${derived1.sendDir}:epoch:1`);
    const refRawAesKey = Buffer.from(hkdfSync("sha256", refIkm, refSalt, refSendInfo, 32));
    const env100k = await encryptEnvelope({
      sendKey: derived1.sendKey,
      sendDir: derived1.sendDir,
      roomHash: actualHash,
      epoch: 1,
      seq: 1,
      plaintext: "PBKDF2_100K_CROSS_VECTOR_OK",
    });
    // 100% zero-shared-code native Node AES-256-GCM decryption + independent canonical AAD verification
    const ivBuf = Buffer.from(env100k.iv, "base64");
    const ctAndTag = Buffer.from(env100k.ct, "base64");
    const ctOnly = ctAndTag.subarray(0, ctAndTag.byteLength - 16);
    const authTag = ctAndTag.subarray(ctAndTag.byteLength - 16);
    const independentAad = Buffer.from(
      `v=1|r=${actualHash}|d=${derived1.sendDir}|e=1|s=1|t=chat`,
      "utf-8"
    );
    const decipher = createDecipheriv("aes-256-gcm", refRawAesKey, ivBuf);
    decipher.setAAD(independentAad);
    decipher.setAuthTag(authTag);
    const nativePlaintext = Buffer.concat([decipher.update(ctOnly), decipher.final()]).toString("utf-8");
    expect(nativePlaintext).toBe("PBKDF2_100K_CROSS_VECTOR_OK");

    // 3. Non-loopback client with missing Origin header MUST be rejected when allowlist is active
    const allowlist = new Set(["https://cipherpeer.example"]);
    const makeReq = (remoteAddress: string, origin?: string) =>
      ({
        headers: origin ? { host: "cipherpeer.example", origin } : { host: "cipherpeer.example" },
        socket: { remoteAddress },
      }) as unknown as IncomingMessage;

    expect(isAllowedUpgradeOrigin(makeReq("203.0.113.42"), allowlist)).toBe(false);
    expect(isAllowedUpgradeOrigin(makeReq("::ffff:198.51.100.7"), allowlist)).toBe(false);
    expect(isAllowedUpgradeOrigin(makeReq("127.0.0.1"), allowlist)).toBe(true);
    expect(isAllowedUpgradeOrigin(makeReq("::1"), allowlist)).toBe(true);
    expect(isAllowedUpgradeOrigin(makeReq("203.0.113.42", "https://cipherpeer.example"), allowlist)).toBe(true);

    // 4. Manus dev preview loopback proxy compatibility (strictly dev + unset allowlist + loopback + exact regex)
    const prevNodeEnv = process.env.NODE_ENV;
    try {
      const makeLoopbackProxyReq = (origin: string, remoteAddress = "127.0.0.1", host = "127.0.0.1:3000") =>
        ({
          headers: { host, origin, "x-forwarded-host": "evil.example" },
          socket: { remoteAddress },
        }) as unknown as IncomingMessage;
      process.env.NODE_ENV = "development";
      expect(
        isAllowedUpgradeOrigin(
          makeLoopbackProxyReq("https://8328-abc123-def456.us5.manus.computer"),
          null
        )
      ).toBe(true);
      expect(
        isAllowedUpgradeOrigin(
          makeLoopbackProxyReq("https://8328-abc123.us5.manus.computer.evil.com"),
          null
        )
      ).toBe(false);
      expect(
        isAllowedUpgradeOrigin(makeLoopbackProxyReq("https://evil.example"), null)
      ).toBe(false);
      expect(
        isAllowedUpgradeOrigin(
          makeLoopbackProxyReq("https://8328-abc123-def456.us5.manus.computer", "203.0.113.42"),
          null
        )
      ).toBe(false);
      // Explicit allowlist or production mode MUST NOT auto-allow preview host
      expect(
        isAllowedUpgradeOrigin(
          makeLoopbackProxyReq("https://8328-abc123-def456.us5.manus.computer"),
          allowlist
        )
      ).toBe(false);
      process.env.NODE_ENV = "production";
      expect(
        isAllowedUpgradeOrigin(
          makeLoopbackProxyReq("https://8328-abc123-def456.us5.manus.computer"),
          null
        )
      ).toBe(false);
    } finally {
      process.env.NODE_ENV = prevNodeEnv;
    }
  });

  it("(Round 2 / A05 & Resource Budget) enforces strict Origin allowlist (no Host fallback), pre-queue rate limit (incl. binary), per-IP cap, and idle room TTL", async () => {
    const expectHttpStatus = (
      targetUrl: string,
      headers: Record<string, string>,
      expectedStatus: number
    ) =>
      new Promise<void>((resolve, reject) => {
        let settled = false;
        const w = new WebSocket(targetUrl, { headers });
        w.on("open", () => {
          settled = true;
          w.close();
          reject(new Error(`Expected HTTP ${expectedStatus}, got open`));
        });
        w.on("unexpected-response", (_req, res) => {
          settled = true;
          try {
            expect(res.statusCode).toBe(expectedStatus);
            resolve();
          } catch (err) {
            reject(err);
          }
        });
        w.on("error", err => {
          if (!settled) reject(err);
        });
      });

    const strictHttp = createServer();
    const strictHandle = attachSignalingServer(strictHttp, {
      allowedOrigins: ["https://cipherpeer.example"],
      rateWindowMs: 5000,
      maxFramesPerWindow: 6,
      maxClientsPerIp: 2,
      idleRoomTtlMs: 120,
      heartbeatIntervalMs: 60_000,
    });
    await new Promise<void>(resolve => strictHttp.listen(0, "127.0.0.1", () => resolve()));
    const addr = strictHttp.address();
    if (!addr || typeof addr === "string") throw new Error("bind failed");
    const strictUrl = `ws://127.0.0.1:${addr.port}/api/ws`;

    try {
      // 1. Even matching Host Origin MUST be rejected with strict 403 when explicit allowlist is set
      await expectHttpStatus(strictUrl, { origin: `http://127.0.0.1:${addr.port}` }, 403);

      // 2. Allowlisted Origin succeeds + pre-queue rate limit triggers RATE_LIMITED across binary & text frames
      const w1 = await new Promise<WebSocket>((resolve, reject) => {
        const w = new WebSocket(strictUrl, { headers: { origin: "https://cipherpeer.example" } });
        w.on("open", () => resolve(w));
        w.on("error", reject);
      });
      const w2 = await new Promise<WebSocket>((resolve, reject) => {
        const w = new WebSocket(strictUrl, { headers: { origin: "https://cipherpeer.example" } });
        w.on("open", () => resolve(w));
        w.on("error", reject);
      });

      // 3. 3rd connection from same IP MUST get HTTP 429 Too Many Requests
      await expectHttpStatus(strictUrl, { origin: "https://cipherpeer.example" }, 429);

      // 4. Send 4 binary + 6 text frames (> maxFramesPerWindow=6) -> MUST receive real RATE_LIMITED
      const received: ServerToClientMessage[] = [];
      w1.on("message", d => received.push(JSON.parse(d.toString("utf-8"))));
      for (let i = 0; i < 4; i++) w1.send(Buffer.from("bin"));
      for (let i = 0; i < 6; i++) w1.send("{");
      await new Promise(r => setTimeout(r, 150));
      expect(received.some(m => m.type === "error" && m.code === "RATE_LIMITED")).toBe(true);

      // 5. Idle room TTL cleans up waiting room automatically
      const ttlHash = await deriveRoomHash(generateRoomCode());
      const kp = await generateEphemeralKeyPair();
      w2.send(JSON.stringify({ type: "join", roomHash: ttlHash, pubKeyB64: kp.publicKeyB64 }));
      await new Promise(r => setTimeout(r, 50));
      expect(strictHandle.getRoomCount()).toBe(1);
      await new Promise(r => setTimeout(r, 260));
      expect(strictHandle.getRoomCount()).toBe(0);

      w1.terminate();
      w2.terminate();
    } finally {
      await strictHandle.close();
      await new Promise<void>(resolve => strictHttp.close(() => resolve()));
    }

    // 6. Malformed explicit allowlist MUST fail-closed (never fall back to Host)
    const badCfgHttp = createServer();
    const badCfgHandle = attachSignalingServer(badCfgHttp, {
      allowedOrigins: ["not-a-valid-origin"],
    });
    await new Promise<void>(resolve => badCfgHttp.listen(0, "127.0.0.1", () => resolve()));
    const badAddr = badCfgHttp.address();
    if (!badAddr || typeof badAddr === "string") throw new Error("bind failed");
    try {
      await expectHttpStatus(
        `ws://127.0.0.1:${badAddr.port}/api/ws`,
        { origin: `http://127.0.0.1:${badAddr.port}` },
        403
      );
    } finally {
      await badCfgHandle.close();
      await new Promise<void>(resolve => badCfgHttp.close(() => resolve()));
    }

    // 7. Explicit empty allowlist [] MUST also fail-closed
    const emptyCfgHttp = createServer();
    const emptyCfgHandle = attachSignalingServer(emptyCfgHttp, { allowedOrigins: [] });
    await new Promise<void>(resolve => emptyCfgHttp.listen(0, "127.0.0.1", () => resolve()));
    const emptyAddr = emptyCfgHttp.address();
    if (!emptyAddr || typeof emptyAddr === "string") throw new Error("bind failed");
    try {
      await expectHttpStatus(
        `ws://127.0.0.1:${emptyAddr.port}/api/ws`,
        { origin: `http://127.0.0.1:${emptyAddr.port}` },
        403
      );
    } finally {
      await emptyCfgHandle.close();
      await new Promise<void>(resolve => emptyCfgHttp.close(() => resolve()));
    }

    // 8. Empty TRUSTED_ORIGINS="" MUST NOT mask CIPHERPEER_ALLOWED_ORIGINS
    const prevTrusted = process.env.TRUSTED_ORIGINS;
    const prevLegacy = process.env.CIPHERPEER_ALLOWED_ORIGINS;
    process.env.TRUSTED_ORIGINS = "";
    process.env.CIPHERPEER_ALLOWED_ORIGINS = "https://env-allow.example";
    const envHttp = createServer();
    const envHandle = attachSignalingServer(envHttp);
    await new Promise<void>(resolve => envHttp.listen(0, "127.0.0.1", () => resolve()));
    const envAddr = envHttp.address();
    if (!envAddr || typeof envAddr === "string") throw new Error("bind failed");
    const envUrl = `ws://127.0.0.1:${envAddr.port}/api/ws`;
    try {
      await expectHttpStatus(envUrl, { origin: `http://127.0.0.1:${envAddr.port}` }, 403);
      const okEnv = await new Promise<WebSocket>((resolve, reject) => {
        const w = new WebSocket(envUrl, { headers: { origin: "https://env-allow.example" } });
        w.on("open", () => resolve(w));
        w.on("error", reject);
      });
      okEnv.close();
    } finally {
      if (prevTrusted === undefined) delete process.env.TRUSTED_ORIGINS;
      else process.env.TRUSTED_ORIGINS = prevTrusted;
      if (prevLegacy === undefined) delete process.env.CIPHERPEER_ALLOWED_ORIGINS;
      else process.env.CIPHERPEER_ALLOWED_ORIGINS = prevLegacy;
      await envHandle.close();
      await new Promise<void>(resolve => envHttp.close(() => resolve()));
    }

    // 9. Dead-socket ping/pong heartbeat terminates unresponsive peer and cleans room
    const hbHttp = createServer();
    const hbHandle = attachSignalingServer(hbHttp, { heartbeatIntervalMs: 70, idleRoomTtlMs: 60_000 });
    await new Promise<void>(resolve => hbHttp.listen(0, "127.0.0.1", () => resolve()));
    const hbAddr = hbHttp.address();
    if (!hbAddr || typeof hbAddr === "string") throw new Error("bind failed");
    try {
      const deadWs = await new Promise<WebSocket>((resolve, reject) => {
        const w = new WebSocket(`ws://127.0.0.1:${hbAddr.port}/api/ws`, { autoPong: false });
        w.on("open", () => resolve(w));
        w.on("error", reject);
      });
      const hbHash = await deriveRoomHash(generateRoomCode());
      const kp = await generateEphemeralKeyPair();
      deadWs.send(JSON.stringify({ type: "join", roomHash: hbHash, pubKeyB64: kp.publicKeyB64 }));
      await new Promise(r => setTimeout(r, 30));
      expect(hbHandle.getRoomCount()).toBe(1);
      await new Promise<void>(resolve => {
        if (deadWs.readyState === WebSocket.CLOSED) resolve();
        else deadWs.on("close", () => resolve());
      });
      await new Promise(r => setTimeout(r, 30));
      expect(hbHandle.getRoomCount()).toBe(0);
    } finally {
      await hbHandle.close();
      await new Promise<void>(resolve => hbHttp.close(() => resolve()));
    }
  });

  it("(Option 1 / D6) live production bundle (NODE_ENV=production dist/index.js) serves strict CSP over real HTTP", async () => {
    expect(existsSync("dist/index.js")).toBe(true);
    // Allocate a free ephemeral port cleanly
    const probe = createServer();
    await new Promise<void>(resolve => probe.listen(0, "127.0.0.1", () => resolve()));
    const addr = probe.address();
    if (!addr || typeof addr === "string") throw new Error("Failed to pick free port");
    const prodPort = addr.port;
    await new Promise<void>(resolve => probe.close(() => resolve()));

    const child = spawn(process.execPath, ["dist/index.js"], {
      env: { ...process.env, NODE_ENV: "production", PORT: String(prodPort) },
      stdio: ["ignore", "pipe", "pipe"],
    });
    try {
      // Wait for live server readiness
      let ready = false;
      for (let i = 0; i < 40; i++) {
        try {
          const res = await fetch(`http://127.0.0.1:${prodPort}/api/health`);
          if (res.ok) {
            ready = true;
            break;
          }
        } catch {
          // retry until listening
        }
        await new Promise(r => setTimeout(r, 100));
      }
      expect(ready).toBe(true);

      for (const path of ["/", "/api/health"]) {
        const res = await fetch(`http://127.0.0.1:${prodPort}${path}`);
        expect(res.status).toBe(200);
        const csp = res.headers.get("content-security-policy") ?? "";
        expect(csp).toContain("script-src 'self';");
        expect(csp).toContain("style-src 'self';");
        expect(csp).toContain("font-src 'self';");
        expect(csp).toContain("connect-src 'self';");
        expect(csp).not.toContain("'unsafe-inline'");
        expect(csp).not.toContain("'unsafe-eval'");
        expect(csp).not.toContain("ws:");
        expect(res.headers.get("x-content-type-options")).toBe("nosniff");
        expect(res.headers.get("referrer-policy")).toBe("no-referrer");
      }
    } finally {
      child.kill("SIGTERM");
      await new Promise<void>(resolve => {
        const killer = setTimeout(() => {
          child.kill("SIGKILL");
          resolve();
        }, 1500);
        child.once("exit", () => {
          clearTimeout(killer);
          resolve();
        });
      });
    }
  }, 15_000);

  it("(Option 1 / D3+D2) CipherSessionController recovers cleanly from dropped rekey_ack, rekey_confirm, and rekey_committed frames without split-brain", async () => {
    const waitUntil = async (pred: () => boolean, timeoutMs = 1500) => {
      const start = Date.now();
      while (Date.now() - start < timeoutMs) {
        if (pred()) return;
        await new Promise(r => setTimeout(r, 15));
      }
      throw new Error("Timed out waiting for Rekey convergence condition");
    };

    const setupPair = async (
      shouldDeliver: (from: "A" | "B", frame: ControlWireMessage) => boolean,
      timeoutMs = 260,
      retryMs = 45
    ) => {
      const roomCode = generateRoomCode();
      const roomHash = await deriveRoomHash(roomCode);
      const kpA = await generateEphemeralKeyPair();
      const kpB = await generateEphemeralKeyPair();
      const keysA = await deriveSessionKeys({
        localPrivateKey: kpA.keyPair.privateKey,
        localPublicKeyRaw: kpA.publicKeyRaw,
        remotePublicKeyB64: kpB.publicKeyB64,
        roomCode,
        roomHash,
        epoch: 1,
      });
      const keysB = await deriveSessionKeys({
        localPrivateKey: kpB.keyPair.privateKey,
        localPublicKeyRaw: kpB.publicKeyRaw,
        remotePublicKeyB64: kpA.publicKeyB64,
        roomCode,
        roomHash,
        epoch: 1,
      });

      let ctrlA!: CipherSessionController;
      let ctrlB!: CipherSessionController;
      ctrlA = new CipherSessionController({
        rekeyTimeoutMs: timeoutMs,
        rekeyRetryMs: retryMs,
        controlFrameSender: frame => {
          if (shouldDeliver("A", frame)) void ctrlB.receiveControlFrameForTest(frame);
        },
      });
      ctrlB = new CipherSessionController({
        rekeyTimeoutMs: timeoutMs,
        rekeyRetryMs: retryMs,
        controlFrameSender: frame => {
          if (shouldDeliver("B", frame)) void ctrlA.receiveControlFrameForTest(frame);
        },
      });
      ctrlA.hydrateEstablishedSessionForTest({ roomCode, roomHash, localKeyBundle: kpA, sessionKeys: keysA });
      ctrlB.hydrateEstablishedSessionForTest({ roomCode, roomHash, localKeyBundle: kpB, sessionKeys: keysB });
      return { ctrlA, ctrlB };
    };

    // Scenario 1: Drop rekey_ack -> both controllers timeout & roll back cleanly to Epoch 1
    {
      const { ctrlA, ctrlB } = await setupPair((_from, f) => f.kind !== "rekey_ack");
      try {
        await ctrlA.initiateRekey();
        await waitUntil(() => !ctrlA.getSnapshot().rekeyInProgress && !ctrlB.getSnapshot().rekeyInProgress);
        expect(ctrlA.getSnapshot().epoch).toBe(1);
        expect(ctrlB.getSnapshot().epoch).toBe(1);
        const env = await ctrlA.encryptMessageForTest("STILL_EPOCH_1_AFTER_ACK_DROP");
        await ctrlB.receiveCipherEnvelopeForTest(env);
        expect(ctrlB.getSnapshot().messages.some(m => m.text === "STILL_EPOCH_1_AFTER_ACK_DROP")).toBe(true);
      } finally {
        ctrlA.dispose();
        ctrlB.dispose();
      }
    }

    // Scenario 2: Drop 1st rekey_confirm -> Initiator automatic retry heals BOTH to Epoch 2
    {
      let confirmSeen = 0;
      const { ctrlA, ctrlB } = await setupPair((_from, f) => {
        if (f.kind === "rekey_confirm") {
          confirmSeen += 1;
          return confirmSeen > 1;
        }
        return true;
      });
      try {
        await ctrlA.initiateRekey();
        await waitUntil(() => ctrlA.getSnapshot().epoch === 2 && ctrlB.getSnapshot().epoch === 2);
        expect(confirmSeen).toBeGreaterThanOrEqual(2);
        expect(ctrlA.getSnapshot().safetyNumber).toBe(ctrlB.getSnapshot().safetyNumber);
        const env = await ctrlB.encryptMessageForTest("EPOCH_2_AFTER_CONFIRM_RETRY");
        await ctrlA.receiveCipherEnvelopeForTest(env);
        expect(ctrlA.getSnapshot().messages.some(m => m.text === "EPOCH_2_AFTER_CONFIRM_RETRY")).toBe(true);
      } finally {
        ctrlA.dispose();
        ctrlB.dispose();
      }
    }

    // Scenario 3: Drop ALL rekey_confirm -> BOTH Initiator & Responder roll back cleanly to Epoch 1 (ZERO split-brain!)
    {
      const { ctrlA, ctrlB } = await setupPair((_from, f) => f.kind !== "rekey_confirm");
      try {
        await ctrlA.initiateRekey();
        await waitUntil(() => !ctrlA.getSnapshot().rekeyInProgress && !ctrlB.getSnapshot().rekeyInProgress);
        expect(ctrlA.getSnapshot().epoch).toBe(1);
        expect(ctrlB.getSnapshot().epoch).toBe(1);
        const env = await ctrlA.encryptMessageForTest("ZERO_SPLIT_BRAIN_EPOCH_1");
        await ctrlB.receiveCipherEnvelopeForTest(env);
        expect(ctrlB.getSnapshot().messages.some(m => m.text === "ZERO_SPLIT_BRAIN_EPOCH_1")).toBe(true);
      } finally {
        ctrlA.dispose();
        ctrlB.dispose();
      }
    }

    // Scenario 4: Drop 1st rekey_committed -> Initiator retry triggers idempotent rekey_committed -> BOTH converge to Epoch 2
    {
      let committedSeen = 0;
      const { ctrlA, ctrlB } = await setupPair((_from, f) => {
        if (f.kind === "rekey_committed") {
          committedSeen += 1;
          return committedSeen > 1;
        }
        return true;
      });
      try {
        await ctrlA.initiateRekey();
        await waitUntil(() => ctrlA.getSnapshot().epoch === 2 && ctrlB.getSnapshot().epoch === 2);
        expect(committedSeen).toBeGreaterThanOrEqual(2);
        expect(ctrlA.getSnapshot().safetyNumber).toBe(ctrlB.getSnapshot().safetyNumber);
      } finally {
        ctrlA.dispose();
        ctrlB.dispose();
      }
    }

    // Scenario 5: Drop ALL rekey_committed -> Responder sends 1st Epoch 2 AEAD chat message -> Initiator implicitly commits Epoch 2!
    {
      const { ctrlA, ctrlB } = await setupPair((_from, f) => f.kind !== "rekey_committed", 800, 60);
      try {
        await ctrlA.initiateRekey();
        await waitUntil(() => ctrlB.getSnapshot().epoch === 2);
        expect(ctrlA.getSnapshot().epoch).toBe(1); // still staged awaiting receipt
        const firstEpoch2Msg = await ctrlB.encryptMessageForTest("IMPLICIT_AEAD_COMMIT_OK");
        await ctrlA.receiveCipherEnvelopeForTest(firstEpoch2Msg);
        expect(ctrlA.getSnapshot().epoch).toBe(2);
        expect(ctrlA.getSnapshot().rekeyInProgress).toBe(false);
        expect(ctrlA.getSnapshot().safetyNumber).toBe(ctrlB.getSnapshot().safetyNumber);
        expect(ctrlA.getSnapshot().messages.some(m => m.text === "IMPLICIT_AEAD_COMMIT_OK")).toBe(true);
      } finally {
        ctrlA.dispose();
        ctrlB.dispose();
      }
    }
  }, 15_000);

  it("(Option B Final / D3) recovers from dropped rekey_confirm over a real TCP WebSocket proxy + live attachSignalingServer", async () => {
    const waitUntil = async (pred: () => boolean, timeoutMs = 4000) => {
      const start = Date.now();
      while (Date.now() - start < timeoutMs) {
        if (pred()) return;
        await new Promise(r => setTimeout(r, 20));
      }
      throw new Error("Timed out waiting for real WS-proxy Rekey convergence");
    };

    // Start a real lossy WebSocket proxy in front of the live signaling server (drops 1st rekey_confirm on wire)
    const proxyHttp = createServer();
    const proxyWss = new WebSocketServer({ server: proxyHttp, path: "/api/ws" });
    let droppedConfirmCount = 0;
    proxyWss.on("connection", clientWs => {
      const upstream = new WebSocket(wsUrl);
      const pendingToUpstream: string[] = [];
      upstream.on("open", () => {
        for (const msg of pendingToUpstream.splice(0)) upstream.send(msg);
      });
      clientWs.on("message", data => {
        const text = data.toString("utf-8");
        try {
          const parsed = JSON.parse(text) as { type?: string; kind?: string };
          if (parsed.type === "signal" && parsed.kind === "rekey_confirm" && droppedConfirmCount === 0) {
            droppedConfirmCount += 1;
            return; // genuinely drop 1st rekey_confirm over real TCP!
          }
        } catch {
          // forward as-is
        }
        if (upstream.readyState === WebSocket.OPEN) upstream.send(text);
        else pendingToUpstream.push(text);
      });
      upstream.on("message", data => {
        if (clientWs.readyState === WebSocket.OPEN) clientWs.send(data.toString("utf-8"));
      });
      clientWs.on("close", () => upstream.close());
      upstream.on("close", () => clientWs.close());
    });
    await new Promise<void>(resolve => proxyHttp.listen(0, "127.0.0.1", () => resolve()));
    const proxyAddr = proxyHttp.address();
    if (!proxyAddr || typeof proxyAddr === "string") throw new Error("Proxy bind failed");
    const proxyUrl = `ws://127.0.0.1:${proxyAddr.port}/api/ws`;

    const roomCode = generateRoomCode();
    const nodeWsFactory = (url: string) => new WebSocket(url);
    const ctrlA = new CipherSessionController({
      rekeyTimeoutMs: 2500,
      rekeyRetryMs: 120,
      wsFactory: nodeWsFactory,
      wsUrlOverride: proxyUrl,
    });
    const ctrlB = new CipherSessionController({
      rekeyTimeoutMs: 2500,
      rekeyRetryMs: 120,
      wsFactory: nodeWsFactory,
      wsUrlOverride: wsUrl,
    });
    ctrlA.setForceBlindRelay(true);
    ctrlB.setForceBlindRelay(true);

    try {
      await Promise.all([ctrlA.joinRoom(roomCode), ctrlB.joinRoom(roomCode)]);
      await waitUntil(() => ctrlA.getSnapshot().phase === "ready" && ctrlB.getSnapshot().phase === "ready");
      expect(ctrlA.getSnapshot().safetyNumber).toBe(ctrlB.getSnapshot().safetyNumber);

      // Epoch 1 real E2EE message over real signaling/blind-relay server
      await ctrlA.sendMessage("REAL_WS_PROXY_EPOCH_1_MSG");
      await waitUntil(() => ctrlB.getSnapshot().messages.some(m => m.text === "REAL_WS_PROXY_EPOCH_1_MSG"));

      // Trigger Rekey through lossy TCP proxy -> 1st rekey_confirm dropped -> retry heals BOTH to Epoch 2
      await ctrlA.initiateRekey();
      await waitUntil(() => ctrlA.getSnapshot().epoch === 2 && ctrlB.getSnapshot().epoch === 2);
      expect(droppedConfirmCount).toBe(1);
      expect(ctrlA.getSnapshot().safetyNumber).toBe(ctrlB.getSnapshot().safetyNumber);

      // Epoch 2 real E2EE message succeeds cleanly after recovery
      await ctrlB.sendMessage("REAL_WS_PROXY_EPOCH_2_RECOVERED");
      await waitUntil(() => ctrlA.getSnapshot().messages.some(m => m.text === "REAL_WS_PROXY_EPOCH_2_RECOVERED"));
    } finally {
      ctrlA.dispose();
      ctrlB.dispose();
      await new Promise<void>(resolve => proxyWss.close(() => resolve()));
      await new Promise<void>(resolve => proxyHttp.close(() => resolve()));
    }
  }, 15_000);
});
