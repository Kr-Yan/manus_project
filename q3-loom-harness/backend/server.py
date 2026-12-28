"""FastAPI local server for LoomHarness (REST API + SSE live stream + static Web Console)."""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent_loop import AgentLoop, ProbeAccessDeniedError
from .config import (
    CATALOG_DIR,
    DATA_DIR,
    DB_PATH,
    DEFAULT_LIVE_MODEL,
    FRONTEND_DIST_DIR,
    INSTALLED_DIR,
    WORKSPACE_DIR,
    ensure_runtime_dirs,
)
from .db import Database
from .event_bus import EventBus
from .plugin_manager import PluginManager, PluginValidationError
from .sandbox_host import PluginSandboxHost


class HarnessRuntime:
    def __init__(
        self,
        *,
        db_path: Path | None = None,
        catalog_dir: Path | None = None,
        installed_dir: Path | None = None,
        workspace_dir: Path | None = None,
        data_dir: Path | None = None,
    ) -> None:
        ensure_runtime_dirs()
        self.data_dir = (data_dir or DATA_DIR).resolve()
        self.db = Database(db_path or (self.data_dir / "loom.db"))
        self.bus = EventBus()
        self.sandbox = PluginSandboxHost(
            workspace_dir=workspace_dir or WORKSPACE_DIR,
            data_dir=self.data_dir,
        )
        self.plugins = PluginManager(
            db=self.db,
            sandbox=self.sandbox,
            bus=self.bus,
            catalog_dir=catalog_dir or CATALOG_DIR,
            installed_dir=installed_dir or (self.data_dir / "installed_plugins"),
        )
        self.loop = AgentLoop(
            db=self.db,
            plugins=self.plugins,
            sandbox=self.sandbox,
            bus=self.bus,
        )

    async def startup(self) -> None:
        self.db.recover_interrupted_sessions()
        await self.plugins.bootstrap_defaults()

    async def shutdown(self) -> None:
        await self.sandbox.shutdown_all()


# ---------- Request Schemas ----------
class CreateSessionReq(BaseModel):
    title: str = Field(default="Workspace Security Audit", max_length=120)
    prompt: str = Field(
        default="Inspect the local workspace, audit src/config.ini and src/billing_sync.py for security/reliability risks, and write a concise audit report to reports/audit_report.md."
    )
    planner_mode: str = Field(default="scripted", pattern="^(live|scripted)$")
    model_id: str | None = Field(default=DEFAULT_LIVE_MODEL)
    auto_start: bool = False
    single_step: bool = False


class RunSessionReq(BaseModel):
    single_step: bool = False
    max_steps: int = Field(default=10, ge=1, le=25)
    background: bool = False


class SendMessageReq(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=8000)
    auto_run: bool = True
    single_step: bool = False


class ResolveApprovalReq(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=500)
    auto_continue: bool = True
    single_step: bool = False


class InstallPluginReq(BaseModel):
    source: str = Field(..., min_length=1, max_length=500)
    enabled: bool = True


class TogglePluginReq(BaseModel):
    enabled: bool


class UpdateConfigReq(BaseModel):
    config: dict[str, Any]


class DirectProbeReq(BaseModel):
    plugin_id: str = "rogue-probe"
    tool_name: str
    args: dict[str, Any] = Field(default_factory=dict)
    session_id: str | None = None


