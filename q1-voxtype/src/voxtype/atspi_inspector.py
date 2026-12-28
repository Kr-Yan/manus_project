from __future__ import annotations

import os
import time
from typing import Optional

_ATSPI_IMPORT_ATTEMPTED = False
_ATSPI_MOD = None


def _get_atspi():
    global _ATSPI_IMPORT_ATTEMPTED, _ATSPI_MOD
    if not _ATSPI_IMPORT_ATTEMPTED:
        _ATSPI_IMPORT_ATTEMPTED = True
        try:
            import gi  # type: ignore[import-not-found]

            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi  # type: ignore[import-not-found]

            _ATSPI_MOD = Atspi
        except Exception:
            _ATSPI_MOD = None
    return _ATSPI_MOD


def atspi_available() -> bool:
    """Return True if AT-SPI2 bindings are importable and a D-Bus session bus is configured."""
    return bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS")) and _get_atspi() is not None


def detect_focused_password_control(
    *,
    timeout_ms: int = 160,
    max_depth: int = 14,
    max_nodes: int = 600,
) -> Optional[str]:
    """Query Linux AT-SPI2 accessibility tree with strict time/depth/node bounds.

    Returns a short reason string (e.g. ``atspi_password_control``) if the currently focused
    accessible control has role ``ATSPI_ROLE_PASSWORD_TEXT``; otherwise returns ``None``.
    Always fails safe (returns ``None``) if D-Bus / AT-SPI2 is unavailable.
    """
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return None
    Atspi = _get_atspi()
    if Atspi is None:
        return None

    deadline = time.monotonic() + max(0.03, timeout_ms / 1000.0)
    visited = 0

    def _walk(node, depth: int) -> Optional[str]:
        nonlocal visited
        if node is None or depth > max_depth or visited >= max_nodes or time.monotonic() >= deadline:
            return None
        visited += 1
        try:
            role = node.get_role()
            if role == Atspi.Role.PASSWORD_TEXT:
                st = node.get_state_set()
                if st is not None and st.contains(Atspi.StateType.FOCUSED):
                    return "atspi_password_control:password-text"
            n_children = node.get_child_count()
        except Exception:
            return None

        for idx in range(min(n_children, 64)):
            if visited >= max_nodes or time.monotonic() >= deadline:
                return None
            try:
                child = node.get_child_at_index(idx)
            except Exception:
                continue
            hit = _walk(child, depth + 1)
            if hit:
                return hit
        return None

    try:
        desktop = Atspi.get_desktop(0)
        if desktop is None:
            return None
        n_apps = desktop.get_child_count()
        for idx in range(min(n_apps, 32)):
            if visited >= max_nodes or time.monotonic() >= deadline:
                break
            try:
                app = desktop.get_child_at_index(idx)
            except Exception:
                continue
            hit = _walk(app, 0)
            if hit:
                return hit
    except Exception:
        return None
    return None
