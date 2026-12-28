#!/usr/bin/env python3
"""
Builds frame-accurate 60fps timeline.json and broadcast-grade master_audio.wav:
- 10 paced Mandarin voice segments at exact timestamps (-16 LUFS)
- 116 BPM BGM seamlessly extended on exact 20-beat (10.3448s) grid
- Smooth cosine-ramped BGM ducking: -17 dB under voice, smooth swell on Hook & Outro
- Precision SFX hits (red alert on Hook & Q7, whoosh on cuts, green chime on Q7 flip & Outro)
"""
import json
import math
import os
import subprocess
import wave
import array

FPS = 60
SR = 48000
ATEMPO = 1.06

SEGS = [
    ("01_hook",  "seg01_hook.wav",  0.80, 0.55, [
        "AI 五分钟就能写完代码、跑通自测。",
        "但决定能不能上线的，从来不是 Happy Path，",
        "而是阴影里的并发、边界与安全逃逸。"
    ]),
    ("02_sop",   "seg02_sop.wav",   0.35, 0.45, [
        "这四小时里，我们先在 Manus 建起自进化交付流水线：",
        "编码前双专家透镜拷问底层，交付前零上下文红灯实跑，",
        "驱动原 Builder 闭环红转绿。"
    ]),
    ("03_q5",    "seg03_q5.wav",    0.35, 0.45, [
        "第一款硬核底座，持久化 MCP 终端控制器：",
        "环形缓冲增量游标，Linux 内核 pidfd 原子回收，",
        "27 项实测零僵尸，终评 4.50 分。"
    ]),
    ("04_q3",    "seg04_q3.wav",    0.35, 0.45, [
        "第二款 LoomHarness 本地插件化引擎：",
        "任务中途即可热插拔插件，实时拦截审批与脱敏密钥，",
        "越权恶意插件被牢牢锁死在子进程沙盒内。"
    ]),
    ("05_q6",    "seg05_q6.wav",    0.35, 0.45, [
        "第三款 CipherPeer，WebRTC 端到端直连加前向安全轮换；",
        "切入盲中继，右侧实时抓包仪直证：",
        "服务器只能看到 280 字节不可读密文。"
    ]),
    ("06_q1",    "seg06_q1.wav",    0.35, 0.45, [
        "跨到桌面原生层，VoxType 不抢焦悬浮胶囊把语音润色直落任意应用，",
        "系统级 AT-SPI2 精准拦截密码框，",
        "剪贴板无损还原，全程 /dev/shm 零落盘。"
    ]),
    ("07_q2",    "seg07_q2.wav",    0.35, 0.45, [
        "再到高并发联机，NEON PUCK 用 60Hz 服务端权威物理",
        "撑起双人霓虹气垫球，",
        "16 房满载下稳守 17.67ms P95 丝滑帧率。"
    ]),
    ("08_q4",    "seg08_q4.wav",    0.35, 0.45, [
        "浏览器侧边栏里，MV3 代理 SidePilot 用蓝色高亮透明呈现每步计划，",
        "提交前 0ms 重验 DOM 指纹，",
        "目标一旦漂移，立刻触发安全急停。"
    ]),
    ("09_q7",    "seg09_q7.wav",    0.40, 0.65, [
        "压轴第七款，我们把这套红蓝方法论产品化为 ShipGate MCP：",
        "专测 MCP 与 Agent 工具，一键把带病版假绿灯打成 1.40 分 9 项红灯，",
        "经双透镜加固复测，直接翻绿拉满 5.00 分。"
    ]),
    ("10_outro", "seg10_outro.wav", 0.40, 3.00, [
        "四小时，七款真实作品，六题均分 4.11，240+ 项零 Mock 实测。",
        "AI 赋予光速构建，",
        "架构敬畏、对抗实证与人类判断，才让它真正能上线。"
    ]),
]

def ffprobe_dur(path):
    return float(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", path
    ]).decode().strip())

def read_wav_stereo_f32(path):
    with wave.open(path, "rb") as w:
        assert w.getframerate() == SR and w.getnchannels() == 2 and w.getsampwidth() == 2, (path, w.getparams())
        raw = w.readframes(w.getnframes())
    arr = array.array("h")
    arr.frombytes(raw)
    return arr  # interleaved L, R int16

def build_subtitles(phrases, v_start, v_dur):
    weights = [max(len(p), 4) for p in phrases]
    tot = sum(weights)
    subs = []
    t = v_start
    for p, wt in zip(phrases, weights):
        d = v_dur * (wt / tot)
        subs.append({"start": round(t, 4), "end": round(t + d, 4), "text": p})
        t += d
    return subs

