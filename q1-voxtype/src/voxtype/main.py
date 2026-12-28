from __future__ import annotations

import argparse
import asyncio
import atexit
import os
import signal
import sys
from pathlib import Path
from typing import Optional, Set

import uvicorn

from .audio import PulseAudioRecorder
from .engine import DictationEngine
from .hud_x11 import FloatingHUDX11
from .models import AppConfig
from .os_adapter import create_default_adapter
from .pipeline import LLMPolisher, ManusASRBackend
from .proc_guard import ProcessRegistry
from .server import create_app


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="VoxType Desktop Voice Input Daemon")
    p.add_argument("--host", default="127.0.0.1", help="Local control server bind host (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=8765, help="Local control server port (default: 8765)")
    p.add_argument("--display", default=None, help="X11 DISPLAY override (e.g. :99)")
    p.add_argument("--hotkey", default="Ctrl+Shift+Space", help="Global hotkey (default: Ctrl+Shift+Space)")
    p.add_argument("--audio-source", default=None, help="PulseAudio input source name")
    p.add_argument("--no-hud", action="store_true", help="Disable X11 floating HUD overlay")
    p.add_argument("--token-file", default=None, help="Optional mode-0600 path to write session Bearer token")
    p.add_argument("--allowed-host", action="append", default=[], help="Extra exact Host allowlist entry")
    p.add_argument("--llm-base-url", default=None, help="Override OpenAI-compatible LLM base URL")
    p.add_argument("--llm-timeout", type=float, default=12.0, help="LLM polish timeout in seconds")
    return p.parse_args(argv)


def main(argv: Optional[list[str]] = None) -> int:
    args = parse_args(argv)
    display = args.display or os.environ.get("DISPLAY") or ":0"
    child_env = {**os.environ, "DISPLAY": display}

    proc_registry = ProcessRegistry()
    adapter = create_default_adapter(proc_registry, display=display)
    asr = ManusASRBackend(proc_registry)
    polisher = LLMPolisher(
        model="gpt-6-luna",
        timeout_sec=args.llm_timeout,
        base_url=args.llm_base_url,
    )
    recorder = PulseAudioRecorder(proc_registry, env=child_env)
    hud = FloatingHUDX11(display=display, enabled=(not args.no_hud))

    config = AppConfig(hotkey=args.hotkey, audio_source=args.audio_source)
    engine = DictationEngine(
        os_adapter=adapter,
        asr=asr,
        polisher=polisher,
        recorder=recorder,
        hud=hud,
        config=config,
    )

    allowed_hosts: Set[str] = set(args.allowed_host or [])
    env_extra = os.environ.get("VOXTYPE_ALLOWED_HOSTS", "")
    for item in env_extra.split(","):
        if item.strip():
            allowed_hosts.add(item.strip())

    app = create_app(engine, port=args.port, allowed_hosts=allowed_hosts)

    if args.token_file:
        tf = Path(args.token_file)
        tf.write_text(app.state.session_token, encoding="utf-8")
        os.chmod(tf, 0o600)

    cleaned = False

    def cleanup() -> None:
        nonlocal cleaned
        if cleaned:
            return
        cleaned = True
        engine.shutdown()
        proc_registry.terminate_all()

    atexit.register(cleanup)

    @app.on_event("startup")
    async def _on_startup() -> None:
        engine.bind_loop(asyncio.get_running_loop())
        engine.start()

    @app.on_event("shutdown")
    async def _on_shutdown() -> None:
        cleanup()

    def _sig_handler(_signum, _frame) -> None:
        cleanup()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _sig_handler)
    signal.signal(signal.SIGINT, _sig_handler)

    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
