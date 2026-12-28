import { type KeyboardEvent, useEffect, useRef, useState } from "react";
import {
  AlertOctagon,
  Check,
  Copy,
  Eye,
  EyeOff,
  Flame,
  Lock,
  Radio,
  Send,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Users,
} from "lucide-react";
import { MAX_MESSAGE_BYTES, type TransportMode, type WiretapEvent } from "@shared/protocol";
import type { ChatMessageItem, SecurityStats, SessionPhase } from "@/hooks/useCipherSession";
import { AuditPanel } from "@/components/AuditPanel";
import { Button } from "@/components/ui/button";

interface ChatWorkspaceProps {
  phase: SessionPhase;
  roomCode: string;
  roomHash: string;
  peerId: string;
  remotePeerId: string;
  transportMode: TransportMode;
  forceBlindRelay: boolean;
  setForceBlindRelay: (v: boolean) => void;
  epoch: number;
  safetyNumber: string;
  safetyHashFull: string;
  identiconMatrix: boolean[][];
  isLocalPkLow: boolean;
  isCurrentEpochVerified: boolean;
  onToggleVerify: () => void;
  rekeyInProgress: boolean;
  onInitiateRekey: () => void;
  hasSentAnyMessage: boolean;
  messages: ChatMessageItem[];
  wiretapEvents: WiretapEvent[];
  relayCiphertextCount: number;
  stats: SecurityStats;
  autoBlurOnHidden: boolean;
  setAutoBlurOnHidden: (v: boolean) => void;
  curtainActive: boolean;
  setCurtainActive: (v: boolean) => void;
  buildInviteUrl: () => string;
  onSendMessage: (text: string) => Promise<void>;
  onInjectTamperedCiphertext: () => void;
  onInjectTamperedAad: () => void;
  onInjectReplayAttack: () => void;
  onPanicWipe: () => void;
}

const utf8Encoder = new TextEncoder();

