# CipherPeer — Architecture & Design

## Visual & Interaction Design
Three tail-sampled candidate styles considered:
1. Cold-War Cryptographic Oscilloscope (phosphor green CRT grids, p=0.04)
2. Swiss Precision Field Instrument (graphite matte, hairline technical borders, emerald/amber/crimson signal semantics, p=0.07) — **Selected**
3. Brutalist Paper Ledger (raw off-white archival type with red stamps, p=0.06)

### Selected Design System: Swiss Precision Cryptographic Field Instrument
- **Design Movement**: Contemporary Swiss Technical Instrumentation & Zero-Trust Security Console.
- **Core Principles**: Verifiable transparency over black-box reassurance; tactile state legibility; calm precision without hacker clichés; zero decorative noise.
- **Color Philosophy**: Deep matte graphite canvas (`#090C10`) and elevated instrument slate (`#11161D`) reduce glare while giving semantic status signals instant authority: Verified Emerald (`#10B981`) for P2P Direct / Verified E2EE, Relay Amber (`#F59E0B`) for Blind Relay / Unverified Fingerprint, and Alert Crimson (`#EF4444`) for Tamper/Replay rejection and Panic Wipe.
- **Layout Paradigm**: Asymmetric two-pane workbench on desktop — primary encrypted conversation deck (left, ~60%) paired with a live collapsible Security & Server-Eye Audit Console (right, ~40%) with segmented tabs (`指纹核验`, `服务端抓包`, `攻击实验`, `安全边界`). Responsive stacked tab switcher on narrow viewports.
- **Signature Elements**: Hairline 1px instrument dividers, 6-group monospaced Safety Number readout with deterministic 5x5 symmetric geometric identicon, live wiretap packet inspector cards with byte-length and Base64 ciphertext previews, and full-viewport frosted Privacy Curtain on tab blur.
- **Interaction Philosophy**: Every cryptographic state transition (Handshake -> P2P/Relay -> Verified -> Rekey Epoch N -> Tamper Rejected) produces immediate, deterministic visual feedback with zero ambiguity.
- **Animation**: Crisp 150ms cubic-bezier state transitions, subtle pulse indicator on live channel telemetry, instant zero-lag Panic Wipe.
- **Typography System**: `Inter` / system sans for message prose and controls; `JetBrains Mono` for Safety Numbers, Epoch counters, `roomHash`, IVs, AAD digests, and wiretap ciphertext streams.
- **Brand Essence**: Verifiable peer-to-peer encrypted chat for security-conscious users — proving zero-knowledge transport live instead of promising "absolute security". Adjectives: Rigorous, Transparent, Ephemeral.
- **Brand Voice**: Direct, technical, honest. Examples: *"服务端仅持有房间哈希，从未接触你的口令与明文。"* / *"经过服务端的聊天密文：0 条（当前走 WebRTC P2P 直连）。"*
- **Wordmark & Logo**: `CIPHERPEER` in tracked uppercase geometric sans with an interlocking dual-node hexagonal shield mark in emerald.
- **Signature Brand Color**: Signal Emerald `#10B981`.

## Module Structure
- `shared/protocol.ts`: Shared TypeScript types for signaling frames, encrypted envelopes, wiretap events, and constants (`MAX_MESSAGE_BYTES = 4096`, `PROTOCOL_VERSION = 1`).
- `client/src/lib/crypto.ts`: Pure Web Crypto API E2EE engine (zero React dependencies; runs in both browser and Node `crypto.webcrypto` for deterministic Vitest testing).
  - `deriveRoomHash(roomCode)`
  - `generateEphemeralKeyPair()`, `exportPublicKeyRaw()`, `importPublicKeyRaw()`
  - `comparePublicKeyBytes(a, b)` -> canonical `pkLow` / `pkHigh`
  - `deriveSessionKeys({ localKeyPair, remotePubKeyRaw, roomCode, roomHash, epoch })` -> `{ sendKey, recvKey, sendDir, recvDir, safetyNumber, identiconBits, isLocalPkLow }`
  - `encryptEnvelope(...)` & `decryptEnvelope(...)` with AAD + monotonic sequence check.
- `server/signaling.ts`: Zero-knowledge in-memory WebSocket signaling & blind relay server attached via `noServer: true` on `/api/ws`. Enforces max 2 peers per `roomHash`, payload validation, zero plaintext logging, and truthful `wiretap_event` emissions.
- `server/_core/index.ts`: Wires `attachSignalingServer(server)` on `/api/ws` alongside `/api/health` and Vite/static serving.
- `client/src/hooks/useCipherSession.ts`: Complete session state machine managing WebSocket signaling, WebRTC `RTCPeerConnection` + `RTCDataChannel`, 4.5s ICE fallback to WSS Blind Relay, Rekey (`Epoch + 1`) with `pkLow` concurrency tie-breaker, Tamper/Replay lab injectors, Privacy Curtain, and Panic Wipe.
- `client/src/components/`: Clean modular UI components (`LobbyView`, `ChatDeck`, `AuditPanel`, `SafetyNumberCard`, `WiretapStream`, `AttackLab`, `BoundaryMatrix`, `PrivacyCurtain`).
