import { useState, type ReactNode } from "react";
import { Link, useLocation } from "wouter";
import {
  Activity,
  FileCode2,
  Menu,
  MessageSquareQuote,
  ShieldCheck,
  Terminal,
  X,
} from "lucide-react";

const NAV_ITEMS = [
  {
    path: "/",
    index: "01",
    label: "工程总览",
    sub: "架构 · PTY 沙盒 · 边界",
    icon: Terminal,
  },
  {
    path: "/tools",
    index: "02",
    label: "协议契约",
    sub: "8 Tools Schema · 错包",
    icon: FileCode2,
  },
  {
    path: "/audit",
    index: "03",
    label: "验收与证据",
    sub: "四轮复评 · 24 测试",
    icon: ShieldCheck,
  },
  {
    path: "/interview",
    index: "04",
    label: "接入与口述",
    sub: "Manus 配置 · 复盘稿",
    icon: MessageSquareQuote,
  },
];

interface DossierLayoutProps {
  children: ReactNode;
}

export function DossierLayout({ children }: DossierLayoutProps) {
  const [location] = useLocation();
  const [mobileOpen, setMobileOpen] = useState(false);

  return (
    <div className="min-h-screen bg-[#0B0E11] text-[#EDF1F5] flex flex-col lg:flex-row">
      {/* Desktop Left Fixed Rail */}
      <aside className="hidden lg:flex lg:flex-col lg:w-[244px] lg:shrink-0 lg:fixed lg:inset-y-0 lg:left-0 border-r border-white/[0.09] bg-[#0D1116]/95 backdrop-blur-sm z-30">
        {/* Custom Wordmark */}
        <div className="px-5 pt-6 pb-5 border-b border-white/[0.08]">
          <Link href="/" className="group block">
            <div className="flex items-center gap-2.5">
              <div className="w-8 h-8 rounded bg-[#141A21] border border-amber-500/40 flex items-center justify-center font-mono text-sm font-bold text-amber-400 shadow-[0_0_14px_rgba(245,158,11,0.16)]">
                &gt;_
              </div>
              <div>
                <div className="font-display font-bold tracking-tight text-[15px] text-[#EDF1F5] flex items-center gap-1">
                  <span>MCP</span>
                  <span className="text-amber-400 font-mono">//</span>
                  <span>TERM</span>
                </div>
                <div className="font-mono text-[10px] tracking-[0.14em] uppercase text-[#8B98A5]">
                  POSIX PTY · v0.1.0
                </div>
              </div>
            </div>
          </Link>
        </div>

        {/* Navigation Links */}
        <nav className="flex-1 px-3 py-5 space-y-1.5 overflow-y-auto">
          <div className="px-2.5 pb-2 font-mono text-[10px] uppercase tracking-[0.16em] text-[#8B98A5]/80">
            Dossier Sections
          </div>
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active =
              item.path === "/"
                ? location === "/"
                : location.startsWith(item.path);
            return (
              <Link
                key={item.path}
                href={item.path}
                className={`group flex items-start gap-3 px-3 py-2.5 rounded-md border transition-colors ${
                  active
                    ? "bg-amber-500/[0.11] border-amber-500/40 text-[#EDF1F5]"
                    : "border-transparent text-[#8B98A5] hover:bg-white/[0.03] hover:text-[#EDF1F5]"
                }`}
              >
                <span
                  className={`font-mono text-[11px] pt-0.5 tabular-nums ${
                    active ? "text-amber-400 font-semibold" : "text-[#8B98A5]/60"
                  }`}
                >
                  {item.index}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="text-[13px] font-medium truncate">
                      {item.label}
                    </span>
                    <Icon
                      className={`w-3.5 h-3.5 shrink-0 ${
                        active
                          ? "text-amber-400"
                          : "text-[#8B98A5]/50 group-hover:text-[#8B98A5]"
                      }`}
                    />
                  </div>
                  <div className="text-[11px] text-[#8B98A5]/80 truncate mt-0.5">
                    {item.sub}
                  </div>
                </div>
              </Link>
            );
          })}
        </nav>

        {/* Frozen Telemetry Footer */}
        <div className="p-4 border-t border-white/[0.08] bg-[#090C0F]/70 space-y-2.5">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 font-mono text-[11px] text-emerald-400">
              <span className="w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
              FROZEN · PASS
            </span>
            <span className="font-mono text-[11px] font-semibold text-amber-400 tabular-nums">
              4.50 / 5.0
            </span>
          </div>
          <div className="grid grid-cols-2 gap-1.5 font-mono text-[10px] text-[#8B98A5]">
            <div className="px-2 py-1 rounded bg-[#11161C] border border-white/[0.06] flex items-center justify-between tabular-nums">
              <span>TESTS</span>
              <span className="text-emerald-400">27/27</span>
            </div>
            <div className="px-2 py-1 rounded bg-[#11161C] border border-white/[0.06] flex items-center justify-between tabular-nums">
              <span>P0/P1</span>
              <span className="text-emerald-400">0 OPEN</span>
            </div>
          </div>
          <div className="flex items-center gap-1.5 font-mono text-[10px] text-[#8B98A5]/80 pt-0.5">
            <Activity className="w-3 h-3 text-amber-400/80 shrink-0" />
            <span className="truncate">PR_SET_CHILD_SUBREAPER · 0 Leak</span>
          </div>
        </div>
      </aside>

      {/* Mobile Header */}
      <header className="lg:hidden sticky top-0 z-40 border-b border-white/[0.09] bg-[#0D1116]/95 backdrop-blur-md">
        <div className="px-4 h-14 flex items-center justify-between">
          <Link href="/" className="flex items-center gap-2">
            <div className="w-7 h-7 rounded bg-[#141A21] border border-amber-500/40 flex items-center justify-center font-mono text-xs font-bold text-amber-400">
              &gt;_
            </div>
            <span className="font-display font-bold text-sm tracking-tight">
              MCP<span className="text-amber-400 font-mono">//</span>TERM
            </span>
          </Link>
          <div className="flex items-center gap-2.5">
            <span className="font-mono text-[11px] px-2 py-0.5 rounded bg-amber-500/15 text-amber-400 border border-amber-500/30 tabular-nums">
              4.50 / 5.0
            </span>
            <button
              type="button"
              onClick={() => setMobileOpen((v) => !v)}
              aria-label="切换导航菜单"
              className="p-1.5 rounded border border-white/10 text-[#EDF1F5] hover:bg-white/5"
            >
              {mobileOpen ? <X className="w-4 h-4" /> : <Menu className="w-4 h-4" />}
            </button>
          </div>
        </div>
        {mobileOpen && (
          <nav className="px-3 pb-3 pt-1 border-t border-white/[0.06] space-y-1 bg-[#0D1116]">
            {NAV_ITEMS.map((item) => {
              const active =
                item.path === "/"
                  ? location === "/"
                  : location.startsWith(item.path);
              return (
                <Link
                  key={item.path}
                  href={item.path}
                  onClick={() => setMobileOpen(false)}
                  className={`flex items-center justify-between px-3 py-2 rounded border text-sm ${
                    active
                      ? "bg-amber-500/12 border-amber-500/40 text-[#EDF1F5]"
                      : "border-transparent text-[#8B98A5]"
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <span className="font-mono text-xs text-amber-400">
                      {item.index}
                    </span>
                    <span>{item.label}</span>
                  </span>
                  <span className="text-xs text-[#8B98A5]/80">{item.sub}</span>
                </Link>
              );
            })}
          </nav>
        )}
      </header>

      {/* Main Content Canvas */}
      <main className="flex-1 lg:pl-[244px] min-w-0">
        <div className="max-w-[1160px] mx-auto px-4 sm:px-8 py-8 sm:py-10">
          {children}
          <footer className="mt-16 pt-6 border-t border-white/[0.08] flex flex-col sm:flex-row sm:items-center sm:justify-between gap-2 text-xs text-[#8B98A5] font-mono">
            <div>
              mcp-terminal-controller · Wave 1 Q5 Engineering Dossier · SOP v1.4
            </div>
            <div className="tabular-nums">
              Python 3.12 · mcp&gt;=2.0.0,&lt;3.0.0 · 27/27 Verified · Linux pidfd
            </div>
          </footer>
        </div>
      </main>
    </div>
  );
}
