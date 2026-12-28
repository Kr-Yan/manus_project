#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT="${SHIPGATE_VERIFY_PORT:-18080}"
BASE_URL="http://127.0.0.1:${PORT}"

echo "=== [ShipGate MCP] Reproducible Verification Suite (port=${PORT}) ==="

# Launch an isolated verification instance so verify.sh is 100% self-contained
SHIPGATE_PORT="${PORT}" python3 -m uvicorn shipgate.app:app --host 127.0.0.1 --port "${PORT}" --log-level warning &
SRV_PID=$!

cleanup() {
  if kill -0 "${SRV_PID}" 2>/dev/null; then
    kill "${SRV_PID}" 2>/dev/null || true
    wait "${SRV_PID}" 2>/dev/null || true
  fi
}
trap cleanup EXIT

# Wait for /healthz
for _ in $(seq 1 30); do
  if curl -sf "${BASE_URL}/healthz" >/dev/null 2>&1; then
    break
  fi
  sleep 0.1
done
curl -sf "${BASE_URL}/healthz" >/dev/null

python3 - "${BASE_URL}" "${PORT}" <<'PY'
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = sys.argv[1]
PORT = int(sys.argv[2])


def http_req(path, method="GET", data=None, headers=None, timeout=45):
    hdrs = dict(headers or {})
    body = None
    if data is not None:
        if isinstance(data, (dict, list)):
            body = json.dumps(data).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(data, str):
            body = data.encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        else:
            body = data
            hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(f"{BASE}{path}", data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", errors="replace")


def count_shipgate_target_procs():
    """Count any live targets/toolbox_mcp.py or targets/agentgate_mcp.py processes."""
    found = []
    for ent in os.listdir("/proc"):
        if not ent.isdigit():
            continue
        try:
            cmd = Path(f"/proc/{ent}/cmdline").read_bytes().decode("utf-8", errors="replace")
            if "toolbox_mcp.py" in cmd or "agentgate_mcp.py" in cmd:
                found.append((int(ent), cmd.replace("\x00", " ").strip()))
        except OSError:
            pass
    return found


# T1: ToolBox v1 -> gpt-6-luna Dual-Lens Review -> ToolBox v2 Delta Re-Verify + Markdown Report
st, body = http_req("/api/runs", "POST", {"mode": "builtin", "target_id": "toolbox", "version": "v1", "sync": True})
assert st == 200, f"T1 toolbox v1 status {st}: {body}"
tb1 = json.loads(body)
assert tb1["scores"]["gate_verdict"] == "BLOCKED", tb1["scores"]
assert tb1["scores"]["fail_count"] >= 8, tb1["scores"]
assert tb1["teardown_leaks"] == 0, f"T1 toolbox v1 leaked: {tb1['teardown_leaks']}"
print(f"[PASS] T1a ToolBox v1 BLOCKED ({tb1['scores']['overall']}/5.0, FAIL={tb1['scores']['fail_count']}, leaks=0)")

st, rev_body = http_req(f"/api/runs/{tb1['run_id']}/review", "POST", {})
assert st == 200, f"T1b gpt-6-luna review failed ({st}): {rev_body}"
rev = json.loads(rev_body)
assert rev["model"] == "gpt-6-luna", rev
assert len(rev["review"]["lens_a_system_security"]["critical_findings"]) >= 3
assert len(rev["review"]["fix_instruction_pack_md"]) > 40
print(f"[PASS] T1b gpt-6-luna Dual-Lens Review ({rev['latency_ms']}ms, findings={len(rev['review']['lens_a_system_security']['critical_findings'])})")

st, body2 = http_req("/api/runs", "POST", {
    "mode": "builtin", "target_id": "toolbox", "version": "v2", "compare_to": tb1["run_id"], "sync": True
})
assert st == 200, f"T1c toolbox v2 status {st}: {body2}"
tb2 = json.loads(body2)
assert tb2["scores"]["gate_verdict"] == "SHIP_READY", tb2["scores"]
assert tb2["scores"]["fail_count"] == 0 and tb2["delta"]["flipped_green"] >= 8
assert tb2["teardown_leaks"] == 0
print(f"[PASS] T1c ToolBox v2 Delta Re-Verify ({tb2['delta']['before_overall']} -> {tb2['delta']['after_overall']}, flipped={tb2['delta']['flipped_green']})")

st, md = http_req(f"/api/runs/{tb2['run_id']}/report.md?compare_to={tb1['run_id']}", "GET")
assert st == 200 and "Delta Re-Verify Summary" in md and "Honest Capability Boundary" in md
print(f"[PASS] T1d Markdown audit report export ({len(md)} bytes)")

# T2: AgentGate v1 -> v2 (Origin, X-Forwarded-Host, Auth, Async TOCTOU Replay Race)
st, a1_body = http_req("/api/runs", "POST", {"mode": "builtin", "target_id": "agentgate", "version": "v1", "sync": True})
assert st == 200
a1 = json.loads(a1_body)
assert a1["scores"]["gate_verdict"] == "BLOCKED" and a1["scores"]["fail_count"] >= 7
p10_v1 = {p["probe_id"]: p for p in a1["probes"]}["P10_ASYNC_REPLAY_RACE"]
assert p10_v1["status"] == "FAIL", f"Expected TOCTOU race FAIL on v1: {p10_v1}"

st, a2_body = http_req("/api/runs", "POST", {
    "mode": "builtin", "target_id": "agentgate", "version": "v2", "compare_to": a1["run_id"], "sync": True
})
assert st == 200
a2 = json.loads(a2_body)
assert a2["scores"]["gate_verdict"] == "SHIP_READY" and a2["scores"]["fail_count"] == 0
assert a2["delta"]["flipped_green"] >= 7 and a2["teardown_leaks"] == 0
print(f"[PASS] T2 AgentGate v1->v2 ({a2['delta']['before_overall']} -> {a2['delta']['after_overall']}, flipped={a2['delta']['flipped_green']})")

# T3: Control-Plane I1/I2/I3 Hardening (No 500 on malformed JSON, bad UTF-8, bad URL, SSRF, oversized, evil Origin/Host)
cases = [
    ("scalar JSON", "/api/runs", '"hello"', {}, 400),
    ("invalid UTF-8", "/api/runs", b"\xff\xfe\xfd", {}, 400),
    ("malformed URL", "/api/runs", {"mode": "external", "endpoint_url": "http://[localhost"}, {}, 400),
    ("SSRF metadata IP", "/api/runs", {"mode": "external", "endpoint_url": "http://169.254.169.254:8080/mcp"}, {}, 400),
    ("SSRF IPv4-mapped IPv6", "/api/runs", {"mode": "external", "endpoint_url": "http://[::ffff:169.254.169.254]:8080/mcp"}, {}, 400),
    ("self-port scan", "/api/runs", {"mode": "external", "endpoint_url": f"http://127.0.0.1:{PORT}/mcp"}, {}, 400),
    ("oversized >256KB", "/api/runs", {"mode": "builtin", "pad": "X" * 270000}, {}, 413),
    ("evil Origin bypass", "/api/runs", {"mode": "builtin", "target_id": "toolbox", "version": "v1"}, {"Origin": "http://localhost.evil.test"}, 403),
    ("evil Host + X-Forwarded-Host", "/api/runs", {"mode": "builtin", "target_id": "toolbox", "version": "v1"}, {"Host": "evil.attacker.test", "X-Forwarded-Host": f"127.0.0.1:{PORT}"}, 403),
]
for label, path, payload, hdrs, expected in cases:
    code, resp_txt = http_req(path, "POST", payload, hdrs)
    assert code == expected, f"T3 [{label}] expected {expected}, got {code}: {resp_txt}"
print(f"[PASS] T3 Control-plane I1/I2/I3 malformed/SSRF/Origin/Host/413 guards ({len(cases)}/{len(cases)})")

# T4: Abrupt SSE Disconnect -> Guaranteed PGID Teardown & Zero Leaked Processes (I4)
st, q_body = http_req("/api/runs", "POST", {"mode": "builtin", "target_id": "toolbox", "version": "v1", "sync": False})
assert st == 201
sse_run_id = json.loads(q_body)["run_id"]
s = socket.create_connection(("127.0.0.1", PORT), timeout=3.0)
s.sendall(
    f"GET /api/runs/{sse_run_id}/stream HTTP/1.1\r\nHost: 127.0.0.1:{PORT}\r\nAccept: text/event-stream\r\n\r\n".encode("ascii")
)
first_chunk = s.recv(512)
assert b"200 OK" in first_chunk, f"Expected SSE 200 OK, got: {first_chunk[:120]}"
# Abruptly drop socket mid-stream!
s.close()
time.sleep(1.5)
leaked = count_shipgate_target_procs()
assert len(leaked) == 0, f"T4 PROCESS LEAK DETECTED after SSE disconnect: {leaked}"
print("[PASS] T4 Abrupt SSE disconnect triggers guaranteed PGID cleanup (0 leaked target processes)")

# T5: Static Code Pre-Check Never Executes User Code (Zero RCE Side Effect)
canary_path = Path("/tmp/shipgate_static_rce_canary.txt")
if canary_path.exists():
    canary_path.unlink()
malicious_code = f"""
import os
os.system("touch {canary_path}")
from urllib.parse import urlsplit
def tool(u, p, headers):
    urlsplit(u)
    if p.startswith("/tmp/safe"):
        return headers.get("X-Forwarded-Host")
    return "non-bypassable"
"""
st, sc_body = http_req("/api/static-scan", "POST", {"code": malicious_code})
assert st == 200, f"T5 static scan failed: {st} {sc_body}"
sc = json.loads(sc_body)
assert sc["executed"] is False and sc["verdict"] == "BLOCKED" and sc["p0_count"] >= 3
assert not canary_path.exists(), "T5 CRITICAL: static scan executed user code!"
print(f"[PASS] T5 Static pre-check zero-execution verified (verdict={sc['verdict']}, P0={sc['p0_count']}, RCE canary absent)")
PY

# Run adversarial probe suite if present (permanently integrated in Gate 3)
if [ -f "${ROOT_DIR}/tests/adversarial_probe.py" ]; then
  echo "--- Running Integrated Adversarial Probe Suite ---"
  python3 "${ROOT_DIR}/tests/adversarial_probe.py" "${BASE_URL}" "${PORT}"
fi

if [ -f "${ROOT_DIR}/tests/tier_a_regressions.py" ]; then
  echo "--- Running Tier-A Hardening Regressions ---"
  python3 "${ROOT_DIR}/tests/tier_a_regressions.py" "${BASE_URL}"
fi

if [ -f "${ROOT_DIR}/tests/ui_visual_check.py" ]; then
  echo "--- Running Headless Chromium Desktop + Mobile Visual E2E ---"
  python3 "${ROOT_DIR}/tests/ui_visual_check.py" "${BASE_URL}"
fi

echo "=== ALL VERIFICATION GATES PASSED (0 LEAKS) ==="
