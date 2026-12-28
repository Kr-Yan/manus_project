# Test Plan, Verification & Debug Log — CipherPeer

## 1. Reproducible Verification Command
```bash
bash /home/ubuntu/cipherpeer/verify.sh
```
Exit policy (Invariant I4): `set -euo pipefail`. Any TypeScript error, unit/protocol assertion failure, HTTP readiness error, Playwright E2E failure, console/page error, storage leak, or server-log plaintext match terminates immediately with non-zero exit code (no WARN-only pass-through).

## 2. Test Matrix & Observed Results

| ID | Category | Scenario | Expected | Actual Status |
| :--- | :--- | :--- | :--- | :--- |
| **U1** | Happy / Crypto | Ephemeral ECDH P-256 + HKDF-SHA-256 canonical directional keys (`pkLow`/`pkHigh`) & Safety Number | Both peers derive complementary `L2H`/`H2L` keys and identical Safety Number regardless of join order | **PASS** |
| **U2** | Security / MITM | Malicious signaling server substitutes ECDH public keys without knowing `#room=` `roomCode` | Both Safety Numbers mismatch AND Mallory fails AES-GCM decryption (`TAMPER_DETECTED`) due to `roomCode` HKDF binding | **PASS** |
| **U3** | Security / Integrity | 1-bit ciphertext flip, AAD `seq` mutation, and verbatim replay of valid historical packet | Receiver rejects with `TAMPER_DETECTED` (×2) and `REPLAY_REJECTED` (×1) without advancing `lastRecvSeq` | **PASS** |
| **U4** | Security / PFS | Epoch 1 → Epoch 2 Rekey isolation + empty `""` and 4097B oversized message rejection | Epoch 1 key fails on Epoch 2 packet; Safety Number rotates; empty/oversized blocked before encryption | **PASS** |
| **U5** | Edge / Multi-byte (I3) | Unicode room code (`密室🔐2026`), exact 4096B 4-byte Emoji (1024×`🔐`), 4097B boundary (`4093+'🔐'`), negative/0/float/`>uint32` seq, malformed Base64 | Exact 4096B passes; 4097B fails `MESSAGE_TOO_LARGE`; invalid seq & malformed Base64 fail `INVALID_FRAME` | **PASS** |
| **U6** | Security / Server | 3rd peer joins occupied 2-peer room (`ROOM_FULL`); plaintext field injected in `relay_envelope`; valid blind relay zero-plaintext check | 3rd peer rejected (`ROOM_FULL`); unexpected fields rejected (`INVALID_FRAME`); wiretap JSON contains zero plaintext & zero raw `roomCode` | **PASS** |
| **U7** | Security / CSWSH & Hygiene (I1/I2/I4) | Cross-origin WS upgrade (`Origin: http://127.0.0.1.evil.example`), malformed Origin URL, invalid `join` from existing member, malformed JSON/array, disconnect cleanup | Evil/malformed Origins get HTTP 403; invalid `join` causes zero side effects on existing membership; disconnect clears room map (`getRoomCount() === 0`) | **PASS** |
| **E2E-1** | Happy / Dual-Browser | Peer A generates 80-bit code; Peer B opens `/#room=...`; WebRTC DataChannel P2P Direct established; CJK+Emoji bidirectional chat | `#room=` scrubbed from Peer B URL; both display `P2P 直连`; matching Safety Numbers; Wiretap honestly reports `0 条` chat ciphertexts via server | **PASS** |
| **E2E-2** | Security / Wiretap | Toggle "模拟 NAT 受限 (强制盲中继)", send `TOP_SECRET_E2E_9421` | Peer B decrypts plaintext; Wiretap displays Base64 ciphertext (`48 chars`) with ZERO plaintext & ZERO `roomCode`; server `web.log` verified zero-plaintext | **PASS** |
| **E2E-3/4** | Security / Live Attack Lab | Trigger 1-bit ciphertext tamper, AAD tamper, and replay attack over live wire | Peer B logs `TAMPER_DETECTED` (count=2) & `REPLAY_REJECTED` (count=1) alerts; tampered probe strings never appear as chat messages | **PASS** |
| **E2E-5** | Security / Rekey + Concurrency | Sequential Rekey (E1→E2) + simultaneous concurrent Rekey click on both browsers (E2→E3) | Safety Number rotates and matches identically on E2 & E3; verification resets to `待核验`; `pkLow` tie-breaker resolves concurrency with zero deadlock | **PASS** |
| **E2E-6** | Security / Endpoint & Mobile | 3rd browser `ROOM_FULL`, XSS `<img onerror=...>` payload, Privacy Curtain toggle, Panic Wipe, `localStorage`/`sessionStorage`/`cookie` audit, 390×844 mobile viewport | 3rd peer blocked; XSS rendered literally (`window.__cipherpeer_xss === undefined`); Panic Wipe returns A to Lobby & locks B composer; all Web Storage empty; zero horizontal overflow; 0 console errors | **PASS** |

