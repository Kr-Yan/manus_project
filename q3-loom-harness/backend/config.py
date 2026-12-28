"""Centralized runtime paths and constants for LoomHarness."""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = PROJECT_ROOT / "backend"
CATALOG_DIR = Path(os.environ.get("LOOM_CATALOG_DIR", str(PROJECT_ROOT / "plugin_catalog"))).resolve()
DATA_DIR = Path(os.environ.get("LOOM_DATA_DIR", str(PROJECT_ROOT / "data"))).resolve()
INSTALLED_DIR = DATA_DIR / "installed_plugins"
DB_PATH = DATA_DIR / "loom.db"
WORKSPACE_DIR = Path(
    os.environ.get("LOOM_WORKSPACE_DIR", str(PROJECT_ROOT / "sample_workspace"))
).resolve()
FRONTEND_DIST_DIR = PROJECT_ROOT / "frontend" / "dist"

DEFAULT_LIVE_MODEL = os.environ.get("LOOM_LIVE_MODEL", "gpt-6.1-sol")
DEFAULT_PLUGIN_TIMEOUT_SEC = 3.0
MAX_RPC_FRAME_BYTES = 1024 * 1024  # 1 MiB hard cap per NDJSON frame
DEFAULT_MAX_STEPS_PER_TURN = 10


def ensure_runtime_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    INSTALLED_DIR.mkdir(parents=True, exist_ok=True)
    WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
    (WORKSPACE_DIR / "reports").mkdir(parents=True, exist_ok=True)