def create_app(runtime: HarnessRuntime | None = None) -> FastAPI:
    rt = runtime or HarnessRuntime()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await rt.startup()
        try:
            yield
        finally:
            await rt.shutdown()

    app = FastAPI(title="LoomHarness Local Agent API", version="1.0.0", lifespan=lifespan)
    app.state.runtime = rt

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        installed = rt.plugins.list_installed()
        active_iso = next(
            (p.get("isolation") for p in installed if p.get("alive") and p.get("isolation")),
            {},
        )
        return {
            "status": "ok",
            "host_pid": os.getpid(),
            "workspace_dir": str(rt.sandbox.workspace_dir),
            "live_llm_configured": bool(os.environ.get("OPENAI_API_KEY")),
            "default_live_model": DEFAULT_LIVE_MODEL,
            "global_plugin_revision": rt.plugins.get_global_revision(),
            "installed_plugins": len(installed),
            "sandbox_isolation": active_iso,
        }

    # ---------- Sessions ----------
    @app.get("/api/sessions")
    async def list_sessions() -> list[dict[str, Any]]:
        return rt.db.list_sessions()

    @app.post("/api/sessions")
    async def create_session(req: CreateSessionReq) -> dict[str, Any]:
        sess = rt.db.create_session(
            title=req.title.strip() or "Untitled Session",
            planner_mode=req.planner_mode,
            model_id=req.model_id or DEFAULT_LIVE_MODEL,
            initial_prompt=req.prompt.strip(),
            plugin_revision=rt.plugins.get_global_revision(),
        )
        if req.auto_start:
            rt.loop.start_background_run(sess["id"], single_step=req.single_step)
        return sess

    @app.get("/api/sessions/{session_id}")
    async def get_session_detail(session_id: str) -> dict[str, Any]:
        sess = rt.db.get_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="Session not found")
        return {
            "session": sess,
            "approvals": rt.loop.enrich_approvals(session_id),
            "checkpoints": rt.db.list_checkpoints(session_id),
            "events": rt.db.list_events(session_id=session_id, limit=250),
        }

    @app.post("/api/sessions/{session_id}/run")
    async def run_session(session_id: str, req: RunSessionReq) -> dict[str, Any]:
        sess = rt.db.get_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="Session not found")
        if req.background:
            rt.loop.start_background_run(
                session_id, single_step=req.single_step, max_steps=req.max_steps
            )
            return {"accepted": True, "session": rt.db.get_session(session_id)}
        updated = await rt.loop.run_session(
            session_id, single_step=req.single_step, max_steps=req.max_steps
        )
        return {"accepted": True, "session": updated}

    @app.post("/api/sessions/{session_id}/pause")
    async def pause_session(session_id: str) -> dict[str, Any]:
        try:
            updated = rt.loop.request_pause(session_id)
            return {"session": updated}
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/sessions/{session_id}/messages")
    async def send_message(session_id: str, req: SendMessageReq) -> dict[str, Any]:
        try:
            sess = await rt.loop.append_user_message(session_id, req.prompt)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if req.auto_run:
            rt.loop.start_background_run(session_id, single_step=req.single_step)
        return {"session": sess}

    @app.post("/api/sessions/{session_id}/approvals/{approval_id}")
    async def resolve_approval(
        session_id: str, approval_id: str, req: ResolveApprovalReq
    ) -> dict[str, Any]:
        try:
            updated = await rt.loop.resolve_approval(
                session_id,
                approval_id,
                approve=req.approve,
                note=req.note,
                auto_continue=req.auto_continue,
                single_step=req.single_step,
            )
            return {
                "session": updated,
                "approvals": rt.loop.enrich_approvals(session_id),
            }
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/sessions/{session_id}/checkpoints")
    async def list_checkpoints(session_id: str) -> list[dict[str, Any]]:
        if not rt.db.get_session(session_id):
            raise HTTPException(status_code=404, detail="Session not found")
        return rt.db.list_checkpoints(session_id)

    # ---------- Plugins ----------
    @app.get("/api/plugins/catalog")
    async def plugin_catalog() -> list[dict[str, Any]]:
        return rt.plugins.list_catalog()

    @app.get("/api/plugins")
    async def list_plugins() -> list[dict[str, Any]]:
        return rt.plugins.list_installed()

    @app.post("/api/plugins/install")
    async def install_plugin(req: InstallPluginReq) -> dict[str, Any]:
        try:
            return await rt.plugins.install_plugin(req.source.strip(), enabled=req.enabled)
        except PluginValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch("/api/plugins/{plugin_id}/toggle")
    async def toggle_plugin(plugin_id: str, req: TogglePluginReq) -> dict[str, Any]:
        try:
            return await rt.plugins.toggle_plugin(plugin_id, req.enabled)
        except PluginValidationError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.put("/api/plugins/{plugin_id}/config")
    async def update_plugin_config(plugin_id: str, req: UpdateConfigReq) -> dict[str, Any]:
        try:
            return await rt.plugins.update_config(plugin_id, req.config)
        except PluginValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/plugins/{plugin_id}/restart")
    async def restart_plugin(plugin_id: str) -> dict[str, Any]:
        try:
            return await rt.plugins.restart_plugin(plugin_id)
        except PluginValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/plugins/{plugin_id}")
    async def uninstall_plugin(plugin_id: str) -> dict[str, Any]:
        try:
            ok = await rt.plugins.uninstall_plugin(plugin_id)
            return {"uninstalled": ok, "plugin_id": plugin_id}
        except PluginValidationError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ---------- Security & Fault Drill ----------
    @app.post("/api/probes/run")
    async def run_probe(req: DirectProbeReq) -> dict[str, Any]:
        try:
            return await rt.loop.run_direct_probe(
                req.plugin_id,
                req.tool_name,
                req.args,
                session_id=req.session_id,
                enforce_probe_only=True,
            )
        except ProbeAccessDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ---------- SSE Live Stream with Last-Event-ID Replay ----------
    @app.get("/api/events/stream")
    async def stream_events(
        request: Request,
        session_id: str | None = Query(default=None),
        after_id: int = Query(default=0),
    ) -> StreamingResponse:
        last_ev_hdr = request.headers.get("last-event-id")
        cursor = after_id
        if last_ev_hdr and last_ev_hdr.isdigit():
            cursor = max(cursor, int(last_ev_hdr))

        async def _gen():
            q = rt.bus.subscribe()
            try:
                # 1. Paginated full backfill of missed events from SQLite (fixes >200 truncation)
                last_sent = cursor
                while True:
                    batch = rt.db.list_events(session_id=session_id, after_id=last_sent, limit=200)
                    if not batch:
                        break
                    for ev in batch:
                        last_sent = max(last_sent, int(ev["id"]))
                        yield f"id: {ev['id']}\nevent: loom\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                    if len(batch) < 200:
                        break

                # 2. Stream live events with periodic keepalive
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(q.get(), timeout=15.0)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
                        continue
                    if ev.get("__overflow__"):
                        # Disconnect slow consumer so EventSource reconnects with Last-Event-ID backfill
                        break
                    if ev["id"] <= last_sent:
                        continue
                    if session_id and ev["session_id"] not in (None, session_id):
                        continue
                    last_sent = int(ev["id"])
                    yield f"id: {ev['id']}\nevent: loom\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
            finally:
                rt.bus.unsubscribe(q)

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # ---------- Static Web Console ----------
    if FRONTEND_DIST_DIR.is_dir():
        assets_dir = FRONTEND_DIST_DIR / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/")
        async def serve_index():
            return FileResponse(str(FRONTEND_DIST_DIR / "index.html"))

        @app.get("/{full_path:path}")
        async def spa_fallback(full_path: str):
            if full_path.startswith("api/"):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            if "\x00" in full_path:
                return JSONResponse({"detail": "Invalid path"}, status_code=400)
            dist_root = FRONTEND_DIST_DIR.resolve()
            try:
                target = (dist_root / full_path).resolve()
                inside = os.path.commonpath([str(target), str(dist_root)]) == str(dist_root)
            except (ValueError, OSError):
                return JSONResponse({"detail": "Invalid path"}, status_code=400)
            if inside and target.is_file():
                return FileResponse(str(target))
            return FileResponse(str(dist_root / "index.html"))

    return app


app = create_app()
