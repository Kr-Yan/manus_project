from __future__ import annotations

import ctypes
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

from .x11_bindings import (
    CURRENT_TIME,
    PROP_MODE_REPLACE,
    SELECTION_CLEAR,
    SELECTION_NOTIFY,
    SELECTION_REQUEST,
    X11_NONE,
    XA_ATOM,
    XEvent,
    XSelectionRequestEvent,
)

MAX_CLIPBOARD_BACKUP_BYTES = 8 * 1024 * 1024  # 8 MB cap for non-text clipboard backup
XCLIP_TIMEOUT_SEC = 1.8  # <= 2s hard cap (Lens A #1)


@dataclass
class ClipboardSnapshot:
    """Multi-target MIME clipboard snapshot captured prior to transient paste injection."""

    has_content: bool = False
    mime: str = "UTF8_STRING"
    data: bytes = b""
    too_large_media: bool = False
    targets: Dict[str, bytes] = field(default_factory=dict)


class X11SelectionOwner:
    """
    Self-hosted X11 CLIPBOARD SelectionOwner window.
    Eliminates orphan xclip daemons during paste, detects SelectionClear concurrency races
    (external clipboard preemption), and observes SelectionRequest delivery.
    """

    def __init__(self, x11: ctypes.CDLL, display_name: str) -> None:
        self._x11 = x11
        self._display_name = display_name
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._dpy: Optional[int] = None
        self._win: int = 0
        self._thread: Optional[threading.Thread] = None

        self._payload: bytes = b""
        self._mime: str = "UTF8_STRING"
        self._targets: Dict[str, bytes] = {}
        self._transient: bool = False
        self._generation: int = 0
        self._owner_active: bool = False
        self._lost_ownership: bool = False
        self._consumed_event = threading.Event()

        self._atoms: Dict[str, int] = {}

    def start(self) -> bool:
        if self._thread and self._thread.is_alive():
            return True
        self._stop.clear()
        self._ready.clear()
        self._thread = threading.Thread(target=self._run, name="voxtype-x11-clipboard", daemon=True)
        self._thread.start()
        return self._ready.wait(timeout=2.0)

    def _run(self) -> None:
        dpy = self._x11.XOpenDisplay(self._display_name.encode("utf-8"))
        if not dpy:
            return
        self._dpy = dpy
        root = self._x11.XDefaultRootWindow(dpy)
        win = self._x11.XCreateSimpleWindow(dpy, root, -10, -10, 1, 1, 0, 0, 0)
        self._win = win

        for name in (
            "CLIPBOARD",
            "TARGETS",
            "TIMESTAMP",
            "UTF8_STRING",
            "STRING",
            "TEXT",
            "text/plain",
            "text/plain;charset=utf-8",
            "text/html",
            "image/png",
            "image/jpeg",
            "image/bmp",
            "x-kde-passwordManagerHint",
        ):
            self._atoms[name] = self._x11.XInternAtom(dpy, name.encode("utf-8"), 0)

        self._x11.XFlush(dpy)
        self._ready.set()

        ev = XEvent()
        try:
            while not self._stop.is_set():
                if self._x11.XPending(dpy) == 0:
                    time.sleep(0.01)
                    continue
                self._x11.XNextEvent(dpy, ctypes.byref(ev))
                if ev.type == SELECTION_CLEAR:
                    with self._lock:
                        self._owner_active = False
                        self._lost_ownership = True
                elif ev.type == SELECTION_REQUEST:
                    self._handle_selection_request(dpy, ev.xselectionrequest)
        finally:
            try:
                if win:
                    self._x11.XDestroyWindow(dpy, win)
                self._x11.XCloseDisplay(dpy)
            except Exception:
                pass
            self._dpy = None
            self._win = 0

    def _handle_selection_request(self, dpy: int, req: XSelectionRequestEvent) -> None:
        with self._lock:
            payload = self._payload
            mime = self._mime
            targets_map = dict(self._targets)
            transient = self._transient

        prop = req.property if req.property != X11_NONE else req.target
        notify = XEvent()
        notify.xselection.type = SELECTION_NOTIFY
        notify.xselection.display = dpy
        notify.xselection.requestor = req.requestor
        notify.xselection.selection = req.selection
        notify.xselection.target = req.target
        notify.xselection.property = X11_NONE
        notify.xselection.time = req.time

        targets_atom = self._atoms["TARGETS"]
        ts_atom = self._atoms["TIMESTAMP"]
        hint_atom = self._atoms["x-kde-passwordManagerHint"]

        def _atom_for(name: str) -> int:
            atom = self._atoms.get(name)
            if atom is None:
                atom = self._x11.XInternAtom(dpy, name.encode("utf-8"), 0)
                self._atoms[name] = atom
            return atom

        text_alias_names = ("UTF8_STRING", "text/plain;charset=utf-8", "text/plain", "STRING", "TEXT")

        if req.target == targets_atom:
            offered = [targets_atom, ts_atom]
            seen_atoms = set(offered)
            if targets_map:
                for t_name in targets_map:
                    a = _atom_for(t_name)
                    if a not in seen_atoms:
                        offered.append(a)
                        seen_atoms.add(a)
                if "UTF8_STRING" in targets_map:
                    for alias in text_alias_names:
                        a = _atom_for(alias)
                        if a not in seen_atoms:
                            offered.append(a)
                            seen_atoms.add(a)
            elif mime == "UTF8_STRING":
                for alias in text_alias_names:
                    a = _atom_for(alias)
                    if a not in seen_atoms:
                        offered.append(a)
                        seen_atoms.add(a)
            else:
                a = _atom_for(mime)
                if a not in seen_atoms:
                    offered.append(a)
            if transient:
                offered.append(hint_atom)
            arr = (ctypes.c_ulong * len(offered))(*offered)
            self._x11.XChangeProperty(
                dpy, req.requestor, prop, XA_ATOM, 32, PROP_MODE_REPLACE, ctypes.byref(arr), len(offered)
            )
            notify.xselection.property = prop
        elif req.target == ts_atom:
            ts = (ctypes.c_ulong * 1)(int(time.time()) & 0xFFFFFFFF)
            self._x11.XChangeProperty(
                dpy, req.requestor, prop, ts_atom, 32, PROP_MODE_REPLACE, ctypes.byref(ts), 1
            )
            notify.xselection.property = prop
        elif req.target == hint_atom and transient:
            secret = b"secret"
            buf = ctypes.create_string_buffer(secret, len(secret))
            self._x11.XChangeProperty(
                dpy, req.requestor, prop, self._atoms["UTF8_STRING"], 8, PROP_MODE_REPLACE, buf, len(secret)
            )
            notify.xselection.property = prop
        else:
            matched_data: Optional[bytes] = None
            text_atoms = {_atom_for(n) for n in text_alias_names}
            if targets_map:
                for t_name, t_bytes in targets_map.items():
                    if req.target == _atom_for(t_name):
                        matched_data = t_bytes
                        break
                if matched_data is None and "UTF8_STRING" in targets_map and req.target in text_atoms:
                    matched_data = targets_map["UTF8_STRING"]
            elif mime == "UTF8_STRING" and req.target in text_atoms:
                matched_data = payload
            elif mime != "UTF8_STRING" and req.target == _atom_for(mime):
                matched_data = payload

            if matched_data is not None:
                buf = ctypes.create_string_buffer(matched_data, len(matched_data)) if matched_data else None
                self._x11.XChangeProperty(
                    dpy, req.requestor, prop, req.target, 8, PROP_MODE_REPLACE, buf, len(matched_data)
                )
                notify.xselection.property = prop
                self._consumed_event.set()

        self._x11.XSendEvent(dpy, req.requestor, 0, 0, ctypes.byref(notify))
        self._x11.XFlush(dpy)

    def claim(
        self,
        data: bytes,
        *,
        mime: str = "UTF8_STRING",
        transient: bool = False,
        targets: Optional[Dict[str, bytes]] = None,
    ) -> Tuple[bool, int]:
        if not self._dpy or not self._win:
            return False, 0
        with self._lock:
            self._payload = data
            self._mime = mime
            self._targets = dict(targets) if targets else {}
            self._transient = transient
            self._generation += 1
            gen = self._generation
            self._lost_ownership = False
            self._consumed_event.clear()
            self._x11.XSetSelectionOwner(self._dpy, self._atoms["CLIPBOARD"], self._win, CURRENT_TIME)
            self._x11.XFlush(self._dpy)
            actual = self._x11.XGetSelectionOwner(self._dpy, self._atoms["CLIPBOARD"])
            self._owner_active = actual == self._win
            return self._owner_active, gen

    def wait_consumed(self, base_delay_ms: int, max_wait_ms: int = 800) -> bool:
        """Honor configured base_delay_ms floor and adaptively extend up to max_wait_ms if unconsumed."""
        base_sec = max(0.08, base_delay_ms / 1000.0)
        max_sec = max(base_sec, max_wait_ms / 1000.0)
        t0 = time.monotonic()
        while (time.monotonic() - t0) < base_sec:
            if self.was_preempted():
                return False
            time.sleep(0.03)
        if self._consumed_event.is_set():
            return True
        while (time.monotonic() - t0) < max_sec:
            if self.was_preempted():
                return False
            if self._consumed_event.wait(timeout=0.05):
                time.sleep(0.05)
                return True
        return self._consumed_event.is_set()

    def was_preempted(self) -> bool:
        if not self._dpy or not self._win:
            return True
        with self._lock:
            if self._lost_ownership or not self._owner_active:
                return True
            actual = self._x11.XGetSelectionOwner(self._dpy, self._atoms["CLIPBOARD"])
            return actual != self._win

    def stop(self) -> None:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.0)
