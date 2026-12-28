from __future__ import annotations

import asyncio
import hmac
import json
import secrets
from pathlib import Path
from typing import Optional, Set
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .audio import AudioError, MAX_AUDIO_BYTES
from .engine import DictationEngine
from .models import ConfigPatch, PolishStyle, RepolishRequest, SampleRunRequest
from .pipeline import PipelineError

MAX_JSON_BODY_BYTES = 16 * 1024  # 16 KB hard limit for JSON control APIs (I3/I5)
PACKAGE_STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_DIR = Path(__file__).resolve().parents[2] / "static"


def _constant_time_eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def _parse_origin(raw_url: str) -> Optional[tuple[str, str, int]]:
    """Safely parse Origin into normalized (scheme, hostname, effective_port) using urlsplit (I2)."""
    try:
        parsed = urlsplit(raw_url)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https") or not parsed.netloc:
            return None
        if parsed.username is not None or parsed.password is not None:
            return None
        if parsed.path != "" or parsed.query or parsed.fragment:
            return None
        hostname = (parsed.hostname or "").lower()
        if not hostname:
            return None
        port = parsed.port
        if port is None:
            port = 443 if scheme == "https" else 80
        return (scheme, hostname, port)
    except Exception:
        return None


def _parse_host_header(raw_host: str, default_scheme: str) -> Optional[tuple[str, int]]:
    """Parse HTTP Host header safely into (hostname, effective_port)."""
    try:
        parsed = urlsplit(f"{default_scheme}://{raw_host}")
        if parsed.username is not None or parsed.password is not None or parsed.path or parsed.query or parsed.fragment:
            return None
        hostname = (parsed.hostname or "").lower()
        if not hostname:
            return None
        port = parsed.port
        if port is None:
            port = 443 if default_scheme == "https" else 80
        return (hostname, port)
    except Exception:
        return None


