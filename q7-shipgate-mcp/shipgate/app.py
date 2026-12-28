"""
ShipGate MCP — Single-Source FastAPI Control Plane.
Implements SOP v1.2.1 invariants I1–I6:
- I1: Strict validation before any temp-dir, subprocess, or state mutation.
- I2: Zero HTTP 500 on malformed JSON/UTF-8/URL/Origin; exact parsed Host/Origin checks; ignores X-Forwarded-Host.
- I3: 256KB hard body cap (Content-Length + streaming chunk cap); concurrency semaphore.
- I4: Guaranteed try/finally PGID teardown + /proc starttime verification on completion or SSE disconnect.
- I5: Minimal route surface & honest capability boundaries.
- I6: Zero-Mock real execution of targets, probes, and gpt-6-luna.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import time
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from shipgate.llm_reviewer import run_dual_lens_review
from shipgate.net_guard import TargetValidationError, validate_loopback_endpoint
from shipgate.probes import ProbeResult, compute_scores, run_all_probes
from shipgate.report import compute_delta, render_markdown_report
from shipgate.static_scanner import scan_code_snippet
from shipgate.target_manager import (
    BUILTIN_TARGETS,
    ManagedTargetHandle,
    start_builtin_target,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "static"

MAX_REQUEST_BODY_BYTES = 262144  # 256 KB
MAX_STORED_RUNS = 40
MAX_CONCURRENT_RUNS = 2
MAX_QUEUED_RUNS = 4
QUEUED_TTL_SEC = 120.0
MAX_CONCURRENT_LLM_REVIEWS = 2

CONTROL_PORT = int(os.environ.get("SHIPGATE_PORT", "8080"))

app = FastAPI(title="ShipGate MCP", docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

_RUNS: OrderedDict[str, dict] = OrderedDict()
_RUN_LOCK = asyncio.Lock()
_EXEC_SEM = asyncio.Semaphore(MAX_CONCURRENT_RUNS)
_ACTIVE_RUN_IDS: set[str] = set()
_REVIEW_LOCK = asyncio.Lock()
_REVIEW_INFLIGHT: dict[str, asyncio.Task] = {}
_LLM_SEM = asyncio.Semaphore(MAX_CONCURRENT_LLM_REVIEWS)
_LLM_CALL_COUNT = 0


def _evict_expired_queued_runs(now: float | None = None) -> int:
    """Expire stale unconsumed queued runs past QUEUED_TTL_SEC to bound pending queue budget."""
    ts = time.time() if now is None else now
    expired = 0
    for rec in _RUNS.values():
        if rec["status"] == "queued" and not rec.get("_started") and (ts - rec["created_at"]) > QUEUED_TTL_SEC:
            rec["status"] = "expired"
            rec["error"] = "Queued run expired before SSE stream started."
            rec["finished_at"] = ts
            expired += 1
    return expired


def _count_queued_runs() -> int:
    return sum(1 for rec in _RUNS.values() if rec["status"] == "queued" and not rec.get("_started"))


def _is_valid_host_header(host_hdr: str) -> bool:
    if not host_hdr or len(host_hdr) > 255 or any(c in host_hdr for c in (" ", "\t", "\r", "\n", "/")):
        return False
    try:
        parsed = urlsplit(f"http://{host_hdr}")
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError:
        return False
    if not hostname or parsed.username or parsed.password:
        return False
    h = hostname.lower()
    if h in ("127.0.0.1", "localhost", "::1"):
        return True
    # Allow Manus ephemeral preview proxy domain via strict suffix check (never startswith!)
    if h.endswith(".manus.computer") and len(h) > len(".manus.computer"):
        return True
    return False


def _is_valid_origin_header(origin_hdr: str, host_hdr: str) -> bool:
    try:
        parsed = urlsplit(origin_hdr)
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not hostname:
        return False
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return False
    # Exact netloc match against validated Host header (never startswith, never X-Forwarded-Host)
    return parsed.netloc.lower() == host_hdr.lower()


@app.middleware("http")
async def security_and_limits_middleware(request: Request, call_next):
    # Strictly ignore X-Forwarded-Host; validate Host header directly (I2)
    host_hdr = request.headers.get("host", "")
    if not _is_valid_host_header(host_hdr):
        return JSONResponse(status_code=403, content={"error": "Invalid or disallowed Host header."})

    # On mutating requests, if Origin header is present, verify exact parsed match (I2)
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin_hdr = request.headers.get("origin")
        if origin_hdr is not None and not _is_valid_origin_header(origin_hdr, host_hdr):
            return JSONResponse(status_code=403, content={"error": "Cross-origin request rejected."})

        # Early Content-Length check (I3)
        cl_raw = request.headers.get("content-length")
        if cl_raw is not None:
            try:
                cl_val = int(cl_raw)
                if cl_val < 0:
                    return JSONResponse(status_code=400, content={"error": "Invalid Content-Length."})
                if cl_val > MAX_REQUEST_BODY_BYTES:
                    return JSONResponse(
                        status_code=413,
                        content={"error": f"Request body exceeds {MAX_REQUEST_BODY_BYTES} byte limit."},
                    )
            except ValueError:
                return JSONResponse(status_code=400, content={"error": "Malformed Content-Length."})

    try:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response
    except Exception:
        return JSONResponse(status_code=400, content={"error": "Malformed request or unhandled processing error."})


async def _read_json_object(request: Request) -> tuple[dict | None, JSONResponse | None]:
    """Read bounded request body (<=256KB even with chunked encoding) and parse strict JSON object (I2+I3)."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_REQUEST_BODY_BYTES:
            return None, JSONResponse(
                status_code=413,
                content={"error": f"Request body exceeds {MAX_REQUEST_BODY_BYTES} byte limit."},
            )
        chunks.append(chunk)

    raw = b"".join(chunks)
    try:
        text = raw.decode("utf-8")
        data = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None, JSONResponse(status_code=400, content={"error": "Invalid UTF-8 or malformed JSON body."})

    if not isinstance(data, dict):
        return None, JSONResponse(status_code=400, content={"error": "Request body must be a JSON object."})
    return data, None


