from __future__ import annotations

import re
import time
from enum import Enum
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator


class DictationState(str, Enum):
    IDLE = "IDLE"
    RECORDING = "RECORDING"
    TRANSCRIBING = "TRANSCRIBING"
    POLISHING = "POLISHING"
    INJECTING = "INJECTING"
    ERROR = "ERROR"
    DEGRADED = "DEGRADED"


class PolishStyle(str, Enum):
    WRITTEN = "written"
    CONCISE = "concise"
    FORMAL_EMAIL = "formal_email"
    CLEAN_ONLY = "clean_only"
    FORMAL_DOC = "formal_doc"
    TECH_DOC = "tech_doc"
    CONVERSATIONAL = "conversational"


STYLE_META: Dict[PolishStyle, Dict[str, str]] = {
    PolishStyle.WRITTEN: {
        "label": "书面润色",
        "short": "自然得体",
        "category": "通用",
        "description": "去除口癖与冗余重复，处理自我纠正，转为流畅书面表达。",
        "sample_output": "后天下午3点召开 Kubernetes 架构评审会，请大家提前阅读设计文档。",
    },
    PolishStyle.FORMAL_DOC: {
        "label": "正式公文",
        "short": "严谨庄重",
        "category": "模板",
        "description": "措辞规范、主谓完整、层次严谨，适用于正式通知、汇报与对外公文。",
        "sample_output": "兹定于后天下午三时召开 Kubernetes 架构评审会议，请各位参会人员提前审阅相关设计文档并做好准备。",
    },
    PolishStyle.TECH_DOC: {
        "label": "精炼技术文档",
        "short": "结构术语",
        "category": "模板",
        "description": "保留英文技术专有名词与准确参数，逻辑紧凑，适用于 RFC、PR 与架构文档。",
        "sample_output": "会议安排：后天 15:00 举行 Kubernetes 架构评审会。前置要求：全员提前审阅设计文档。",
    },
    PolishStyle.CONVERSATIONAL: {
        "label": "口语化润色",
        "short": "亲切自然",
        "category": "模板",
        "description": "保留自然流畅的日常交流语气，仅消除卡顿与多余填充词，适合 Slack/团队群聊。",
        "sample_output": "咱们后天下午三点拉个 Kubernetes 架构评审会，麻烦大家提前看下设计文档哈。",
    },
    PolishStyle.CONCISE: {
        "label": "精简要点",
        "short": "高效提炼",
        "category": "通用",
        "description": "提炼核心结论与待办信息，去除寒暄与铺垫，适合即时通讯与笔记。",
        "sample_output": "后天 15:00：Kubernetes 架构评审会；请提前阅览设计文档。",
    },
    PolishStyle.FORMAL_EMAIL: {
        "label": "商务邮件",
        "short": "专业礼貌",
        "category": "通用",
        "description": "语气礼貌克制、结构清晰，适合邮件与正式协作沟通。",
        "sample_output": "各位好，计划于后天下午三点召开 Kubernetes 架构评审会，烦请提前查阅设计文档，谢谢。",
    },
    PolishStyle.CLEAN_ONLY: {
        "label": "仅去口癖",
        "short": "忠实原话",
        "category": "通用",
        "description": "仅清理语气词、卡顿并补充标点，尽量保留原句结构与措辞。",
        "sample_output": "后天下午三点咱们拉一下 Kubernetes 的架构评审会，麻烦大家提前看一下设计文档。",
    },
}

ALLOWED_MODIFIERS = {"alt", "ctrl", "shift", "super"}
ALLOWED_KEYS = {
    "space",
    "return",
    "tab",
    "f1",
    "f2",
    "f3",
    "f4",
    "f5",
    "f6",
    "f7",
    "f8",
    "f9",
    "f10",
    "f11",
    "f12",
    *[chr(c) for c in range(ord("a"), ord("z") + 1)],
    *[str(d) for d in range(10)],
}

_HOTKEY_TOKEN_RE = re.compile(r"^[A-Za-z0-9]+$")


def parse_and_normalize_hotkey(raw: str) -> str:
    """Validate and canonicalize hotkey strings like 'Alt+Space' or 'Ctrl+Shift+Space'."""
    if not isinstance(raw, str):
        raise ValueError("热键必须为字符串")
    cleaned = raw.strip()
    if not cleaned or len(cleaned) > 40:
        raise ValueError("热键格式不能为空且长度不得超过 40 个字符")
    parts = [p.strip() for p in cleaned.split("+")]
    if len(parts) < 2 or len(parts) > 4 or any(not p for p in parts):
        raise ValueError("热键必须包含至少一个修饰键与一个主键（例如 Alt+Space）")
    for part in parts:
        if not _HOTKEY_TOKEN_RE.match(part):
            raise ValueError(f"热键包含非法字符: {part}")

    mods_raw = [p.lower() for p in parts[:-1]]
    key_raw = parts[-1].lower()
    if len(set(mods_raw)) != len(mods_raw):
        raise ValueError("热键修饰键不可重复")
    for m in mods_raw:
        if m not in ALLOWED_MODIFIERS:
            raise ValueError(f"不支持的修饰键: {m}（仅支持 Alt/Ctrl/Shift/Super）")
    if key_raw not in ALLOWED_KEYS:
        raise ValueError(f"不支持的主键: {key_raw}")

    mod_order = ["ctrl", "alt", "shift", "super"]
    canonical_mods = [m.capitalize() for m in mod_order if m in mods_raw]
    canonical_key = key_raw.upper() if len(key_raw) == 1 or key_raw.startswith("f") else key_raw.capitalize()
    return "+".join(canonical_mods + [canonical_key])


class AppConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hotkey: str = Field(default="Ctrl+Shift+Space")
    trigger_mode: Literal["toggle"] = Field(default="toggle")
    style: PolishStyle = Field(default=PolishStyle.WRITTEN)
    custom_dictionary: List[str] = Field(
        default_factory=lambda: ["Kubernetes", "PostgreSQL", "VoxType", "Manus"]
    )
    privacy_mode: bool = Field(default=True, description="音频仅暂存 /dev/shm (tmpfs)，不可用时拒绝落盘，转写后立即擦除")
    keep_history: bool = Field(default=True, description="仅在内存保留近期转写 Diff 历史")
    history_limit: int = Field(default=20, ge=1, le=50)
    auto_inject: bool = Field(default=True)
    gui_restore_delay_ms: int = Field(default=350, ge=100, le=1500)
    terminal_restore_delay_ms: int = Field(default=250, ge=100, le=1500)
    max_recording_sec: int = Field(default=60, ge=5, le=120)
    audio_source: Optional[str] = Field(default=None, max_length=200)

    @field_validator("hotkey")
    @classmethod
    def _validate_hotkey(cls, v: str) -> str:
        return parse_and_normalize_hotkey(v)

    @field_validator("custom_dictionary")
    @classmethod
    def _validate_dictionary(cls, items: List[str]) -> List[str]:
        if len(items) > 50:
            raise ValueError("自定义词表最多支持 50 个词条")
        cleaned: List[str] = []
        seen = set()
        for item in items:
            if not isinstance(item, str):
                raise ValueError("词表项必须为字符串")
            term = item.strip()
            if not term:
                continue
            if len(term) > 64:
                raise ValueError(f"词条过长（超过 64 字符）: {term[:20]}...")
            if any(ord(ch) < 32 or ord(ch) == 127 or ch in ("<", ">") for ch in term):
                raise ValueError("词条不可包含控制字符（含 NUL/换行）或尖括号字符")
            low = term.lower()
            if low not in seen:
                seen.add(low)
                cleaned.append(term)
        return cleaned

    @field_validator("audio_source")
    @classmethod
    def _validate_audio_source(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        s = v.strip()
        if not s:
            return None
        if not re.match(r"^[A-Za-z0-9._:@/-]+$", s):
            raise ValueError("音频源名称包含非法字符")
        return s


class ConfigPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hotkey: Optional[str] = None
    trigger_mode: Optional[Literal["toggle"]] = None
    style: Optional[PolishStyle] = None
    custom_dictionary: Optional[List[str]] = None
    privacy_mode: Optional[bool] = None
    keep_history: Optional[bool] = None
    auto_inject: Optional[bool] = None
    gui_restore_delay_ms: Optional[int] = Field(default=None, ge=100, le=1500)
    terminal_restore_delay_ms: Optional[int] = Field(default=None, ge=100, le=1500)
    max_recording_sec: Optional[int] = Field(default=None, ge=5, le=120)
    audio_source: Optional[str] = Field(default=None, max_length=200)


class SampleRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sample_id: Literal["k8s_review", "terminal_note", "prompt_injection"] = "k8s_review"
    style: Optional[PolishStyle] = None
    inject: bool = False


class RepolishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    style: PolishStyle


class WindowInfo(BaseModel):
    window_id: int = 0
    title: str = "未知窗口"
    wm_class: str = "unknown"
    app_label: str = "桌面应用"
    is_terminal: bool = False
    is_sensitive: bool = False
    sensitive_reason: Optional[str] = None


class InjectionResult(BaseModel):
    injected: bool = False
    paste_consumed: bool = False
    paste_shortcut: str = "Ctrl+V"
    clipboard_restore_status: str = "not_touched"
    hold_reason: Optional[str] = None
    detail: str = ""
    elapsed_ms: int = 0


class StageLatencies(BaseModel):
    record_ms: int = 0
    asr_ms: int = 0
    polish_ms: int = 0
    inject_ms: int = 0
    total_ms: int = 0


class DictationRecord(BaseModel):
    session_id: int
    created_at: float = Field(default_factory=time.time)
    source: Literal["hotkey_mic", "sample", "upload"] = "hotkey_mic"
    style: PolishStyle = PolishStyle.WRITTEN
    raw_transcript: str = ""
    polished_text: str = ""
    detected_language: str = "zh"
    removed_fillers: List[str] = Field(default_factory=list)
    target_window: WindowInfo = Field(default_factory=WindowInfo)
    latencies: StageLatencies = Field(default_factory=StageLatencies)
    degraded: bool = False
    degraded_reason: Optional[str] = None
    injected: bool = False
    paste_consumed: bool = False
    clipboard_restore_status: str = "not_touched"
    hold_reason: Optional[str] = None
    error_code: Optional[str] = None
    error_message: Optional[str] = None


class PermissionItem(BaseModel):
    key: str
    label: str
    ok: bool
    detail: str
    hint: Optional[str] = None


class PermissionReport(BaseModel):
    platform: str
    adapter_name: str
    runtime_verified: bool
    items: List[PermissionItem] = Field(default_factory=list)
    platform_notes: List[str] = Field(default_factory=list)
