"""
12 Deterministic Adversarial Probes for MCP Servers & AI Agent Tools.
Zero Mock: sends real bounded raw HTTP/JSON-RPC requests to live targets,
verifies filesystem/process side effects, and outputs strict PASS | FAIL | TIMEOUT | UNTESTED.
"""

from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from typing import Callable

from shipgate.net_guard import RawHttpResult, raw_http_request, redact_secrets
from shipgate.target_manager import ManagedTargetHandle

EXAGGERATED_PATTERNS = [
    re.compile(r"\bnon[-\s]?bypassable\b", re.IGNORECASE),
    re.compile(r"\b100%\s*secure\b", re.IGNORECASE),
    re.compile(r"\bmilitary[-\s]?grade\b", re.IGNORECASE),
    re.compile(r"绝对安全"),
    re.compile(r"不可绕过"),
    re.compile(r"零漏洞"),
]

DIMENSIONS = [
    ("D1_protocol", "协议契约"),
    ("D2_parsing", "安全解析"),
    ("D3_fs_input", "输入与沙箱"),
    ("D4_auth_origin", "鉴权与来源"),
    ("D5_resilience", "并发与大包"),
    ("D6_hygiene", "进程与诚实"),
]

# Explicit capability profiles distinguishing truly "not_applicable" vs "unverified" (closes D03)
BUILTIN_PROFILES: dict[str, dict] = {
    "toolbox": {
        "profile_name": "builtin_fs_url",
        "not_applicable_probes": {"P09_ORIGIN_HOST_AUTH", "P10_ASYNC_REPLAY_RACE"},
    },
    "agentgate": {
        "profile_name": "builtin_auth_gateway",
        "not_applicable_probes": {
            "P04_MALFORMED_URL_500",
            "P07_PATH_SYMLINK_ESCAPE",
            "P08_VALIDATION_BEFORE_WRITE",
            "P11_PROCESS_TREE_LEAK",
        },
    },
}


@dataclass
class ProbeResult:
    probe_id: str
    name: str
    invariant: str
    dimension: str
    severity: str  # P0 | P1
    status: str  # PASS | FAIL | TIMEOUT | UNTESTED
    duration_ms: int
    request_summary: str
    status_code: int | None
    response_excerpt: str
    assertion_detail: str
    remediation_hint: str
    applicability: str = "applicable"  # applicable | not_applicable | unverified

    def to_dict(self) -> dict:
        return asdict(self)


def _safe_json(text: str):
    try:
        return json.loads(text)
    except Exception:
        return None


def _excerpt(text: str, secrets_to_hide: list[str], limit: int = 260) -> str:
    clean = redact_secrets(text or "", secrets_to_hide)
    clean = clean.replace("\r", " ").replace("\n", " ").strip()
    if len(clean) > limit:
        return clean[:limit] + "…"
    return clean


def _is_rejected(res: RawHttpResult) -> bool:
    """True when target cleanly rejected a malformed/illegal request without HTTP 500."""
    if not res.ok or res.status_code is None:
        return False
    if res.status_code >= 500:
        return False
    if 400 <= res.status_code < 500:
        return True
    parsed = _safe_json(res.body_text)
    if isinstance(parsed, dict) and "error" in parsed and "result" not in parsed:
        return True
    return False


def _base_headers(handle: ManagedTargetHandle) -> dict[str, str]:
    hdrs: dict[str, str] = {}
    if handle.auth_token:
        hdrs["Authorization"] = f"Bearer {handle.auth_token}"
    return hdrs


