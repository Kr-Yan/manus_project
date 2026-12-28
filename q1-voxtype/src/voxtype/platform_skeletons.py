from __future__ import annotations

import ctypes
import hashlib
import platform
import subprocess
import time
from typing import Callable, Optional

from .models import InjectionResult, PermissionItem, PermissionReport, WindowInfo, parse_and_normalize_hotkey
from .window_classifier import classify_window


class MacOSAdapter:
    """
    Architecture extension skeleton for future macOS support.
    Honest boundary: Quartz CGEventTap global hotkey listening is NOT implemented in this release.
    Current release delivers full runtime implementation exclusively on Linux X11.
    """

    platform_name = "macos"
    runtime_verified = False
    implementation_status = "skeleton_not_implemented"

    def __init__(self) -> None:
        self._current_hotkey = "Ctrl+Shift+Space"

    def check_permissions(self) -> PermissionReport:
        is_darwin = platform.system() == "Darwin"
        items = [
            PermissionItem(
                key="accessibility",
                label="辅助功能权限 (Accessibility / AXIsProcessTrusted)",
                ok=False if not is_darwin else self._check_ax_trusted(),
                detail="需在 macOS 物理机授予辅助功能权限" if not is_darwin else "已检查 AXIsProcessTrusted",
                hint="系统设置 → 隐私与安全性 → 辅助功能 → 允许 VoxType",
            ),
            PermissionItem(
                key="microphone",
                label="麦克风权限 (AVCaptureDevice)",
                ok=False,
                detail="需在 macOS 物理机授予麦克风权限",
                hint="系统设置 → 隐私与安全性 → 麦克风 → 允许 VoxType",
            ),
        ]
        return PermissionReport(
            platform="macos",
            adapter_name="MacOSAdapter",
            runtime_verified=False,
            items=items,
            platform_notes=[
                "【未实现骨架】MacOSAdapter 当前仅为 OSAdapter 接口占位骨架，Quartz CGEventTap 热键监听尚未实现；当前版本仅完整交付 Linux X11。"
            ],
        )

    @staticmethod
    def _check_ax_trusted() -> bool:
        try:
            app_svc = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
            app_svc.AXIsProcessTrusted.restype = ctypes.c_bool
            return bool(app_svc.AXIsProcessTrusted())
        except Exception:
            return False

    def get_active_window(self) -> WindowInfo:
        if platform.system() != "Darwin":
            return WindowInfo(title="macOS Frontmost App", wm_class="com.apple.TextEdit", app_label="macOS")
        script = 'tell application "System Events" to get {name, bundle identifier} of first process whose frontmost is true'
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=1.5)
        parts = [p.strip() for p in res.stdout.strip().split(",")] if res.returncode == 0 else []
        title = parts[0] if parts else "未知应用"
        bundle = parts[1] if len(parts) > 1 else "unknown"
        return classify_window(1, title, bundle)

    def start_hotkey_listener(self, hotkey: str, on_trigger: Callable[[], None], on_cancel: Callable[[], None]) -> None:
        self._current_hotkey = parse_and_normalize_hotkey(hotkey)
        raise NotImplementedError("MacOSAdapter 当前仅为接口骨架，Quartz CGEventTap 全局热键监听尚未实现")

    def set_cancel_grab(self, enabled: bool) -> None:
        pass

    def rebind_hotkey(self, new_hotkey: str) -> None:
        self._current_hotkey = parse_and_normalize_hotkey(new_hotkey)

    def stop_hotkey_listener(self) -> None:
        pass

    def inject_text_atomic(
        self,
        text: str,
        expected_window: Optional[WindowInfo],
        *,
        gui_delay_ms: int = 350,
        terminal_delay_ms: int = 250,
    ) -> InjectionResult:
        if platform.system() != "Darwin":
            return InjectionResult(injected=False, hold_reason="unsupported_host", detail="非 macOS 运行环境")
        orig = subprocess.run(["pbpaste"], capture_output=True, timeout=1.5)
        orig_bytes = orig.stdout if orig.returncode == 0 else b""
        try:
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=1.5, check=True)
            subprocess.run(
                ["osascript", "-e", 'tell application "System Events" to keystroke "v" using command down'],
                timeout=1.5,
                check=True,
            )
            time.sleep(gui_delay_ms / 1000.0)
            return InjectionResult(
                injected=True,
                paste_consumed=True,
                paste_shortcut="Cmd+V",
                clipboard_restore_status="restored",
                detail="已通过 Cmd+V 发送粘贴",
            )
        finally:
            cur = subprocess.run(["pbpaste"], capture_output=True, timeout=1.5)
            if cur.returncode == 0 and hashlib.sha256(cur.stdout).hexdigest() == hashlib.sha256(text.encode("utf-8")).hexdigest():
                subprocess.run(["pbcopy"], input=orig_bytes, timeout=1.5)

    def shutdown(self) -> None:
        self.stop_hotkey_listener()


class WindowsAdapter:
    """
    Architecture extension skeleton for future Windows support.
    Honest boundary: user32 RegisterHotKey and SendInput are NOT implemented in this release.
    Current release delivers full runtime implementation exclusively on Linux X11.
    """

    platform_name = "windows"
    runtime_verified = False
    implementation_status = "skeleton_not_implemented"

    def __init__(self) -> None:
        self._current_hotkey = "Ctrl+Shift+Space"

    def check_permissions(self) -> PermissionReport:
        is_win = platform.system() == "Windows"
        items = [
            PermissionItem(
                key="uac",
                label="Windows UIPI / 管理员窗口隔离",
                ok=is_win,
                detail="普通权限进程无法向提权（Administrator）窗口发送 SendInput",
                hint="向管理员终端输入时需以同等权限运行或改用手动复制",
            ),
            PermissionItem(
                key="hotkey",
                label="全局热键 (user32.RegisterHotKey)",
                ok=is_win,
                detail="需在 Windows 环境运行",
            ),
        ]
        return PermissionReport(
            platform="windows",
            adapter_name="WindowsAdapter",
            runtime_verified=False,
            items=items,
            platform_notes=[
                "【未实现骨架】WindowsAdapter 当前仅为 OSAdapter 接口占位骨架，RegisterHotKey 与 SendInput 注入均尚未实现；当前版本仅完整交付 Linux X11。"
            ],
        )

    def get_active_window(self) -> WindowInfo:
        return WindowInfo(title="Windows Foreground", wm_class="win32", app_label="Windows")

    def start_hotkey_listener(self, hotkey: str, on_trigger: Callable[[], None], on_cancel: Callable[[], None]) -> None:
        self._current_hotkey = parse_and_normalize_hotkey(hotkey)
        raise NotImplementedError("WindowsAdapter 当前仅为接口骨架，user32.RegisterHotKey 监听尚未实现")

    def set_cancel_grab(self, enabled: bool) -> None:
        pass

    def rebind_hotkey(self, new_hotkey: str) -> None:
        self._current_hotkey = parse_and_normalize_hotkey(new_hotkey)

    def stop_hotkey_listener(self) -> None:
        pass

    def inject_text_atomic(
        self,
        text: str,
        expected_window: Optional[WindowInfo],
        *,
        gui_delay_ms: int = 350,
        terminal_delay_ms: int = 250,
    ) -> InjectionResult:
        return InjectionResult(injected=False, hold_reason="not_implemented", detail="WindowsAdapter SendInput 注入尚未实现（仅骨架）")

    def shutdown(self) -> None:
        self.stop_hotkey_listener()