def _store_run(run_rec: dict):
    _RUNS[run_rec["run_id"]] = run_rec
    while len(_RUNS) > MAX_STORED_RUNS:
        _RUNS.popitem(last=False)


def _public_run(run_rec: dict) -> dict:
    """Return sanitized public run view without internal secrets or handle objects."""
    out = {
        "run_id": run_rec["run_id"],
        "mode": run_rec["mode"],
        "target_id": run_rec["target_id"],
        "version": run_rec["version"],
        "target_label": run_rec["target_label"],
        "status": run_rec["status"],
        "created_at": run_rec["created_at"],
        "finished_at": run_rec.get("finished_at"),
        "compare_to": run_rec.get("compare_to"),
        "probes": run_rec["probes"],
        "scores": run_rec.get("scores"),
        "teardown_note": run_rec.get("teardown_note", ""),
        "teardown_leaks": run_rec.get("teardown_leaks", 0),
        "llm_review": run_rec.get("llm_review"),
        "error": run_rec.get("error"),
    }
    comp_id = run_rec.get("compare_to")
    if comp_id and comp_id in _RUNS and run_rec.get("scores"):
        before = _RUNS[comp_id]
        if before.get("scores"):
            out["delta"] = compute_delta(before, run_rec)
    return out


@app.get("/")
async def index():
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return PlainTextResponse(html, media_type="text/html; charset=utf-8")


@app.get("/healthz")
async def healthz():
    _evict_expired_queued_runs()
    return {
        "status": "ok",
        "service": "shipgate-mcp",
        "active_runs": len(_ACTIVE_RUN_IDS),
        "queued_runs": _count_queued_runs(),
        "stored_runs": len(_RUNS),
        "llm_calls": _LLM_CALL_COUNT,
    }