def create_app(
    engine: DictationEngine,
    *,
    port: int = 8765,
    session_token: Optional[str] = None,
    allowed_hosts: Optional[Set[str]] = None,
) -> FastAPI:
    token = session_token or secrets.token_urlsafe(32)

    valid_hosts: Set[str] = {
        f"127.0.0.1:{port}",
        f"localhost:{port}",
        "127.0.0.1",
        "localhost",
    }
    external_forwarding_hosts: Set[str] = set()
    if allowed_hosts:
        for h in allowed_hosts:
            cleaned = h.strip().lower()
            if cleaned:
                valid_hosts.add(cleaned)
                parsed_h = _parse_host_header(cleaned, "https")
                if parsed_h and parsed_h[0] not in ("127.0.0.1", "localhost"):
                    external_forwarding_hosts.add(cleaned)

    app = FastAPI(title="VoxType Control Center", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.engine = engine
    app.state.session_token = token
    app.state.valid_hosts = valid_hosts

    # --- Security Middleware: Exact Host & Origin Verification, Zero Wildcard CORS (I2 / Lens A #3) ---
    @app.middleware("http")
    async def security_guard_middleware(request: Request, call_next):
        # 1. Never trust X-Forwarded-Host; strictly verify HTTP Host against exact allowlist
        raw_host = (request.headers.get("host") or "").strip().lower()
        if raw_host not in valid_hosts:
            return JSONResponse(
                status_code=403,
                content={"error": "FORBIDDEN_HOST", "message": "拒绝非本地允许列表的 Host 访问"},
            )

        # 2. Strict exact Origin check including scheme + hostname + effective port (NEVER startswith!)
        origin = request.headers.get("origin")
        if origin is not None:
            parsed_origin = _parse_origin(origin.strip())
            req_scheme = (request.url.scheme or "http").lower()
            expected_schemes = {"https", req_scheme} if raw_host in external_forwarding_hosts else {req_scheme}
            host_tuple = _parse_host_header(raw_host, parsed_origin[0] if parsed_origin else req_scheme)
            if (
                parsed_origin is None
                or host_tuple is None
                or parsed_origin[0] not in expected_schemes
                or (parsed_origin[1], parsed_origin[2]) != host_tuple
            ):
                return JSONResponse(
                    status_code=403,
                    content={"error": "FORBIDDEN_ORIGIN", "message": "Origin (scheme + host + port) 精确同源校验失败"},
                )

        # 3. Pre-check Content-Length against route size caps before reading body (I1/I3)
        cl_raw = request.headers.get("content-length")
        if cl_raw is not None:
            try:
                cl = int(cl_raw)
                if cl < 0:
                    return JSONResponse(status_code=400, content={"error": "BAD_CONTENT_LENGTH", "message": "非法 Content-Length"})
            except ValueError:
                return JSONResponse(status_code=400, content={"error": "BAD_CONTENT_LENGTH", "message": "Content-Length 非数字"})
            limit = MAX_AUDIO_BYTES + 4096 if request.url.path == "/api/dictation/upload" else MAX_JSON_BODY_BYTES
            if cl > limit:
                return JSONResponse(
                    status_code=413,
                    content={"error": "PAYLOAD_TOO_LARGE", "message": f"请求体超过上限（{limit} bytes）"},
                )

        response = await call_next(request)
        # Hardened response headers; zero Access-Control-Allow-Origin: *
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    # --- Global Safe Error Handlers (Zero HTTP 500 on malformed external input — I2) ---
    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_req: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={"error": "VALIDATION_ERROR", "message": "参数校验失败", "details": exc.errors()[:5]},
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_req: Request, exc: StarletteHTTPException):
        detail = exc.detail
        if isinstance(detail, dict):
            return JSONResponse(status_code=exc.status_code, content=detail)
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": f"HTTP_{exc.status_code}", "message": str(detail)},
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_req: Request, exc: Exception):
        return JSONResponse(
            status_code=400,
            content={"error": "REQUEST_FAILED", "message": f"请求处理失败: {type(exc).__name__}"},
        )

    def _require_auth(request: Request, allow_query_token: bool = False) -> None:
        auth = request.headers.get("authorization", "")
        provided = ""
        if auth.startswith("Bearer "):
            provided = auth[7:].strip()
        elif allow_query_token:
            provided = (request.query_params.get("token") or "").strip()
        if not provided or not _constant_time_eq(provided, token):
            raise HTTPException(
                status_code=401,
                detail={"error": "UNAUTHORIZED", "message": "缺少或无效的本地 Session Bearer Token"},
            )

    async def _read_json_object(request: Request) -> dict:
        raw = await request.body()
        if len(raw) > MAX_JSON_BODY_BYTES:
            raise HTTPException(
                status_code=413,
                detail={"error": "PAYLOAD_TOO_LARGE", "message": f"JSON 请求体超过 {MAX_JSON_BODY_BYTES} bytes"},
            )
        if not raw.strip():
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HTTPException(
                status_code=400,
                detail={"error": "MALFORMED_JSON", "message": f"JSON 格式解析失败: {exc}"},
            )
        if not isinstance(parsed, dict):
            raise HTTPException(
                status_code=400,
                detail={"error": "JSON_OBJECT_REQUIRED", "message": "请求体必须是 JSON 对象（禁止标量或数组）"},
            )
        return parsed

    # --- Routes (Minimal Surface — I5) ---

    @app.get("/", response_class=HTMLResponse)
    async def serve_control_center():
        html_path = PACKAGE_STATIC_DIR / "index.html"
        if not html_path.is_file():
            html_path = STATIC_DIR / "index.html"
        if not html_path.is_file():
            return HTMLResponse("<h1>VoxType Control Center missing static/index.html</h1>", status_code=404)
        html = html_path.read_text(encoding="utf-8")
        # Inline session token ONLY into same-origin served HTML bootstrap (Lens A #3)
        safe_token_json = json.dumps(token)
        html = html.replace("__VOXTYPE_SESSION_TOKEN__", safe_token_json)
        return HTMLResponse(content=html, status_code=200)

    @app.get("/api/health")
    async def api_health():
        return {
            "ok": True,
            "service": "voxtype",
            "state": engine._state.value,
            "hotkey": engine.config.hotkey,
            "platform": engine.os_adapter.platform_name,
        }

    @app.get("/api/state")
    async def api_state(request: Request):
        _require_auth(request)
        return engine.get_snapshot()

    @app.get("/api/events")
    async def api_events(request: Request):
        _require_auth(request, allow_query_token=True)
        q = engine.subscribe()

        async def event_stream():
            try:
                init_payload = json.dumps({"type": "snapshot", **engine.get_snapshot()}, ensure_ascii=False)
                yield f"data: {init_payload}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(q.get(), timeout=15.0)
                        yield f"data: {json.dumps(msg, ensure_ascii=False)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                engine.unsubscribe(q)

        return StreamingResponse(event_stream(), media_type="text/event-stream")

    @app.put("/api/config")
    async def api_update_config(request: Request):
        _require_auth(request)
        body = await _read_json_object(request)
        try:
            patch = ConfigPatch(**body)
            updated = await engine.update_config(patch)
            return {"ok": True, "config": updated.model_dump(), "hotkey_error": engine._hotkey_error}
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail={"error": "CONFIG_INVALID", "message": "配置项校验未通过", "details": exc.errors()[:5]},
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail={"error": "CONFIG_APPLY_FAILED", "message": str(exc)},
            )

    @app.post("/api/dictation/toggle")
    async def api_toggle(request: Request):
        _require_auth(request)
        return await engine.handle_hotkey_trigger()

    @app.post("/api/dictation/cancel")
    async def api_cancel(request: Request):
        _require_auth(request)
        return await engine.handle_cancel()

    @app.post("/api/dictation/sample")
    async def api_run_sample(request: Request):
        _require_auth(request)
        body = await _read_json_object(request)
        try:
            req = SampleRunRequest(**body)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail={"error": "INVALID_SAMPLE_REQUEST", "message": "样本试跑参数无效", "details": exc.errors()[:5]},
            )
        try:
            record = await engine.run_sample(req.sample_id, style=req.style, inject=req.inject)
            return {"ok": True, "record": record.model_dump()}
        except (AudioError, PipelineError) as exc:
            raise HTTPException(status_code=400, detail={"error": exc.code, "message": exc.message})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"error": "SAMPLE_ERROR", "message": str(exc)})

    @app.post("/api/dictation/upload")
    async def api_upload_wav(request: Request):
        _require_auth(request)
        style_raw = (request.query_params.get("style") or "").strip()
        inject_raw = (request.query_params.get("inject") or "false").strip().lower()
        style_override: Optional[PolishStyle] = None
        if style_raw:
            try:
                style_override = PolishStyle(style_raw)
            except ValueError:
                raise HTTPException(status_code=422, detail={"error": "INVALID_STYLE", "message": f"不支持的润色风格: {style_raw}"})

        # Stream-read body with strict byte cap (never buffer >10MB into RAM)
        chunks = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > MAX_AUDIO_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail={"error": "AUDIO_TOO_LARGE", "message": f"音频体积超出上限（最大 {MAX_AUDIO_BYTES // (1024 * 1024)} MB）"},
                )
            chunks.append(chunk)
        wav_bytes = b"".join(chunks)

        try:
            record = await engine.run_wav_bytes(
                wav_bytes,
                source="upload",
                style=style_override,
                should_inject=(inject_raw == "true"),
            )
            return {"ok": True, "record": record.model_dump()}
        except (AudioError, PipelineError) as exc:
            status = 413 if exc.code == "AUDIO_TOO_LARGE" else 400
            raise HTTPException(status_code=status, detail={"error": exc.code, "message": exc.message})

    @app.post("/api/history/clear")
    async def api_clear_history(request: Request):
        _require_auth(request)
        await engine.clear_history()
        return {"ok": True}

    @app.post("/api/records/{session_id}/repolish")
    async def api_repolish(session_id: int, request: Request):
        _require_auth(request)
        body = await _read_json_object(request)
        try:
            req = RepolishRequest(**body)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail={"error": "INVALID_STYLE", "message": "风格参数无效", "details": exc.errors()[:3]})
        try:
            rec = await engine.repolish_record(session_id, req.style)
            return {"ok": True, "record": rec.model_dump()}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail={"error": "RECORD_NOT_FOUND", "message": str(exc)})
        except (AudioError, ValueError) as exc:
            raise HTTPException(status_code=400, detail={"error": "REPOLISH_FAILED", "message": str(exc)})

    return app
