from __future__ import annotations

import ctypes
import math
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

from .models import DictationState

_CWOverrideRedirect = 1 << 9
_CWBackPixel = 1 << 1
_CWBorderPixel = 1 << 3
_ZPixmap = 2
_InputHint = 1 << 0


class _XSetWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("background_pixmap", ctypes.c_ulong),
        ("background_pixel", ctypes.c_ulong),
        ("border_pixmap", ctypes.c_ulong),
        ("border_pixel", ctypes.c_ulong),
        ("bit_gravity", ctypes.c_int),
        ("win_gravity", ctypes.c_int),
        ("backing_store", ctypes.c_int),
        ("backing_planes", ctypes.c_ulong),
        ("backing_pixel", ctypes.c_ulong),
        ("save_under", ctypes.c_int),
        ("event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", ctypes.c_int),
        ("colormap", ctypes.c_ulong),
        ("cursor", ctypes.c_ulong),
    ]


class _XWMHints(ctypes.Structure):
    _fields_ = [
        ("flags", ctypes.c_long),
        ("input", ctypes.c_int),
        ("initial_state", ctypes.c_int),
        ("icon_pixmap", ctypes.c_ulong),
        ("icon_window", ctypes.c_ulong),
        ("icon_x", ctypes.c_int),
        ("icon_y", ctypes.c_int),
        ("icon_mask", ctypes.c_ulong),
        ("window_group", ctypes.c_ulong),
    ]


def _pick_cjk_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        ]
        if bold
        else [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Light.otf",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        ]
    )
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size, index=0)
            except Exception:
                continue
    return ImageFont.load_default()


@dataclass
class HUDModel:
    visible: bool = False
    state: DictationState = DictationState.IDLE
    primary_text: str = "就绪"
    secondary_text: str = ""
    hint_text: str = "Esc 取消"
    bars: List[float] = field(default_factory=lambda: [0.15] * 7)
    elapsed_sec: float = 0.0
    accent_hex: str = "#F43F5E"
    hide_at: float = 0.0