@app.get("/api/targets")
async def list_targets():
    return {
        "targets": [
            {
                "id": t["id"],
                "name": t["name"],
                "subtitle": t["subtitle"],
                "versions": t["versions"],
                "requires_auth": t["requires_auth"],
            }
            for t in BUILTIN_TARGETS.values()
        ],
        "honest_boundary": (
            "ShipGate MCP 对目标执行 12 项确定性运行态探针（零 Mock）；"
            "全部通过代表通过已知边界基线，不代表绝对零漏洞。"
        ),
    }


@app.post("/api/runs")
async def create_run(request: Request):
    """
    Validate all parameters BEFORE any side effects (I1).
    Supports `sync: true` for immediate JSON response, or default `sync: false` for live SSE stream.
    """
    global _ACTIVE_RUNS
    data, err_resp = await _read_json_object(request)
    if err_resp is not None:
        return err_resp

    mode = data.get("mode", "builtin")
    if mode not in ("builtin", "external"):
        return JSONResponse(status_code=400, content={"error": "mode must be 'builtin' or 'external'."})

    compare_to = data.get("compare_to")
    if compare_to is not None:
        if not isinstance(compare_to, str) or compare_to not in _RUNS:
            return JSONResponse(status_code=400, content={"error": "compare_to references an unknown run_id."})

    sync_exec = bool(data.get("sync", False))
    if "sync" in data and not isinstance(data["sync"], bool):
        return JSONResponse(status_code=400, content={"error": "sync must be a boolean."})

    target_id = ""
    version = ""
    target_label = ""
    external_endpoint = None
    auth_token: str | None = None

    if mode == "builtin":
        target_id = data.get("target_id", "")
        version = data.get("version", "")
        if not isinstance(target_id, str) or target_id not in BUILTIN_TARGETS:
            return JSONResponse(status_code=400, content={"error": "Invalid built-in target_id."})
        if not isinstance(version, str) or version not in ("v1", "v2"):
            return JSONResponse(status_code=400, content={"error": "version must be 'v1' or 'v2'."})
        meta = BUILTIN_TARGETS[target_id]
        ver_label = "v1 带病版" if version == "v1" else "v2 加固版"
        target_label = f"{meta['name']} ({ver_label})"
    else:
        raw_url = data.get("endpoint_url", "")
        forbidden = {CONTROL_PORT}
        if request.url.port:
            forbidden.add(int(request.url.port))
        try:
            external_endpoint = validate_loopback_endpoint(raw_url, forbidden_ports=forbidden)
        except TargetValidationError as exc:
            return JSONResponse(status_code=400, content={"error": str(exc)})
        raw_tok = data.get("auth_token")
        if raw_tok is not None:
            if not isinstance(raw_tok, str) or len(raw_tok) > 512 or "\r" in raw_tok or "\n" in raw_tok:
                return JSONResponse(status_code=400, content={"error": "Invalid auth_token format."})
            auth_token = raw_tok.strip() or None
        target_id = "external"
        version = "live"
        target_label = f"External Loopback ({external_endpoint.host_header}{external_endpoint.path})"

    async with _RUN_LOCK:
        _evict_expired_queued_runs()
        if len(_ACTIVE_RUN_IDS) >= MAX_CONCURRENT_RUNS:
            return JSONResponse(
                status_code=429,
                content={"error": f"Too many concurrent gate runs (max {MAX_CONCURRENT_RUNS}); please wait."},
            )
        if (not sync_exec) and _count_queued_runs() >= MAX_QUEUED_RUNS:
            return JSONResponse(
                status_code=429,
                content={"error": f"Too many pending queued runs (max {MAX_QUEUED_RUNS}); consume or wait for TTL expiry."},
            )
        run_id = "run_" + secrets.token_hex(6)
        run_rec = {
            "run_id": run_id,
            "mode": mode,
            "target_id": target_id,
            "version": version,
            "target_label": target_label,
            "status": "queued",
            "created_at": time.time(),
            "finished_at": None,
            "compare_to": compare_to,
            "probes": [],
            "scores": None,
            "teardown_note": "",
            "teardown_leaks": 0,
            "llm_review": None,
            "error": None,
            "_external_endpoint": external_endpoint,
            "_auth_token": auth_token,
            "_source_excerpt": "",
            "_secrets": [auth_token] if auth_token else [],
            "_started": False,
        }
        _store_run(run_rec)

    if sync_exec:
        await _execute_run_sync(run_rec)
        return JSONResponse(status_code=200, content=_public_run(run_rec))

    return JSONResponse(
        status_code=201,
        content={
            "run_id": run_id,
            "target_label": target_label,
            "stream_url": f"/api/runs/{run_id}/stream",
        },
    )