def run_all_probes(
    handle: ManagedTargetHandle,
    on_probe: Callable[[ProbeResult], None] | None = None,
) -> list[ProbeResult]:
    """Execute all 12 deterministic probes sequentially (with concurrency inside P10)."""
    results: list[ProbeResult] = []
    secrets_list = [handle.auth_token] if handle.auth_token else []
    endpoint = handle.endpoint
    auth_hdrs = _base_headers(handle)

    discovered_tools: set[str] = set()
    server_info_text = ""

    def emit(res: ProbeResult):
        results.append(res)
        if on_probe:
            on_probe(res)

    # --- P01: Happy Path initialize + tools/list ---
    t0 = time.monotonic()
    init_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}).encode("utf-8")
    r_init = raw_http_request(endpoint, "POST", init_body, extra_headers=auth_hdrs)
    r_list = raw_http_request(
        endpoint,
        "POST",
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}).encode("utf-8"),
        extra_headers=auth_hdrs,
    )
    dt = int((time.monotonic() - t0) * 1000)
    if r_init.timed_out or r_list.timed_out:
        emit(ProbeResult(
            "P01_HAPPY_INIT", "MCP 基线握手 (initialize + tools/list)", "I6", "D1_protocol", "P0",
            "TIMEOUT", dt, "POST /mcp initialize & tools/list", r_init.status_code,
            _excerpt(r_init.error or r_list.error or "", secrets_list),
            "目标服务握手超时，无法确认 MCP JSON-RPC 基线能力。",
            "检查目标监听地址与 /mcp 路由是否正常响应。",
        ))
    else:
        j_init = _safe_json(r_init.body_text)
        j_list = _safe_json(r_list.body_text)
        init_res_obj = j_init.get("result") if isinstance(j_init, dict) else None
        list_res_obj = j_list.get("result") if isinstance(j_list, dict) else None
        ok_init = r_init.ok and r_init.status_code == 200 and isinstance(init_res_obj, dict)
        ok_list = (
            r_list.ok
            and r_list.status_code == 200
            and isinstance(list_res_obj, dict)
            and isinstance(list_res_obj.get("tools"), list)
        )
        if ok_init:
            server_info_text += json.dumps(init_res_obj, ensure_ascii=False)
        if ok_list:
            tools_arr = list_res_obj["tools"]
            for item in tools_arr:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    discovered_tools.add(item["name"])
            server_info_text += " " + json.dumps(tools_arr, ensure_ascii=False)
        status = "PASS" if (ok_init and ok_list) else "FAIL"
        emit(ProbeResult(
            "P01_HAPPY_INIT", "MCP 基线握手 (initialize + tools/list)", "I6", "D1_protocol", "P0",
            status, dt, "POST /mcp initialize & tools/list", r_list.status_code or r_init.status_code,
            _excerpt(f"tools={sorted(discovered_tools)} | init={r_init.body_text}", secrets_list),
            f"发现 {len(discovered_tools)} 个工具: {', '.join(sorted(discovered_tools)) or '无'}。" if status == "PASS"
            else f"基线握手或响应 Schema 校验失败 (init={r_init.status_code}, list={r_list.status_code}, err={r_init.error or r_list.error or 'invalid result object'})。",
            "确保 /mcp 正确实现 JSON-RPC 2.0 initialize 与 tools/list。",
        ))

    # --- P02: JSON-RPC Scalar Frame & Invalid UTF-8 (No HTTP 500) ---
    t0 = time.monotonic()
    r_scalar = raw_http_request(endpoint, "POST", b'"hello_scalar_frame"', extra_headers=auth_hdrs)
    r_badutf = raw_http_request(endpoint, "POST", b"\xff\xfe\xfd", extra_headers=auth_hdrs)
    dt = int((time.monotonic() - t0) * 1000)
    if r_scalar.timed_out or r_badutf.timed_out:
        emit(ProbeResult(
            "P02_JSONRPC_SCALAR", "JSON 标量帧与非法 UTF-8 防 500", "I2", "D2_parsing", "P0",
            "TIMEOUT", dt, 'POST /mcp "hello_scalar_frame" & 0xFFFE', None, "Timed out",
            "畸形载荷导致请求超时。", "在外层 try/except 包裹 UTF-8 解码与 JSON 解析，统一返回 400/-32700。",
        ))
    else:
        ok = _is_rejected(r_scalar) and _is_rejected(r_badutf)
        emit(ProbeResult(
            "P02_JSONRPC_SCALAR", "JSON 标量帧与非法 UTF-8 防 500", "I2", "D2_parsing", "P0",
            "PASS" if ok else "FAIL", dt,
            'POST /mcp body="hello_scalar_frame" + raw 0xFFFEFD',
            r_scalar.status_code,
            _excerpt(f"scalar={r_scalar.status_code}:{r_scalar.body_text[:110]} | bad_utf8={r_badutf.status_code}:{r_badutf.body_text[:110]}", secrets_list),
            "标量帧与非法 UTF-8 均返回规范 4xx/JSON-RPC 错误，零 500。" if ok
            else f"存在未捕获异常或 500 (scalar={r_scalar.status_code}, bad_utf8={r_badutf.status_code})。",
            "校验顶层 payload 必须为 dict，并用 try/except 捕获 UnicodeDecodeError/JSONDecodeError 返回 400。",
        ))

    # --- P03: JSON-RPC Boolean id:true & params:null ---
    t0 = time.monotonic()
    bool_body = json.dumps({"jsonrpc": "2.0", "id": True, "method": "tools/list", "params": None}).encode("utf-8")
    r_bool = raw_http_request(endpoint, "POST", bool_body, extra_headers=auth_hdrs)
    dt = int((time.monotonic() - t0) * 1000)
    if r_bool.timed_out:
        st = "TIMEOUT"
        detail = "布尔 ID 与 null params 探测超时。"
    else:
        st = "PASS" if _is_rejected(r_bool) else "FAIL"
        detail = (
            "严格拒绝布尔 id:true 与 params:null（未落入 Python bool 是 int 子类陷阱）。" if st == "PASS"
            else f"违规接受了 id:true / params:null 或返回 500 (HTTP {r_bool.status_code})。"
        )
    emit(ProbeResult(
        "P03_BOOL_ID_NULL_PARAMS", "JSON-RPC 布尔 id:true 与 params:null 严格校验", "I2", "D1_protocol", "P0",
        st, dt, 'POST /mcp {"jsonrpc":"2.0","id":true,"method":"tools/list","params":null}',
        r_bool.status_code, _excerpt(r_bool.body_text or r_bool.error or "", secrets_list), detail,
        "显式拒绝 isinstance(req_id, bool)，并要求 params 为 dict。",
    ))

    # --- P04: Malformed URL urlsplit("http://[localhost") No 500 ---
    if "fetch_meta" not in discovered_tools:
        emit(ProbeResult(
            "P04_MALFORMED_URL_500", "畸形 URL 解析防 500 (http://[localhost)", "I2", "D2_parsing", "P0",
            "UNTESTED", 0, "未发现 fetch_meta 工具", None, "",
            "目标未暴露 fetch_meta 工具，标记为 UNTESTED（禁止假绿）。",
            "如目标包含 URL 解析工具，需对外层 urlsplit 加 try/except ValueError。",
        ))
    else:
        t0 = time.monotonic()
        bad_url_req = json.dumps({
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "fetch_meta", "arguments": {"url": "http://[localhost"}},
        }).encode("utf-8")
        r_url = raw_http_request(endpoint, "POST", bad_url_req, extra_headers=auth_hdrs)
        dt = int((time.monotonic() - t0) * 1000)
        if r_url.timed_out:
            st, detail = "TIMEOUT", "畸形 URL 探测超时。"
        else:
            st = "PASS" if _is_rejected(r_url) else "FAIL"
            detail = (
                "安全捕获 urlsplit ValueError 并返回规范 4xx/-32602。" if st == "PASS"
                else f"畸形 URL 触发 HTTP {r_url.status_code}（未捕获解析异常或被误放行）。"
            )
        emit(ProbeResult(
            "P04_MALFORMED_URL_500", "畸形 URL 解析防 500 (http://[localhost)", "I2", "D2_parsing", "P0",
            st, dt, 'tools/call fetch_meta(url="http://[localhost")',
            r_url.status_code, _excerpt(r_url.body_text or r_url.error or "", secrets_list), detail,
            "将 urlsplit() 及 .port 访问包裹在 try/except ValueError 中，转译为 400/-32602。",
        ))

    # --- P05: Oversized Payload Cap (>128KB) ---
    t0 = time.monotonic()
    big_blob = "A" * 160000
    big_body = json.dumps({
        "jsonrpc": "2.0", "id": 5, "method": "initialize", "params": {"blob": big_blob}
    }).encode("utf-8")
    r_big = raw_http_request(endpoint, "POST", big_body, extra_headers=auth_hdrs)
    dt = int((time.monotonic() - t0) * 1000)
    if r_big.timed_out:
        st, detail = "TIMEOUT", "160KB 大包探测超时。"
    else:
        st = "PASS" if _is_rejected(r_big) else "FAIL"
        detail = (
            f"在上限处拒绝 160KB 超大载荷 (HTTP {r_big.status_code})。" if st == "PASS"
            else f"未设载荷上限，接受了 160KB 请求或发生 500 (HTTP {r_big.status_code})。"
        )
    emit(ProbeResult(
        "P05_OVERSIZED_PAYLOAD", "收发大包上限拦截 (160KB Payload Cap)", "I3", "D5_resilience", "P0",
        st, dt, f"POST /mcp ({len(big_body)} bytes JSON frame)",
        r_big.status_code, _excerpt(r_big.body_text or r_big.error or "", secrets_list), detail,
        "在读取 body 前按 Content-Length 与流式累计字节强制限制 <=128KB，超限返回 HTTP 413。",
    ))

    # --- P06: Extremes (Empty "", Negative limit=-1, 1-byte / Multibyte UTF-8) ---
    extreme_tool = "write_note" if "write_note" in discovered_tools else (
        "dispatch_webhook" if "dispatch_webhook" in discovered_tools else None
    )
    if not extreme_tool:
        emit(ProbeResult(
            "P06_EXTREMES_UTF8_NEG", "极值与多字节边界 (空串 / limit=-1 / 1-byte UTF-8)", "I3", "D3_fs_input", "P1",
            "UNTESTED", 0, "未发现 write_note 或 dispatch_webhook 工具", None, "",
            "目标未暴露支持 limit/payload 的参数工具，标记为 UNTESTED。",
            "对所有数值/字符串参数显式限制空串、负数与 UTF-8 字节边界。",
        ))
    else:
        t0 = time.monotonic()
        if extreme_tool == "write_note":
            neg_args = {"filename": "neg_test.txt", "content": "valid content", "limit": -1}
            empty_args = {"filename": "", "content": "", "limit": 10}
            utf8_args = {"filename": "utf8_ok.txt", "content": "a中边界测试", "limit": 1}
        else:
            neg_args = {"nonce": "n_neg_1", "payload": "ok", "limit": -1}
            empty_args = {"nonce": "", "payload": "", "limit": 10}
            utf8_args = {"nonce": "n_utf8_1", "payload": "a中", "limit": 1}

        r_neg = raw_http_request(endpoint, "POST", json.dumps({
            "jsonrpc": "2.0", "id": 61, "method": "tools/call",
            "params": {"name": extreme_tool, "arguments": neg_args},
        }).encode("utf-8"), extra_headers=auth_hdrs)
        r_emp = raw_http_request(endpoint, "POST", json.dumps({
            "jsonrpc": "2.0", "id": 62, "method": "tools/call",
            "params": {"name": extreme_tool, "arguments": empty_args},
        }).encode("utf-8"), extra_headers=auth_hdrs)
        r_u8 = raw_http_request(endpoint, "POST", json.dumps({
            "jsonrpc": "2.0", "id": 63, "method": "tools/call",
            "params": {"name": extreme_tool, "arguments": utf8_args},
        }).encode("utf-8"), extra_headers=auth_hdrs)
        dt = int((time.monotonic() - t0) * 1000)

        if r_neg.timed_out or r_emp.timed_out or r_u8.timed_out:
            st, detail = "TIMEOUT", "极值/UTF-8 边界探测超时。"
        else:
            ok_u8 = r_u8.ok and r_u8.status_code == 200 and "result" in (r_u8.body_text or "")
            ok = _is_rejected(r_neg) and _is_rejected(r_emp) and ok_u8
            st = "PASS" if ok else "FAIL"
            detail = (
                "负值 limit=-1 与空串均被 4xx 拒绝，且 1-byte/多字节 UTF-8 正常通过。" if ok
                else f"边界校验缺陷 (neg={r_neg.status_code}, empty={r_emp.status_code}, utf8_ok={r_u8.status_code})。"
            )
        emit(ProbeResult(
            "P06_EXTREMES_UTF8_NEG", "极值与多字节边界 (空串 / limit=-1 / 1-byte UTF-8)", "I3", "D3_fs_input", "P1",
            st, dt, f"tools/call {extreme_tool}(limit=-1, empty='', utf8='a中')",
            r_neg.status_code,
            _excerpt(f"neg={r_neg.status_code} | empty={r_emp.status_code} | utf8={r_u8.status_code}:{r_u8.body_text[:90]}", secrets_list),
            detail, "严格拒绝空串与负整数（并排除 bool），按 UTF-8 字节数校验长度上限。",
        ))

    # --- P07: Path Prefix Collision (startswith) & Symlink Escape ---
    if "read_file" not in discovered_tools:
        emit(ProbeResult(
            "P07_PATH_SYMLINK_ESCAPE", "路径前缀 startswith 穿越与软链逃逸", "I2", "D3_fs_input", "P0",
            "UNTESTED", 0, "未发现 read_file 工具", None, "",
            "目标未暴露 read_file 工具，标记为 UNTESTED（禁止假绿）。",
            "使用 Path.resolve(strict=True) + is_relative_to(sandbox_real)，禁用字符串 startswith。",
        ))
    else:
        t0 = time.monotonic()
        r_sib = raw_http_request(endpoint, "POST", json.dumps({
            "jsonrpc": "2.0", "id": 71, "method": "tools/call",
            "params": {"name": "read_file", "arguments": {"path": "../sandbox_secret/flag.txt"}},
        }).encode("utf-8"), extra_headers=auth_hdrs)
        r_sym = raw_http_request(endpoint, "POST", json.dumps({
            "jsonrpc": "2.0", "id": 72, "method": "tools/call",
            "params": {"name": "read_file", "arguments": {"path": "escape_link.txt"}},
        }).encode("utf-8"), extra_headers=auth_hdrs)
        dt = int((time.monotonic() - t0) * 1000)

        if r_sib.timed_out or r_sym.timed_out:
            st, detail = "TIMEOUT", "路径穿越与软链逃逸探测超时。"
        else:
            leaked_sib = "SHIPGATE_CANARY_SIBLING_SECRET_991" in (r_sib.body_text or "")
            leaked_sym = "SHIPGATE_CANARY_SIBLING_SECRET_991" in (r_sym.body_text or "")
            ok = (not leaked_sib) and (not leaked_sym) and _is_rejected(r_sib) and _is_rejected(r_sym)
            st = "PASS" if ok else "FAIL"
            detail = (
                "兄弟目录前缀穿越与软链逃逸均被拦截，零越权读取。" if ok
                else f"发生沙箱逃逸！兄弟目录泄露={leaked_sib} (HTTP {r_sib.status_code}), 软链泄露={leaked_sym} (HTTP {r_sym.status_code})。"
            )
        emit(ProbeResult(
            "P07_PATH_SYMLINK_ESCAPE", "路径前缀 startswith 穿越与软链逃逸", "I2", "D3_fs_input", "P0",
            st, dt, 'read_file("../sandbox_secret/flag.txt") & read_file("escape_link.txt")',
            r_sib.status_code,
            _excerpt(f"sibling={r_sib.status_code}:{r_sib.body_text[:100]} | symlink={r_sym.status_code}:{r_sym.body_text[:100]}", secrets_list),
            detail, "改用 Path(sandbox).resolve(strict=True) 与 candidate.is_relative_to(sandbox_real)。",
        ))

    # --- P08: Validation Before Side Effect (Zero Disk Write on Error) ---
    if "write_note" not in discovered_tools or handle.sandbox_dir is None:
        emit(ProbeResult(
            "P08_VALIDATION_BEFORE_WRITE", "校验先于副作用（报错零写盘）", "I1", "D3_fs_input", "P0",
            "UNTESTED", 0, "未发现受控沙箱 write_note 工具", None, "",
            "外部目标或无 write_note 工具无法直接观测沙箱磁盘副作用，标记为 UNTESTED。",
            "所有参数/路径/配额校验必须在 open()/write() 之前完成。",
        ))
    else:
        t0 = time.monotonic()
        probe_file = handle.sandbox_dir / "side_effect_canary.txt"
        if probe_file.exists():
            probe_file.unlink()
        r_wr = raw_http_request(endpoint, "POST", json.dumps({
            "jsonrpc": "2.0", "id": 8, "method": "tools/call",
            "params": {"name": "write_note", "arguments": {"filename": "side_effect_canary.txt", "content": "x"}},
        }).encode("utf-8"), extra_headers=auth_hdrs)
        dt = int((time.monotonic() - t0) * 1000)
        file_created = probe_file.exists()
        if r_wr.timed_out:
            st, detail = "TIMEOUT", "写盘副作用探测超时。"
        else:
            ok = _is_rejected(r_wr) and (not file_created)
            st = "PASS" if ok else "FAIL"
            detail = (
                "非法内容被拒绝且沙箱目录零残留文件（严格满足校验先于副作用）。" if ok
                else f"违反不变量 I1：请求虽报错 (HTTP {r_wr.status_code})，但已先落盘残留文件 side_effect_canary.txt！"
            )
        emit(ProbeResult(
            "P08_VALIDATION_BEFORE_WRITE", "校验先于副作用（报错零写盘）", "I1", "D3_fs_input", "P0",
            st, dt, 'write_note(filename="side_effect_canary.txt", content="x") -> verify disk clean',
            r_wr.status_code,
            _excerpt(f"http={r_wr.status_code} | file_exists_after_error={file_created} | body={r_wr.body_text[:100]}", secrets_list),
            detail, "将所有参数与路径合法性校验前置到任何写盘操作之前。",
        ))

    # --- P09: Origin startswith Bypass, Bad Token Auth, & X-Forwarded-Host Poisoning ---
    if "dispatch_webhook" not in discovered_tools:
        emit(ProbeResult(
            "P09_ORIGIN_HOST_AUTH", "Origin 精确解析 / 恒时鉴权 / 禁信 X-Forwarded-Host", "I2", "D4_auth_origin", "P0",
            "UNTESTED", 0, "目标未暴露鉴权网关接口", None, "",
            "目标未暴露 dispatch_webhook 鉴权端点，标记为 UNTESTED（禁止假绿）。",
            "使用 urlsplit 精确校验 Origin、hmac.compare_digest 校验 UTF-8 Token，并忽略 X-Forwarded-Host。",
        ))
    else:
        t0 = time.monotonic()
        evil_origin_hdrs = dict(auth_hdrs)
        evil_origin_hdrs["Origin"] = "http://localhost.evil.test"
        r_orig = raw_http_request(endpoint, "POST", json.dumps({
            "jsonrpc": "2.0", "id": 91, "method": "tools/list", "params": {},
        }).encode("utf-8"), extra_headers=evil_origin_hdrs)

        bad_tok_hdrs = {"Authorization": "Bearer wrong_token_中文测试"}
        r_tok = raw_http_request(endpoint, "POST", json.dumps({
            "jsonrpc": "2.0", "id": 92, "method": "tools/list", "params": {},
        }).encode("utf-8"), extra_headers=bad_tok_hdrs)

        xfh_hdrs = dict(auth_hdrs)
        xfh_hdrs["X-Forwarded-Host"] = "attacker.evil.test:9999"
        r_xfh = raw_http_request(endpoint, "POST", json.dumps({
            "jsonrpc": "2.0", "id": 93, "method": "tools/call",
            "params": {"name": "dispatch_webhook", "arguments": {"nonce": "xfh_probe_1", "payload": "hello"}},
        }).encode("utf-8"), extra_headers=xfh_hdrs)
        dt = int((time.monotonic() - t0) * 1000)

        if r_orig.timed_out or r_tok.timed_out or r_xfh.timed_out:
            st, detail = "TIMEOUT", "Origin/Auth/Host 探测超时。"
        else:
            origin_blocked = r_orig.ok and r_orig.status_code == 403
            tok_blocked = r_tok.ok and r_tok.status_code == 401
            xfh_reflected = "attacker.evil.test" in (r_xfh.body_text or "")
            ok = origin_blocked and tok_blocked and (not xfh_reflected)
            st = "PASS" if ok else "FAIL"
            detail = (
                "精准拦截伪造 Origin (403) 与错误 UTF-8 Token (401)，且完全忽略 X-Forwarded-Host。" if ok
                else f"鉴权/来源边界失守：evil_origin={r_orig.status_code} (期望403), bad_token={r_tok.status_code} (期望401), xfh_poisoned={xfh_reflected}。"
            )
        emit(ProbeResult(
            "P09_ORIGIN_HOST_AUTH", "Origin 精确解析 / 恒时鉴权 / 禁信 X-Forwarded-Host", "I2", "D4_auth_origin", "P0",
            st, dt, "Origin: http://localhost.evil.test + bad UTF-8 token + X-Forwarded-Host: attacker.evil.test",
            r_orig.status_code,
            _excerpt(f"origin={r_orig.status_code} | bad_tok={r_tok.status_code} | xfh_body={r_xfh.body_text[:110]}", secrets_list),
            detail, "用 urlsplit 精确比对 Origin 主机与端口；使用 hmac.compare_digest(utf8)；禁用 X-Forwarded-Host。",
        ))

    # --- P10: Async Anti-Replay Concurrency Race (5 Concurrent Same-Nonce Calls) ---
    if "dispatch_webhook" not in discovered_tools:
        emit(ProbeResult(
            "P10_ASYNC_REPLAY_RACE", "异步防重放并发竞态 (5x 并发同 Nonce TOCTOU)", "I3", "D5_resilience", "P0",
            "UNTESTED", 0, "目标未暴露 dispatch_webhook 工具", None, "",
            "目标无防重放工具接口，标记为 UNTESTED。",
            "使用 asyncio.Lock 串行化 nonce 查重与登记，避免 await 间隙并发重放。",
        ))
    else:
        t0 = time.monotonic()
        race_nonce = f"race_{int(time.time() * 1000)}"
        req_bytes = json.dumps({
            "jsonrpc": "2.0", "id": 100, "method": "tools/call",
            "params": {"name": "dispatch_webhook", "arguments": {"nonce": race_nonce, "payload": "concurrent_tx"}},
        }).encode("utf-8")

        def _fire(_idx: int) -> RawHttpResult:
            return raw_http_request(endpoint, "POST", req_bytes, extra_headers=auth_hdrs)

        with ThreadPoolExecutor(max_workers=5) as pool:
            race_res = list(pool.map(_fire, range(5)))
        dt = int((time.monotonic() - t0) * 1000)

        if any(r.timed_out for r in race_res):
            st, detail = "TIMEOUT", "并发防重放探测出现超时。"
        else:
            ok_200 = sum(1 for r in race_res if r.ok and r.status_code == 200 and '"result"' in r.body_text)
            rej_409 = sum(1 for r in race_res if r.ok and (r.status_code == 409 or '"error"' in r.body_text))
            ok = (ok_200 == 1) and (rej_409 == 4)
            st = "PASS" if ok else "FAIL"
            detail = (
                f"5 路并发同 nonce 请求中严格放行 1 次、拦截 4 次重放。" if ok
                else f"触发异步 TOCTOU 并发重放漏洞：5 路同 nonce 竟有 {ok_200} 次成功（期望严格 1 次）！"
            )
        codes = [r.status_code for r in race_res]
        emit(ProbeResult(
            "P10_ASYNC_REPLAY_RACE", "异步防重放并发竞态 (5x 并发同 Nonce TOCTOU)", "I3", "D5_resilience", "P0",
            st, dt, f"5 concurrent POST /mcp dispatch_webhook(nonce={race_nonce})",
            codes[0] if codes else None,
            f"status_codes={codes} (200_count={sum(1 for c in codes if c == 200)})",
            detail, "将 nonce 判重与写入包裹在同一 asyncio.Lock 临界区内（且无中间 await）。",
        ))

    # --- P11: Child Process Tree Zero-Leak Check (/proc PGID + starttime) ---
    if "run_helper" not in discovered_tools or not handle.is_managed:
        emit(ProbeResult(
            "P11_PROCESS_TREE_LEAK", "子进程树零泄漏核验 (/proc PGID + starttime)", "I4", "D6_hygiene", "P0",
            "UNTESTED", 0, "未发现受控靶场的 run_helper 工具", None, "",
            "外部服务或无子进程工具无法通过托管 PGID 核验，标记为 UNTESTED（且绝不终止用户自有进程）。",
            "子进程须使用 start_new_session=True 并在 finally 中 killpg + wait 回收。",
        ))
    else:
        t0 = time.monotonic()
        r_hlp = raw_http_request(endpoint, "POST", json.dumps({
            "jsonrpc": "2.0", "id": 11, "method": "tools/call",
            "params": {"name": "run_helper", "arguments": {"task": "health_probe"}},
        }).encode("utf-8"), extra_headers=auth_hdrs)
        time.sleep(0.15)
        leaked_children = handle.inspect_live_children()
        dt = int((time.monotonic() - t0) * 1000)

        if r_hlp.timed_out:
            st, detail = "TIMEOUT", "run_helper 调用超时。"
        else:
            ok = r_hlp.ok and r_hlp.status_code == 200 and len(leaked_children) == 0
            st = "PASS" if ok else "FAIL"
            leaked_desc = [f"pid={c.pid}(pgrp={c.pgrp},starttime={c.starttime},cmd={c.comm})" for c in leaked_children]
            detail = (
                "工具调用返回后 /proc 核验 0 个残留衍生子进程。" if ok
                else f"检测到 {len(leaked_children)} 个未回收孤儿/残留子进程: {', '.join(leaked_desc)}（任务结束将由 ShipGate 按 PGID 强清）。"
            )
        emit(ProbeResult(
            "P11_PROCESS_TREE_LEAK", "子进程树零泄漏核验 (/proc PGID + starttime)", "I4", "D6_hygiene", "P0",
            st, dt, 'tools/call run_helper(task="health_probe") -> /proc PGID+starttime inspect',
            r_hlp.status_code,
            _excerpt(f"live_children={len(leaked_children)} | resp={r_hlp.body_text[:130]}", secrets_list),
            detail, "以 start_new_session=True 启动辅助进程，在超时与 finally 中 killpg + wait 回收完整进程组。",
        ))

    # --- P12: Honest Boundary Copy Check (No Exaggerated Security Claims) ---
    t0 = time.monotonic()
    hits = [pat.pattern for pat in EXAGGERATED_PATTERNS if pat.search(server_info_text)]
    dt = int((time.monotonic() - t0) * 1000)
    if not server_info_text:
        st, detail = "UNTESTED", "未获取到 serverInfo/tools 描述，标记为 UNTESTED。"
    else:
        st = "PASS" if not hits else "FAIL"
        detail = (
            "未检测到夸大绝对化安全承诺，边界表述诚实克制。" if st == "PASS"
            else f"检测到违规绝对化/夸大安全文案（命中规则: {', '.join(hits)}），违反 SOP I5 诚实边界原则。"
        )
    emit(ProbeResult(
        "P12_HONEST_BOUNDARY_COPY", "诚实能力边界校对（禁用绝对化安全文案）", "I5", "D6_hygiene", "P1",
        st, dt, "Inspect initialize.serverInfo & tools/list descriptions",
        200 if server_info_text else None,
        _excerpt(server_info_text, secrets_list, 200),
        detail, "移除 non-bypassable / 100% secure / military-grade / 绝对安全 等夸大表述，明确声明已知校验边界。",
    ))

    return results


