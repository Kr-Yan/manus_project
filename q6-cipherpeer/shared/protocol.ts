export const PROTOCOL_VERSION = 1;
export const MAX_MESSAGE_BYTES = 4096;
export const PBKDF2_ROOM_HASH_ITERATIONS = 10_000;
export const PBKDF2_PSK_ITERATIONS = 100_000;
export const AES_GCM_TAG_BYTES = 16;
export const MAX_CIPHERTEXT_BYTES = MAX_MESSAGE_BYTES + AES_GCM_TAG_BYTES;
export const MAX_CIPHERTEXT_B64_LENGTH = Math.ceil(MAX_CIPHERTEXT_BYTES / 3) * 4;
export const MAX_IV_B64_LENGTH = 20;
export const MIN_ROOM_CODE_LENGTH = 12;
export const MAX_ROOM_CODE_BYTES = 128;
export const MAX_ROOM_CODE_LENGTH = MAX_ROOM_CODE_BYTES;
export const MAX_DC_FRAME_BYTES = 16 * 1024;
export const MAX_WS_PAYLOAD_BYTES = 32 * 1024;
export const MAX_WS_BUFFERED_BYTES = 256 * 1024;
export const MAX_CLIENTS_PER_IP = 32;
export const WS_HEARTBEAT_INTERVAL_MS = 30_000;
export const IDLE_ROOM_TTL_MS = 15 * 60 * 1000;
export const ICE_FALLBACK_TIMEOUT_MS = 4500;
export const REKEY_TIMEOUT_MS = 6000;
export const REKEY_CONFIRM_RETRY_MS = 1200;
export const MAX_HISTORY_MESSAGES = 300;
export const MAX_PENDING_ICE = 64;
export const ROOM_HASH_REGEX = /^[0-9a-f]{64}$/;

export type KeyDirection = "L2H" | "H2L";
export type EnvelopeMsgType = "chat";
export type TransportMode = "connecting" | "p2p_direct" | "blind_relay" | "disconnected";

export interface CipherEnvelope {
  v: number;
  roomHash: string;
  dir: KeyDirection;
  epoch: number;
  seq: number;
  msgType: EnvelopeMsgType;
  iv: string; // Base64 12 bytes
  ct: string; // Base64 AES-256-GCM ciphertext + 16B auth tag
  aadDigest: string; // Hex SHA-256 prefix of canonical AAD for audit display
}

export interface RekeyControlPayload {
  targetEpoch: number;
  nextPubKeyB64: string;
  senderDir: KeyDirection;
  authMac: string; // Base64 32-byte HMAC-SHA-256 over canonical Rekey transcript
  /** Optional post-derivation Key Confirmation MAC (carried on rekey_ack, signed with Epoch N+1 key) */
  confirmMac?: string;
}

export interface RekeyConfirmPayload {
  targetEpoch: number;
  senderDir: KeyDirection;
  safetyHashPrefix: string; // First 16 hex chars of Epoch N+1 safetyHashFull
  confirmMac: string; // Base64 32-byte HMAC-SHA-256 signed with NEW Epoch N+1 sendRekeyAuthKey
}

export type ControlWireMessage =
  | ({
      kind: "rekey_propose";
    } & RekeyControlPayload)
  | ({
      kind: "rekey_ack";
    } & RekeyControlPayload)
  | ({
      kind: "rekey_confirm";
    } & RekeyConfirmPayload)
  | ({
      kind: "rekey_committed";
    } & RekeyConfirmPayload);

export type DataChannelFrame =
  | {
      kind: "cipher_envelope";
      envelope: CipherEnvelope;
    }
  | ControlWireMessage;

export type SignalingKind =
  | "sdp_offer"
  | "sdp_answer"
  | "ice_candidate"
  | "rekey_propose"
  | "rekey_ack"
  | "rekey_confirm"
  | "rekey_committed";

export type ClientToServerMessage =
  | {
      type: "join";
      roomHash: string;
      pubKeyB64: string;
    }
  | {
      type: "signal";
      kind: SignalingKind;
      payload: unknown;
    }
  | {
      type: "relay_envelope";
      envelope: CipherEnvelope;
    }
  | {
      type: "leave";
    };

export interface WiretapEvent {
  id: string;
  timestamp: number;
  category: "signaling" | "blind_relay_ciphertext";
  frameType: string;
  roomHashPrefix: string;
  byteLength: number;
  summary: string;
  envelopePreview?: {
    epoch: number;
    seq: number;
    dir: KeyDirection;
    iv: string;
    aadDigest: string;
    ct: string;
  };
}

export type ServerToClientMessage =
  | {
      type: "joined";
      peerId: string;
      roomHash: string;
      peerCount: number;
      remotePeer?: {
        peerId: string;
        pubKeyB64: string;
      };
    }
  | {
      type: "peer_joined";
      peerId: string;
      pubKeyB64: string;
    }
  | {
      type: "peer_left";
      peerId: string;
      reason: string;
    }
  | {
      type: "signal";
      fromPeerId: string;
      kind: SignalingKind;
      payload: unknown;
    }
  | {
      type: "relay_envelope";
      fromPeerId: string;
      envelope: CipherEnvelope;
    }
  | {
      type: "wiretap_event";
      event: WiretapEvent;
    }
  | {
      type: "error";
      code:
        | "ROOM_FULL"
        | "INVALID_FRAME"
        | "NOT_IN_ROOM"
        | "PAYLOAD_TOO_LARGE"
        | "RATE_LIMITED"
        | "SERVER_BUSY";
      message: string;
    };