async def _execute_run_sync(run_rec: dict):
    async with _RUN_LOCK:
        if run_rec["_started"]:
            return
        run_rec["_started"] = True

    await _EXEC_SEM.acquire()
    run_id = run_rec["run_id"]
    _ACTIVE_RUN_IDS.add(run_id)
    run_rec["status"] = "running"
    handle: ManagedTargetHandle | None = None
    try:
        if run_rec["mode"] == "builtin":
            handle = await asyncio.to_thread(start_builtin_target, run_rec["target_id"], run_rec["version"])
            run_rec["_source_excerpt"] = handle.source_excerpt
            if handle.auth_token:
                run_rec["_secrets"].append(handle.auth_token)
        else:
            handle = ManagedTargetHandle(
                target_id="external",
                version="live",
                endpoint=run_rec["_external_endpoint"],
                auth_token=run_rec["_auth_token"],
                is_managed=False,
            )

        probes = await asyncio.to_thread(run_all_probes, handle)
        run_rec["probes"] = [p.to_dict() for p in probes]
        run_rec["scores"] = compute_scores(probes, mode=run_rec["mode"], target_id=run_rec["target_id"])
        run_rec["status"] = "completed"
    except Exception as exc:
        run_rec["status"] = "error"
        run_rec["error"] = str(exc)
    finally:
        try:
            if handle is not None:
                leaks = await asyncio.to_thread(handle.teardown)
                run_rec["teardown_leaks"] = len(leaks)
                if handle.is_managed:
                    run_rec["teardown_note"] = (
                        f"PGID {handle.pgid} 完整进程树已销毁，/proc 核验残留进程 = {len(leaks)}"
                    )
                else:
                    run_rec["teardown_note"] = "外部用户自有服务（遵循边界：ShipGate 绝不终止外部进程）"
            run_rec["finished_at"] = time.time()
        finally:
            _ACTIVE_RUN_IDS.discard(run_id)
            _EXEC_SEM.release()


@app.get("/api/runs/{run_id}")
async def get_run(run_id: str):
    if run_id not in _RUNS:
        return JSONResponse(status_code=404, content={"error": "Run not found."})
    return _public_run(_RUNS[run_id])