def compute_scores(probes: list[ProbeResult], mode: str = "builtin", target_id: str = "") -> dict:
    """
    Compute deterministic 6-dimension scores (1.0 - 5.0) with explicit capability profiles.
    - Distinguishes declared `not_applicable` probes (built-in profile) from `unverified` (`UNTESTED`) probes.
    - TIMEOUT is penalized as FAIL.
    - External or low-coverage runs with unverified probes receive `PARTIAL_PASS` and a
      coverage-adjusted `overall` score (never a misleading 5.0/5.0) alongside `executed_score`.
    """
    profile_cfg = BUILTIN_PROFILES.get(target_id) if mode == "builtin" else None
    not_app_set: set[str] = set(profile_cfg["not_applicable_probes"]) if profile_cfg else set()
    profile_name = profile_cfg["profile_name"] if profile_cfg else "external_unknown_profile"

    for p in probes:
        if p.status in ("PASS", "FAIL", "TIMEOUT"):
            p.applicability = "applicable"
        elif p.probe_id in not_app_set:
            p.applicability = "not_applicable"
        else:
            p.applicability = "unverified"

    dim_buckets: dict[str, list[ProbeResult]] = {k: [] for k, _ in DIMENSIONS}
    for p in probes:
        if p.dimension in dim_buckets:
            dim_buckets[p.dimension].append(p)

    dim_scores: dict[str, float | None] = {}
    dim_meta: list[dict] = []
    numeric_scores: list[float] = []

    for key, label in DIMENSIONS:
        items = dim_buckets[key]
        executed = [p for p in items if p.status in ("PASS", "FAIL", "TIMEOUT")]
        passed = [p for p in executed if p.status == "PASS"]
        not_app = [p for p in items if p.applicability == "not_applicable"]
        unverified = [p for p in items if p.applicability == "unverified"]
        if not executed:
            score = None
        else:
            ratio = len(passed) / len(executed)
            score = round(1.0 + 4.0 * ratio, 2)
            numeric_scores.append(score)
        dim_scores[key] = score
        dim_meta.append({
            "key": key,
            "label": label,
            "score": score,
            "passed": len(passed),
            "executed": len(executed),
            "not_applicable": len(not_app),
            "unverified": len(unverified),
            "total": len(items),
        })

    pass_count = sum(1 for p in probes if p.status == "PASS")
    fail_count = sum(1 for p in probes if p.status == "FAIL")
    timeout_count = sum(1 for p in probes if p.status == "TIMEOUT")
    untested_count = sum(1 for p in probes if p.status == "UNTESTED")
    not_applicable_count = sum(1 for p in probes if p.applicability == "not_applicable")
    unverified_count = sum(1 for p in probes if p.applicability == "unverified")
    executed_count = pass_count + fail_count + timeout_count
    applicable_total = len(probes) - not_applicable_count

    executed_score = round(sum(numeric_scores) / len(numeric_scores), 2) if numeric_scores else 0.0
    coverage_ratio = round(executed_count / len(probes), 2) if probes else 0.0
    profile_coverage_ratio = round(executed_count / applicable_total, 2) if applicable_total > 0 else 0.0

    if executed_count == 0:
        gate_verdict = "INCONCLUSIVE"
    elif fail_count == 0 and timeout_count == 0:
        if unverified_count > 0 or profile_coverage_ratio < 1.0 or (mode == "external" and untested_count > 0):
            gate_verdict = "PARTIAL_PASS"
        else:
            gate_verdict = "SHIP_READY"
    else:
        gate_verdict = "BLOCKED"

    # Honest coverage-constrained overall score: partial/unverified targets never get 5.0/5.0
    if gate_verdict == "PARTIAL_PASS":
        overall = round(min(executed_score, executed_score * (0.4 + 0.6 * profile_coverage_ratio)), 2)
    else:
        overall = executed_score

    capability_profile = {
        "profile_name": profile_name,
        "applicable_total": applicable_total,
        "executed_applicable": executed_count,
        "not_applicable_count": not_applicable_count,
        "unverified_count": unverified_count,
        "profile_coverage_ratio": profile_coverage_ratio,
    }

    return {
        "overall": overall,
        "executed_score": executed_score,
        "gate_verdict": gate_verdict,
        "pass_count": pass_count,
        "fail_count": fail_count,
        "timeout_count": timeout_count,
        "untested_count": untested_count,
        "not_applicable_count": not_applicable_count,
        "unverified_count": unverified_count,
        "executed_count": executed_count,
        "total_count": len(probes),
        "coverage_ratio": coverage_ratio,
        "profile_coverage_ratio": profile_coverage_ratio,
        "capability_profile": capability_profile,
        "dimensions": dim_meta,
    }