## 3. Real Debugging & Independent Shift-Left Security Audit Log

### Audit Finding 1 — Validate-Before-Side-Effects Violation on Re-Join (Invariant I1)
- **Issue**: Initial `server/signaling.ts` executed `removePeer(currentPeer, "rejoin")` at the top of the `join` branch before validating `parsed.roomHash`, `parsed.pubKeyB64`, and target room capacity. An already-joined peer sending a malformed `join` frame would be unexpectedly evicted from its active room.
- **Root Cause**: State teardown preceded input validation.
- **Fix & Regression Check**: Reordered `join` handler so `roomHash` regex, strict Base64 65-byte uncompressed P-256 public key check, and 2-peer capacity check execute strictly before mutating `currentPeer` or `rooms`. Verified via automated Vitest case `U7` asserting `getPeerCount(roomHash) === 1` after invalid `join`.

### Audit Finding 2 — Cross-Site WebSocket Hijacking (CSWSH) & Strict Base64 Bypass (Invariant I2/I3)
- **Issue**: Initial `/api/ws` upgrade handler parsed pathname via naive string split without validating `Origin` against host headers, and `Buffer.from(str, "base64")` in Node silently strips non-Base64 characters instead of failing.
- **Root Cause**: Relying on string splitting and permissive `Buffer.from` decoding allowed crafted cross-origin upgrades or garbage Base64 strings to bypass early validation.
- **Fix & Regression Check**: Replaced pathname/origin handling with standard `new URL(...)` validation matching `Host`/`X-Forwarded-Host`/`X-Original-Host` (rejecting prefix-spoofing origins like `http://127.0.0.1.evil.example` and malformed URLs with HTTP `403 Forbidden`), and enforced strict `^[A-Za-z0-9+/]+={0,2}$` + length-mod-4 checks in both `crypto.ts` and `signaling.ts`. Verified in `U5` and `U7`.

### Audit Finding 3 — Playwright Browser Executable Path in Sandbox
- **Issue**: Default `playwright.chromium.launch()` failed looking for `/home/ubuntu/.cache/ms-playwright/.../chrome-headless-shell`.
- **Root Cause**: Sandbox ships system Chromium at `/usr/bin/chromium` rather than Playwright's downloaded cache.
- **Fix & Regression Check**: Configured `tests/e2e_verify.py` with `executable_path="/usr/bin/chromium"`. Full 4-context Playwright suite runs cleanly in ~9 seconds with 0 console errors.

### Audit Finding 4 — Uint32 IV Packing Boundary & Absolute Claim Cleanup (Invariant I3/I5)
- **Issue**: `uint32BE()` silently truncates negative or `> 0xFFFFFFFF` sequence/epoch numbers, and one tooltip string in `AuditPanel.tsx` used the absolute phrasing `"100% 排除信令公钥篡改"`.
- **Root Cause**: Missing upper-bound integer validation and overly absolute copy overlooking Web static-JS supply-chain trust boundaries.
- **Fix & Regression Check**: Added explicit `1 <= epoch/seq <= 0xFFFFFFFF` integer guards in `crypto.ts` and `signaling.ts` (verified in `U5`) and revised the copy to accurately state the frontend code-integrity precondition.

---

## 4. Gate 3 Independent Assessment Red-to-Green Polish Log (2 P0 + 6 P1)

Following the independent Gate 3 assessment (`docs/ASSESSMENT_REPORT.md` initial 3.17/5.00; `tests/adversarial_probe.py` initial 9 PASS / 9 FAIL), all 8 triaged P0/P1 defects were fixed in a single bounded round and `tests/adversarial_probe.py` was permanently integrated into `verify.sh` Stage 5 (now **18 PASS / 0 FAIL**):

