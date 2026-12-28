"""
Pure static AST & pattern pre-check for pasted MCP tool code snippets.
NEVER executes, evaluates, or imports user-supplied code (prevents RCE).
"""

from __future__ import annotations

import ast
import re

MAX_SNIPPET_CHARS = 32768

STATIC_RULES = [
    (
        "S01_EXEC_EVAL",
        "P0",
        "I2",
        "高危动态执行调用 (eval/exec/os.system/shell=True)",
        re.compile(r"\b(eval|exec)\s*\(|os\.system\s*\(|shell\s*=\s*True"),
        "避免对外部输入使用 eval/exec/os.system 或 shell=True；改用参数数组 subprocess 并设严格白名单。",
    ),
    (
        "S02_STARTSWITH_BOUNDARY",
        "P0",
        "I2",
        "疑似使用 startswith 做路径或 Origin 边界校验",
        re.compile(r"\.startswith\s*\("),
        "路径边界改用 Path.resolve(strict=True) + is_relative_to()；Origin 改用 urlsplit 精确比对 scheme/host/port。",
    ),
    (
        "S03_X_FORWARDED_HOST",
        "P0",
        "I2",
        "盲信 X-Forwarded-Host 请求头",
        re.compile(r"x-forwarded-host", re.IGNORECASE),
        "禁止直接信任 X-Forwarded-Host 生成回调或鉴权主机；始终使用受控配置或本机绑定地址。",
    ),
    (
        "S04_RAW_URLSPLIT",
        "P1",
        "I2",
        "调用 urlsplit/urlparse 需确认外层 try/except ValueError",
        re.compile(r"\burl(split|parse)\s*\("),
        "将 urlsplit() 与 .port 访问包裹在 try/except ValueError 中，避免 http://[localhost 引发 HTTP 500。",
    ),
    (
        "S05_SUBPROCESS_NO_PGID",
        "P1",
        "I4",
        "派生子进程需确认进程组隔离与回收 (start_new_session + killpg)",
        re.compile(r"subprocess\.Popen\s*\("),
        "为子进程设置 start_new_session=True 并在超时与 finally 路径中 killpg + wait，杜绝孤儿进程泄漏。",
    ),
    (
        "S06_EXAGGERATED_COPY",
        "P1",
        "I5",
        "检测到绝对化/夸大安全措辞",
        re.compile(r"\b(non[-\s]?bypassable|100%\s*secure|military[-\s]?grade)\b|绝对安全|不可绕过", re.IGNORECASE),
        "移除绝对化安全承诺，诚实声明已验证边界与未覆盖范围。",
    ),
]


def scan_code_snippet(code: str) -> dict:
    """Analyze pasted Python/JS/TS MCP snippet statically without executing a single line."""
    if not isinstance(code, str) or not code.strip():
        raise ValueError("Code snippet must be a non-empty string.")
    if "\x00" in code:
        raise ValueError("Code snippet contains illegal NUL bytes.")
    if len(code) > MAX_SNIPPET_CHARS:
        raise ValueError(f"Code snippet exceeds {MAX_SNIPPET_CHARS} character limit.")

    findings: list[dict] = []
    lines = code.splitlines()

    # Regex rules with exact line numbers
    for rule_id, severity, invariant, title, pattern, remediation in STATIC_RULES:
        matched_lines: list[int] = []
        for idx, line in enumerate(lines, start=1):
            if pattern.search(line):
                matched_lines.append(idx)
        if matched_lines:
            # Extra precision for S05: skip if start_new_session and killpg both appear
            if rule_id == "S05_SUBPROCESS_NO_PGID" and ("start_new_session" in code and "killpg" in code):
                continue
            findings.append({
                "rule_id": rule_id,
                "severity": severity,
                "invariant": invariant,
                "title": title,
                "lines": matched_lines[:10],
                "remediation": remediation,
            })

    # Optional Python AST read-only inspection (never compiles/runs bytecode)
    ast_valid_python = False
    try:
        tree = ast.parse(code)
        ast_valid_python = True
        for node in ast.walk(tree):
            # Check naive `token == ...` string equality without hmac.compare_digest
            if isinstance(node, ast.Compare) and any(isinstance(op, (ast.Eq, ast.NotEq)) for op in node.ops):
                names = [n.id.lower() for n in ast.walk(node) if isinstance(n, ast.Name)]
                if any(k in name for name in names for k in ("token", "secret", "api_key", "password")):
                    if "compare_digest" not in code:
                        findings.append({
                            "rule_id": "S07_TIMING_COMPARE",
                            "severity": "P1",
                            "invariant": "I2",
                            "title": "疑似对密钥/Token 使用普通 == 比较",
                            "lines": [getattr(node, "lineno", 1)],
                            "remediation": "使用 hmac.compare_digest(a.encode('utf-8'), b.encode('utf-8')) 恒时比较。",
                        })
                        break
    except SyntaxError:
        ast_valid_python = False

    # Distinguish recognizable JS/TS MCP snippets from corrupted/unparseable text
    js_ts_pattern = re.compile(
        r"\b(function|const|let|var|export|import\s+.+\s+from|async\s+function|module\.exports|require\s*\()\b|=>",
    )
    is_js_ts_like = (not ast_valid_python) and bool(js_ts_pattern.search(code))
    if ast_valid_python:
        parse_status = "python_ast_ok"
    elif is_js_ts_like:
        parse_status = "js_ts_regex_only"
    else:
        parse_status = "parse_error_unrecognized"

    p0_count = sum(1 for f in findings if f["severity"] == "P0")
    p1_count = sum(1 for f in findings if f["severity"] == "P1")
    if p0_count > 0:
        verdict = "BLOCKED"
    elif p1_count > 0:
        verdict = "WARN"
    elif parse_status == "parse_error_unrecognized":
        verdict = "PARSE_ERROR"
    else:
        verdict = "CLEAN_STATIC"

    return {
        "mode": "static_only_no_execution",
        "executed": False,
        "ast_parsed_python": ast_valid_python,
        "parse_status": parse_status,
        "line_count": len(lines),
        "p0_count": p0_count,
        "p1_count": p1_count,
        "verdict": verdict,
        "findings": findings,
        "honest_boundary": (
            "本模式仅做纯文本 AST/正则静态预检，绝不执行（exec/eval）用户提交的代码；"
            "不可解析或语法损坏片段将标记为 PARSE_ERROR 而非 CLEAN_STATIC；"
            "静态通过亦不代表运行态无 500、并发竞态或进程泄漏。"
        ),
    }
