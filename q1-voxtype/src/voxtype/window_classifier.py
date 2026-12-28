from __future__ import annotations

from .models import WindowInfo

TERMINAL_CLASS_HINTS = (
    "xterm",
    "uxterm",
    "gnome-terminal",
    "konsole",
    "alacritty",
    "kitty",
    "wezterm",
    "tilix",
    "urxvt",
    "rxvt",
    "terminator",
    "st-256color",
    "foot",
    "iterm",
    "terminal",
    "warp",
)

SENSITIVE_WINDOW_PATTERNS = (
    "1password",
    "bitwarden",
    "keepass",
    "lastpass",
    "dashlane",
    "polkit",
    "ssh-askpass",
    "pinentry",
    "gnome-keyring",
    "seahorse",
    "keychain",
    "sudo",
    "password",
    "密码",
    "口令",
)


def classify_window(window_id: int, title: str, wm_class: str) -> WindowInfo:
    """Classify an X11 top-level window into terminal/sensitive metadata and a concise HUD label."""
    low_class = (wm_class or "").lower()
    low_title = (title or "").lower()
    combined = f"{low_class} {low_title}"

    is_terminal = any(hint in low_class for hint in TERMINAL_CLASS_HINTS)
    matched_sensitive = None
    for pat in SENSITIVE_WINDOW_PATTERNS:
        if pat in combined:
            matched_sensitive = pat
            break

    if "chromium" in low_class or "chrome" in low_class:
        app_label = "Chromium"
    elif "firefox" in low_class:
        app_label = "Firefox"
    elif "xterm" in low_class:
        app_label = "xterm"
    elif "code" in low_class:
        app_label = "VS Code"
    elif wm_class and wm_class != "unknown":
        app_label = wm_class.split(".")[-1][:18]
    elif title and title != "未知窗口":
        app_label = title[:18]
    else:
        app_label = "桌面应用"

    return WindowInfo(
        window_id=window_id,
        title=title or "未知窗口",
        wm_class=wm_class or "unknown",
        app_label=app_label,
        is_terminal=is_terminal,
        is_sensitive=matched_sensitive is not None,
        sensitive_reason=f"命中敏感窗口规则 ({matched_sensitive})" if matched_sensitive else None,
    )
