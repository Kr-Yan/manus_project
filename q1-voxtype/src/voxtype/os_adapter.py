from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from typing import Callable, Dict, List, Optional, Tuple

from .models import InjectionResult, PermissionItem, PermissionReport, WindowInfo, parse_and_normalize_hotkey
from .atspi_inspector import detect_focused_password_control
from .platform_skeletons import MacOSAdapter, WindowsAdapter
from .proc_guard import ProcessRegistry
from .window_classifier import SENSITIVE_WINDOW_PATTERNS, TERMINAL_CLASS_HINTS, classify_window
from .x11_bindings import (
    CONTROL_MASK,
    GRAB_MODE_ASYNC,
    KEY_PRESS,
    LOCK_MASK,
    MOD1_MASK,
    MOD2_MASK,
    MOD4_MASK,
    SHIFT_MASK,
    X11_KEYSYM_NAMES,
    XErrorHandlerType,
    XEvent,
    load_x11,
)
from .x11_clipboard import (
    MAX_CLIPBOARD_BACKUP_BYTES,
    XCLIP_TIMEOUT_SEC,
    ClipboardSnapshot,
    X11SelectionOwner,
)

# Backward-compatible internal alias
_X11SelectionOwner = X11SelectionOwner


class HotkeyConflictError(Exception):
    pass