def render_hud_capsule_pil(model: HUDModel, width: int = 436, height: int = 62) -> Image.Image:
    """
    Render a studio-grade 2x supersampled anti-aliased dark glass capsule (#0F172A)
    with colored status ring, 7-bar live waveform, stage label, and 'Esc 取消' badge (Lens B #5).
    """
    scale = 2
    W, H = width * scale, height * scale
    # Subtle matte dark backing matching X11 non-composited desktop cleanly
    img = Image.new("RGBA", (W, H), (11, 15, 25, 255))
    draw = ImageDraw.Draw(img)

    # Color palette by state
    accent_map = {
        DictationState.RECORDING: ((244, 63, 94), (251, 113, 133)),      # Rose
        DictationState.TRANSCRIBING: ((56, 189, 248), (125, 211, 252)),  # Sky
        DictationState.POLISHING: ((129, 140, 248), (165, 180, 252)),    # Indigo
        DictationState.INJECTING: ((16, 185, 129), (52, 211, 153)),      # Emerald
        DictationState.IDLE: ((16, 185, 129), (52, 211, 153)),           # Emerald confirm
        DictationState.DEGRADED: ((245, 158, 11), (251, 191, 36)),       # Amber
        DictationState.ERROR: ((239, 68, 68), (248, 113, 113)),          # Red
    }
    accent, accent_hi = accent_map.get(model.state, ((56, 189, 248), (125, 211, 252)))

    # Outer dark glass capsule (#0F172A) with luminous status border ring
    pad = 4
    radius = (H - pad * 2) // 2
    draw.rounded_rectangle(
        [pad, pad, W - pad - 1, H - pad - 1],
        radius=radius,
        fill=(15, 23, 42, 255),
        outline=(*accent, 230),
        width=4,
    )
    # Subtle inner specular top-edge highlight
    draw.rounded_rectangle(
        [pad + 4, pad + 4, W - pad - 5, H - pad - 5],
        radius=max(8, radius - 4),
        fill=None,
        outline=(51, 65, 85, 150),
        width=2,
    )

    # Left status ring + glowing center dot
    cx, cy = 44, H // 2
    draw.ellipse([cx - 22, cy - 22, cx + 22, cy + 22], fill=(*accent, 42), outline=(*accent, 220), width=3)
    draw.ellipse([cx - 9, cy - 9, cx + 9, cy + 9], fill=(*accent_hi, 255))

    # 7-bar live waveform (or animated shimmer when processing)
    bar_x0 = 84
    bar_w = 7
    bar_gap = 7
    max_bar_h = 44
    phase = time.monotonic() * 6.5

    for idx in range(7):
        if model.state == DictationState.RECORDING:
            level = model.bars[idx] if idx < len(model.bars) else 0.15
            level = min(1.0, max(0.14, float(level)))
        elif model.state in (DictationState.TRANSCRIBING, DictationState.POLISHING):
            level = 0.28 + 0.45 * (0.5 + 0.5 * math.sin(phase - idx * 0.65))
        elif model.state in (DictationState.INJECTING, DictationState.IDLE):
            level = (0.30, 0.52, 0.72, 0.90, 0.72, 0.52, 0.30)[idx]
        else:
            level = 0.22
        bh = max(10, int(max_bar_h * level))
        bx = bar_x0 + idx * (bar_w + bar_gap)
        by0 = cy - bh // 2
        by1 = cy + bh // 2
        draw.rounded_rectangle([bx, by0, bx + bar_w, by1], radius=bar_w // 2, fill=(*accent_hi, 245))

    # Text block: primary stage label + secondary target app / timer
    font_main = _pick_cjk_font(28, bold=True)
    font_sub = _pick_cjk_font(20, bold=False)
    font_hint = _pick_cjk_font(19, bold=False)

    text_x = 196
    primary = model.primary_text[:20]
    secondary = model.secondary_text[:26]

    if secondary:
        draw.text((text_x, 22), primary, font=font_main, fill=(248, 250, 252, 255))
        draw.text((text_x, 64), secondary, font=font_sub, fill=(148, 163, 184, 255))
    else:
        draw.text((text_x, 42), primary, font=font_main, fill=(248, 250, 252, 255))

    # Right-side subtle keycap hint pill (e.g. "Esc 取消")
    if model.hint_text:
        hint_w = 132
        hint_h = 44
        hx1 = W - 26
        hx0 = hx1 - hint_w
        hy0 = cy - hint_h // 2
        hy1 = cy + hint_h // 2
        draw.rounded_rectangle(
            [hx0, hy0, hx1, hy1],
            radius=16,
            fill=(30, 41, 59, 255),
            outline=(71, 85, 105, 220),
            width=2,
        )
        bbox = draw.textbbox((0, 0), model.hint_text, font=font_hint)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        draw.text(
            (hx0 + (hint_w - tw) // 2, hy0 + (hint_h - th) // 2 - 3),
            model.hint_text,
            font=font_hint,
            fill=(203, 213, 225, 255),
        )

    # 2x supersampling LANCZOS downsample for razor-sharp anti-aliased edges
    return img.resize((width, height), Image.Resampling.LANCZOS)


class FloatingHUDX11:
    """Non-focus-stealing override_redirect X11 floating voice capsule HUD."""

    def __init__(self, display: Optional[str] = None, enabled: bool = True) -> None:
        self.display = display or os.environ.get("DISPLAY") or ":0"
        self.enabled = enabled
        self._width = 436
        self._height = 62
        self._lock = threading.Lock()
        self._model = HUDModel()
        self._stop = threading.Event()
        self._dirty = threading.Event()
        self._thread: Optional[threading.Thread] = None

        self._x11: Optional[ctypes.CDLL] = None
        self._libc: Optional[ctypes.CDLL] = None

    def start(self) -> None:
        if not self.enabled:
            return
        try:
            self._x11 = ctypes.CDLL("libX11.so.6")
            self._libc = ctypes.CDLL("libc.so.6")
            self._setup_x11_types()
        except Exception:
            self.enabled = False
            return

        self._stop.clear()
        self._thread = threading.Thread(target=self._render_loop, name="voxtype-hud-x11", daemon=True)
        self._thread.start()

    def _setup_x11_types(self) -> None:
        assert self._x11 is not None and self._libc is not None
        x = self._x11
        x.XInitThreads()
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x.XDefaultScreen.argtypes = [ctypes.c_void_p]
        x.XDefaultScreen.restype = ctypes.c_int
        x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x.XDefaultRootWindow.restype = ctypes.c_ulong
        x.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x.XDisplayWidth.restype = ctypes.c_int
        x.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x.XDisplayHeight.restype = ctypes.c_int
        x.XDefaultVisual.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x.XDefaultVisual.restype = ctypes.c_void_p
        x.XDefaultDepth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x.XDefaultDepth.restype = ctypes.c_int
        x.XCreateWindow.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(_XSetWindowAttributes),
        ]
        x.XCreateWindow.restype = ctypes.c_ulong
        x.XSetWMHints.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XWMHints)]
        x.XDefaultGC.argtypes = [ctypes.c_void_p, ctypes.c_int]
        x.XDefaultGC.restype = ctypes.c_void_p
        x.XMapRaised.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x.XUnmapWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x.XCreateImage.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.c_int,
            ctypes.c_int,
        ]
        x.XCreateImage.restype = ctypes.c_void_p
        x.XPutImage.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
            ctypes.c_uint,
        ]
        x.XDestroyImage.argtypes = [ctypes.c_void_p]
        x.XFlush.argtypes = [ctypes.c_void_p]

        self._libc.malloc.argtypes = [ctypes.c_size_t]
        self._libc.malloc.restype = ctypes.c_void_p
        self._libc.free.argtypes = [ctypes.c_void_p]
        self._libc.free.restype = None

    def update(
        self,
        *,
        visible: bool,
        state: DictationState,
        primary_text: str,
        secondary_text: str = "",
        hint_text: str = "Esc 取消",
        bars: Optional[List[float]] = None,
        auto_hide_sec: float = 0.0,
    ) -> None:
        with self._lock:
            self._model.visible = visible
            self._model.state = state
            self._model.primary_text = primary_text
            self._model.secondary_text = secondary_text
            self._model.hint_text = hint_text
            if bars is not None:
                self._model.bars = list(bars)
            self._model.hide_at = (time.monotonic() + auto_hide_sec) if (visible and auto_hide_sec > 0) else 0.0
        self._dirty.set()

    def update_bars(self, bars: List[float], elapsed_sec: float, target_label: str) -> None:
        mins = int(elapsed_sec) // 60
        secs = int(elapsed_sec) % 60
        with self._lock:
            if self._model.state != DictationState.RECORDING:
                return
            self._model.bars = list(bars)
            self._model.primary_text = f"聆听中  {mins:02d}:{secs:02d}"
            self._model.secondary_text = f"目标: {target_label} · 再按热键完成"
        self._dirty.set()

    def _render_loop(self) -> None:
        assert self._x11 is not None and self._libc is not None
        x = self._x11
        dpy = x.XOpenDisplay(self.display.encode("utf-8"))
        if not dpy:
            return

        screen = x.XDefaultScreen(dpy)
        root = x.XDefaultRootWindow(dpy)
        sw = x.XDisplayWidth(dpy, screen)
        sh = x.XDisplayHeight(dpy, screen)
        visual = x.XDefaultVisual(dpy, screen)
        depth = x.XDefaultDepth(dpy, screen)
        gc = x.XDefaultGC(dpy, screen)

        pos_x = max(16, (sw - self._width) // 2)
        pos_y = max(16, sh - self._height - 34)

        attrs = _XSetWindowAttributes()
        attrs.override_redirect = 1
        attrs.background_pixel = 0x0F172A
        attrs.border_pixel = 0x0F172A

        win = x.XCreateWindow(
            dpy,
            root,
            pos_x,
            pos_y,
            self._width,
            self._height,
            0,
            depth,
            1,  # InputOutput
            visual,
            _CWOverrideRedirect | _CWBackPixel | _CWBorderPixel,
            ctypes.byref(attrs),
        )
        hints = _XWMHints()
        hints.flags = _InputHint
        hints.input = 0  # Strictly non-focus-stealing
        x.XSetWMHints(dpy, win, ctypes.byref(hints))
        x.XFlush(dpy)

        mapped = False
        try:
            while not self._stop.is_set():
                self._dirty.wait(timeout=0.08)
                self._dirty.clear()
                with self._lock:
                    if self._model.visible and self._model.hide_at > 0 and time.monotonic() >= self._model.hide_at:
                        self._model.visible = False
                        self._model.hide_at = 0.0
                    snap = HUDModel(
                        visible=self._model.visible,
                        state=self._model.state,
                        primary_text=self._model.primary_text,
                        secondary_text=self._model.secondary_text,
                        hint_text=self._model.hint_text,
                        bars=list(self._model.bars),
                        hide_at=self._model.hide_at,
                    )

                if not snap.visible:
                    if mapped:
                        x.XUnmapWindow(dpy, win)
                        x.XFlush(dpy)
                        mapped = False
                    continue

                if not mapped:
                    x.XMapRaised(dpy, win)
                    mapped = True

                pil_img = render_hud_capsule_pil(snap, self._width, self._height)
                # X11 ZPixmap on little-endian 24/32-bit expects BGRA byte order
                raw_bgra = pil_img.tobytes("raw", "BGRA")
                nbytes = len(raw_bgra)
                c_buf = self._libc.malloc(nbytes)
                if not c_buf:
                    continue
                ctypes.memmove(c_buf, raw_bgra, nbytes)
                ximg = x.XCreateImage(
                    dpy,
                    visual,
                    depth,
                    _ZPixmap,
                    0,
                    c_buf,
                    self._width,
                    self._height,
                    32,
                    self._width * 4,
                )
                if ximg:
                    x.XPutImage(dpy, win, gc, ximg, 0, 0, 0, 0, self._width, self._height)
                    x.XDestroyImage(ximg)  # Also frees c_buf cleanly!
                    x.XFlush(dpy)
                else:
                    self._libc.free(c_buf)
        finally:
            try:
                if mapped:
                    x.XUnmapWindow(dpy, win)
                x.XDestroyWindow(dpy, win)
                x.XCloseDisplay(dpy)
            except Exception:
                pass

    def stop(self) -> None:
        self._stop.set()
        self._dirty.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.2)