1. **[P0 / B10 — Async Anti-Replay Race Condition (I3)]**
   - **Root Cause**: `handleIncomingCipherEnvelope` read `lastRecvSeqRef.current` before `await decryptEnvelope(...)` and committed after the `await`, allowing concurrent duplicate ciphertexts arriving on the same event-loop turn (or under decrypt latency) to bypass replay protection and render multiple times.
   - **Fix**: Replaced concurrent calls with a strictly serialized Promise queue (`recvQueueRef`) guarded by a monotonic `sessionGenRef` (incremented on join/leave/Panic Wipe). Sequence check and `lastRecvSeqRef` commit now execute atomically inside the serialized critical section only after authenticated AES-GCM decryption succeeds. Verified by `B03` & `B10` (20 concurrent frames under 100ms `crypto.subtle.decrypt` delay → exactly 1 rendered).
2. **[P0 / B01, B02 — Off-Curve P-256 Key Crash & Rekey Deadlock (I2)]**
   - **Root Cause**: Server only checked 65-byte length and `0x04` prefix without validating the P-256 curve equation; client `completeInitialHandshake` / `handleRekeyAck` lacked `try/catch` and cleared `rekeyPendingRef` or left `rekeyInProgress = true` permanently when receiving an invalid curve point.
   - **Fix**: Added real `webcrypto.subtle.importKey("raw", ..., P-256)` validation on the server (`join`, `rekey_propose`, `rekey_ack`) with counterpart error notification on rejected `rekey_ack`; wrapped client `importKey`/`deriveBits` and all handshake/Rekey handlers in `try/catch`; moved Rekey state commit strictly AFTER derivation succeeds; added immediate rollback on server `INVALID_FRAME` error plus a 6s `REKEY_TIMEOUT_MS` fallback timer. Verified by `B01` & `B02` (0 `pageerror`, `rekey-btn` recovers cleanly).
3. **[P1 / B12 — Low-Entropy Room Code Floor]**
   - **Root Cause**: UI and crypto allowed 4-character room codes (`0042`), enabling offline dictionary recovery against deterministic `SHA-256(roomCode)`.
   - **Fix**: Enforced `MIN_ROOM_CODE_LENGTH = 12` and `MAX_ROOM_CODE_LENGTH = 128` across `LobbyView.tsx`, `useCipherSession.ts` (`joinRoom` + `#room=` fragment cap), and `crypto.ts` (`assertValidRoomCode` + `deriveSessionKeys`). Verified by `B12`, `B06`, and `U5b`.
4. **[P1 / B11 — Receiver-Side 4096B Plaintext Bound (I3)]**
   - **Root Cause**: 4096B UTF-8 limit was enforced on `encryptEnvelope` only; a custom sender could transmit a valid 5000B AES-GCM ciphertext.
   - **Fix**: Added pre-decrypt ciphertext size bound (`<= 4112B` = `4096 + 16B` GCM tag) in `server/signaling.ts` and `client/src/lib/crypto.ts`, plus post-decrypt UTF-8 plaintext byte bound (`<= 4096B`) before returning/rendering. Verified by `B11`.
5. **[P1 / A05 — Untrusted `X-Forwarded-Host` Origin Bypass (I2)]**
   - **Root Cause**: `isAllowedUpgradeOrigin` trusted raw `X-Forwarded-Host` and `X-Original-Host` headers from unauthenticated clients, enabling cross-origin CSWSH bypass.
   - **Fix**: Removed `X-Forwarded-Host`/`X-Original-Host` trust; allowed only exact parsed `Origin.host === req.headers.host` (plus optional explicit `CIPHERPEER_ALLOWED_ORIGINS` env allowlist). Verified by `A04`, `A05`, and `U7`.
6. **[P1 / A02 — Binary WS Frame Rejection, Rate Limiting & OOM Budgets]**
   - **Root Cause**: `ws` message handler converted binary frames via `Buffer.toString()` without checking `isBinary`, and lacked per-socket rate limiting, `bufferedAmount` backpressure checks, and history/ICE caps.
   - **Fix**: Rejected `isBinary === true` explicitly with `INVALID_FRAME`; added per-socket sliding window rate limit (`200 frames / 5s` → `RATE_LIMITED`), global room/client caps (`500` / `1000`), `ws.bufferedAmount > 256KB` termination, and client ring-buffer caps (`MAX_HISTORY_MESSAGES = 300`, `MAX_PENDING_ICE = 64`). Verified by `A02`, `A03`, and `U7`.
7. **[P1 / B09 — Starter OAuth/tRPC Surface & 50MB Body Limit Removal (I5)]**
   - **Root Cause**: Unmodified starter template still mounted `/api/oauth/*`, `/api/trpc/*`, `express.json({ limit: "50mb" })`, and `sessionStorage` fallback in `client/src/main.tsx`, contradicting the zero-account/zero-storage Non-Goals.
   - **Fix**: Removed OAuth & tRPC routes from `server/_core/index.ts`, added explicit 404 catch-all for unknown `/api/*`, reduced body parser limit to `64kb`, and stripped `client/src/main.tsx` to a minimal React root render. Verified by `B09`.