class OSAdapter(ABC):
    """OS abstraction for global hotkey listening, active window inspection, and atomic paste injection."""

    platform_name: str = "unknown"
    runtime_verified: bool = False

    @abstractmethod
    def check_permissions(self) -> PermissionReport:
        raise NotImplementedError

    @abstractmethod
    def get_active_window(self) -> WindowInfo:
        raise NotImplementedError

    @abstractmethod
    def start_hotkey_listener(
        self,
        hotkey: str,
        on_trigger: Callable[[], None],
        on_cancel: Callable[[], None],
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    def set_cancel_grab(self, enabled: bool) -> None:
        raise NotImplementedError

    @abstractmethod
    def rebind_hotkey(self, new_hotkey: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def stop_hotkey_listener(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def inject_text_atomic(
        self,
        text: str,
        expected_window: Optional[WindowInfo],
        *,
        gui_delay_ms: int = 350,
        terminal_delay_ms: int = 250,
    ) -> InjectionResult:
        raise NotImplementedError

    def shutdown(self) -> None:
        self.stop_hotkey_listener()


# Register skeleton classes as virtual subclasses of OSAdapter for contract clarity
OSAdapter.register(MacOSAdapter)
OSAdapter.register(WindowsAdapter)


class LinuxX11Adapter(OSAdapter):
    """Full Linux X11 desktop adapter: XGrabKey + Active Window + Concurrent-Safe Clipboard + Paste."""

    platform_name = "linux-x11"
    runtime_verified = True

    def __init__(self, proc_registry: ProcessRegistry, display: Optional[str] = None) -> None:
        self._procs = proc_registry
        self.display = display or os.environ.get("DISPLAY") or ":0"
        self._env = {**os.environ, "DISPLAY": self.display}
        self._x11 = load_x11()
        self._clipboard_tx_lock = threading.Lock()
        self._hotkey_lock = threading.Lock()

        self._hk_dpy: Optional[int] = None
        self._hk_root: int = 0
        self._hk_stop = threading.Event()
        self._hk_thread: Optional[threading.Thread] = None
        self._current_hotkey: Optional[str] = None
        self._current_grab: Optional[Tuple[int, int]] = None  # (keycode, mod_mask)
        self._cancel_keycode: int = 0
        self._cancel_grabbed: bool = False
        self._on_trigger: Optional[Callable[[], None]] = None
        self._on_cancel: Optional[Callable[[], None]] = None
        self._last_x11_error_code: int = 0

        # Keep ctypes callback reference alive so GC never frees it!
        self._error_handler_cb = XErrorHandlerType(self._on_x11_error)
        self._x11.XSetErrorHandler(self._error_handler_cb)

        self._sel_owner = X11SelectionOwner(self._x11, self.display)
        self._sel_owner.start()

    def _on_x11_error(self, _dpy, err_ptr) -> int:
        try:
            self._last_x11_error_code = int(err_ptr.contents.error_code)
        except Exception:
            self._last_x11_error_code = 1
        return 0

    def check_permissions(self) -> PermissionReport:
        session_type = os.environ.get("XDG_SESSION_TYPE", "x11").lower()
        is_wayland = session_type == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))

        dpy_ok = False
        try:
            d = self._x11.XOpenDisplay(self.display.encode("utf-8"))
            if d:
                dpy_ok = True
                self._x11.XCloseDisplay(d)
        except Exception:
            dpy_ok = False

        xdotool_ok = shutil.which("xdotool") is not None
        xclip_ok = shutil.which("xclip") is not None
        parec_ok = shutil.which("parec") is not None
        asr_ok = shutil.which("manus-speech-to-text") is not None

        pulse_ok = False
        pulse_detail = "未检测到 PulseAudio 录音源"
        if parec_ok and shutil.which("pactl"):
            try:
                res = subprocess.run(
                    ["pactl", "info"],
                    env=self._env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=1.5,
                )
                if res.returncode == 0:
                    pulse_ok = True
                    pulse_detail = "PulseAudio 音频服务已就绪"
            except Exception:
                pass

        items = [
            PermissionItem(
                key="display",
                label="X11 桌面会话",
                ok=dpy_ok and not is_wayland,
                detail=f"DISPLAY={self.display} 已连接" if dpy_ok else f"无法连接 X11 ({self.display})",
                hint="Linux Wayland 会话需切换至 X11 或 XWayland 方可使用全局 XGrabKey 热键" if is_wayland else None,
            ),
            PermissionItem(
                key="hotkey",
                label="全局快捷键监听 (XGrabKey)",
                ok=dpy_ok and self._current_grab is not None,
                detail=f"已注册 {self._current_hotkey}" if self._current_grab else "尚未注册或热键冲突",
                hint="若提示热键冲突，请在左侧切换其他组合键（如 Ctrl+Shift+Space）",
            ),
            PermissionItem(
                key="microphone",
                label="麦克风采集 (PulseAudio)",
                ok=parec_ok and pulse_ok,
                detail=pulse_detail if parec_ok else "缺少 parec 工具",
                hint="请确认 PulseAudio 服务运行并已选择有效输入源",
            ),
            PermissionItem(
                key="injection",
                label="跨应用注入与剪贴板保护",
                ok=xdotool_ok and xclip_ok and self._sel_owner is not None,
                detail="SelectionOwner + xdotool + xclip 就绪" if (xdotool_ok and xclip_ok) else "缺少 xdotool 或 xclip",
            ),
            PermissionItem(
                key="asr",
                label="真实语音识别引擎",
                ok=asr_ok,
                detail="manus-speech-to-text 可用" if asr_ok else "未检测到 ASR CLI",
            ),
        ]

        notes = [
            "当前版本仅交付 Linux X11 完整实现（已在本沙箱通过 Xvfb + openbox + PulseAudio + Chromium/xterm 真跑验证）。",
            "macOS (CGEventTap) 与 Windows (RegisterHotKey / SendInput) 当前仅为 OSAdapter 接口扩展骨架（未实现原生热键与注入），留待后续独立平台迭代。",
            "Linux Wayland 因合成器隔离不支持 X11 XGrabKey/xdotool；开启 D-Bus/AT-SPI2 无障碍树时可识别浏览器等应用内密码输入框（ROLE_PASSWORD_TEXT），未启用无障碍树的应用则回退至 X11 窗口级分类。",
        ]
        return PermissionReport(
            platform="linux-x11",
            adapter_name="LinuxX11Adapter",
            runtime_verified=True,
            items=items,
            platform_notes=notes,
        )

    def _run_x11_cmd(
        self,
        cmd: List[str],
        *,
        timeout: float = XCLIP_TIMEOUT_SEC,
        input_bytes: Optional[bytes] = None,
    ) -> Tuple[int, bytes]:
        """Run bounded X11 helper commands with strict DEVNULL stderr and PGID/SID cleanup (Lens A #1)."""
        tracked = self._procs.spawn(
            cmd,
            role="x11_helper",
            env=self._env,
            stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        try:
            out, _ = tracked.popen.communicate(input=input_bytes, timeout=timeout)
            return tracked.popen.returncode or 0, out or b""
        except subprocess.TimeoutExpired:
            self._procs.terminate(tracked, grace_sec=0.2)
            return -1, b""
        finally:
            self._procs.terminate(tracked, grace_sec=0.15)

    def get_active_window(self) -> WindowInfo:
        rc, out = self._run_x11_cmd(["xdotool", "getactivewindow"], timeout=1.2)
        if rc != 0 or not out.strip().isdigit():
            return WindowInfo()
        win_id = int(out.strip())

        _, title_b = self._run_x11_cmd(["xdotool", "getwindowname", str(win_id)], timeout=1.2)
        title = title_b.decode("utf-8", errors="replace").strip()

        wm_class = "unknown"
        rc_prop, prop_b = self._run_x11_cmd(["xprop", "-id", str(win_id), "WM_CLASS"], timeout=1.2)
        if rc_prop == 0 and prop_b:
            prop_s = prop_b.decode("utf-8", errors="replace")
            if "=" in prop_s:
                rhs = prop_s.split("=", 1)[1].strip()
                parts = [p.strip().strip('"') for p in rhs.split(",") if p.strip()]
                if parts:
                    wm_class = ".".join(parts)

        info = classify_window(win_id, title, wm_class)
        if not info.is_sensitive:
            pw_reason = detect_focused_password_control(timeout_ms=150)
            if pw_reason:
                info.is_sensitive = True
                info.sensitive_reason = pw_reason
        return info

    def _hotkey_to_x11(self, dpy: int, hotkey: str) -> Tuple[int, int]:
        norm = parse_and_normalize_hotkey(hotkey)
        parts = norm.split("+")
        mod_mask = 0
        for m in parts[:-1]:
            low = m.lower()
            if low == "ctrl":
                mod_mask |= CONTROL_MASK
            elif low == "alt":
                mod_mask |= MOD1_MASK
            elif low == "shift":
                mod_mask |= SHIFT_MASK
            elif low == "super":
                mod_mask |= MOD4_MASK
        key_name = X11_KEYSYM_NAMES.get(parts[-1].lower())
        if not key_name:
            raise ValueError(f"无法映射 X11 按键: {parts[-1]}")
        keysym = self._x11.XStringToKeysym(key_name)
        if not keysym:
            raise ValueError(f"X11 KeySym 无效: {parts[-1]}")
        keycode = int(self._x11.XKeysymToKeycode(dpy, keysym))
        if keycode == 0:
            raise ValueError(f"X11 KeyCode 不可用: {parts[-1]}")
        return keycode, mod_mask

    def _grab_four_masks(self, dpy: int, root: int, keycode: int, mod_mask: int) -> None:
        self._last_x11_error_code = 0
        grabbed: List[int] = []
        for extra in (0, LOCK_MASK, MOD2_MASK, LOCK_MASK | MOD2_MASK):
            m = mod_mask | extra
            self._x11.XGrabKey(dpy, keycode, m, root, 0, GRAB_MODE_ASYNC, GRAB_MODE_ASYNC)
            grabbed.append(m)
        self._x11.XSync(dpy, 0)
        if self._last_x11_error_code == 10:  # BadAccess (hotkey already grabbed)
            for m in grabbed:
                self._x11.XUngrabKey(dpy, keycode, m, root)
            self._x11.XSync(dpy, 0)
            raise HotkeyConflictError("目标全局热键已被其他应用占用 (X11 BadAccess)")

    def _ungrab_four_masks(self, dpy: int, root: int, keycode: int, mod_mask: int) -> None:
        for extra in (0, LOCK_MASK, MOD2_MASK, LOCK_MASK | MOD2_MASK):
            self._x11.XUngrabKey(dpy, keycode, mod_mask | extra, root)
        self._x11.XSync(dpy, 0)

    def start_hotkey_listener(
        self,
        hotkey: str,
        on_trigger: Callable[[], None],
        on_cancel: Callable[[], None],
    ) -> None:
        with self._hotkey_lock:
            self._on_trigger = on_trigger
            self._on_cancel = on_cancel
            dpy = self._x11.XOpenDisplay(self.display.encode("utf-8"))
            if not dpy:
                raise RuntimeError(f"无法打开 X11 Display: {self.display}")
            root = self._x11.XDefaultRootWindow(dpy)
            keycode, mod_mask = self._hotkey_to_x11(dpy, hotkey)
            try:
                self._grab_four_masks(dpy, root, keycode, mod_mask)
            except Exception:
                self._x11.XCloseDisplay(dpy)
                raise

            esc_sym = self._x11.XStringToKeysym(b"Escape")
            self._cancel_keycode = int(self._x11.XKeysymToKeycode(dpy, esc_sym))
            self._hk_dpy = dpy
            self._hk_root = root
            self._current_hotkey = parse_and_normalize_hotkey(hotkey)
            self._current_grab = (keycode, mod_mask)
            self._hk_stop.clear()
            self._hk_thread = threading.Thread(target=self._hotkey_loop, name="voxtype-x11-hotkey", daemon=True)
            self._hk_thread.start()

    def set_cancel_grab(self, enabled: bool) -> None:
        """Grab Escape ONLY during active RECORDING so normal apps keep Escape when IDLE."""
        with self._hotkey_lock:
            if not self._hk_dpy or not self._cancel_keycode:
                return
            if enabled and not self._cancel_grabbed:
                try:
                    self._grab_four_masks(self._hk_dpy, self._hk_root, self._cancel_keycode, 0)
                    self._cancel_grabbed = True
                except HotkeyConflictError:
                    self._cancel_grabbed = False
            elif not enabled and self._cancel_grabbed:
                self._ungrab_four_masks(self._hk_dpy, self._hk_root, self._cancel_keycode, 0)
                self._cancel_grabbed = False

    def rebind_hotkey(self, new_hotkey: str) -> None:
        """Atomic hotkey rebind (I1): grab new key first; rollback with zero side effects on conflict."""
        norm = parse_and_normalize_hotkey(new_hotkey)
        with self._hotkey_lock:
            if norm == self._current_hotkey:
                return
            if not self._hk_dpy:
                self._current_hotkey = norm
                return
            new_kc, new_mod = self._hotkey_to_x11(self._hk_dpy, norm)
            old_grab = self._current_grab
            self._grab_four_masks(self._hk_dpy, self._hk_root, new_kc, new_mod)
            if old_grab is not None:
                self._ungrab_four_masks(self._hk_dpy, self._hk_root, old_grab[0], old_grab[1])
            self._current_hotkey = norm
            self._current_grab = (new_kc, new_mod)

    def _hotkey_loop(self) -> None:
        ev = XEvent()
        while not self._hk_stop.is_set():
            dpy = self._hk_dpy
            if not dpy:
                break
            if self._x11.XPending(dpy) == 0:
                time.sleep(0.015)
                continue
            with self._hotkey_lock:
                if not self._hk_dpy or self._x11.XPending(self._hk_dpy) == 0:
                    continue
                self._x11.XNextEvent(self._hk_dpy, ctypes.byref(ev))
                cur_grab = self._current_grab
                cancel_kc = self._cancel_keycode
                cancel_on = self._cancel_grabbed
                on_trigger = self._on_trigger
                on_cancel = self._on_cancel

            if ev.type == KEY_PRESS:
                kc = int(ev.xkey.keycode)
                clean_state = int(ev.xkey.state) & ~(LOCK_MASK | MOD2_MASK)
                if cur_grab and kc == cur_grab[0] and (clean_state & cur_grab[1]) == cur_grab[1]:
                    if on_trigger:
                        threading.Thread(target=on_trigger, daemon=True).start()
                elif cancel_on and kc == cancel_kc:
                    if on_cancel:
                        threading.Thread(target=on_cancel, daemon=True).start()

    def stop_hotkey_listener(self) -> None:
        self._hk_stop.set()
        if self._hk_thread and self._hk_thread.is_alive():
            self._hk_thread.join(timeout=1.0)
        with self._hotkey_lock:
            if self._hk_dpy:
                try:
                    if self._cancel_grabbed and self._cancel_keycode:
                        self._ungrab_four_masks(self._hk_dpy, self._hk_root, self._cancel_keycode, 0)
                    if self._current_grab:
                        self._ungrab_four_masks(self._hk_dpy, self._hk_root, self._current_grab[0], self._current_grab[1])
                    self._x11.XCloseDisplay(self._hk_dpy)
                except Exception:
                    pass
                self._hk_dpy = None
                self._current_grab = None
                self._cancel_grabbed = False

    def _snapshot_clipboard(self) -> ClipboardSnapshot:
        """Read current X11 clipboard safely via bounded xclip, preserving multi-target rich MIME (UTF8 + HTML)."""
        rc_t, targets_b = self._run_x11_cmd(
            ["xclip", "-selection", "clipboard", "-o", "-t", "TARGETS"],
            timeout=XCLIP_TIMEOUT_SEC,
        )
        if rc_t != 0 or not targets_b.strip():
            return ClipboardSnapshot(has_content=False)

        targets = [line.strip() for line in targets_b.decode("utf-8", errors="replace").splitlines() if line.strip()]
        rich_text_candidates = ("UTF8_STRING", "text/html", "text/plain;charset=utf-8", "text/plain", "STRING")
        if any(t in targets for t in rich_text_candidates):
            captured: Dict[str, bytes] = {}
            total_bytes = 0
            primary_data = b""
            primary_mime = "UTF8_STRING"

            # Prefer UTF8_STRING (or fallback text target) + preserve text/html when co-present
            ordered_fetch: List[str] = []
            if "UTF8_STRING" in targets:
                ordered_fetch.append("UTF8_STRING")
            elif "text/plain;charset=utf-8" in targets:
                ordered_fetch.append("text/plain;charset=utf-8")
            elif "text/plain" in targets:
                ordered_fetch.append("text/plain")
            elif "STRING" in targets:
                ordered_fetch.append("STRING")
            if "text/html" in targets:
                ordered_fetch.append("text/html")

            for mime_name in ordered_fetch:
                rc_d, data = self._run_x11_cmd(
                    ["xclip", "-selection", "clipboard", "-o", "-t", mime_name],
                    timeout=XCLIP_TIMEOUT_SEC,
                )
                if rc_d == 0:
                    if total_bytes + len(data) > MAX_CLIPBOARD_BACKUP_BYTES:
                        return ClipboardSnapshot(has_content=True, mime=mime_name, too_large_media=True)
                    total_bytes += len(data)
                    norm_key = "UTF8_STRING" if mime_name in ("UTF8_STRING", "text/plain;charset=utf-8", "text/plain", "STRING") else mime_name
                    captured[norm_key] = data
                    if norm_key == "UTF8_STRING":
                        primary_data = data
                        primary_mime = "UTF8_STRING"
                    elif not primary_data:
                        primary_data = data
                        primary_mime = mime_name

            if captured:
                return ClipboardSnapshot(
                    has_content=True,
                    mime=primary_mime,
                    data=primary_data,
                    targets=captured,
                )
            return ClipboardSnapshot(has_content=False)

        for img_mime in ("image/png", "image/jpeg", "image/bmp"):
            if img_mime in targets:
                rc_i, data = self._run_x11_cmd(
                    ["xclip", "-selection", "clipboard", "-o", "-t", img_mime],
                    timeout=XCLIP_TIMEOUT_SEC,
                )
                if rc_i != 0:
                    return ClipboardSnapshot(has_content=False)
                if len(data) > MAX_CLIPBOARD_BACKUP_BYTES:
                    return ClipboardSnapshot(has_content=True, mime=img_mime, too_large_media=True)
                return ClipboardSnapshot(has_content=True, mime=img_mime, data=data)

        return ClipboardSnapshot(has_content=True, mime=targets[0], too_large_media=True)

    def inject_text_atomic(
        self,
        text: str,
        expected_window: Optional[WindowInfo],
        *,
        gui_delay_ms: int = 350,
        terminal_delay_ms: int = 250,
    ) -> InjectionResult:
        t0 = time.monotonic()
        if not text:
            return InjectionResult(injected=False, hold_reason="empty_text", detail="待注入文本为空")

        with self._clipboard_tx_lock:
            current_win = self.get_active_window()

            # Security check 1: Sensitive password/keychain window guard
            if current_win.is_sensitive:
                return InjectionResult(
                    injected=False,
                    hold_reason="sensitive_window",
                    detail=f"检测到敏感安全窗口（{current_win.app_label}），已中止自动粘贴并暂存文本",
                    clipboard_restore_status="preserved_untouched",
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                )

            # Security check 1b: Unknown / unidentifiable active window -> hold safely
            if current_win.window_id <= 0:
                return InjectionResult(
                    injected=False,
                    hold_reason="unknown_window",
                    detail="未能识别当前活跃窗口 ID，为防误贴已暂存文本供手动复制",
                    clipboard_restore_status="preserved_untouched",
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                )

            # Security check 2: Focus drift guard
            if expected_window and expected_window.window_id > 0 and current_win.window_id != expected_window.window_id:
                return InjectionResult(
                    injected=False,
                    hold_reason="focus_changed",
                    detail=f"活跃焦点已从 {expected_window.app_label} 切换至 {current_win.app_label}，为防误贴已暂存文本",
                    clipboard_restore_status="preserved_untouched",
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                )

            snapshot = self._snapshot_clipboard()
            if snapshot.too_large_media:
                return InjectionResult(
                    injected=False,
                    hold_reason="clipboard_large_media",
                    detail="原剪贴板包含大体积非文本媒体，为防丢失未覆盖，请在控制中心手动复制",
                    clipboard_restore_status="preserved_untouched",
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                )

            payload_bytes = text.encode("utf-8")
            shortcut = "ctrl+shift+v" if current_win.is_terminal else "ctrl+v"
            shortcut_label = "Ctrl+Shift+V" if current_win.is_terminal else "Ctrl+V"
            wait_ms = terminal_delay_ms if current_win.is_terminal else gui_delay_ms

            paste_consumed = False
            restore_status = "not_needed"
            injected_ok = False
            detail = ""
            claimed = False

            # Security check 3: Re-verify focus & sensitivity AFTER potentially slow clipboard snapshot,
            # immediately BEFORE claiming clipboard or sending paste keystrokes (zero clipboard side effects).
            pre_paste_win = self.get_active_window()
            if pre_paste_win.is_sensitive:
                return InjectionResult(
                    injected=False,
                    hold_reason="sensitive_window",
                    detail=f"发键前复核检测到敏感窗口（{pre_paste_win.app_label}），已中止粘贴并暂存文本",
                    clipboard_restore_status="preserved_untouched",
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                )
            if pre_paste_win.window_id != current_win.window_id or (
                expected_window and expected_window.window_id > 0 and pre_paste_win.window_id != expected_window.window_id
            ):
                return InjectionResult(
                    injected=False,
                    hold_reason="focus_changed",
                    detail=f"发键前焦点由 {current_win.app_label} 切换至 {pre_paste_win.app_label}，已拦截粘贴并暂存文本",
                    clipboard_restore_status="preserved_untouched",
                    elapsed_ms=int((time.monotonic() - t0) * 1000),
                )

            try:
                claimed, _gen = self._sel_owner.claim(payload_bytes, mime="UTF8_STRING", transient=True)
                if not claimed:
                    return InjectionResult(
                        injected=False,
                        hold_reason="clipboard_claim_failed",
                        detail="无法获取 X11 剪贴板所有权，已暂存文本",
                        clipboard_restore_status="preserved_untouched",
                        elapsed_ms=int((time.monotonic() - t0) * 1000),
                    )

                rc_paste, _ = self._run_x11_cmd(
                    ["xdotool", "key", "--clearmodifiers", shortcut],
                    timeout=1.5,
                )
                injected_ok = rc_paste == 0

                paste_consumed = self._sel_owner.wait_consumed(base_delay_ms=wait_ms, max_wait_ms=800)
                if not injected_ok:
                    detail = "发送系统粘贴快捷键失败"
                elif paste_consumed:
                    detail = f"已发送 {shortcut_label} 且目标应用（{current_win.app_label}）已读取剪贴板"
                else:
                    detail = f"已发送 {shortcut_label} 至 {current_win.app_label}（未收到剪贴板读取回执，请确认光标处落字）"
            finally:
                # Only touch clipboard restoration if we actually claimed transient ownership!
                if claimed:
                    try:
                        if self._sel_owner.was_preempted():
                            restore_status = "skipped_external_mutation"
                        elif snapshot.has_content:
                            ok_r, _ = self._sel_owner.claim(
                                snapshot.data,
                                mime=snapshot.mime,
                                transient=False,
                                targets=snapshot.targets or None,
                            )
                            restore_status = "restored" if ok_r else "restore_failed"
                        else:
                            self._sel_owner.claim(b"", mime="UTF8_STRING", transient=True)
                            restore_status = "cleared_empty"
                    except Exception:
                        restore_status = "restore_error"

            return InjectionResult(
                injected=injected_ok,
                paste_consumed=paste_consumed,
                paste_shortcut=shortcut_label,
                clipboard_restore_status=restore_status,
                detail=detail,
                elapsed_ms=int((time.monotonic() - t0) * 1000),
            )

    def shutdown(self) -> None:
        self.stop_hotkey_listener()
        self._sel_owner.stop()
        self._procs.terminate_role("x11_helper")


def create_default_adapter(proc_registry: ProcessRegistry, display: Optional[str] = None) -> OSAdapter:
    sys_name = platform.system()
    if sys_name == "Darwin":
        return MacOSAdapter()  # type: ignore[return-value]
    if sys_name == "Windows":
        return WindowsAdapter()  # type: ignore[return-value]
    return LinuxX11Adapter(proc_registry, display=display)


__all__ = [
    "ClipboardSnapshot",
    "HotkeyConflictError",
    "LinuxX11Adapter",
    "MAX_CLIPBOARD_BACKUP_BYTES",
    "MacOSAdapter",
    "OSAdapter",
    "SENSITIVE_WINDOW_PATTERNS",
    "TERMINAL_CLASS_HINTS",
    "WindowsAdapter",
    "X11SelectionOwner",
    "XCLIP_TIMEOUT_SEC",
    "_X11SelectionOwner",
    "classify_window",
    "create_default_adapter",
]
