import { useState } from "react";
import {
  AlertOctagon,
  CheckCircle2,
  Fingerprint,
  Info,
  Radio,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Terminal,
  Zap,
} from "lucide-react";
import type { TransportMode, WiretapEvent } from "@shared/protocol";
import type { SecurityStats, SessionPhase } from "@/hooks/useCipherSession";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";

type AuditTab = "verify" | "wiretap" | "lab" | "boundaries";

interface AuditPanelProps {
  phase: SessionPhase;
  roomHash: string;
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
  wiretapEvents: WiretapEvent[];
  relayCiphertextCount: number;
  stats: SecurityStats;
  hasSentAnyMessage: boolean;
  onInjectTamperedCiphertext: () => void;
  onInjectTamperedAad: () => void;
  onInjectReplayAttack: () => void;
}

export function AuditPanel({
  phase,
  roomHash,
  transportMode,
  forceBlindRelay,
  setForceBlindRelay,
  epoch,
  safetyNumber,
  safetyHashFull,
  identiconMatrix,
  isLocalPkLow,
  isCurrentEpochVerified,
  onToggleVerify,
  rekeyInProgress,
  onInitiateRekey,
  wiretapEvents,
  relayCiphertextCount,
  stats,
  hasSentAnyMessage,
  onInjectTamperedCiphertext,
  onInjectTamperedAad,
  onInjectReplayAttack,
}: AuditPanelProps) {
  const [activeTab, setActiveTab] = useState<AuditTab>("wiretap");
  const isReady = phase === "ready";

  // Fold consecutive repetitive WEBRTC_ICE_CANDIDATE frames so ciphertext cards remain prominent
  const groupedWiretapEvents = wiretapEvents.reduce<
    Array<{ event: WiretapEvent; count: number; totalBytes: number }>
  >((acc, ev) => {
    const prev = acc[acc.length - 1];
    if (
      prev &&
      ev.category === "signaling" &&
      ev.frameType === "WEBRTC_ICE_CANDIDATE" &&
      prev.event.frameType === "WEBRTC_ICE_CANDIDATE"
    ) {
      prev.count += 1;
      prev.totalBytes += ev.byteLength;
    } else {
      acc.push({ event: ev, count: 1, totalBytes: ev.byteLength });
    }
    return acc;
  }, []);

  return (
    <aside className="flex flex-col h-full bg-[#0D1117] border-l border-[#212A36] overflow-hidden">
      {/* Segmented Tab Header */}
      <div className="px-3 pt-3 pb-2 border-b border-[#212A36] bg-[#11161D]">
        <div
          role="tablist"
          aria-label="可验证安全审计面板标签"
          className="grid grid-cols-4 gap-1 p-1 rounded-lg bg-[#090C10] border border-[#1E2733]"
        >
          {(
            [
              { id: "wiretap", label: "服务端抓包", icon: Radio },
              { id: "verify", label: "指纹核验", icon: Fingerprint },
              { id: "lab", label: "攻击实验", icon: Zap },
              { id: "boundaries", label: "安全边界", icon: Info },
            ] as const
          ).map(tab => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={active}
                data-testid={`audit-tab-${tab.id}`}
                onClick={() => setActiveTab(tab.id)}
                className={`flex items-center justify-center gap-1.5 py-1.5 px-2 rounded-md text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 ${
                  active
                    ? "bg-[#1B2430] text-[#F0F6FC] border border-[#2D3B4E]"
                    : "text-[#A8B7C9] hover:text-[#E2E8F0] border border-transparent"
                }`}
              >
                <Icon className="w-3.5 h-3.5 shrink-0" />
                <span className="truncate">{tab.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Tab Body */}
      <div role="tabpanel" className="flex-1 overflow-y-auto p-4 space-y-4">
        {activeTab === "wiretap" && (
          <div className="space-y-3.5" data-testid="wiretap-panel">
            {/* Honest Transport-Aware Counter Banner (Hardening #3) */}
            {transportMode === "p2p_direct" ? (
              <div
                data-testid="wiretap-p2p-banner"
                className="p-3.5 rounded-lg bg-emerald-500/10 border border-emerald-500/35 space-y-1.5"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-mono font-semibold text-emerald-300">
                    经过服务端的聊天密文：{relayCiphertextCount} 条
                  </span>
                  <span className="text-xs font-mono px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-200">
                    P2P 直连
                  </span>
                </div>
                <p className="text-xs text-emerald-100/90 leading-relaxed">
                  当前处于 WebRTC DataChannel 点对点直连阶段，新发送的聊天消息<strong>不经过服务器</strong>（上方计数为本会话累计经盲中继转发数，列表仅保留最近 80 条服务端事件）。
                </p>
              </div>
            ) : (
              <div
                data-testid="wiretap-relay-banner"
                className="p-3.5 rounded-lg bg-amber-500/10 border border-amber-500/35 space-y-1.5"
              >
                <div className="flex items-center justify-between">
                  <span className="text-xs font-mono font-semibold text-amber-300">
                    经过服务端的聊天密文：{relayCiphertextCount} 条
                  </span>
                  <span className="text-xs font-mono px-2 py-0.5 rounded bg-amber-500/20 text-amber-200">
                    {transportMode === "blind_relay" ? "盲中继模式" : "等待连通"}
                  </span>
                </div>
                <p className="text-xs text-amber-100/90 leading-relaxed">
                  服务端作为盲中继可见连接 IP、时间戳、流量频次与下方 Base64 密文/随机 IV/AAD 摘要，但未接触高熵原始 <code className="font-mono">roomCode</code> 或明文。
                </p>
              </div>
            )}

            {/* Quick NAT Simulation Toggle */}
            <div className="p-3 rounded-lg bg-[#11161D] border border-[#212A36] flex items-center justify-between gap-3">
              <div>
                <div className="text-xs font-medium text-[#E6EDF3]">
                  模拟 NAT 受限（强制盲中继）
                </div>
                <div className="text-xs text-[#A5B4C6]">
                  开启后发消息即可在下方实时查验服务器抓到的密文包
                </div>
              </div>
              <Switch
                checked={forceBlindRelay}
                onCheckedChange={setForceBlindRelay}
                data-testid="audit-force-relay-switch"
              />
            </div>

            {/* Honest Trade-off Box */}
            <div className="p-3 rounded-lg bg-[#11161D]/80 border border-[#243040] text-xs text-[#B1C0D2] leading-relaxed">
              <strong className="text-[#CBD5E1]">链路隐私权衡：</strong>
              P2P 直连使服务端看不到聊天密文，但 ICE 穿透会向对端暴露本端 IP；盲中继使对端不直连本端 IP（若此前已建过 P2P 则无法收回已暴露的 IP），但服务端可见双方连接 IP、时间、频次与密文长度。
            </div>

            {/* Live Wiretap Frame Feed */}
            <div className="space-y-2">
              <div className="flex items-center justify-between text-xs font-mono text-[#A8B7C9]">
                <span className="inline-flex items-center gap-1.5">
                  <Terminal className="w-3.5 h-3.5 text-emerald-400" />
                  SERVER-EYE WIRETAP LOG ({wiretapEvents.length})
                </span>
                <span>roomHash: {roomHash ? `${roomHash.slice(0, 10)}…` : "--"}</span>
              </div>

              {wiretapEvents.length === 0 ? (
                <div className="p-6 rounded-lg border border-dashed border-[#243040] text-center text-xs text-[#A8B7C9]">
                  等待信令/中继数据包进入服务端视角...
                </div>
              ) : (
                <div className="space-y-2">
                  {groupedWiretapEvents.map(({ event: ev, count, totalBytes }) => {
                    const isCipher = ev.category === "blind_relay_ciphertext";
                    return (
                      <div
                        key={ev.id}
                        data-testid={isCipher ? "wiretap-cipher-card" : "wiretap-signal-card"}
                        className={`p-3 rounded-lg border font-mono text-xs space-y-1.5 ${
                          isCipher
                            ? "bg-amber-500/[0.06] border-amber-500/35"
                            : "bg-[#11161D] border-[#1F2937]"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span
                            className={`font-semibold ${
                              isCipher ? "text-amber-300" : "text-emerald-300"
                            }`}
                          >
                            {ev.frameType}
                            {count > 1 ? ` ×${count}` : ""}
                          </span>
                          <span className="text-[#A8B7C9] shrink-0">
                            {totalBytes} B ·{" "}
                            {new Date(ev.timestamp).toLocaleTimeString("zh-CN", {
                              hour12: false,
                            })}
                          </span>
                        </div>
                        <p className="font-sans text-[#B4C2D3] text-xs leading-snug">
                          {ev.summary}
                        </p>
                        {ev.envelopePreview && (
                          <div className="mt-1.5 p-2 rounded bg-[#090C10] border border-[#1E2733] space-y-1 text-xs break-all">
                            <div className="text-[#A8B7C9]">
                              dir=<span className="text-[#E6EDF3]">{ev.envelopePreview.dir}</span>{" "}
                              · iv=<span className="text-amber-300">{ev.envelopePreview.iv}</span> ·
                              aad=<span className="text-sky-300">{ev.envelopePreview.aadDigest}</span>
                            </div>
                            <div className="text-[#A8B7C9]">
                              ct:{" "}
                              <span className="text-[#CBD5E1]" data-testid="wiretap-ciphertext-b64">
                                {ev.envelopePreview.ct}
                              </span>
                            </div>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        )}

        {activeTab === "verify" && (
          <div className="space-y-4" data-testid="verify-panel">
            {!safetyNumber ? (
              <div className="p-6 rounded-lg border border-dashed border-[#243040] text-center text-xs text-[#A8B7C9]">
                等待双方完成临时 ECDH P-256 握手后生成 Safety Number 指纹...
              </div>
            ) : (
              <>
                <div className="p-4 rounded-xl bg-[#11161D] border border-[#243040] space-y-4">
                  <div className="flex items-center justify-between">
                    <div>
                      <div className="text-xs font-semibold text-[#F0F6FC]">
                        双向 Safety Number 指纹
                      </div>
                      <div className="text-xs text-[#A8B7C9] font-mono mt-0.5">
                        Epoch {epoch} · 规范序角色：{isLocalPkLow ? "pkLow (低序)" : "pkHigh (高序)"}
                      </div>
                    </div>
                    <span
                      data-testid="verify-status-badge"
                      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded text-xs font-mono border ${
                        isCurrentEpochVerified
                          ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/40"
                          : "bg-amber-500/15 text-amber-300 border-amber-500/40"
                      }`}
                    >
                      {isCurrentEpochVerified ? (
                        <>
                          <CheckCircle2 className="w-3 h-3" /> 已核验
                        </>
                      ) : (
                        <>
                          <ShieldAlert className="w-3 h-3" /> 待核验
                        </>
                      )}
                    </span>
                  </div>

                  {/* 5x5 Symmetric Identicon + 6-Group Monospace Readout */}
                  <div className="flex items-center gap-4 p-3 rounded-lg bg-[#090C10] border border-[#1E2733]">
                    <div
                      className="grid grid-cols-5 gap-1 p-2 rounded bg-[#11161D] border border-[#212A36] shrink-0"
                      aria-label="Safety Number Geometric Identicon"
                    >
                      {identiconMatrix.flatMap((row, rIdx) =>
                        row.map((on, cIdx) => (
                          <span
                            key={`${rIdx}-${cIdx}`}
                            className={`w-2.5 h-2.5 rounded-[2px] ${
                              on
                                ? isCurrentEpochVerified
                                  ? "bg-emerald-400"
                                  : "bg-amber-400"
                                : "bg-[#1C2430]"
                            }`}
                          />
                        ))
                      )}
                    </div>
                    <div className="space-y-1 min-w-0">
                      <div
                        data-testid="safety-number-readout"
                        className="font-mono text-base sm:text-lg font-bold tracking-wider text-[#F0F6FC] leading-snug break-words"
                      >
                        {safetyNumber}
                      </div>
                      <div className="font-mono text-xs text-[#A8B7C9] truncate" title={safetyHashFull}>
                        SHA-256: {safetyHashFull.slice(0, 32)}…
                      </div>
                    </div>
                  </div>

                  {stats.rekeyCount > 0 && !isCurrentEpochVerified && (
                    <div className="p-2.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-200 text-xs">
                      密钥已轮换至 Epoch {epoch}，Safety Number 已同步更新，请再次与对端核对一致。
                    </div>
                  )}

                  <Button
                    type="button"
                    onClick={onToggleVerify}
                    data-testid="toggle-verify-btn"
                    variant={isCurrentEpochVerified ? "outline" : "default"}
                    className={`w-full text-xs font-semibold ${
                      isCurrentEpochVerified
                        ? "bg-emerald-500/10 hover:bg-emerald-500/20 text-emerald-300 border-emerald-500/40"
                        : "bg-emerald-500 hover:bg-emerald-400 text-[#031912]"
                    }`}
                  >
                    {isCurrentEpochVerified
                      ? `已核验 Epoch ${epoch}（点击撤销本地标记）`
                      : `线下核对一致，标记 Epoch ${epoch} 已核验`}
                  </Button>
                </div>

                {/* Active Rekey Card */}
                <div className="p-4 rounded-xl bg-[#11161D] border border-[#243040] space-y-3">
                  <div className="flex items-center justify-between">
                    <div className="text-xs font-semibold text-[#F0F6FC]">
                      主动密钥轮换 (Epoch PFS)
                    </div>
                    <span className="text-xs font-mono text-[#A5B4C6]">
                      当前 Epoch {epoch} · 已轮换 {stats.rekeyCount} 次
                    </span>
                  </div>
                  <p className="text-xs text-[#B1C0D2] leading-relaxed">
                    执行带提交回执的认证轮换（<code className="font-mono">propose → ack → confirm → committed</code>）：双方暂存新代际密钥、支持 <code className="font-mono">confirm</code> 幂等重传与首条新代际 AEAD 密文隐式确认，超时自动回滚旧密钥，并发轮换由 <code className="font-mono">pkLow</code> 仲裁无死锁。
                  </p>
                  <Button
                    type="button"
                    disabled={!isReady || rekeyInProgress}
                    onClick={onInitiateRekey}
                    data-testid="rekey-btn"
                    variant="outline"
                    className="w-full border-emerald-500/40 text-emerald-300 hover:bg-emerald-500/10 text-xs font-mono"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 mr-1.5 ${rekeyInProgress ? "animate-spin" : ""}`} />
                    {rekeyInProgress ? "正在协商新密钥..." : `轮换至 Epoch ${epoch + 1}`}
                  </Button>
                </div>

                <div className="p-3 rounded-lg bg-[#11161D]/80 border border-[#243040] text-xs text-[#B1C0D2] leading-relaxed">
                  <strong className="text-[#E6EDF3]">防信令 MITM 双保险：</strong>
                  ① 原始高熵 <code className="font-mono">roomCode</code> 经 PBKDF2-SHA-256 慢拉伸（100,000 次迭代）后混入 HKDF-SHA-256，在口令未泄漏时可阻止无口令恶意信令解密；② 在前端代码未被篡改前提下，经独立信道核对主视图或右侧 Safety Number 一致可识破公钥替换。
                </div>
              </>
            )}
          </div>
        )}

        {activeTab === "lab" && (
          <div className="space-y-4" data-testid="attack-lab-panel">
            <div className="p-3 rounded-lg bg-[#11161D] border border-[#243040] text-xs text-[#9CA3AF] leading-relaxed">
              点击下方按钮将通过<strong className="text-[#F0F6FC]">真实当前传输链路</strong>向对端发送构造的异常密文包，验证接收端 <code className="font-mono text-emerald-300">AES-256-GCM</code> 认证标签、AAD 绑定与单调递增防重放窗口真实生效。
            </div>

            <div className="space-y-2.5">
              <div className="p-3.5 rounded-lg bg-[#11161D] border border-[#212A36] space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-[#F0F6FC]">
                    1. 密文 1-bit 篡改攻击测试
                  </span>
                  <span className="text-xs font-mono text-red-300">AES-GCM Tag</span>
                </div>
                <p className="text-xs text-[#B4C2D3]">
                  翻转密文首字节最低 1 bit 后发出。对端应抛 <code className="font-mono">TAMPER_DETECTED</code> 并拒绝渲染。
                </p>
                <Button
                  type="button"
                  disabled={!isReady}
                  onClick={onInjectTamperedCiphertext}
                  data-testid="lab-tamper-ct-btn"
                  variant="outline"
                  className="w-full border-red-500/40 text-red-300 hover:bg-red-500/10 text-xs"
                >
                  <AlertOctagon className="w-3.5 h-3.5 mr-1.5" />
                  注入 1-bit 密文篡改包
                </Button>
              </div>

              <div className="p-3.5 rounded-lg bg-[#11161D] border border-[#212A36] space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-[#F0F6FC]">
                    2. AAD 头部序号篡改测试
                  </span>
                  <span className="text-xs font-mono text-red-300">AAD Integrity</span>
                </div>
                <p className="text-xs text-[#B4C2D3]">
                  不改动密文主体，仅篡改包头绑定在 AAD 中的 <code className="font-mono">seq</code>。对端重建 AAD 验签必然失败。
                </p>
                <Button
                  type="button"
                  disabled={!isReady}
                  onClick={onInjectTamperedAad}
                  data-testid="lab-tamper-aad-btn"
                  variant="outline"
                  className="w-full border-red-500/40 text-red-300 hover:bg-red-500/10 text-xs"
                >
                  <AlertOctagon className="w-3.5 h-3.5 mr-1.5" />
                  注入 AAD 篡改包
                </Button>
              </div>

              <div className="p-3.5 rounded-lg bg-[#11161D] border border-[#212A36] space-y-2">
                <div className="flex items-center justify-between">
                  <span className="text-xs font-semibold text-[#F0F6FC]">
                    3. 历史密文包重放攻击测试
                  </span>
                  <span className="text-xs font-mono text-amber-300">Anti-Replay</span>
                </div>
                <p className="text-xs text-[#B4C2D3]">
                  原样重发上一条已加密送达的合法历史密文包。对端单调序号窗口（<code className="font-mono">seq &lt;= lastRecvSeq</code>）应立即拦截。
                </p>
                <Button
                  type="button"
                  disabled={!isReady || !hasSentAnyMessage}
                  onClick={onInjectReplayAttack}
                  data-testid="lab-replay-btn"
                  variant="outline"
                  className="w-full border-amber-500/40 text-amber-300 hover:bg-amber-500/10 text-xs"
                >
                  <RefreshCw className="w-3.5 h-3.5 mr-1.5" />
                  {hasSentAnyMessage ? "重放上一条合法密文包" : "请先发送至少 1 条正常消息"}
                </Button>
              </div>
            </div>

            {/* Live Security Telemetry Counters */}
            <div className="grid grid-cols-3 gap-2 pt-1">
              <div className="p-2.5 rounded-lg bg-[#11161D] border border-[#1E2733] text-center">
                <div className="font-mono text-lg font-bold text-red-400" data-testid="stat-tamper-blocked">
                  {stats.tamperBlocked}
                </div>
                <div className="text-xs text-[#A8B7C9]">篡改拦截</div>
              </div>
              <div className="p-2.5 rounded-lg bg-[#11161D] border border-[#1E2733] text-center">
                <div className="font-mono text-lg font-bold text-amber-400" data-testid="stat-replay-blocked">
                  {stats.replayBlocked}
                </div>
                <div className="text-xs text-[#A8B7C9]">重放拦截</div>
              </div>
              <div className="p-2.5 rounded-lg bg-[#11161D] border border-[#1E2733] text-center">
                <div className="font-mono text-lg font-bold text-emerald-400" data-testid="stat-rekey-count">
                  {stats.rekeyCount}
                </div>
                <div className="text-xs text-[#A8B7C9]">密钥轮换</div>
              </div>
            </div>
          </div>
        )}

        {activeTab === "boundaries" && (
          <div className="space-y-3 text-xs" data-testid="boundaries-panel">
            <div className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-100 leading-relaxed">
              <div className="font-semibold flex items-center gap-1.5 text-emerald-300 mb-1">
                <ShieldCheck className="w-4 h-4" />
                拒绝宣称“绝对安全”：四段式诚实威胁模型
              </div>
              以下明确区分本系统通过可验证密码学/工程手段降低的风险，以及 Web 架构下无法消除的安全边界。
            </div>

            {[
              {
                stage: "1. 发送端 (Sender)",
                mitigated:
                  "零 localStorage/sessionStorage/IndexedDB/Cookie；口令经 #room= Fragment 传入并立即抹除地址栏；关闭输入法自动补全；切换标签页自动模糊防窥；一键紧急清屏销毁密钥句柄。",
                limit:
                  "无法防御本机木马/键盘记录器、恶意浏览器扩展读取 DOM、旁人物理偷拍或复制到系统剪贴板后的跨应用读取。",
              },
              {
                stage: "2. 传输过程 (Transport)",
                mitigated:
                  "WebRTC DTLS / WSS TLS 外层加密 + 应用层 AES-256-GCM 认证加密；规范公钥字节序方向隔离密钥防 Nonce 冲突；AAD 绑定防篡改；单调递增序号防重放。",
                limit:
                  "P2P 直连会通过 ICE 向对端暴露本端公网/局域网 IP；盲中继隐藏直连 IP 但服务端可见包时间、频次与密文长度；未内置 Tor 匿名路由。",
              },
              {
                stage: "3. 中间服务 (Signaling / Blind Relay)",
                mitigated:
                  "零数据库、零消息日志、仅接收单向 roomHash；原始 roomCode 混入 HKDF 且叠加 Safety Number 双向指纹核验防首次信令 MITM；服务端视角抓包仪实时公开服务器真实收到的全部数据。",
                limit:
                  "浏览器端 JS 代码由托管服务器分发（Web 供应链信任问题）：若托管服务器被攻陷并下发恶意前端脚本，可在加密前窃取明文。",
              },
              {
                stage: "4. 接收端 (Receiver)",
                mitigated:
                  "纯文本 React 节点渲染（杜绝 HTML/XSS 脚本注入）；对端断开或刷新立即销毁临时密钥并锁定会话；失焦遮罩与 Panic Wipe。",
                limit:
                  "无法阻止接收方主动截屏/拍照转发；JS 引擎垃圾回收无法像 C/Rust 那样确定性 memset 物理内存，短暂内存镜像取证超出浏览器沙箱能力。",
              },
            ].map(row => (
              <div
                key={row.stage}
                className="p-3 rounded-lg bg-[#11161D] border border-[#212A36] space-y-1.5"
              >
                <div className="font-mono font-semibold text-[#F0F6FC] text-xs">
                  {row.stage}
                </div>
                <p className="text-xs text-emerald-200/90 leading-relaxed">
                  <span className="font-mono text-emerald-400">[已降低]</span> {row.mitigated}
                </p>
                <p className="text-xs text-amber-200/90 leading-relaxed">
                  <span className="font-mono text-amber-400">[诚实边界]</span> {row.limit}
                </p>
              </div>
            ))}
          </div>
        )}
      </div>
    </aside>
  );
}
