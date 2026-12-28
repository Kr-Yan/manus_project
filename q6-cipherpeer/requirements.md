# CipherPeer — Product Requirements

## Core Requirements (P0)
1. **Accountless 1v1 Encrypted Room**: Generate high-entropy room code or join with an existing code; share via `#room=<code>` URL fragment; scrub URL via `history.replaceState` after entry; send only `SHA-256("cipherpeer:room:v1:" + roomCode)` (`roomHash`) to the server.
2. **True End-to-End Encryption (Web Crypto API)**:
   - Ephemeral ECDH P-256 keypair per session (`extractable: false`).
   - HKDF-SHA-256 combining ECDH shared secret + SHA-256 of raw `roomCode` + canonical public keys + `roomHash` + `epoch`.
   - Directional AES-256-GCM keys strictly ordered by canonical raw public key byte order (`pkLow` vs `pkHigh`).
   - Unique 96-bit IV (`epoch || seq || random32`) and AAD binding `{version, roomHash, dir, epoch, seq, msgType}`.
   - Strictly monotonic sequence verification rejecting replayed/out-of-order packets.
   - Active in-session Rekey (`Epoch + 1`) with `pkLow` concurrency tie-breaker, `seq = 0` reset, and fingerprint refresh.
3. **Dual-Mode Transport**: WebRTC DataChannel (P2P primary) with 4.5s ICE timeout fallback to WSS Blind Relay, manual "Simulate NAT Restriction (Force Blind Relay)" toggle, and explicit P2P-IP vs. Relay-metadata trade-off disclosures.
4. **Verifiable Security Workbench**:
   - Safety Number 6-group fingerprint + visual identicon + Verified/Unverified toggle (resets/flags on Rekey).
   - Truthful Server-Eye Wiretap panel: shows only signaling frames and "0 chat ciphertexts via server" in P2P Direct mode; shows real relayed Base64 ciphertext/IV/AAD in Blind Relay mode.
   - Tamper (1-bit flip) & Replay attack self-test triggers that genuinely fail decryption/replay verification on the receiver.
5. **Endpoint Anti-Leakage**: Memory-only state (zero `localStorage`/`sessionStorage`/`IndexedDB`/Cookie), tab-hidden Privacy Curtain blur, one-click Panic Wipe, `autocomplete="off"`, pure text rendering.
6. **Zero Database & Zero Plaintext Logs**: Express + `ws` in-memory signaling/relay only.