def main():
    os.makedirs("/home/ubuntu/q8-video/audio/paced", exist_ok=True)
    os.makedirs("/home/ubuntu/q8-video/src", exist_ok=True)

    timeline = []
    cur_frame = 0
    for sid, fname, lead, tail, phrases in SEGS:
        src = f"/home/ubuntu/q8-video/audio/clean/{fname}"
        dst = f"/home/ubuntu/q8-video/audio/paced/{fname}"
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-i", src,
            "-af", f"atempo={ATEMPO},afade=t=in:st=0:d=0.015",
            "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", dst
        ], check=True)
        vdur = ffprobe_dur(dst)
        scene_dur = lead + vdur + tail
        n_frames = int(round(scene_dur * FPS))
        exact_dur = n_frames / FPS
        start_s = cur_frame / FPS
        end_s = (cur_frame + n_frames) / FPS
        v_start = start_s + lead
        v_end = v_start + vdur
        subs = build_subtitles(phrases, lead, vdur)
        timeline.append({
            "id": sid,
            "audio": dst,
            "voice_dur": round(vdur, 4),
            "lead_s": lead,
            "tail_s": round(exact_dur - lead - vdur, 4),
            "scene_dur": round(exact_dur, 4),
            "start_s": round(start_s, 4),
            "end_s": round(end_s, 4),
            "voice_start_s": round(v_start, 4),
            "voice_end_s": round(v_end, 4),
            "start_frame": cur_frame,
            "frames": n_frames,
            "subtitles": subs,
        })
        cur_frame += n_frames

    total_s = cur_frame / FPS
    total_samples = int(round(total_s * SR))
    print(f"Timeline locked: {total_s:.3f}s ({cur_frame} frames @ {FPS}fps)")

    with open("/home/ubuntu/q8-video/src/timeline.json", "w", encoding="utf-8") as f:
        json.dump({"fps": FPS, "total_frames": cur_frame, "total_s": round(total_s, 4), "scenes": timeline}, f, ensure_ascii=False, indent=2)

    # 1. Extend 116 BPM BGM seamlessly on exact 24-beat (12.4138s) grid so it covers total_s + buffer
    # 116 BPM -> 1 beat = 60/116 = 0.51724138s; 24 beats = 12.4138s; crossfade = 2 beats = 1.0345s
    bgm_src = "/home/ubuntu/q8-video/audio/bgm_116bpm.mp3"
    bgm_ext = "/home/ubuntu/q8-video/audio/bgm_extended_48k.wav"
    xfade = 1.0345
    # Part A: 0..56.0s; Part B: 42.5517..105.038s (offset = 13.4483 = 26 beats; net added = 12.41s -> ~117.4s)
    fc = (
        f"[0:a]atrim=0:56.0,asetpts=PTS-STARTPTS[a1];"
        f"[0:a]atrim=42.5517,asetpts=PTS-STARTPTS[a2];"
        f"[a1][a2]acrossfade=d={xfade}:c1=tri:c2=tri,"
        f"atrim=0:{total_s:.4f},asetpts=PTS-STARTPTS,"
        f"afade=t=in:st=0:d=0.45,afade=t=out:st={total_s - 2.6:.4f}:d=2.6,"
        f"aresample={SR}[out]"
    )
    subprocess.run([
        "ffmpeg", "-y", "-v", "error", "-i", bgm_src,
        "-filter_complex", fc, "-map", "[out]", "-ac", "2", "-c:a", "pcm_s16le", bgm_ext
    ], check=True)

    # 2. Convert SFX to 48kHz stereo WAV
    sfx_wavs = {}
    for key, fn in [("red", "sfx_red_alert.mp3"), ("whoosh", "sfx_whoosh.mp3"), ("green", "sfx_green_chime.mp3")]:
        wpath = f"/home/ubuntu/q8-video/audio/{key}_48k.wav"
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-i", f"/home/ubuntu/q8-video/audio/{fn}",
            "-ar", str(SR), "-ac", "2", "-c:a", "pcm_s16le", wpath
        ], check=True)
        sfx_wavs[key] = read_wav_stereo_f32(wpath)

    # 3. Mix in float64 buffers (use Python/numpy if available, fallback fast array)
    import numpy as np
    bgm_i16 = np.frombuffer(read_wav_stereo_f32(bgm_ext).tobytes(), dtype=np.int16).reshape(-1, 2).astype(np.float64) / 32768.0
    if len(bgm_i16) < total_samples:
        pad = np.zeros((total_samples - len(bgm_i16), 2), dtype=np.float64)
        bgm_i16 = np.vstack([bgm_i16, pad])
    else:
        bgm_i16 = bgm_i16[:total_samples]

    # Build smooth BGM ducking gain envelope:
    # Base (open Hook / Outro lift): -4.5 dB (0.596)
    # Voice active (ducked by ~17 dB relative to full BGM): -17.5 dB (0.133)
    # Short inter-scene breath (<0.8s): stay gentle around -13.5 dB (0.21) so no harsh pumping
    # Final Outro hold (after voice ends): smooth swell up to -4.0 dB (0.63) over 0.7s, then bgm natural 2.6s fade-out!
    gain = np.full(total_samples, 10 ** (-4.5 / 20.0), dtype=np.float64)

    def apply_smooth_duck(arr, t0, t1, target_gain, ramp_in=0.28, ramp_out=0.35):
        i0 = max(0, int((t0 - ramp_in) * SR))
        i1 = min(total_samples, int(t0 * SR))
        i2 = min(total_samples, int(t1 * SR))
        i3 = min(total_samples, int((t1 + ramp_out) * SR))
        if i1 > i0:
            x = np.linspace(0, math.pi, i1 - i0)
            w = 0.5 * (1.0 - np.cos(x))
            arr[i0:i1] = arr[i0:i1] * (1.0 - w) + target_gain * w
        if i2 > i1:
            arr[i1:i2] = np.minimum(arr[i1:i2], target_gain)
        if i3 > i2:
            x = np.linspace(0, math.pi, i3 - i2)
            w = 0.5 * (1.0 + np.cos(x))
            arr[i2:i3] = arr[i2:i3] * (1.0 - w) + target_gain * w

    # First keep mid-film bed slightly tamed (-12.5 dB) between scenes 01..10 so transitions feel silky, not pumpy
    first_voice = timeline[0]["voice_start_s"]
    last_voice_end = timeline[-1]["voice_end_s"]
    apply_smooth_duck(gain, first_voice, last_voice_end, 10 ** (-12.5 / 20.0), ramp_in=0.35, ramp_out=0.65)
    # Duck to -17.5 dB during every spoken segment
    for sc in timeline:
        apply_smooth_duck(gain, sc["voice_start_s"], sc["voice_end_s"], 10 ** (-17.5 / 20.0), ramp_in=0.18, ramp_out=0.24)

    mix = bgm_i16 * gain[:, None]

    # Add Voice segments (+0.5 dB presence)
    voice_gain = 10 ** (0.5 / 20.0)
    for sc in timeline:
        v = np.frombuffer(read_wav_stereo_f32(sc["audio"]).tobytes(), dtype=np.int16).reshape(-1, 2).astype(np.float64) / 32768.0
        pos = int(round(sc["voice_start_s"] * SR))
        end = min(total_samples, pos + len(v))
        mix[pos:end] += v[:end - pos] * voice_gain

    # Add Precision SFX hits
    def add_sfx(key, t_sec, db):
        s = np.frombuffer(sfx_wavs[key].tobytes(), dtype=np.int16).reshape(-1, 2).astype(np.float64) / 32768.0
        g = 10 ** (db / 20.0)
        pos = max(0, int(round(t_sec * SR)))
        end = min(total_samples, pos + len(s))
        if end > pos:
            mix[pos:end] += s[:end - pos] * g

    # Hook red alert cut at local t=3.55s
    add_sfx("red", timeline[0]["start_s"] + 3.55, -10.0)
    # Subtle whoosh on scene transitions (scenes 2..9)
    for idx in range(1, 9):
        add_sfx("whoosh", timeline[idx]["start_s"] - 0.12, -14.5)
    # Q7 v1 red alert hit
    add_sfx("red", timeline[8]["start_s"] + 0.45, -12.0)
    # Q7 Red->Green climax flip (at ~64% of Q7 scene = local 9.6s, right when "经双透镜加固复测，直接翻绿" hits)
    q7_flip_local = round(timeline[8]["lead_s"] + timeline[8]["voice_dur"] * 0.65, 3)
    add_sfx("green", timeline[8]["start_s"] + q7_flip_local, -7.5)
    # Outro final tagline shimmer
    add_sfx("green", timeline[9]["voice_end_s"] - 0.2, -13.0)

    # Save exact q7_flip_local into timeline.json so visuals sync to exact millisecond!
    timeline[8]["flip_local_s"] = q7_flip_local
    with open("/home/ubuntu/q8-video/src/timeline.json", "w", encoding="utf-8") as f:
        json.dump({"fps": FPS, "total_frames": cur_frame, "total_s": round(total_s, 4), "scenes": timeline}, f, ensure_ascii=False, indent=2)

    # Soft peak limiter at -1.0 dBFS (0.891)
    peak = np.max(np.abs(mix))
    if peak > 0.891:
        mix = np.tanh(mix * (0.891 / peak) * 1.05) / math.tanh(1.05) * 0.891
    out_i16 = np.clip(mix * 32767.0, -32768, 32767).astype(np.int16)

    master_wav = "/home/ubuntu/q8-video/audio/master_audio.wav"
    with wave.open(master_wav, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(out_i16.tobytes())

    # Verify loudness & peak
    res = subprocess.run(["ffmpeg", "-i", master_wav, "-af", "volumedetect", "-f", "null", "-"],
                         stderr=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    for line in res.stderr.splitlines():
        if "volume" in line:
            print(line.strip())
    print(f"Master audio saved: {master_wav} ({ffprobe_dur(master_wav):.3f}s), Q7 flip @ local {q7_flip_local}s")

if __name__ == "__main__":
    main()
