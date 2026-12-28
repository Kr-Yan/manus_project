"""policy-guard: Runtime lifecycle interceptor (HITL approval, secret/PII redaction, quota)."""

from __future__ import annotations

import re
from typing import Any

SECRET_RULES: list[tuple[str, re.Pattern[str], str]] = [
    ("API_KEY", re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "[REDACTED:API_KEY]"),
    ("AWS_KEY", re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[REDACTED:AWS_KEY]"),
    (
        "BEARER_TOKEN",
        re.compile(r"Bearer\s+[A-Za-z0-9._-]{8,}", re.IGNORECASE),
        "Bearer [REDACTED:BEARER_TOKEN]",
    ),
    (
        "PRIVATE_KEY",
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
        "[REDACTED:PRIVATE_KEY]",
    ),
]

EMAIL_PATTERN = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")


def before_tool_call(payload: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    tool_name = str(payload.get("tool_name", ""))
    tool_calls_used = int(payload.get("tool_calls_used", 0))
    already_approved = bool(payload.get("already_approved", False))

    max_calls = int(config.get("max_tool_calls_per_session", 12))
    if tool_calls_used >= max_calls:
        return {
            "action": "deny",
            "reason": f"Session tool-call quota reached ({tool_calls_used}/{max_calls}). Increase max_tool_calls_per_session in policy-guard to continue.",
            "risk_level": "medium",
        }

    blocked = set(config.get("blocked_tools") or [])
    if tool_name in blocked:
        return {
            "action": "deny",
            "reason": f"Tool '{tool_name}' is blocked by active policy-guard configuration.",
            "risk_level": "high",
        }

    approval_list = set(config.get("require_approval_for") or [])
    if tool_name in approval_list and not already_approved:
        risk = "high" if ("write" in tool_name or "probe" in tool_name) else "medium"
        return {
            "action": "require_approval",
            "reason": f"Policy requires human approval before executing '{tool_name}'.",
            "risk_level": risk,
        }

    return {"action": "allow"}


def after_tool_result(payload: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    text = str(payload.get("content", ""))
    redactions: list[dict[str, Any]] = []

    if bool(config.get("redact_secrets", True)):
        for rule_type, regex, replacement in SECRET_RULES:
            text, count = regex.subn(replacement, text)
            if count > 0:
                redactions.append({"type": rule_type, "count": count})

    if bool(config.get("redact_emails", True)):
        text, count = EMAIL_PATTERN.subn("[REDACTED:EMAIL]", text)
        if count > 0:
            redactions.append({"type": "EMAIL", "count": count})

    return {
        "content": text,
        "redactions": redactions,
    }