@app.get("/api/runs/{run_id}/stream")
async def stream_run(run_id: str, request: Request):
    """
    Live SSE stream of deterministic probes.
    Uses bounded queue and guaranteed try/finally PGID cleanup even on abrupt client disconnect (I4).
    """
    if run_id not in _RUNS:
        return JSONResponse(status_code=404, content={"error": "Run not found."})

    run_rec = _RUNS[run_id]

    async def event_generator():
        # If already completed, replay stored state cleanly
        if run_rec["status"] in ("completed", "error", "disconnected"):
            yield f"event: meta\ndata: {json.dumps({'run_id': run_id, 'target_label': run_rec['target_label'], 'replayed': True}, ensure_ascii=False)}\n\n"
            for p in run_rec["probes"]:
                yield f"event: probe\ndata: {json.dumps(p, ensure_ascii=False)}\n\n"
            yield f"event: complete\ndata: {json.dumps(_public_run(run_rec), ensure_ascii=False)}\n\n"
            return

        async with _RUN_LOCK:
            if run_rec["_started"]:
                yield f"event: error\ndata: {json.dumps({'error': 'Run stream is already active.'}, ensure_ascii=False)}\n\n"
                return
            run_rec["_started"] = True

        queue: asyncio.Queue = asyncio.Queue(maxsize=64)
        loop = asyncio.get_running_loop()
        handle_box: list[ManagedTargetHandle] = []
        disconnect_flag = {"dropped": False}

        async def _supervised_worker():
            """
            Single-owner lease task decoupled from SSE request cancellation scope (fixes D01 & D02).
            Acquires _EXEC_SEM strictly before starting target; ALWAYS tears down PGID and releases
            lease synchronously in finally, even if client disconnects after response headers.
            """
            await _EXEC_SEM.acquire()
            _ACTIVE_RUN_IDS.add(run_id)
            lease_released = False

            def _release_lease_once():
                nonlocal lease_released
                if not lease_released:
                    lease_released = True
                    _ACTIVE_RUN_IDS.discard(run_id)
                    _EXEC_SEM.release()

            try:
                if disconnect_flag["dropped"]:
                    run_rec["status"] = "disconnected"
                    return
                run_rec["status"] = "running"

                def _run_blocking():
                    handle: ManagedTargetHandle | None = None
                    try:
                        if run_rec["mode"] == "builtin":
                            handle = start_builtin_target(run_rec["target_id"], run_rec["version"])
                            run_rec["_source_excerpt"] = handle.source_excerpt
                            if handle.auth_token:
                                run_rec["_secrets"].append(handle.auth_token)
                        else:
                            handle = ManagedTargetHandle(
                                target_id="external",
                                version="live",
                                endpoint=run_rec["_external_endpoint"],
                                auth_token=run_rec["_auth_token"],
                                is_managed=False,
                            )
                        handle_box.append(handle)
                        if disconnect_flag["dropped"]:
                            run_rec["status"] = "disconnected"
                            return
                        loop.call_soon_threadsafe(
                            queue.put_nowait,
                            ("meta", {
                                "run_id": run_id,
                                "target_label": run_rec["target_label"],
                                "pinned_endpoint": f"{handle.endpoint.pinned_ip}:{handle.endpoint.port}{handle.endpoint.path}",
                                "managed_pgid": handle.pgid,
                            }),
                        )

                        def _on_probe(res: ProbeResult):
                            d = res.to_dict()
                            run_rec["probes"].append(d)
                            try:
                                loop.call_soon_threadsafe(queue.put_nowait, ("probe", d))
                            except asyncio.QueueFull:
                                pass

                        probes = run_all_probes(handle, on_probe=_on_probe)
                        if disconnect_flag["dropped"]:
                            run_rec["status"] = "disconnected"
                        else:
                            run_rec["scores"] = compute_scores(probes, mode=run_rec["mode"], target_id=run_rec["target_id"])
                            run_rec["status"] = "completed"
                    except Exception as exc:
                        if not disconnect_flag["dropped"]:
                            run_rec["status"] = "error"
                            run_rec["error"] = str(exc)
                            try:
                                loop.call_soon_threadsafe(queue.put_nowait, ("err", {"error": str(exc)}))
                            except asyncio.QueueFull:
                                pass
                    finally:
                        if handle is not None:
                            leaks = handle.teardown()
                            run_rec["teardown_leaks"] = len(leaks)
                            if handle.is_managed:
                                run_rec["teardown_note"] = (
                                    f"PGID {handle.pgid} 完整进程树已销毁，/proc 核验残留进程 = {len(leaks)}"
                                )
                            else:
                                run_rec["teardown_note"] = "外部用户自有服务（遵循边界：ShipGate 绝不终止外部进程）"
                        run_rec["finished_at"] = time.time()
                        try:
                            loop.call_soon_threadsafe(queue.put_nowait, ("done", None))
                        except asyncio.QueueFull:
                            pass

                await asyncio.to_thread(_run_blocking)
            finally:
                _release_lease_once()

        asyncio.create_task(_supervised_worker())
        try:
            while True:
                if await request.is_disconnected():
                    disconnect_flag["dropped"] = True
                    break
                try:
                    ev_type, payload = await asyncio.wait_for(queue.get(), timeout=0.4)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue

                if ev_type == "meta":
                    yield f"event: meta\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                elif ev_type == "probe":
                    yield f"event: probe\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                elif ev_type == "err":
                    yield f"event: error\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                elif ev_type == "done":
                    yield f"event: complete\ndata: {json.dumps(_public_run(run_rec), ensure_ascii=False)}\n\n"
                    break
        except asyncio.CancelledError:
            disconnect_flag["dropped"] = True
            raise
        finally:
            if disconnect_flag["dropped"] and handle_box:
                # Trigger immediate non-blocking teardown of managed target so worker exits promptly
                loop.run_in_executor(None, handle_box[0].teardown)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/runs/{run_id}/review")