8. **[P1 / B08 — HTTP Security Headers & Honest Metadata/Counter Boundaries (I5)]**
   - **Root Cause**: HTTP responses lacked `CSP`, `X-Content-Type-Options`, and `Referrer-Policy` headers; wiretap relay count was derived from an 80-item ring buffer and Relay copy did not clarify prior P2P IP non-revocation or high-entropy PSK preconditions.
   - **Fix**: Added HTTP security headers (`X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, iframe-compatible `Content-Security-Policy`), added independent cumulative `totalRelayCiphertexts` counter, refined honest UI/doc boundary copy, and added IME `isComposing` guard + icon button `aria-label`s. Verified by `B08`.

---

## 5. Gate 3 Round 2 Surgical Polish Log (Closing 4 Residual P1 PARTIAL + D3 Architecture)

Following the Round 1 Delta Re-Verify (3.50/5.00, 2/2 P0 CLOSED, 4 P1 PARTIAL), all 5 targeted Round 2 items were implemented and verified via 4 new dedicated Vitest integration suites (`11/11 PASS`) + full 6-stage `verify.sh` (`18/18` `adversarial_probe.py` PASS, exit 0):

1. **[Close P1 / B12 — Real Complexity & Shannon Entropy Validation + Zero-Knowledge Weak-Hash Denylist]**:
   - Added `evaluateRoomCodeEntropy` & `assertValidRoomCode` (`client/src/lib/crypto.ts`) + real-time UI feedback in `LobbyView.tsx`, rejecting single-character repeats (`AAAAAAAAAAAA`), sequential runs (`123456789012`, `987654321098`, `qwertyuiop12`), and narrow-alphabet low-entropy strings (`abababababab`) while requiring character-class diversity + Shannon entropy floor.
   - Added a zero-knowledge `WEAK_ROOM_HASH_DENYLIST` in `server/signaling.ts` rejecting SHA-256 digests of common weak codes without ever seeing raw `roomCode`.
2. **[Close P1 / B11 — Pre-Decode / Pre-`JSON.parse` Frame Budgets & Exact UTF-8 Byte Cap]**:
   - `parseDataChannelFrame` (`client/src/lib/sessionTransport.ts`) enforces raw DataChannel UTF-8 frame budget `<= 16384B` strictly BEFORE `JSON.parse` and rejects non-string binary frames.
   - `decryptEnvelope` (`client/src/lib/crypto.ts`) enforces `iv.length <= 20` and `ct.length <= MAX_CIPHERTEXT_B64_LENGTH (5484)` strictly BEFORE `base64ToBytes`.
   - Room codes and `#room=` URL fragments enforce exact `MAX_ROOM_CODE_BYTES = 128` UTF-8 bytes (`truncateUtf8Bytes` + `utf8ByteLength`), verified on 43-char CJK (129 UTF-8 bytes).
3. **[Close P1 / A05 — Strict Deployment Origin Allowlist]**:
   - When `TRUSTED_ORIGINS` / `CIPHERPEER_ALLOWED_ORIGINS` (or `options.allowedOrigins`) is configured, `isAllowedUpgradeOrigin` strictly allows ONLY allowlisted origins with ZERO fallback to `req.headers.host` and fails closed even if all configured entries are malformed; same-Host fallback applies exclusively in unconfigured local dev mode. Verified by dedicated Vitest tests covering both valid allowlist and malformed fail-closed allowlist.
4. **[Close P1 / Resource Budgets & Rate-Limit Proof]**:
   - Moved per-socket rate limiting (`150 frames / 5s`) and `pendingQueueDepth <= 128` synchronously BEFORE `socketQueue` enqueue, counting BOTH binary and text frames.
   - Added per-IP connection cap (`MAX_CLIENTS_PER_IP = 32` → HTTP 429), 30s WebSocket `ping/pong` dead-socket heartbeat, and `IDLE_ROOM_TTL_MS` (15m) idle/waiting room cleanup.
   - Added direct Vitest proof triggering real `RATE_LIMITED` across mixed binary+text burst, HTTP 429 per-IP rejection, and automated idle room eviction.
5. **[Elevate D3 Architecture — Authenticated Rekey HMAC-SHA-256 & Modular Hook Slimming]**:
   - Extended HKDF-SHA-256 (`deriveSessionKeys`) to derive canonical directional `sendRekeyAuthKey` / `recvRekeyAuthKey` (`HMAC-SHA-256`, `extractable: false`).
   - Extracted `client/src/lib/rekeyProtocol.ts` (277 lines, signing/verifying Rekey transcript before ECDH derivation; active MITM/unsigned control frames rejected with `TAMPER_DETECTED` while retaining current Epoch keys) and `client/src/lib/sessionTransport.ts` (248 lines, `RtcTransportController`), reducing `useCipherSession.ts` from 1097 lines to 865 lines (-232 lines).
   - Verified IME `!e.nativeEvent.isComposing` guard in `ChatWorkspace.tsx` and committed `tests/adversarial_probe.py` into Git baseline.
| **U5b** | Security / Entropy & Bounds (P1) | `<12` char roomCode (`0042`), `>128` char roomCode, receiver 5000B ciphertext, off-curve P-256 `(0,0)` point, binary WS frame, forged `X-Forwarded-Host` Origin | All rejected deterministically (`INVALID_ROOM_CODE` / `INVALID_FRAME` / HTTP 403) | **PASS** |
| **ADV-1..18** | Independent Adversarial Suite | `tests/adversarial_probe.py` (A01–A06 raw WS + B01–B12 real Chromium attacks) permanently integrated in `verify.sh` Stage 5 | All 18 probes pass (`18 PASS / 0 FAIL`, exit 0) | **PASS (18/18)** |

---

## 6. Final Critic Closure Log (`A05` Fail-Closed + Strict HTTP Assertions + Boundary & Heartbeat Proof)

Following the Round 2 independent critic (`docs/ASSESSMENT_REPORT.md` Section 8), all remaining residual findings were closed and independently re-verified (Section 9: **5/5 CLOSED**, score **3.67 → 3.83 / 5.00**):

1. **Complete `A05` Fail-Closed & Env/Loopback Consistency (`server/signaling.ts`)**:
   - Explicit `allowedOrigins: []` or all-malformed allowlists return an empty `Set` (strictly fail-closed, never falling back to `req.headers.host`).
   - Non-empty fallback between `TRUSTED_ORIGINS` and `CIPHERPEER_ALLOWED_ORIGINS` ensures `TRUSTED_ORIGINS=""` never masks a configured `CIPHERPEER_ALLOWED_ORIGINS`.
   - Missing `Origin` header under an active allowlist is permitted only for loopback client IPs (`127.0.0.1`, `::1`, `::ffff:127.0.0.1`), and comments accurately state Origin checking mitigates browser CSWSH (not authentication).
2. **Strict HTTP Rejection Assertions & Missing Boundary/Heartbeat Proofs (`server/cipherpeer.test.ts`)**:
   - Removed loose `.on("error", () => resolve())` branches in HTTP 403/429 tests; all rejection assertions strictly require `unexpected-response` with exact expected `statusCode`.
   - Added positive unconfigured same-Host Origin allow test, explicit `allowedOrigins: []` & malformed fail-closed tests, `TRUSTED_ORIGINS=""` + `CIPHERPEER_ALLOWED_ORIGINS` env fallback test, exact inclusive boundaries (`16384B` DataChannel JSON frame, `128B` UTF-8 room code), and real dead-socket `autoPong: false` heartbeat termination & room cleanup test (`11/11` Vitest PASS).
3. **Zero Doc-Code Drift (`docs/ASSESSMENT_REPORT.md` Section 7)**:
   - Synchronized Section 7 Known Limitations with Round 2 HMAC-SHA-256 Rekey authentication and entropy/weak-hash denylist while retaining honest boundaries (no Signal Double Ratchet/PCS, no post-ACK explicit Key Confirmation, no Argon2/PBKDF2 slow KDF, production CSP tightening, endpoint/metadata limits).
4. **Final Verification Run**: `bash verify.sh` re-run independently → **ALL 6 STAGES PASS (EXIT 0)**, `11/11` Vitest, `6/6` Dual-Browser E2E, `18/18` untouched `tests/adversarial_probe.py`, zero-plaintext server log.

---

## 7. Option B Gap-Closing Hardening Log (D4 + D6 + D5 + D3 + D1)

Following user selection of **Option B**, all targeted gap-closing items were implemented and verified with **zero modifications** to `tests/adversarial_probe.py`:

1. **[D4 — Starter Dead-Code Cleanup & Real Human Gate Trail]**:
   - Removed 40+ unrouted starter template files (`drizzle/`, `AIChatBox.tsx`, `Map.tsx`, `DashboardLayout*.tsx`, `ManusDialog.tsx`, `ComponentShowcase.tsx`, `client/src/_core/`, `client/src/lib/trpc.ts`, `client/src/const.ts`, `server/{db,routers,storage}.ts`, unused `server/_core/{oauth,trpc,llm,map,imageGeneration,voiceTranscription,dataApi,storageProxy,sdk,cookies,context,env,heartbeat,mediaTasks,notification,rasterLayers,systemRouter}.ts`, old starter `*.test.ts`, `shared/{_core,const,types}`) and removed unused `db:push`/`db:migrate` scripts from `package.json`.
   - Documented complete Gate 1 → Gate 2 → Gate 3 → Option B human decision/override audit trail and minute-level sprint timebox ledger in `docs/DESIGN_AND_DECISIONS.md` Sections 5 & 6.
2. **[D6 — Native Web Crypto PBKDF2-SHA-256 Slow KDF + Strict Prod/Dev CSP + Non-Loopback Missing-Origin Test]**:
   - Upgraded `deriveRoomHash` (`client/src/lib/crypto.ts`) and server zero-knowledge `WEAK_ROOM_HASH_DENYLIST` (`server/signaling.ts`) to `PBKDF2-SHA-256` (`10,000` iterations, domain-separated salt), and stretched `roomCode` PSK in `deriveSessionKeys` with `PBKDF2-SHA-256` (`100,000` iterations) before HKDF-SHA-256.
   - Extracted `buildSecurityHeaders(isProd)` into `server/_core/securityHeaders.ts` (`30` lines): production mode (`NODE_ENV !== "development"`) strictly enforces `script-src 'self'` and `style-src 'self' https://fonts.googleapis.com` with ZERO `'unsafe-inline'` or `'unsafe-eval'`; Vite HMR allowances exist strictly in dev mode.
   - Exported `isAllowedUpgradeOrigin` and added direct Vitest proof (`server/cipherpeer.test.ts`) verifying non-loopback `remoteAddress` (`203.0.113.42`, `::ffff:198.51.100.7`) without `Origin` is rejected (`false`) when an allowlist is active.
3. **[D3 — 3-Phase Authenticated Rekey with Post-ACK Key Confirmation + Two-Phase Rollback + Hook Decoupling]**:
   - Upgraded `client/src/lib/rekeyProtocol.ts` (`445` lines) & `shared/protocol.ts` to 3-phase `rekey_propose → rekey_ack (with Epoch N+1 confirmMac) → rekey_confirm`: Responder stages Epoch N+1 without discarding Epoch N until explicit `rekey_confirm` verifies under the new Epoch N+1 HMAC key, preventing premature Responder switch when `rekey_ack` is lost (honest boundary: per the Two-Generals problem, if the final `rekey_confirm` itself drops after Initiator commits N+1, Responder times out back to N and divergence surfaces via `EPOCH_MISMATCH`).
   - Extracted React-free `CipherSessionController` into `client/src/lib/sessionEngine.ts` (`901` lines), slimming `client/src/hooks/useCipherSession.ts` from original `1097` lines (`865` in R2) down to a **`99`-line** thin `useSyncExternalStore` React adapter (`rekeyProtocol.ts`: `445` lines, `sessionTransport.ts`: `248` lines).
4. **[D1 — Main-Viewport Safety Number Visibility & High-Contrast Typography]**:
   - Added `data-testid="main-safety-strip"` directly in `ChatWorkspace.tsx` so current Epoch Safety Number and one-click out-of-band verify toggle are visible immediately without switching to secondary tabs; upgraded low-contrast `10–11px` muted technical hints across `ChatWorkspace.tsx` and `AuditPanel.tsx` to `12px` (`text-xs`) higher-contrast palette (`#A5B4C6` / `#B1C0D2` / `#C2CEDB`).
5. **[Verification Result]**: `bash verify.sh` → **ALL 6 STAGES PASS (EXIT 0)** (`tsc --noEmit` 0 errors, `12/12` Vitest PASS, `6/6` Dual-Browser E2E PASS including sequential & concurrent 3-phase Rekey, `18/18` untouched `tests/adversarial_probe.py` PASS, zero-plaintext server log) + `pnpm build` → **`PROD_BUILD_OK`**.

## 8. Option 1 Final Engineering Closure (Post-Section 10 Gaps)
1. **[D3/D2 — Rekey Final-Confirm Packet-Drop Recovery & 5-Scenario Proof]**:
   - Upgraded `shared/protocol.ts`, `server/signaling.ts`, `client/src/lib/rekeyProtocol.ts` (`551` lines), and `client/src/lib/sessionEngine.ts` (`1111` lines; React adapter `client/src/hooks/useCipherSession.ts` remains `99` lines) to dual-side staged commit with domain-separated `rekey_committed` receipt, `1200ms` idempotent `rekey_confirm` retry, Responder idempotent receipt re-emission, and Initiator implicit AEAD commit upon decrypting Responder's first Epoch `N+1` chat message.
   - Added 5-scenario real `CipherSessionController` packet-drop Vitest test (ZERO crypto/state-machine mocks): (1) drop `rekey_ack` → both timeout to Epoch 1; (2) drop 1st `rekey_confirm` → retry heals both to Epoch 2; (3) drop ALL `rekey_confirm` → both roll back cleanly to Epoch 1 (zero split-brain); (4) drop 1st `rekey_committed` → idempotent retry heals both to Epoch 2; (5) drop ALL `rekey_committed` → Responder's 1st Epoch 2 AEAD message implicitly commits Initiator to Epoch 2.
2. **[D4 — Unused Starter Dependency Cleanup]**:
   - Uninstalled 29 unused template dependencies (`@aws-sdk/*`, `@trpc/*`, `drizzle-orm`, `drizzle-kit`, `mysql2`, `jose`, `@types/google.maps`, `@tanstack/react-query`, `streamdown`, `@streamdown/*`, `katex`, `framer-motion`, `axios`, `cookie`, `superjson`, `zod`, etc.), trimming `-330` packages from `pnpm-lock.yaml`.
3. **[D6 — 100k PSK Cross-Vector + Live Production Build CSP HTTP Proof + Tightened `connect-src 'self'`]**:
   - Tightened production `connect-src` in `server/_core/securityHeaders.ts` (`31` lines) from `ws: wss:` to strict same-origin `'self'`.
   - Added independent Node `pbkdf2Sync(100_000)` + `hkdfSync` cross-decryption test against `deriveSessionKeys` + `encryptEnvelope`.
   - Integrated `pnpm build` into `verify.sh` Stage 1 and added a real Vitest test that spawns `NODE_ENV=production node dist/index.js` on an ephemeral port and asserts live HTTP `GET /` and `GET /api/health` return `script-src 'self'`, `style-src 'self' https://fonts.googleapis.com`, `connect-src 'self'`, and ZERO `'unsafe-inline'`/`'unsafe-eval'`/`ws:`.
4. **[D1 — Zero Sub-12px / Low-Contrast Text + E2E Typography & Accessibility Check]**:
   - Eliminated 100% of remaining `text-[10px]`/`text-[11px]` and `#6E7681`/`#8B949E` in `ChatWorkspace.tsx` and `AuditPanel.tsx` (`grep` count = 0).
   - Added Playwright E2E assertions in `tests/e2e_verify.py` verifying zero visible elements with computed `fontSize < 12px` across all 4 audit tabs + chat workspace, plus keyboard focus & `Enter` activation on `main-verify-btn` and `message-input`.
5. **[Exact Verified Module Line Counts & Full Regression]**:
   - `useCipherSession.ts` `99` · `sessionEngine.ts` `1111` · `rekeyProtocol.ts` `551` · `sessionTransport.ts` `248` · `crypto.ts` `826` · `signaling.ts` `819` · `securityHeaders.ts` `31`.
  - `bash verify.sh` → **ALL 6 STAGES PASS (EXIT 0)** (`tsc --noEmit` 0 errors, `pnpm build` 681ms / `dist/index.js` 32.6kb, **`14/14` Vitest PASS**, **`6/6` Dual-Browser E2E PASS**, **`18/18` untouched `tests/adversarial_probe.py` PASS**, zero-plaintext server log; `git diff 36f0585 -- tests/adversarial_probe.py` = 0 lines).

## 9. Final D3 + D1 + D6 Sprint (Option B Final) Verification Log
1. **[D3 — Session Layer Modularization & Real TCP WebSocket-Proxy Packet-Drop Proof]**:
   - Split `client/src/lib/sessionEngine.ts` from `1111` lines down to **`693` lines** (`-37.6%`) by extracting:
     - `client/src/lib/sessionPrimitives.ts` (`172` lines): shared session snapshot types, `SerializedCipherReceiver` (atomic per-session Promise chain anti-replay guard), and `SignalingSocketClient` (with injectable `wsFactory` for real Node `ws` integration testing).
     - `client/src/lib/rekeyCoordinator.ts` (`378` lines): standalone dual-side staged `RekeyCoordinator` owning `rekey_propose → rekey_ack → rekey_confirm → rekey_committed`, idempotent retries, implicit AEAD commit, rollback, and bounded single-shot `maybeHealLaggingPeer` receipt re-emission on lagging `EPOCH_MISMATCH`.
   - Added **Vitest #15** (`server/cipherpeer.test.ts`): boots a real local TCP/WebSocket lossy proxy in front of the live `attachSignalingServer`, connects two real `CipherSessionController` instances over real Node `ws` sockets (`forceBlindRelay = true`), genuinely drops the 1st `rekey_confirm` frame on the TCP wire, verifies automatic retry converges BOTH peers to Epoch 2 with matching Safety Number, and exchanges an Epoch 2 E2EE message over live blind relay (272ms, zero mocks).
2. **[D1 — Full ARIA Semantics, Strict `<12px` Full-DOM Scan, Automated WCAG AA Contrast & Real `Tab`+`Enter` E2E]**:
   - Upgraded `LobbyView.tsx` to 100% `>=12px` WCAG AA contrast and synced copy (`SHA-256(roomCode)` → `PBKDF2-SHA-256(roomCode)`).
   - Added `role="log"` + `aria-live="polite"` (chat timeline), `role="alert"` + `aria-live="assertive"` (security alert cards), `role="status"` + `aria-live="polite"` (CSP-pure Tailwind status banner replacing runtime-style-injecting `sonner`), `role="tablist"` / `role="tab"` / `aria-selected` / `role="tabpanel"` (`AuditPanel.tsx`), and explicit `focus-visible:ring-2` rings; fixed disabled submit/send button contrast (`disabled:bg-[#1E2936] disabled:text-[#B4C2D3] disabled:opacity-100`).
   - Upgraded `tests/e2e_verify.py` to: (a) strict `fontSize < 12` (no `11.9` tolerance) across every visible text-bearing element in `document.body` across mobile Lobby + Workspace + all 4 Audit tabs; (b) automated W3C WCAG AA contrast (`>= 4.5:1`) using native Chromium 1×1 Canvas color resolution (`oklch()` + ancestor `opacity` compositing); (c) real keyboard `Tab` traversal reaching `main-verify-btn` → `Enter` asserting `verify-status-badge` visibly toggles `待核验` → `已核验` → `Tab` traversal reaching `message-input`.
3. **[D6 — Zero-Shared-Code Native `node:crypto` AES-GCM 100k PSK Test & Real Chromium Pure `'self'` Production CSP Proof]**:
   - Upgraded 100k PSK cross-vector test in `server/cipherpeer.test.ts` to 100% zero-shared-code native Node `createDecipheriv("aes-256-gcm", refRawAesKey, ivBuf)` with independently constructed canonical AAD (`v=1|r=...|d=...|e=1|s=1|t=chat`) and `setAuthTag`.
   - Added **[E2E-7]** in `tests/e2e_verify.py`: spawns `NODE_ENV=production node dist/index.js` on a free port, loads it in a real Chromium Playwright page listening to `securitypolicyviolation` + `console` + `pageerror`. Initial E2E-7 run caught 2 genuine `style-src-elem` violations caused by `<Toaster />` (`sonner`) injecting runtime `<style>` tags; removed unused `<Toaster />` and third-party Google Fonts `<link>` tags from `client/index.html`, shrinking production JS bundle by `-34.5 kB` (`426.47 kB → 391.98 kB`) and tightening production CSP in `server/_core/securityHeaders.ts` to pure `'self'` (`style-src 'self'; font-src 'self'; script-src 'self'; connect-src 'self'`). Re-run confirmed **0 CSP violations and 0 console/page errors** in real Chromium.
4. **[Exact Verified Module Line Counts & Full Regression]**:
   - `useCipherSession.ts` `99` · `sessionPrimitives.ts` `172` · `rekeyCoordinator.ts` `378` · `sessionEngine.ts` `693` · `rekeyProtocol.ts` `551` · `sessionTransport.ts` `248` · `crypto.ts` `826` · `signaling.ts` `819` · `securityHeaders.ts` `31`.
   - `bash verify.sh` → **ALL 6 STAGES PASS (EXIT 0)** (`tsc --noEmit` 0 errors, `pnpm build` 668ms / client JS `391.98 kB` / `dist/index.js` `32.5 kb`, **`15/15` Vitest PASS**, **`7/7` Dual-Browser + Prod-CSP E2E PASS**, **`18/18` untouched `tests/adversarial_probe.py` PASS**, zero-plaintext server log; `git diff 36f0585 -- tests/adversarial_probe.py` = `0` lines).
