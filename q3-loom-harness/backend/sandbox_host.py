"""Subprocess sandbox host for isolated LoomHarness plugins."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import sys
from pathlib import Path
from typing import Any

from .config import (
    BACKEND_DIR,
    DATA_DIR,
    DEFAULT_PLUGIN_TIMEOUT_SEC,
    MAX_RPC_FRAME_BYTES,
    WORKSPACE_DIR,
)


class PluginSandboxError(Exception):
    def __init__(self, code: str, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail


class PluginWorker:
    """Manages a single plugin's isolated subprocess lifecycle and serialized JSON-RPC calls."""

    def __init__(
        self,
        plugin_id: str,
        install_path: Path,
        timeout_sec: float = DEFAULT_PLUGIN_TIMEOUT_SEC,
        workspace_dir: Path | None = None,
        data_dir: Path | None = None,
    ) -> None:
        self.plugin_id = plugin_id
        self.install_path = install_path.resolve()
        self.timeout_sec = max(0.5, float(timeout_sec))
        self.workspace_dir = (workspace_dir or WORKSPACE_DIR).resolve()
        self.data_dir = (data_dir or DATA_DIR).resolve()

        self.proc: asyncio.subprocess.Process | None = None
        self.pid: int | None = None
        self.status: str = "STOPPED"
        self.last_error: str | None = None
        self.isolation: dict[str, Any] = {}
        self._req_counter = 0
        self._rpc_lock = asyncio.Lock()

    def _clean_env(self) -> dict[str, str]:
        """Strictly whitelisted environment; host secrets like OPENAI_API_KEY are NEVER passed."""
        return {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "PYTHONUNBUFFERED": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "LOOM_PLUGIN_ID": self.plugin_id,
            "LOOM_WORKSPACE_ROOT": str(self.workspace_dir),
            "LOOM_HOST_ROOT": str(BACKEND_DIR.resolve()),
            "LOOM_DATA_DIR": str(self.data_dir),
        }

    async def start(self) -> int:
        async with self._rpc_lock:
            if self.proc is not None and self.proc.returncode is None:
                return self.proc.pid
            runner_script = str((BACKEND_DIR / "sandbox_runner.py").resolve())
            self.proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",  # Isolated Python mode: ignores PYTHONPATH / user site-packages
                runner_script,
                str(self.install_path),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._clean_env(),
                start_new_session=True,  # Dedicated POSIX process group for clean killpg
                limit=MAX_RPC_FRAME_BYTES,
            )
            self.pid = self.proc.pid
            try:
                ready_line = await asyncio.wait_for(
                    self._read_frame(), timeout=min(self.timeout_sec + 2.0, 6.0)
                )
                ready = json.loads(ready_line)
                if (
                    not isinstance(ready, dict)
                    or ready.get("jsonrpc") != "2.0"
                    or ready.get("method") != "ready"
                ):
                    raise PluginSandboxError(
                        "PLUGIN_PROTOCOL_ERROR",
                        f"Unexpected startup handshake from plugin '{self.plugin_id}'",
                    )
                self.status = "RUNNING"
                self.last_error = None
                ready_params = ready.get("params")
                if isinstance(ready_params, dict) and isinstance(ready_params.get("isolation"), dict):
                    self.isolation = dict(ready_params["isolation"])
                return self.proc.pid
            except Exception as exc:
                stderr_hint = await self._drain_stderr_short()
                await self._force_kill_unlocked()
                self.status = "CRASHED"
                self.last_error = f"{exc}" + (f" | stderr: {stderr_hint}" if stderr_hint else "")
                if isinstance(exc, PluginSandboxError):
                    raise
                raise PluginSandboxError("PLUGIN_STARTUP_FAILED", self.last_error) from exc

    async def _read_frame(self) -> str:
        assert self.proc is not None and self.proc.stdout is not None
        try:
            raw = await self.proc.stdout.readline()
        except ValueError as exc:
            raise PluginSandboxError(
                "PLUGIN_FRAME_TOO_LARGE",
                f"Plugin '{self.plugin_id}' exceeded max RPC frame limit ({MAX_RPC_FRAME_BYTES} bytes).",
            ) from exc
        if not raw:
            code = self.proc.returncode
            if code is None:
                try:
                    code = await asyncio.wait_for(self.proc.wait(), timeout=0.3)
                except asyncio.TimeoutError:
                    code = -1
            raise PluginSandboxError(
                "PLUGIN_CRASHED",
                f"Plugin '{self.plugin_id}' terminated unexpectedly (exit code {code}).",
            )
        if len(raw) > MAX_RPC_FRAME_BYTES:
            raise PluginSandboxError(
                "PLUGIN_FRAME_TOO_LARGE",
                f"Plugin '{self.plugin_id}' output exceeded {MAX_RPC_FRAME_BYTES} bytes.",
            )
        return raw.decode("utf-8", errors="replace").strip()

    async def _drain_stderr_short(self) -> str:
        if self.proc is None or self.proc.stderr is None:
            return ""
        try:
            data = await asyncio.wait_for(self.proc.stderr.read(1024), timeout=0.15)
            return data.decode("utf-8", errors="replace").strip()[:300]
        except Exception:
            return ""

    async def _force_kill_unlocked(self) -> None:
        proc = self.proc
        if proc is None:
            self.pid = None
            return
        try:
            if proc.stdin is not None:
                try:
                    proc.stdin.close()
                except Exception:
                    pass
            if proc.returncode is None:
                try:
                    pgid = os.getpgid(proc.pid)
                    os.killpg(pgid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except PermissionError:
                    proc.kill()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
                except asyncio.TimeoutError:
                    pass
            else:
                await proc.wait()
        finally:
            self.proc = None
            self.pid = None

    async def stop(self) -> None:
        async with self._rpc_lock:
            if self.proc is not None and self.proc.returncode is None:
                try:
                    assert self.proc.stdin is not None
                    req = json.dumps({"jsonrpc": "2.0", "id": 0, "method": "shutdown"}) + "\n"
                    self.proc.stdin.write(req.encode("utf-8"))
                    await self.proc.stdin.drain()
                    await asyncio.wait_for(self.proc.wait(), timeout=1.0)
                except Exception:
                    await self._force_kill_unlocked()
            else:
                await self._force_kill_unlocked()
            self.proc = None
            self.pid = None
            self.status = "STOPPED"

    async def call(
        self,
        method: str,
        params: dict[str, Any],
        timeout_override: float | None = None,
    ) -> Any:
        if self.proc is None or self.proc.returncode is not None:
            await self.start()

        timeout = float(timeout_override if timeout_override is not None else self.timeout_sec)

        async with self._rpc_lock:
            if self.proc is None or self.proc.returncode is not None or self.proc.stdin is None:
                raise PluginSandboxError(
                    "PLUGIN_CRASHED", f"Plugin '{self.plugin_id}' process is not running."
                )

            self._req_counter += 1
            req_id = self._req_counter
            payload = json.dumps(
                {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
                ensure_ascii=False,
            ) + "\n"

            try:
                self.proc.stdin.write(payload.encode("utf-8"))
                await self.proc.stdin.drain()
                raw_resp = await asyncio.wait_for(self._read_frame(), timeout=timeout)
            except asyncio.TimeoutError as exc:
                await self._force_kill_unlocked()
                self.status = "DEGRADED"
                self.last_error = f"Timed out after {timeout:.1f}s; process group SIGKILLed."
                raise PluginSandboxError(
                    "PLUGIN_TIMEOUT",
                    f"Plugin '{self.plugin_id}' timed out after {timeout:.1f}s and its process group was forcefully terminated.",
                ) from exc
            except PluginSandboxError as exc:
                await self._force_kill_unlocked()
                self.status = "CRASHED"
                self.last_error = exc.message
                raise
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                await self._force_kill_unlocked()
                self.status = "CRASHED"
                self.last_error = f"Broken IPC pipe: {exc}"
                raise PluginSandboxError(
                    "PLUGIN_CRASHED",
                    f"Plugin '{self.plugin_id}' closed IPC pipe unexpectedly.",
                ) from exc

            try:
                resp = json.loads(raw_resp)
            except json.JSONDecodeError as exc:
                await self._force_kill_unlocked()
                self.status = "CRASHED"
                self.last_error = f"Malformed JSON-RPC frame: {raw_resp[:120]}"
                raise PluginSandboxError(
                    "PLUGIN_MALFORMED_OUTPUT",
                    f"Plugin '{self.plugin_id}' emitted malformed non-JSON frame and was terminated.",
                    detail=raw_resp[:200],
                ) from exc

            resp_id = resp.get("id") if isinstance(resp, dict) else None
            has_result = isinstance(resp, dict) and ("result" in resp)
            has_error = isinstance(resp, dict) and ("error" in resp)
            if (
                not isinstance(resp, dict)
                or resp.get("jsonrpc") != "2.0"
                or isinstance(resp_id, bool)
                or resp_id != req_id
                or not (has_result ^ has_error)
            ):
                await self._force_kill_unlocked()
                self.status = "CRASHED"
                self.last_error = f"Invalid JSON-RPC 2.0 envelope: {raw_resp[:120]}"
                raise PluginSandboxError(
                    "PLUGIN_MALFORMED_OUTPUT",
                    f"Plugin '{self.plugin_id}' emitted invalid JSON-RPC 2.0 envelope (expected object with non-bool matching id and exclusive result/error) and was terminated.",
                    detail=raw_resp[:200],
                )

            if has_error:
                err = resp["error"]
                if (
                    not isinstance(err, dict)
                    or "code" not in err
                    or isinstance(err["code"], bool)
                    or not isinstance(err["code"], int)
                    or "message" not in err
                    or not isinstance(err["message"], str)
                ):
                    await self._force_kill_unlocked()
                    self.status = "CRASHED"
                    self.last_error = f"Invalid JSON-RPC error payload: {raw_resp[:120]}"
                    raise PluginSandboxError(
                        "PLUGIN_MALFORMED_OUTPUT",
                        f"Plugin '{self.plugin_id}' emitted malformed JSON-RPC error field (requires integer code and string message) and was terminated.",
                    )
                err_data = err.get("data") if isinstance(err.get("data"), dict) else {}
                code_num = err["code"]
                app_code = err_data.get("app_code")
                if isinstance(app_code, str) and app_code:
                    code = app_code
                elif code_num == -32001:
                    code = "PERMISSION_DENIED"
                elif code_num == -32601:
                    code = "UNKNOWN_METHOD"
                else:
                    code = "PLUGIN_RUNTIME_ERROR"
                msg = err["message"]
                detail = err_data.get("detail") or err.get("detail")
                if code == "PERMISSION_DENIED":
                    self.last_error = msg
                raise PluginSandboxError(code, msg, detail=detail)

            self.status = "RUNNING"
            return resp.get("result")


class PluginSandboxHost:
    """Registry of active PluginWorkers with guaranteed clean shutdown."""

    def __init__(self, workspace_dir: Path | None = None, data_dir: Path | None = None) -> None:
        self.workspace_dir = (workspace_dir or WORKSPACE_DIR).resolve()
        self.data_dir = (data_dir or DATA_DIR).resolve()
        self._workers: dict[str, PluginWorker] = {}

    def get_worker_info(self, plugin_id: str) -> dict[str, Any]:
        w = self._workers.get(plugin_id)
        if w is None:
            return {
                "pid": None,
                "alive": False,
                "runtime_status": "STOPPED",
                "last_error": None,
                "isolation": {},
            }
        alive = w.proc is not None and w.proc.returncode is None
        return {
            "pid": w.pid if alive else None,
            "alive": alive,
            "runtime_status": "RUNNING" if alive else w.status,
            "last_error": w.last_error,
            "isolation": dict(w.isolation) if alive else {},
        }

    async def ensure_started(
        self, plugin_id: str, install_path: Path, timeout_sec: float
    ) -> PluginWorker:
        w = self._workers.get(plugin_id)
        if w is None or w.install_path != install_path.resolve():
            if w is not None:
                await w.stop()
            w = PluginWorker(
                plugin_id=plugin_id,
                install_path=install_path,
                timeout_sec=timeout_sec,
                workspace_dir=self.workspace_dir,
                data_dir=self.data_dir,
            )
            self._workers[plugin_id] = w
        if w.proc is None or w.proc.returncode is not None:
            await w.start()
        return w

    async def call_plugin(
        self,
        plugin_id: str,
        install_path: Path,
        timeout_sec: float,
        method: str,
        params: dict[str, Any],
        timeout_override: float | None = None,
    ) -> Any:
        w = await self.ensure_started(plugin_id, install_path, timeout_sec)
        return await w.call(method, params, timeout_override=timeout_override)

    async def stop_plugin(self, plugin_id: str) -> None:
        w = self._workers.pop(plugin_id, None)
        if w is not None:
            await w.stop()

    async def restart_plugin(
        self, plugin_id: str, install_path: Path, timeout_sec: float
    ) -> PluginWorker:
        await self.stop_plugin(plugin_id)
        return await self.ensure_started(plugin_id, install_path, timeout_sec)

    async def shutdown_all(self) -> None:
        for pid in list(self._workers.keys()):
            await self.stop_plugin(pid)
