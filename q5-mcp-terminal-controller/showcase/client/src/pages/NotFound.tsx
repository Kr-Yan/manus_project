import { AlertCircle, Home } from "lucide-react";
import { useEffect } from "react";
import { useLocation } from "wouter";

// Hosting answers this path with HTTP 404 while still serving the app.
const NOT_FOUND_PATH = "/404";

export default function NotFound() {
  const [, setLocation] = useLocation();

  useEffect(() => {
    const robots = document.createElement("meta");
    robots.name = "robots";
    robots.content = "noindex";
    document.head.appendChild(robots);

    if (window.location.pathname.replace(/\/$/, "") !== NOT_FOUND_PATH) {
      window.location.replace(NOT_FOUND_PATH);
    }

    return () => robots.remove();
  }, []);

  return (
    <div className="min-h-screen w-full flex items-center justify-center bg-[#0B0E11] text-[#EDF1F5] px-4">
      <div className="dossier-panel rounded-lg w-full max-w-md p-8 text-center space-y-4">
        <div className="inline-flex items-center justify-center w-12 h-12 rounded-md bg-amber-500/12 border border-amber-500/35 text-amber-400">
          <AlertCircle className="h-6 w-6" />
        </div>
        <div className="font-mono text-xs tracking-[0.14em] uppercase text-amber-400">
          ERROR 404 // ROUTE NOT FOUND
        </div>
        <h1 className="font-display text-2xl font-bold text-[#EDF1F5]">
          未找到该页面
        </h1>
        <p className="text-sm text-[#8B98A5] leading-relaxed">
          你访问的路径不存在或已迁移，请返回工程总览页继续浏览。
        </p>
        <div className="pt-2">
          <button
            type="button"
            onClick={() => setLocation("/")}
            className="inline-flex items-center gap-2 px-4 py-2 rounded-md bg-amber-500 hover:bg-amber-400 text-[#0B0E11] font-mono text-xs font-semibold transition-colors"
          >
            <Home className="w-3.5 h-3.5" />
            返回工程总览
          </button>
        </div>
      </div>
    </div>
  );
}