export function ChatWorkspace(props: ChatWorkspaceProps) {
  const {
    phase,
    roomCode,
    roomHash,
    transportMode,
    epoch,
    safetyNumber,
    isCurrentEpochVerified,
    onToggleVerify,
    messages,
    curtainActive,
    setCurtainActive,
    buildInviteUrl,
    onSendMessage,
    onPanicWipe,
  } = props;

  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [copiedLink, setCopiedLink] = useState(false);
  const [copiedCode, setCopiedCode] = useState(false);
  const [mobilePane, setMobilePane] = useState<"chat" | "audit">("chat");
  const [statusNotice, setStatusNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const noticeTimerRef = useRef<number | null>(null);

  const flashNotice = (kind: "ok" | "err", text: string) => {
    setStatusNotice({ kind, text });
    if (noticeTimerRef.current !== null) window.clearTimeout(noticeTimerRef.current);
    noticeTimerRef.current = window.setTimeout(() => setStatusNotice(null), 2600);
  };

  const draftBytes = utf8Encoder.encode(draft).byteLength;
  const overLimit = draftBytes > MAX_MESSAGE_BYTES;
  const canSend = phase === "ready" && draft.trim().length > 0 && !overLimit && !sending;

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length]);

  const handleCopyInvite = async () => {
    try {
      await navigator.clipboard.writeText(buildInviteUrl());
      setCopiedLink(true);
      flashNotice("ok", "已复制加密邀请链接（口令位于 #room= Fragment，不经服务端日志）");
      setTimeout(() => setCopiedLink(false), 2000);
    } catch {
      flashNotice("err", "剪贴板写入受限，请手动复制房间口令");
    }
  };

  const handleCopyCode = async () => {
    try {
      await navigator.clipboard.writeText(roomCode);
      setCopiedCode(true);
      flashNotice("ok", "已复制房间口令");
      setTimeout(() => setCopiedCode(false), 2000);
    } catch {
      flashNotice("err", "剪贴板写入受限");
    }
  };

  const submitDraft = async () => {
    if (!canSend) return;
    setSending(true);
    try {
      await onSendMessage(draft);
      setDraft("");
    } catch (err) {
      flashNotice("err", err instanceof Error ? err.message : "加密发送失败");
    } finally {
      setSending(false);
    }
  };

  const onComposerKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void submitDraft();
    }
  };

  const transportBadge = (() => {
    if (transportMode === "p2p_direct") {
      return {
        label: "P2P 直连 (WebRTC DataChannel)",
        hint: "0 聊天密文经服务器 · 权衡：向对端暴露 ICE IP",
        cls: "bg-emerald-500/15 text-emerald-300 border-emerald-500/40",
        dot: "bg-emerald-400",
      };
    }
    if (transportMode === "blind_relay") {
      return {
        label: "盲中继降级 (WSS Blind Relay)",
        hint: "对端不直连本端 IP（不收回此前 P2P 已暴露的 IP）· 服务端可见连接时间、IP 与密文长度",
        cls: "bg-amber-500/15 text-amber-300 border-amber-500/40",
        dot: "bg-amber-400",
      };
    }
    if (transportMode === "connecting") {
      return {
        label: phase === "waiting_peer" ? "等待对端加入" : "正在建立 P2P 加密链路",
        hint: "ICE 超时 4.5s 自动降级盲中继",
        cls: "bg-sky-500/15 text-sky-300 border-sky-500/40",
        dot: "bg-sky-400 animate-pulse",
      };
    }
    return {
      label: "会话已断开",
      hint: "临时密钥已失效",
      cls: "bg-red-500/15 text-red-300 border-red-500/40",
      dot: "bg-red-400",
    };
  })();

  return (
    <div className="h-screen flex flex-col bg-[#090C10] text-[#E6EDF3] overflow-hidden relative">
      {/* Privacy Curtain Overlay (Tab hidden / manual shoulder-surf guard) */}
      {curtainActive && (
        <div
          data-testid="privacy-curtain-overlay"
          onClick={() => setCurtainActive(false)}
          className="fixed inset-0 z-50 bg-[#090C10]/90 backdrop-blur-2xl flex flex-col items-center justify-center p-6 text-center cursor-pointer"
        >
          <div className="w-14 h-14 rounded-full bg-emerald-500/10 border border-emerald-500/40 flex items-center justify-center mb-4">
            <EyeOff className="w-6 h-6 text-emerald-400" />
          </div>
          <h2 className="text-lg font-semibold text-[#F0F6FC]">防窥遮罩已启用</h2>
          <p className="mt-1.5 text-xs text-[#B4C2D3] max-w-sm">
            已隐藏所有会话明文与指纹以防止旁人肩窥或系统切换缩略图截屏。点击屏幕任意位置恢复显示。
          </p>
          <Button
            type="button"
            variant="outline"
            className="mt-5 border-emerald-500/40 text-emerald-300 hover:bg-emerald-500/10 text-xs"
          >
            <Eye className="w-3.5 h-3.5 mr-1.5" />
            解除遮罩
          </Button>
        </div>
      )}

      {/* Top Instrument Header */}
      <header className="shrink-0 bg-[#11161D] border-b border-[#212A36] px-3 sm:px-4 py-2.5 flex flex-wrap items-center justify-between gap-2.5">
        <div className="flex items-center gap-3 min-w-0">
          <div className="flex items-center gap-2 shrink-0">
            <div className="w-7 h-7 rounded bg-emerald-500/10 border border-emerald-500/40 flex items-center justify-center">
              <Lock className="w-3.5 h-3.5 text-emerald-400" />
            </div>
            <span className="font-mono text-xs font-bold tracking-[0.16em] text-[#F0F6FC] hidden sm:inline">
              CIPHERPEER
            </span>
          </div>

          <div className="h-4 w-px bg-[#243040] hidden sm:block" />

          {/* Transport Badge + Honest Trade-off Caption */}
          <div className="flex flex-col min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <span
                data-testid="transport-mode-badge"
                className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded text-xs font-mono border ${transportBadge.cls}`}
              >
                <span className={`w-1.5 h-1.5 rounded-full ${transportBadge.dot}`} />
                {transportBadge.label}
              </span>
              <span className="text-xs font-mono text-[#A8B7C9] hidden md:inline">
                Epoch {epoch} · hash:{roomHash.slice(0, 8)}
              </span>
            </div>
            <span
              data-testid="transport-tradeoff-hint"
              className="text-xs text-[#A5B4C6] truncate mt-0.5 hidden lg:block"
            >
              {transportBadge.hint}
            </span>
          </div>
        </div>

        {/* Right Quick Controls */}
        <div className="flex items-center gap-1.5 sm:gap-2">
          {phase === "ready" && (
            <span
              className={`hidden sm:inline-flex items-center gap-1 px-2 py-1 rounded text-xs font-mono border ${
                isCurrentEpochVerified
                  ? "bg-emerald-500/10 text-emerald-300 border-emerald-500/30"
                  : "bg-amber-500/10 text-amber-300 border-amber-500/30"
              }`}
            >
              {isCurrentEpochVerified ? (
                <>
                  <ShieldCheck className="w-3.5 h-3.5" /> 指纹已核验
                </>
              ) : (
                <>
                  <ShieldAlert className="w-3.5 h-3.5" /> 指纹未核验
                </>
              )}
            </span>
          )}

          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={handleCopyInvite}
            aria-label="复制加密邀请链接"
            data-testid="copy-invite-btn"
            className="h-8 px-2.5 text-xs bg-[#090C10] border-[#2B3645] text-[#CBD5E1] hover:text-[#F0F6FC] hover:bg-[#18202A]"
          >
            {copiedLink ? (
              <Check className="w-3.5 h-3.5 text-emerald-400 sm:mr-1.5" />
            ) : (
              <Copy className="w-3.5 h-3.5 sm:mr-1.5" />
            )}
            <span className="hidden sm:inline">{copiedLink ? "已复制" : "邀请链接"}</span>
          </Button>

          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => setCurtainActive(true)}
            aria-label="开启防窥模糊遮罩"
            data-testid="privacy-curtain-btn"
            title="立即开启防窥模糊遮罩"
            className="h-8 px-2.5 text-xs bg-[#090C10] border-[#2B3645] text-[#CBD5E1] hover:text-[#F0F6FC] hover:bg-[#18202A]"
          >
            <EyeOff className="w-3.5 h-3.5 sm:mr-1.5" />
            <span className="hidden md:inline">防窥遮罩</span>
          </Button>

          <Button
            type="button"
            size="sm"
            variant="destructive"
            onClick={() => {
              onPanicWipe();
            }}
            aria-label="紧急清屏并销毁内存密钥"
            data-testid="panic-wipe-btn"
            className="h-8 px-2.5 text-xs bg-red-600/90 hover:bg-red-500 text-white font-semibold"
          >
            <Flame className="w-3.5 h-3.5 sm:mr-1" />
            <span className="hidden sm:inline">紧急清屏</span>
          </Button>
        </div>
      </header>

      {/* Mobile Pane Switcher */}
      <div className="lg:hidden shrink-0 grid grid-cols-2 border-b border-[#212A36] bg-[#0D1117]">
        <button
          type="button"
          onClick={() => setMobilePane("chat")}
          className={`py-2 text-xs font-medium flex items-center justify-center gap-1.5 border-b-2 ${
            mobilePane === "chat"
              ? "border-emerald-400 text-emerald-300"
              : "border-transparent text-[#A8B7C9]"
          }`}
        >
          <Lock className="w-3.5 h-3.5" />
          加密对话 ({messages.filter(m => m.sender === "self" || m.sender === "peer").length})
        </button>
        <button
          type="button"
          onClick={() => setMobilePane("audit")}
          className={`py-2 text-xs font-medium flex items-center justify-center gap-1.5 border-b-2 ${
            mobilePane === "audit"
              ? "border-emerald-400 text-emerald-300"
              : "border-transparent text-[#A8B7C9]"
          }`}
        >
          <SlidersHorizontal className="w-3.5 h-3.5" />
          安全验证与抓包
        </button>
      </div>

      {/* Main Dual-Pane Workbench */}
      <div className="flex-1 flex min-h-0 overflow-hidden">
        {/* Left Pane: Encrypted Conversation Deck */}
        <section
          className={`flex-1 flex flex-col min-w-0 bg-[#090C10] ${
            mobilePane === "audit" ? "hidden lg:flex" : "flex"
          }`}
        >
          {/* Main-Viewport Glanceable Safety Number Bar (D1: critical verification visible without switching tabs) */}
          {statusNotice && (
            <div
              role="status"
              aria-live="polite"
              className={`shrink-0 px-4 sm:px-6 py-2 text-xs font-medium border-b ${
                statusNotice.kind === "err"
                  ? "bg-red-950/60 border-red-500/40 text-red-200"
                  : "bg-emerald-950/60 border-emerald-500/40 text-emerald-200"
              }`}
            >
              {statusNotice.text}
            </div>
          )}
          {phase === "ready" && safetyNumber && (
            <div
              data-testid="main-safety-strip"
              className="shrink-0 px-4 sm:px-6 py-2 bg-[#0E141C] border-b border-[#212A36] flex flex-wrap items-center justify-between gap-2"
            >
              <div className="flex items-center gap-2 min-w-0 flex-wrap">
                <span className="text-xs font-mono text-[#A5B4C6]">
                  Epoch {epoch} Safety Number:
                </span>
                <code className="text-xs font-mono font-semibold text-emerald-300 tracking-wider select-all">
                  {safetyNumber}
                </code>
              </div>
              <button
                type="button"
                data-testid="main-verify-btn"
                onClick={onToggleVerify}
                aria-label={isCurrentEpochVerified ? "取消当前指纹核验标记" : "标记双方已线下核对指纹"}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium border transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 focus-visible:ring-offset-1 focus-visible:ring-offset-[#0E141C] ${
                  isCurrentEpochVerified
                    ? "bg-emerald-500/15 text-emerald-200 border-emerald-500/40 hover:bg-emerald-500/25"
                    : "bg-amber-500/15 text-amber-200 border-amber-500/40 hover:bg-amber-500/25"
                }`}
              >
                {isCurrentEpochVerified ? (
                  <>
                    <ShieldCheck className="w-3.5 h-3.5" /> 已线下核对
                  </>
                ) : (
                  <>
                    <ShieldAlert className="w-3.5 h-3.5" /> 线下核对后点此标记
                  </>
                )}
              </button>
            </div>
          )}

          {/* Messages Scroll Area */}
          <div
            role="log"
            aria-live="polite"
            aria-label="端到端加密聊天记录"
            className="flex-1 overflow-y-auto px-4 sm:px-6 py-5 space-y-3"
            data-testid="chat-timeline"
          >
            {phase === "waiting_peer" && (
              <div
                data-testid="waiting-peer-card"
                className="max-w-lg mx-auto my-8 p-5 rounded-xl bg-[#11161D] border border-[#243040] space-y-4"
              >
                <div className="flex items-center gap-3">
                  <div className="w-10 h-10 rounded-lg bg-sky-500/10 border border-sky-500/30 flex items-center justify-center">
                    <Users className="w-5 h-5 text-sky-400 animate-pulse" />
                  </div>
                  <div>
                    <h2 className="text-sm font-semibold text-[#F0F6FC]">
                      正在等待另一位成员加入加密房间...
                    </h2>
                    <p className="text-xs text-[#B4C2D3]">
                      1v1 房间最多允许 2 人接入，第 3 人将被服务端直接拒绝（ROOM_FULL）。
                    </p>
                  </div>
                </div>

                <div className="p-3 rounded-lg bg-[#090C10] border border-[#1E2733] space-y-2">
                  <div className="flex items-center justify-between text-xs font-mono text-[#A8B7C9]">
                    <span>房间口令（仅本地可见，未发往服务端）</span>
                    <button
                      type="button"
                      onClick={handleCopyCode}
                      className="text-emerald-400 hover:text-emerald-300 inline-flex items-center gap-1"
                    >
                      {copiedCode ? <Check className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
                      {copiedCode ? "已复制" : "复制口令"}
                    </button>
                  </div>
                  <div
                    data-testid="waiting-room-code"
                    className="font-mono text-base font-bold text-emerald-300 tracking-wider select-all"
                  >
                    {roomCode}
                  </div>
                </div>

                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    onClick={handleCopyInvite}
                    className="flex-1 bg-emerald-500 hover:bg-emerald-400 text-[#031912] text-xs font-semibold"
                  >
                    <Copy className="w-3.5 h-3.5 mr-1.5" />
                    复制 #room= 加密邀请链接
                  </Button>
                </div>
              </div>
            )}

            {messages.map(msg => {
              if (msg.sender === "system") {
                return (
                  <div
                    key={msg.id}
                    data-testid="system-message"
                    className="max-w-2xl mx-auto px-3.5 py-2.5 rounded-lg bg-[#11161D]/90 border border-[#243040] text-xs text-[#C2CEDB] leading-relaxed flex items-start gap-2"
                  >
                    <Radio className="w-3.5 h-3.5 text-emerald-400 shrink-0 mt-0.5" />
                    <span>{msg.text}</span>
                  </div>
                );
              }

              if (msg.sender === "security_alert") {
                return (
                  <div
                    key={msg.id}
                    role="alert"
                    aria-live="assertive"
                    data-testid="security-alert-card"
                    data-alert-code={msg.alertCode}
                    className="max-w-2xl mx-auto px-4 py-3 rounded-lg bg-red-500/10 border border-red-500/50 text-xs text-red-200 leading-relaxed flex items-start gap-2.5"
                  >
                    <AlertOctagon className="w-4 h-4 text-red-400 shrink-0 mt-0.5" />
                    <div>
                      <div className="font-mono text-xs font-bold text-red-300 mb-0.5">
                        安全拦截告警 · {msg.alertCode}
                      </div>
                      <div>{msg.text}</div>
                    </div>
                  </div>
                );
              }

              const isSelf = msg.sender === "self";
              return (
                <div
                  key={msg.id}
                  data-testid={isSelf ? "msg-self" : "msg-peer"}
                  className={`flex flex-col ${isSelf ? "items-end" : "items-start"}`}
                >
                  <div
                    className={`max-w-[82%] sm:max-w-[74%] rounded-xl px-4 py-2.5 border ${
                      isSelf
                        ? "bg-emerald-500/15 border-emerald-500/35 text-[#F0F6FC]"
                        : "bg-[#141B24] border-[#253142] text-[#E6EDF3]"
                    }`}
                  >
                    {/* Strictly pure text rendering — never dangerouslySetInnerHTML */}
                    <p className="text-sm leading-relaxed whitespace-pre-wrap break-words">
                      {msg.text}
                    </p>
                  </div>
                  <div className="mt-1 px-1 flex items-center gap-2 text-xs font-mono text-[#A8B7C9]">
                    <span>{isSelf ? "本端" : "对端"}</span>
                    <span>·</span>
                    <span>
                      E{msg.epoch} #{msg.seq}
                    </span>
                    <span>·</span>
                    <span
                      className={
                        msg.transport === "p2p_direct" ? "text-emerald-400/90" : "text-amber-400/90"
                      }
                    >
                      {msg.transport === "p2p_direct" ? "P2P" : "Relay"}
                    </span>
                    <span>·</span>
                    <span>
                      {new Date(msg.timestamp).toLocaleTimeString("zh-CN", {
                        hour12: false,
                      })}
                    </span>
                  </div>
                </div>
              );
            })}
            <div ref={bottomRef} />
          </div>

          {/* Peer Left Banner */}
          {phase === "peer_left" && (
            <div
              data-testid="peer-left-banner"
              className="mx-4 mb-3 p-3 rounded-lg bg-red-500/10 border border-red-500/35 flex items-center justify-between gap-3 text-xs text-red-200"
            >
              <span>对端已离开或连接中断，当前临时会话密钥已失效。</span>
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={onPanicWipe}
                className="h-7 text-xs border-red-500/40 text-red-200 hover:bg-red-500/15"
              >
                清空并返回大厅
              </Button>
            </div>
          )}

          {/* Encrypted Composer */}
          <div className="shrink-0 p-3 sm:p-4 bg-[#11161D] border-t border-[#212A36]">
            <div className="flex items-end gap-2.5">
              <div className="flex-1 relative">
                <textarea
                  rows={2}
                  value={draft}
                  onChange={e => setDraft(e.target.value)}
                  onKeyDown={onComposerKeyDown}
                  disabled={phase !== "ready"}
                  data-testid="message-input"
                  autoComplete="off"
                  autoCorrect="off"
                  spellCheck={false}
                  placeholder={
                    phase === "ready"
                      ? "输入消息（将在本地以 AES-256-GCM 加密后发送，Enter 发送 / Shift+Enter 换行）"
                      : phase === "waiting_peer"
                        ? "等待对端加入完成 ECDH 握手后即可输入..."
                        : "会话已断开，无法发送消息"
                  }
                  className="w-full resize-none rounded-lg bg-[#090C10] border border-[#2B3645] focus:border-emerald-500 focus:ring-1 focus:ring-emerald-500/40 outline-none px-3.5 py-2.5 text-sm text-[#F0F6FC] placeholder:text-[#8696AB] disabled:opacity-60"
                />
                <div className="mt-1 flex items-center justify-between text-xs font-mono text-[#A8B7C9]">
                  <span>纯内存 · 禁用浏览器自动补全 · 纯文本防 XSS</span>
                  <span className={overLimit ? "text-red-400 font-semibold" : ""}>
                    {draftBytes} / {MAX_MESSAGE_BYTES} B
                  </span>
                </div>
              </div>
              <Button
                type="button"
                disabled={!canSend}
                onClick={() => void submitDraft()}
                data-testid="send-message-btn"
                className="h-12 px-4 mb-5 bg-emerald-500 hover:bg-emerald-400 text-[#031912] font-semibold disabled:bg-[#1E2936] disabled:text-[#B4C2D3] disabled:opacity-100"
              >
                <Send className="w-4 h-4 sm:mr-1.5" />
                <span className="hidden sm:inline">加密发送</span>
              </Button>
            </div>
          </div>
        </section>

        {/* Right Pane: Security & Server-Eye Audit Console */}
        <div
          className={`w-full lg:w-[440px] xl:w-[470px] shrink-0 h-full ${
            mobilePane === "chat" ? "hidden lg:block" : "block"
          }`}
        >
          <AuditPanel
            phase={props.phase}
            roomHash={props.roomHash}
            transportMode={props.transportMode}
            forceBlindRelay={props.forceBlindRelay}
            setForceBlindRelay={props.setForceBlindRelay}
            epoch={props.epoch}
            safetyNumber={props.safetyNumber}
            safetyHashFull={props.safetyHashFull}
            identiconMatrix={props.identiconMatrix}
            isLocalPkLow={props.isLocalPkLow}
            isCurrentEpochVerified={props.isCurrentEpochVerified}
            onToggleVerify={props.onToggleVerify}
            rekeyInProgress={props.rekeyInProgress}
            onInitiateRekey={props.onInitiateRekey}
            wiretapEvents={props.wiretapEvents}
            relayCiphertextCount={props.relayCiphertextCount}
            stats={props.stats}
            hasSentAnyMessage={props.hasSentAnyMessage}
            onInjectTamperedCiphertext={props.onInjectTamperedCiphertext}
            onInjectTamperedAad={props.onInjectTamperedAad}
            onInjectReplayAttack={props.onInjectReplayAttack}
          />
        </div>
      </div>
    </div>
  );
}
