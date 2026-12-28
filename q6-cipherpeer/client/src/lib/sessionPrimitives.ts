import {
  type ClientToServerMessage,
  type ServerToClientMessage,
  type TransportMode,
  type WiretapEvent,
} from "@shared/protocol";

export type SessionPhase =
  | "lobby"
  | "connecting_ws"
  | "waiting_peer"
  | "ready"
  | "peer_left"
  | "error";

export interface ChatMessageItem {
  id: string;
  sender: "self" | "peer" | "system" | "security_alert";
  text: string;
  timestamp: number;
  epoch?: number;
  seq?: number;
  transport?: "p2p_direct" | "blind_relay";
  aadDigest?: string;
  cipherBytes?: number;
  alertCode?: string;
}

export interface SecurityStats {
  messagesSentP2P: number;
  messagesSentRelay: number;
  messagesRecvDecrypted: number;
  tamperBlocked: number;
  replayBlocked: number;
  epochMismatchBlocked: number;
  rekeyCount: number;
}

export const INITIAL_STATS: SecurityStats = {
  messagesSentP2P: 0,
  messagesSentRelay: 0,
  messagesRecvDecrypted: 0,
  tamperBlocked: 0,
  replayBlocked: 0,
  epochMismatchBlocked: 0,
  rekeyCount: 0,
};

export interface CipherSessionSnapshot {
  webCryptoSupported: boolean;
  phase: SessionPhase;
  errorMessage: string | null;
  roomCode: string;
  roomHash: string;
  urlScrubbedNotice: boolean;
  peerId: string;
  remotePeerId: string;
  transportMode: TransportMode;
  forceBlindRelay: boolean;
  epoch: number;
  safetyNumber: string;
  safetyHashFull: string;
  identiconMatrix: boolean[][];
  isLocalPkLow: boolean;
  verifiedEpoch: number | null;
  rekeyInProgress: boolean;
  hasSentAnyMessage: boolean;
  messages: ChatMessageItem[];
  wiretapEvents: WiretapEvent[];
  relayCiphertextCount: number;
  stats: SecurityStats;
  autoBlurOnHidden: boolean;
  curtainActive: boolean;
}

/**
 * (P0 / B10) Serialized per-session decryption & monotonic anti-replay queue.
 * Guarantees lastRecvSeq check and commit remain atomic across async decrypt calls.
 */
export class SerializedCipherReceiver {
  private chain: Promise<void> = Promise.resolve();

  public reset(): void {
    this.chain = Promise.resolve();
  }

  public enqueue(task: () => Promise<void>): Promise<void> {
    this.chain = this.chain.then(task).catch(() => {});
    return this.chain;
  }
}

export interface MinimalWebSocketLike {
  readonly readyState: number;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  onopen: ((ev: any) => void) | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  onmessage: ((ev: any) => void) | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  onerror: ((ev: any) => void) | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  onclose: ((ev: any) => void) | null;
  send(data: string): void;
  close(): void;
}

const WS_OPEN_STATE = 1;

/**
 * Clean WebSocket signaling wrapper outside React state hooks.
 * Supports optional custom socket factory for real-network loopback proxy tests in Node.
 */
export class SignalingSocketClient {
  private ws: MinimalWebSocketLike | null = null;

  constructor(private readonly wsFactory?: (url: string) => MinimalWebSocketLike) {}

  public connect(params: {
    url: string;
    onOpen: () => void;
    onMessage: (msg: ServerToClientMessage) => Promise<void>;
    onError: () => void;
    onClose: () => void;
  }): void {
    this.closeSilent();
    const ws: MinimalWebSocketLike = this.wsFactory
      ? this.wsFactory(params.url)
      : new WebSocket(params.url);
    this.ws = ws;
    ws.onopen = params.onOpen;
    ws.onmessage = ev => {
      if (typeof ev.data !== "string") return;
      try {
        const msg = JSON.parse(ev.data) as ServerToClientMessage;
        void params.onMessage(msg);
      } catch {
        // Ignore malformed server frame
      }
    };
    ws.onerror = params.onError;
    ws.onclose = params.onClose;
  }

  public send(msg: ClientToServerMessage): void {
    if (this.ws && this.ws.readyState === WS_OPEN_STATE) {
      this.ws.send(JSON.stringify(msg));
    }
  }

  public leaveAndClose(): void {
    if (!this.ws) return;
    try {
      if (this.ws.readyState === WS_OPEN_STATE) {
        this.ws.send(JSON.stringify({ type: "leave" } satisfies ClientToServerMessage));
      }
    } catch {
      // ignore
    }
    this.closeSilent();
  }

  public closeSilent(): void {
    if (!this.ws) return;
    try {
      this.ws.onopen = this.ws.onmessage = this.ws.onerror = this.ws.onclose = null;
      this.ws.close();
    } catch {
      // ignore
    }
    this.ws = null;
  }
}
