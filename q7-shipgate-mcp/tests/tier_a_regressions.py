#!/usr/bin/env python3
"""
Real-wire Tier A regression suite for ShipGate MCP.
Verifies:
  R1 (D6): Managed target subprocess /proc/<pid>/environ strips all parent secrets.
  R2 (D3): Explicit capability_profile distinguishes not_applicable vs unverified & constrains PARTIAL_PASS overall (<4.0).
  R3 (D3): Queued run capacity cap (MAX_QUEUED_RUNS=4 -> 429) & queue recovery after SSE drain.
  R4 (D4): Concurrent POST /api/runs/{id}/review triggers strictly 1 real gpt-6-luna call (Singleflight).
  R5 (D2): Strict HTTP/1.1 chunked framing (valid trailers vs malformed hex/truncated/missing-CRLF) & static PARSE_ERROR.
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from shipgate.target_manager import start_builtin_target

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080").rstrip("/")


def req(path: str, method: str = "GET", data=None, timeout: int = 60):
    hdrs = {}
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    r = urllib.request.Request(BASE + path, data=body, headers=hdrs, method=method)
    try:
        resp = urllib.request.urlopen(r, timeout=timeout)
    except urllib.error.HTTPError as exc:
        resp = exc
    with resp:
        raw = resp.read().decode("utf-8", "replace")
        try:
            return resp.status, json.loads(raw)
        except ValueError:
            return resp.status, raw


class ChunkFixtureHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        cl = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(cl)
        if len(raw) > 131072:
            body = json.dumps({"error": "too large"}).encode("utf-8")
            self.send_response(413)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True
            return
        try:
            payload = json.loads(raw)
        except Exception:
            payload = None
        if (
            not isinstance(payload, dict)
            or isinstance(payload.get("id"), bool)
            or not isinstance(payload.get("params"), dict)
        ):
            body = json.dumps({"error": "invalid request"}).encode("utf-8")
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True
            return
        method = payload.get("method")
        if method == "initialize":
            res_obj = {"protocolVersion": "2024-11-05", "serverInfo": {"name": "chunk-test", "version": "1"}, "capabilities": {"tools": {}}}
        else:
            res_obj = {"tools": []}
        body = json.dumps({"jsonrpc": "2.0", "id": payload.get("id", 1), "result": res_obj}).encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.end_headers()

        mode = self.server.chunk_mode
        if mode == "valid_trailer":
            self.wfile.write(f"{len(body):x};ext=1\r\n".encode() + body + b"\r\n0\r\nX-Trailer: ok\r\n\r\n")
        elif mode == "bad_hex":
            self.wfile.write(b"ZZ\r\n" + body + b"\r\n0\r\n\r\n")
        elif mode == "truncated":
            self.wfile.write(f"{len(body) + 50:x}\r\n".encode() + body)
        elif mode == "missing_final_crlf":
            self.wfile.write(f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n")
        self.close_connection = True


class ChunkServer:
    def __init__(self, chunk_mode: str):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), ChunkFixtureHandler)
        self.srv.daemon_threads = True
        self.srv.chunk_mode = chunk_mode
        self.th = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/mcp"

    def __enter__(self):
        self.th.start()
        return self

    def __exit__(self, *args):
        self.srv.shutdown()
        self.srv.server_close()
        self.th.join(timeout=3)


def test_r1_minimal_env():
    # Ensure parent definitely has a canary secret in env while spawning managed target
    os.environ["SHIPGATE_PARENT_SECRET_CANARY"] = "top_secret_canary_value_42"
    handle = start_builtin_target("toolbox", "v2")
    try:
        raw_env = Path(f"/proc/{handle.proc.pid}/environ").read_bytes().decode("utf-8", "replace")
        env_map = {}
        for entry in raw_env.split("\x00"):
            if "=" in entry:
                k, v = entry.split("=", 1)
                env_map[k] = v
        assert "OPENAI_API_KEY" not in env_map, f"OPENAI_API_KEY leaked into target env: {list(env_map)}"
        assert "OPENAI_API_BASE" not in env_map, f"OPENAI_API_BASE leaked into target env: {list(env_map)}"
        assert "SHIPGATE_PARENT_SECRET_CANARY" not in env_map, "Parent secret canary leaked into target env!"
        assert env_map.get("PYTHONUNBUFFERED") == "1"
        assert env_map.get("TMPDIR") == str(handle.temp_root)
    finally:
        leaks = handle.teardown()
        os.environ.pop("SHIPGATE_PARENT_SECRET_CANARY", None)
    assert len(leaks) == 0, f"Leaked processes after R1 teardown: {leaks}"
    print("[PASS] R1 (D6) Managed target /proc/environ strips OPENAI_API_KEY & parent secrets (0 leaks)")


def test_r2_capability_profile_and_coverage():
    st, tb = req("/api/runs", "POST", {"mode": "builtin", "target_id": "toolbox", "version": "v2", "sync": True})
    assert st == 200
    sc = tb["scores"]
    assert sc["gate_verdict"] == "SHIP_READY" and sc["overall"] == 5.0
    assert sc["capability_profile"]["profile_name"] == "builtin_fs_url"
    assert sc["not_applicable_count"] == 2 and sc["unverified_count"] == 0 and sc["profile_coverage_ratio"] == 1.0

    with ChunkServer("valid_trailer") as srv:
        st, ext = req("/api/runs", "POST", {"mode": "external", "endpoint_url": srv.url, "sync": True})
        assert st == 200
        esc = ext["scores"]
        assert esc["gate_verdict"] == "PARTIAL_PASS", esc
        assert esc["capability_profile"]["profile_name"] == "external_unknown_profile"
        assert esc["unverified_count"] > 0 and esc["executed_score"] == 5.0
        assert esc["overall"] < 4.0, f"Expected coverage-constrained overall < 4.0, got {esc['overall']}"
    print(f"[PASS] R2 (D3) Capability profile & honest coverage score (builtin=5.0/100%, external PARTIAL_PASS overall={esc['overall']}/exec={esc['executed_score']})")


def test_r3_queued_cap():
    _, h0 = req("/healthz")
    existing_q = h0.get("queued_runs", 0)
    to_create = max(0, 4 - existing_q)
    created = []
    for _ in range(to_create):
        st, b = req("/api/runs", "POST", {"mode": "builtin", "target_id": "toolbox", "version": "v2", "sync": False})
        assert st == 201, f"Expected 201 filling queue, got {st}: {b}"
        created.append(b["run_id"])
    st_over, b_over = req("/api/runs", "POST", {"mode": "builtin", "target_id": "toolbox", "version": "v2", "sync": False})
    assert st_over == 429, f"Expected 429 when queued runs hit cap 4, got {st_over}: {b_over}"
    # Drain created queued runs via SSE so server returns clean
    for rid in created:
        st_s, txt = req(f"/api/runs/{rid}/stream", "GET", timeout=30)
        assert st_s == 200 and "event: complete" in str(txt)
    _, h1 = req("/healthz")
    assert h1["active_runs"] == 0, h1
    print(f"[PASS] R3 (D3) Queued cap enforced (429 at >4 pending) & drained cleanly (queued={h1['queued_runs']}, active=0)")


def test_r4_llm_singleflight():
    st, r = req("/api/runs", "POST", {"mode": "builtin", "target_id": "toolbox", "version": "v1", "sync": True})
    assert st == 200
    rid = r["run_id"]
    _, h_before = req("/healthz")
    calls_before = h_before["llm_calls"]

    def _call_review(_):
        return req(f"/api/runs/{rid}/review", "POST", {}, timeout=60)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(_call_review, i) for i in range(2)]
        outs = [f.result(timeout=60) for f in futs]

    _, h_after = req("/healthz")
    calls_after = h_after["llm_calls"]
    assert all(code == 200 for code, _ in outs), outs
    assert (calls_after - calls_before) == 1, f"Expected strictly 1 LLM call, got {calls_after - calls_before}"
    coalesced_flags = [body.get("coalesced") for _, body in outs]
    cached_flags = [body.get("cached") for _, body in outs]
    assert (True in coalesced_flags) or (True in cached_flags), (coalesced_flags, cached_flags)
    assert outs[0][1]["review"] == outs[1][1]["review"]
    print(f"[PASS] R4 (D4) Real gpt-6-luna Singleflight coalescing (2 concurrent requests -> 1 paid call, delta={calls_after - calls_before})")


def test_r5_chunked_and_static_parse_error():
    for bad_mode in ("bad_hex", "truncated", "missing_final_crlf"):
        with ChunkServer(bad_mode) as srv:
            st, body = req("/api/runs", "POST", {"mode": "external", "endpoint_url": srv.url, "sync": True})
            assert st == 200 and body["status"] == "completed", (bad_mode, st, body)
            p01 = body["probes"][0]
            assert p01["status"] == "FAIL", (bad_mode, p01)
            assert "malformed chunked" in p01["assertion_detail"].lower(), (bad_mode, p01)

    st, bad_py = req("/api/static-scan", "POST", {"code": "def broken(:\n  @@@\n"})
    assert st == 200 and bad_py["verdict"] == "PARSE_ERROR" and bad_py["parse_status"] == "parse_error_unrecognized", bad_py

    st, ok_js = req("/api/static-scan", "POST", {"code": "const mcpTool = async (args) => { return { ok: true }; };\n"})
    assert st == 200 and ok_js["verdict"] == "CLEAN_STATIC" and ok_js["parse_status"] == "js_ts_regex_only", ok_js
    print("[PASS] R5 (D2) Strict chunked framing (valid trailers + 3 malformed modes) & static PARSE_ERROR vs JS/TS clean")


def main():
    test_r1_minimal_env()
    test_r2_capability_profile_and_coverage()
    test_r3_queued_cap()
    test_r4_llm_singleflight()
    test_r5_chunked_and_static_parse_error()
    print("TIER-A REGRESSIONS: 5 PASS / 0 FAIL")
    return 0


if __name__ == "__main__":
    sys.exit(main())
