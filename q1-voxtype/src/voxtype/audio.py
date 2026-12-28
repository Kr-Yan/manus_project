from __future__ import annotations

import math
import os
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .proc_guard import ProcessRegistry, TrackedProcess

SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2  # s16le
MAX_AUDIO_BYTES = 10 * 1024 * 1024  # 10 MB hard cap (I3)
MIN_RECORDING_MS = 300
SILENCE_PEAK_RMS_THRESHOLD = 0.008


class AudioError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class RecordedAudio:
    session_dir: Path
    wav_path: Path
    duration_ms: int
    peak_rms: float
    byte_size: int


def _is_tmpfs_mount(path: Path) -> bool:
    """Verify via /proc/mounts that `path` resides on a genuine Linux tmpfs mount."""
    try:
        resolved = os.path.realpath(str(path))
        best_mount = ""
        best_fstype = ""
        with open("/proc/mounts", "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mnt, fstype = parts[1], parts[2]
                if resolved == mnt or resolved.startswith(mnt.rstrip("/") + "/"):
                    if len(mnt) >= len(best_mount):
                        best_mount = mnt
                        best_fstype = fstype
        return best_fstype == "tmpfs"
    except OSError:
        return False


def create_ephemeral_session_dir(session_id: int, *, privacy_ram_only: bool = True) -> Path:
    """Create a mode-0700 RAM-backed temp directory under /dev/shm.

    When privacy_ram_only is True (default), fail closed if /dev/shm is unavailable rather than
    silently writing audio to persistent /tmp storage.
    """
    shm = Path("/dev/shm")
    if shm.is_dir() and os.access(str(shm), os.W_OK) and _is_tmpfs_mount(shm):
        base = shm
    elif privacy_ram_only:
        raise AudioError(
            "TMPFS_UNAVAILABLE",
            "隐私模式要求 /dev/shm 为可写 tmpfs；当前内存文件系统不可用或非 tmpfs，已拒绝降级写入磁盘 /tmp",
        )
    else:
        base = Path(tempfile.gettempdir())
    path = Path(tempfile.mkdtemp(prefix=f"voxtype_s{session_id}_", dir=str(base)))
    os.chmod(path, 0o700)
    return path


def wipe_session_dir(session_dir: Optional[Path]) -> None:
    """Securely unlink all audio & ASR sidecar files in the ephemeral directory."""
    if session_dir is None:
        return
    try:
        if session_dir.exists():
            for child in session_dir.iterdir():
                if child.is_file():
                    try:
                        # Truncate before unlink to drop content immediately in tmpfs
                        with open(child, "r+b") as fh:
                            fh.truncate(0)
                    except OSError:
                        pass
                    try:
                        child.unlink(missing_ok=True)
                    except OSError:
                        pass
            shutil.rmtree(session_dir, ignore_errors=True)
    except OSError:
        pass


def compute_pcm_rms(chunk: bytes) -> float:
    """Compute normalized RMS amplitude (0.0 .. 1.0) for s16le PCM bytes."""
    n_samples = len(chunk) // 2
    if n_samples <= 0:
        return 0.0
    samples = struct.unpack(f"<{n_samples}h", chunk[: n_samples * 2])
    sum_sq = 0.0
    for s in samples:
        sum_sq += s * s
    rms = math.sqrt(sum_sq / n_samples) / 32768.0
    return min(1.0, max(0.0, rms))


def compute_wav_metrics(wav_bytes: bytes) -> Tuple[int, float]:
    """Validate WAV header strictly (I2) and return (duration_ms, peak_rms)."""
    if not wav_bytes or len(wav_bytes) < 44:
        raise AudioError("INVALID_WAV", "音频文件过小或缺少合法 WAV 文件头")
    if len(wav_bytes) > MAX_AUDIO_BYTES:
        raise AudioError("AUDIO_TOO_LARGE", f"音频体积超出上限（最大 {MAX_AUDIO_BYTES // (1024 * 1024)} MB）")
    if wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
        raise AudioError("INVALID_WAV", "仅支持标准 RIFF/WAVE PCM 音频格式")

    import io

    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            n_channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            n_frames = wf.getnframes()
            if n_channels not in (1, 2) or sampwidth != 2 or framerate < 8000 or framerate > 96000:
                raise AudioError("UNSUPPORTED_WAV", "仅支持 16-bit PCM WAV（8kHz–96kHz，单声道或立体声）")
            if n_frames <= 0:
                raise AudioError("EMPTY_AUDIO", "音频内容为空")
            duration_ms = int((n_frames / float(framerate)) * 1000)
            if duration_ms > 120_000:
                raise AudioError("AUDIO_TOO_LONG", "单次音频时长不可超过 120 秒")
            frame_size = n_channels * sampwidth
            expected_bytes = n_frames * frame_size
            raw = wf.readframes(n_frames)
            if len(raw) != expected_bytes or (len(raw) % frame_size) != 0:
                raise AudioError(
                    "TRUNCATED_WAV",
                    f"WAV 音频数据不完整或被截断（头声明 {expected_bytes}B，实际仅读取 {len(raw)}B）",
                )
    except AudioError:
        raise
    except Exception as exc:
        raise AudioError("INVALID_WAV", f"WAV 文件解析失败: {exc}") from exc

    step = max(1, (framerate * n_channels * 2) // 10)  # ~100ms chunks
    step -= step % 2
    peak = 0.0
    for off in range(0, len(raw), max(2, step)):
        peak = max(peak, compute_pcm_rms(raw[off : off + max(2, step)]))
    return duration_ms, peak


class PulseAudioRecorder:
    """Real-time PulseAudio microphone capture using parec with 7-bar RMS telemetry."""

    def __init__(
        self,
        proc_registry: ProcessRegistry,
        *,
        env: Optional[dict] = None,
        on_level: Optional[Callable[[float, List[float], float], None]] = None,
        on_max_duration: Optional[Callable[[], None]] = None,
    ) -> None:
        self._procs = proc_registry
        self._env = env
        self._on_level = on_level
        self._on_max_duration = on_max_duration
        self._lock = threading.Lock()
        self._tracked: Optional[TrackedProcess] = None
        self._reader_thread: Optional[threading.Thread] = None
        self._pcm_chunks: List[bytes] = []
        self._total_bytes = 0
        self._peak_rms = 0.0
        self._started_at = 0.0
        self._stop_event = threading.Event()
        self._max_duration_sec = 60
        self._aborted = False

    def is_recording(self) -> bool:
        with self._lock:
            return self._tracked is not None and not self._stop_event.is_set()

    def start(self, *, audio_source: Optional[str] = None, max_duration_sec: int = 60) -> None:
        with self._lock:
            if self._tracked is not None:
                raise AudioError("ALREADY_RECORDING", "录音正在进行中")
            if shutil.which("parec") is None:
                raise AudioError("NO_RECORDER", "未找到 PulseAudio 录音工具 parec，请检查音频环境")

            cmd = [
                "parec",
                "--format=s16le",
                f"--rate={SAMPLE_RATE}",
                f"--channels={CHANNELS}",
                "--latency-msec=40",
                "--process-time-msec=20",
                "--raw",
            ]
            if audio_source:
                cmd.append(f"--device={audio_source}")

            self._pcm_chunks = []
            self._total_bytes = 0
            self._peak_rms = 0.0
            self._aborted = False
            self._max_duration_sec = max(5, min(120, int(max_duration_sec)))
            self._stop_event.clear()
            self._started_at = time.monotonic()

            self._tracked = self._procs.spawn(
                cmd,
                role="parec",
                env=self._env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            self._reader_thread = threading.Thread(
                target=self._read_loop,
                args=(self._tracked,),
                name="voxtype-parec-reader",
                daemon=True,
            )
            self._reader_thread.start()

    def _read_loop(self, tracked: TrackedProcess) -> None:
        stdout = tracked.popen.stdout
        if stdout is None:
            return
        chunk_size = 1600  # 50ms at 16kHz s16le mono
        bar_history = [0.08] * 7
        hit_limit = False

        try:
            fd = stdout.fileno()
            while not self._stop_event.is_set():
                data = os.read(fd, chunk_size)
                if not data:
                    break
                elapsed = time.monotonic() - self._started_at
                rms = compute_pcm_rms(data)
                with self._lock:
                    if self._total_bytes + len(data) <= MAX_AUDIO_BYTES:
                        self._pcm_chunks.append(data)
                        self._total_bytes += len(data)
                    else:
                        hit_limit = True
                    if rms > self._peak_rms:
                        self._peak_rms = rms

                # Smoothly shape 7 live waveform bars around the live RMS level
                visual = min(1.0, math.pow(rms * 4.5, 0.75)) if rms > 0.002 else 0.06
                bar_history = bar_history[1:] + [visual]
                # Symmetric energy distribution for crisp studio pill waveform
                bars = [
                    round(min(1.0, max(0.08, bar_history[i] * w)), 3)
                    for i, w in enumerate((0.55, 0.78, 0.95, 1.0, 0.92, 0.75, 0.52))
                ]
                if self._on_level is not None:
                    try:
                        self._on_level(rms, bars, elapsed)
                    except Exception:
                        pass

                if elapsed >= self._max_duration_sec or hit_limit:
                    self._stop_event.set()
                    if self._on_max_duration is not None and not self._aborted:
                        threading.Thread(target=self._on_max_duration, daemon=True).start()
                    break
        except OSError:
            pass

    def stop_and_export(self, session_id: int, *, privacy_ram_only: bool = True) -> RecordedAudio:
        with self._lock:
            tracked = self._tracked
            reader = self._reader_thread
            self._stop_event.set()

        if tracked is not None:
            self._procs.terminate(tracked, grace_sec=0.4)
        if reader is not None and reader.is_alive():
            reader.join(timeout=1.0)

        with self._lock:
            pcm_data = b"".join(self._pcm_chunks)
            peak_rms = self._peak_rms
            elapsed_ms = int((time.monotonic() - self._started_at) * 1000) if self._started_at else 0
            self._pcm_chunks = []
            self._total_bytes = 0
            self._tracked = None
            self._reader_thread = None

        sample_duration_ms = int((len(pcm_data) / (SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH)) * 1000)
        duration_ms = max(sample_duration_ms, elapsed_ms)

        if duration_ms < MIN_RECORDING_MS or len(pcm_data) < (SAMPLE_RATE * SAMPLE_WIDTH * MIN_RECORDING_MS // 1000) // 2:
            raise AudioError("RECORDING_TOO_SHORT", f"录音时长过短（{duration_ms}ms < {MIN_RECORDING_MS}ms），已忽略误触")
        if peak_rms < SILENCE_PEAK_RMS_THRESHOLD:
            raise AudioError("SILENCE_ONLY", "未检测到有效语音输入（仅静音或环境底噪）")

        session_dir = create_ephemeral_session_dir(session_id, privacy_ram_only=privacy_ram_only)
        wav_path = session_dir / "capture.wav"
        try:
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(CHANNELS)
                wf.setsampwidth(SAMPLE_WIDTH)
                wf.setframerate(SAMPLE_RATE)
                wf.writeframes(pcm_data)
            os.chmod(wav_path, 0o600)
        except Exception as exc:
            wipe_session_dir(session_dir)
            raise AudioError("WAV_WRITE_FAILED", f"内存暂存音频失败: {exc}") from exc

        return RecordedAudio(
            session_dir=session_dir,
            wav_path=wav_path,
            duration_ms=duration_ms,
            peak_rms=peak_rms,
            byte_size=wav_path.stat().st_size,
        )

    def abort(self) -> None:
        with self._lock:
            self._aborted = True
            tracked = self._tracked
            reader = self._reader_thread
            self._stop_event.set()
        if tracked is not None:
            self._procs.terminate(tracked, grace_sec=0.3)
        if reader is not None and reader.is_alive():
            reader.join(timeout=0.8)
        with self._lock:
            self._pcm_chunks = []
            self._total_bytes = 0
            self._tracked = None
            self._reader_thread = None