async def review_run(run_id: str):
    """
    Trigger real gpt-6-luna Dual-Lens review grounded in deterministic probe evidence.
    Uses singleflight in-flight coalescing per run_id + global LLM concurrency semaphore so
    concurrent clicks never trigger duplicate paid LLM calls or mutate deterministic scores.
    """
    global _LLM_CALL_COUNT
    if run_id not in _RUNS:
        return JSONResponse(status_code=404, content={"error": "Run not found."})
    run_rec = _RUNS[run_id]
    if run_rec["status"] != "completed" or not run_rec.get("scores"):
        return JSONResponse(
            status_code=409,
            content={"error": "Dual-lens review requires a completed probe run with deterministic evidence."},
        )

    async with _REVIEW_LOCK:
        if run_rec.get("llm_review"):
            cached = dict(run_rec["llm_review"])
            cached["cached"] = True
            cached["coalesced"] = False
            return JSONResponse(status_code=200, content=cached)

        existing_task = _REVIEW_INFLIGHT.get(run_id)
        coalesced = existing_task is not None
        if existing_task is None:
            async def _invoke_once():
                global _LLM_CALL_COUNT
                try:
                    async with _LLM_SEM:
                        _LLM_CALL_COUNT += 1
                        res = await asyncio.to_thread(
                            run_dual_lens_review,
                            run_rec["target_label"],
                            run_rec["probes"],
                            run_rec["scores"],
                            run_rec.get("_source_excerpt", ""),
                            run_rec.get("_secrets", []),
                        )
                        run_rec["llm_review"] = res
                        return res
                finally:
                    async with _REVIEW_LOCK:
                        if _REVIEW_INFLIGHT.get(run_id) is asyncio.current_task():
                            _REVIEW_INFLIGHT.pop(run_id, None)

            existing_task = asyncio.create_task(_invoke_once())
            _REVIEW_INFLIGHT[run_id] = existing_task

    try:
        result = await asyncio.shield(existing_task)
        out = dict(result)
        out["cached"] = False
        out["coalesced"] = coalesced
        return JSONResponse(status_code=200, content=out)
    except Exception as exc:
        return JSONResponse(
            status_code=502,
            content={"error": f"LLM dual-lens review failed (deterministic probe results unaffected): {exc}"},
        )


@app.get("/api/runs/{run_id}/report.md")
async def export_report(run_id: str, compare_to: str | None = None):
    if run_id not in _RUNS:
        return JSONResponse(status_code=404, content={"error": "Run not found."})
    run_rec = _RUNS[run_id]
    if run_rec["status"] != "completed" or not run_rec.get("scores"):
        return JSONResponse(
            status_code=409,
            content={"error": "Report export requires a completed probe run."},
        )
    if compare_to is not None:
        if not isinstance(compare_to, str) or compare_to not in _RUNS:
            return JSONResponse(
                status_code=400,
                content={"error": f"Unknown or evicted compare_to run_id: {compare_to}"},
            )
        before_run = _RUNS[compare_to]
    else:
        before_id = run_rec.get("compare_to")
        before_run = _RUNS.get(before_id) if before_id else None
    md = render_markdown_report(run_rec, before_run=before_run)
    return PlainTextResponse(
        md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="shipgate_{run_id}.md"'},
    )


@app.post("/api/static-scan")
async def static_scan(request: Request):
    """Pure static pre-check on pasted MCP code snippets — NEVER executes user code."""
    data, err_resp = await _read_json_object(request)
    if err_resp is not None:
        return err_resp

    code = data.get("code", "")
    try:
        result = scan_code_snippet(code)
        return JSONResponse(status_code=200, content=result)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})
