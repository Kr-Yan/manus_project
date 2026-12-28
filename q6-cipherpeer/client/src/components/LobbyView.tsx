import { type FormEvent } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Cpu,
  EyeOff,
  KeyRound,
  RefreshCw,
  ShieldCheck,
  WifiOff,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import { MAX_ROOM_CODE_BYTES, MIN_ROOM_CODE_LENGTH } from "@shared/protocol";
import { evaluateRoomCodeEntropy, truncateUtf8Bytes } from "@/lib/crypto";

interface LobbyViewProps {
  webCryptoSupported: boolean;
  roomCode: string;
  setRoomCode: (v: string) => void;
  errorMessage: string | null;
  urlScrubbedNotice: boolean;
  forceBlindRelay: boolean;
  setForceBlindRelay: (v: boolean) => void;
  isConnecting: boolean;
  onGenerateCode: () => void;
  onJoin: () => void;
}

export function LobbyView({
  webCryptoSupported,
  roomCode,
  setRoomCode,
  errorMessage,
  urlScrubbedNotice,
  forceBlindRelay,
  setForceBlindRelay,
  isConnecting,
  onGenerateCode,
  onJoin,
}: LobbyViewProps) {
  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    onJoin();
  };

  const entropyCheck = evaluateRoomCodeEntropy(roomCode);
  const hasTypedCode = roomCode.trim().length > 0;

  return (
    <div className="min-h-screen bg-[#090C10] instrument-grid flex flex-col justify-between px-4 py-8 sm:py-12">
      {/* Top Status Bar */}
      <header className="max-w-5xl w-full mx-auto flex items-center justify-between border-b border-[#212A36] pb-4">
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 rounded-md bg-emerald-500/10 border border-emerald-500/40 flex items-center justify-center">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path
                d="M12 2L20 6.5V17.5L12 22L4 17.5V6.5L12 2Z"
                stroke="#10B981"
                strokeWidth="1.75"
              />
              <circle cx="9.2" cy="12" r="2.2" stroke="#10B981" strokeWidth="1.6" />
              <circle cx="14.8" cy="12" r="2.2" stroke="#10B981" strokeWidth="1.6" />
              <path d="M11.4 12H12.6" stroke="#10B981" strokeWidth="1.6" />
            </svg>
          </div>
          <div>
            <div className="font-mono text-sm font-bold tracking-[0.18em] text-[#F0F6FC]">
              CIPHERPEER
            </div>
            <div className="text-xs text-[#A8B7C9]">
              零知识 P2P 端到端加密工作台 · Protocol v1
            </div>
          </div>
        </div>

        <div
          className={`inline-flex items-center gap-2 px-2.5 py-1 rounded text-xs font-mono border ${
            webCryptoSupported
              ? "bg-emerald-500/10 text-emerald-300 border-emerald-500/30"
              : "bg-red-500/10 text-red-300 border-red-500/30"
          }`}
        >
          <span
            className={`w-1.5 h-1.5 rounded-full ${
              webCryptoSupported ? "bg-emerald-400" : "bg-red-400"
            }`}
          />
          {webCryptoSupported ? "Web Crypto API 就绪" : "非安全上下文（已禁用）"}
        </div>
      </header>

      {/* Main Entry Card */}
      <main className="max-w-xl w-full mx-auto my-8">
        <div className="mb-6">
          <h1 className="text-2xl sm:text-3xl font-semibold tracking-tight text-[#F0F6FC]">
            建立可验证的 1v1 端到端加密会话
          </h1>
          <p className="mt-2 text-sm text-[#B4C2D3] leading-relaxed">
            仅靠 HTTPS / WSS 并不等于端到端加密。CipherPeer 在浏览器内以原生 Web Crypto API 完成临时 ECDH P-256 握手并混入原始房间口令派生 AES-256-GCM 密钥，优先走 WebRTC P2P 直连，服务端零数据库、零明文。
          </p>
        </div>

        {!webCryptoSupported && (
          <div className="mb-5 p-3.5 rounded-lg bg-red-500/10 border border-red-500/40 text-red-200 text-xs flex items-start gap-2.5">
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-red-400" />
            <div>
              当前浏览器未暴露 <code className="font-mono">window.crypto.subtle</code>（通常因非 HTTPS/localhost 访问导致）。系统已强制阻断建房，绝不降级为明文传输。
            </div>
          </div>
        )}

        {urlScrubbedNotice && (
          <div className="mb-5 p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-200 text-xs flex items-center gap-2">
            <ShieldCheck className="w-4 h-4 shrink-0 text-emerald-400" />
            <span>已从邀请链接 <code className="font-mono">#room=</code> 导入房间口令，并立即清除地址栏痕迹。</span>
          </div>
        )}

        <form
          onSubmit={handleSubmit}
          className="rounded-xl bg-[#11161D] border border-[#212A36] p-5 sm:p-6 shadow-2xl shadow-black/40 space-y-5"
        >
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <label htmlFor="room-code-input" className="text-xs font-medium text-[#CBD5E1] uppercase tracking-wider font-mono">
                共享房间口令 (Room Code)
              </label>
              <button
                type="button"
                onClick={onGenerateCode}
                data-testid="generate-room-code-btn"
                className="inline-flex items-center gap-1.5 text-xs text-emerald-400 hover:text-emerald-300 font-mono transition-colors"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                生成 80-bit 随机口令
              </button>
            </div>

            <div className="relative">
              <KeyRound className="w-4 h-4 text-[#A8B7C9] absolute left-3.5 top-1/2 -translate-y-1/2" />
              <input
                id="room-code-input"
                data-testid="room-code-input"
                type="text"
                value={roomCode}
                onChange={e => setRoomCode(truncateUtf8Bytes(e.target.value, MAX_ROOM_CODE_BYTES))}
                placeholder={`至少 ${MIN_ROOM_CODE_LENGTH} 位高熵随机口令（≤${MAX_ROOM_CODE_BYTES} UTF-8 字节）`}
                autoComplete="off"
                autoCorrect="off"
                autoCapitalize="off"
                spellCheck={false}
                className="w-full pl-10 pr-3.5 py-2.5 rounded-lg bg-[#090C10] border border-[#2B3645] focus:border-emerald-500 focus:ring-1 focus:ring-emerald-500/40 outline-none font-mono text-sm text-[#F0F6FC] placeholder:text-[#485363] transition-colors"
              />
            </div>
            <p className="text-xs text-[#B4C2D3] leading-relaxed">
              需满足 ≥{MIN_ROOM_CODE_LENGTH} 字符（≤{MAX_ROOM_CODE_BYTES} UTF-8 字节）且通过复杂度与香农熵校验（拒绝单一重复/连续序列）；高熵随机口令仅存本地内存并混入 HKDF，服务端仅见单向{" "}
              <code className="font-mono text-[#E2E8F0]">PBKDF2-SHA-256(roomCode)</code>。
            </p>
            {hasTypedCode && !entropyCheck.valid && (
              <p data-testid="room-code-entropy-hint" className="text-xs text-amber-300 font-mono">
                熵值不足：{entropyCheck.reason}
              </p>
            )}
          </div>

          <div className="flex items-center justify-between gap-3 p-3 rounded-lg bg-[#0D1117] border border-[#1E2733]">
            <div className="flex items-start gap-2.5">
              <WifiOff className="w-4 h-4 text-amber-400 shrink-0 mt-0.5" />
              <div>
                <div className="text-xs font-medium text-[#E6EDF3]">
                  模拟 NAT 受限（强制走 WSS 盲中继）
                </div>
                <div className="text-xs text-[#A8B7C9]">
                  默认优先 WebRTC P2P 直连；开启后直接降级盲中继，便于实时查验服务端密文抓包。
                </div>
              </div>
            </div>
            <Switch
              checked={forceBlindRelay}
              onCheckedChange={setForceBlindRelay}
              data-testid="lobby-force-relay-switch"
            />
          </div>

          {errorMessage && (
            <div
              data-testid="lobby-error-banner"
              className="p-3 rounded-lg bg-red-500/10 border border-red-500/40 text-red-200 text-xs flex items-start gap-2"
            >
              <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-red-400" />
              <span>{errorMessage}</span>
            </div>
          )}

          <Button
            type="submit"
            disabled={
              !webCryptoSupported ||
              isConnecting ||
              !entropyCheck.valid
            }
            data-testid="join-room-btn"
            className="w-full h-11 bg-emerald-500 hover:bg-emerald-400 text-[#031912] font-semibold text-sm tracking-wide flex items-center justify-center gap-2 disabled:bg-[#1E2936] disabled:text-[#B4C2D3] disabled:opacity-100"
          >
            {isConnecting ? "正在生成临时密钥并接入房间..." : "进入加密房间"}
            <ArrowRight className="w-4 h-4" />
          </Button>
        </form>

        {/* Honest 4-pillar capabilities */}
        <div className="mt-6 grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
          <div className="p-3 rounded-lg bg-[#11161D]/70 border border-[#1E2733]">
            <div className="flex items-center gap-1.5 text-emerald-400 font-mono text-xs mb-1">
              <Cpu className="w-3.5 h-3.5" />
              双保险抗 MITM
            </div>
            <p className="text-[#B4C2D3] leading-relaxed">
              ECDH P-256 + 原始口令混入 HKDF，叠加 Safety Number 双向指纹核验。
            </p>
          </div>
          <div className="p-3 rounded-lg bg-[#11161D]/70 border border-[#1E2733]">
            <div className="flex items-center gap-1.5 text-emerald-400 font-mono text-xs mb-1">
              <ShieldCheck className="w-3.5 h-3.5" />
              实时可验证审计
            </div>
            <p className="text-[#B4C2D3] leading-relaxed">
              内置服务端视角抓包仪与 1-bit 篡改/重放实验台，拒绝空口承诺。
            </p>
          </div>
          <div className="p-3 rounded-lg bg-[#11161D]/70 border border-[#1E2733]">
            <div className="flex items-center gap-1.5 text-emerald-400 font-mono text-xs mb-1">
              <EyeOff className="w-3.5 h-3.5" />
              端侧零落盘护栏
            </div>
            <p className="text-[#B4C2D3] leading-relaxed">
              纯内存运行、URL 痕迹清除、切换标签页防窥模糊与一键紧急销毁。
            </p>
          </div>
        </div>
      </main>

      <footer className="max-w-5xl w-full mx-auto pt-4 border-t border-[#1C2430] flex flex-wrap items-center justify-between gap-2 text-xs text-[#A8B7C9] font-mono">
        <span>NO DATABASE · NO PLAINTEXT LOGS · NO LOCALSTORAGE</span>
        <span>诚实声明：Web 端无法防御本机木马、恶意插件或被攻陷的静态 JS 托管层</span>
      </footer>
    </div>
  );
}
