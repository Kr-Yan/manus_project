import { useEffect, useRef, useSyncExternalStore } from "react";
import { MAX_ROOM_CODE_BYTES } from "@shared/protocol";
import { truncateUtf8Bytes } from "@/lib/crypto";
import {
  type ChatMessageItem,
  CipherSessionController,
  type SecurityStats,
  type SessionPhase,
} from "@/lib/sessionEngine";

export type { ChatMessageItem, SecurityStats, SessionPhase };

/**
 * Thin React adapter hook over the React-free `CipherSessionController` (`sessionEngine.ts`).
 * Owns only React subscription, `#room=` URL fragment scrubbing on mount,
 * and `visibilitychange` Privacy Curtain activation.
 */
export function useCipherSession() {
  const controllerRef = useRef<CipherSessionController | null>(null);
  if (!controllerRef.current) {
    controllerRef.current = new CipherSessionController();
  }
  const controller = controllerRef.current;

  const snap = useSyncExternalStore(controller.subscribe, controller.getSnapshot, controller.getSnapshot);

  // Extract #room= fragment capped to exact MAX_ROOM_CODE_BYTES UTF-8 bytes & immediately scrub URL
  useEffect(() => {
    const hash = window.location.hash;
    if (hash && hash.length > 1) {
      try {
        const extracted = new URLSearchParams(hash.slice(1)).get("room")?.trim();
        if (extracted) {
          controller.setRoomCode(truncateUtf8Bytes(extracted, MAX_ROOM_CODE_BYTES));
          controller.setUrlScrubbedNotice(true);
        }
      } catch {
        // Ignore malformed fragment safely
      } finally {
        window.history.replaceState(null, "", window.location.pathname + window.location.search);
      }
    }
  }, [controller]);

  // Tab hidden / background Privacy Curtain trigger
  useEffect(() => {
    const onVisibility = () => {
      const current = controller.getSnapshot();
      if (current.autoBlurOnHidden && document.hidden && current.phase !== "lobby") {
        controller.setCurtainActive(true);
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, [controller]);

  useEffect(() => () => controller.dispose(), [controller]);

  return {
    webCryptoSupported: snap.webCryptoSupported,
    phase: snap.phase,
    errorMessage: snap.errorMessage,
    roomCode: snap.roomCode,
    setRoomCode: controller.setRoomCode,
    roomHash: snap.roomHash,
    urlScrubbedNotice: snap.urlScrubbedNotice,
    peerId: snap.peerId,
    remotePeerId: snap.remotePeerId,
    transportMode: snap.transportMode,
    forceBlindRelay: snap.forceBlindRelay,
    setForceBlindRelay: controller.setForceBlindRelay,
    epoch: snap.epoch,
    safetyNumber: snap.safetyNumber,
    safetyHashFull: snap.safetyHashFull,
    identiconMatrix: snap.identiconMatrix,
    isLocalPkLow: snap.isLocalPkLow,
    isCurrentEpochVerified: snap.verifiedEpoch === snap.epoch && snap.safetyNumber.length > 0,
    toggleVerifyCurrentEpoch: controller.toggleVerifyCurrentEpoch,
    rekeyInProgress: snap.rekeyInProgress,
    hasSentAnyMessage: snap.hasSentAnyMessage,
    messages: snap.messages,
    wiretapEvents: snap.wiretapEvents,
    relayCiphertextCount: snap.relayCiphertextCount,
    stats: snap.stats,
    autoBlurOnHidden: snap.autoBlurOnHidden,
    setAutoBlurOnHidden: controller.setAutoBlurOnHidden,
    curtainActive: snap.curtainActive,
    setCurtainActive: controller.setCurtainActive,
    generateFreshRoomCode: controller.generateFreshRoomCode,
    buildInviteUrl: controller.buildInviteUrl,
    joinRoom: controller.joinRoom,
    sendMessage: controller.sendMessage,
    initiateRekey: controller.initiateRekey,
    injectTamperedCiphertext: controller.injectTamperedCiphertext,
    injectTamperedAad: controller.injectTamperedAad,
    injectReplayAttack: controller.injectReplayAttack,
    panicWipe: controller.panicWipe,
  };
}
