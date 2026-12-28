#!/usr/bin/env python3
"""
Parallel 6-worker Chromium -> FFmpeg 1080p 60fps video renderer + keyframe previewer.
Usage:
  python3 render_video.py --preview    # Renders 12 reading-hold keyframes + contact sheet (~4s)
  python3 render_video.py --render     # Renders all 10 scenes in parallel (60fps) + muxes master MP4
"""
import argparse
import concurrent.futures
import json
import os
import subprocess
import time
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = "/home/ubuntu/q8-video"
TIMELINE_PATH = f"{ROOT}/src/timeline.json"
PLAYER_URL = f"file://{ROOT}/src/scene_player.html"
OUT_SCENES = f"{ROOT}/out/scenes"
FINAL_MP4 = f"{ROOT}/out/Q8_7Products_Promo_1080p60.mp4"


def render_preview(tl):
    os.makedirs(f"{ROOT}/qa/preview", exist_ok=True)
    # 12 critical reading-hold / climax timestamps
    picks = [
        ("01_hook",  4.8,  "01_hook_red"),
        ("02_sop",   8.2,  "02_sop_bars"),
        ("03_q5",    5.2,  "03_q5_zoom"),
        ("04_q3",    5.0,  "04_q3_approval"),
        ("05_q6",    7.2,  "05_q6_wiretap"),
        ("06_q1",    7.5,  "06_q1_injected"),
        ("07_q2",    6.0,  "07_q2_playing"),
        ("08_q4",    6.5,  "08_q4_flipped"),
        ("09_q7",    5.5,  "09_q7_red"),
        ("09_q7",   12.0,  "10_q7_green"),
        ("10_outro", 4.5,  "11_outro_wall"),
        ("10_outro",12.5,  "12_outro_manifesto"),
    ]
    by_id = {s["id"]: s for s in tl["scenes"]}
    paths = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox", "--disable-gpu"])
        page = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        page.goto(PLAYER_URL, wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        for sid, loc_t, tag in picks:
            sc = by_id[sid]
            page.evaluate("""(cfg) => window.renderFrame(cfg)""", {
                "id": sid,
                "t": loc_t,
                "dur": sc["scene_dur"],
                "globalT": sc["start_s"] + loc_t,
                "totalS": tl["total_s"],
                "subtitles": sc["subtitles"],
                "flipLocal": sc.get("flip_local_s"),
            })
            outp = f"{ROOT}/qa/preview/{tag}.png"
            page.screenshot(path=outp, type="png")
            paths.append((tag, outp))
        b.close()

    # Build 3x4 contact sheet (1920x1440 -> each tile 640x360)
    cols, rows = 3, 4
    tw, th = 640, 360
    sheet = Image.new("RGB", (cols * tw, rows * th), (7, 11, 20))
    for i, (tag, pth) in enumerate(paths):
        im = Image.open(pth).resize((tw, th), Image.Resampling.LANCZOS)
        sheet.paste(im, ((i % cols) * tw, (i // cols) * th))
    sheet_path = f"{ROOT}/qa/preview_sheet_12.png"
    sheet.save(sheet_path)
    print(f"Preview contact sheet saved: {sheet_path}")


def render_one_scene(args):
    sc, fps, total_s = args
    sid = sc["id"]
    n_frames = sc["frames"]
    out_mp4 = f"{OUT_SCENES}/{sid}.mp4"
    t0 = time.time()

    ff_cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "image2pipe", "-vcodec", "mjpeg", "-framerate", str(fps), "-i", "-",
        "-c:v", "libx264", "-preset", "fast", "-crf", "16",
        "-pix_fmt", "yuv420p", "-r", str(fps),
        out_mp4
    ]
    proc = subprocess.Popen(ff_cmd, stdin=subprocess.PIPE)

    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox", "--disable-gpu"])
        page = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
        page.goto(PLAYER_URL, wait_until="networkidle")
        page.evaluate("document.fonts.ready")

        base_cfg = {
            "id": sid,
            "dur": sc["scene_dur"],
            "totalS": total_s,
            "subtitles": sc["subtitles"],
            "flipLocal": sc.get("flip_local_s"),
        }
        start_s = sc["start_s"]
        for f in range(n_frames):
            loc_t = f / fps
            base_cfg["t"] = loc_t
            base_cfg["globalT"] = start_s + loc_t
            page.evaluate("(cfg) => window.renderFrame(cfg)", base_cfg)
            buf = page.screenshot(type="jpeg", quality=96)
            proc.stdin.write(buf)
        b.close()

    proc.stdin.close()
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"ffmpeg failed for {sid} with code {ret}")
    dt = time.time() - t0
    print(f"[DONE] {sid:10s} {n_frames:4d} frames in {dt:5.1f}s ({n_frames/dt:.1f} fps)", flush=True)
    return out_mp4


def render_full(tl):
    os.makedirs(OUT_SCENES, exist_ok=True)
    t0 = time.time()
    fps = tl["fps"]
    total_s = tl["total_s"]
    tasks = [(sc, fps, total_s) for sc in tl["scenes"]]

    # 5 workers balances 6 cores (Chromium + ffmpeg pipe) without RAM/CPU thrashing
    with concurrent.futures.ProcessPoolExecutor(max_workers=5) as ex:
        list(ex.map(render_one_scene, tasks))

    # Concatenate all 10 scene MP4s (identical codec/timebase -> stream copy concat!)
    concat_txt = f"{OUT_SCENES}/concat.txt"
    with open(concat_txt, "w") as f:
        for sc in tl["scenes"]:
            f.write(f"file '{OUT_SCENES}/{sc['id']}.mp4'\n")

    video_only = f"{ROOT}/out/video_only.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-v", "error",
        "-f", "concat", "-safe", "0", "-i", concat_txt,
        "-c", "copy", video_only
    ], check=True)

    # Mux with master_audio.wav -> final streaming-friendly 1080p60 H.264 + AAC 48kHz MP4
    master_wav = f"{ROOT}/audio/master_audio.wav"
    subprocess.run([
        "ffmpeg", "-y", "-v", "error",
        "-i", video_only, "-i", master_wav,
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        "-shortest",
        FINAL_MP4
    ], check=True)

    print(f"\nALL RENDERING + MUX COMPLETE in {time.time() - t0:.1f}s -> {FINAL_MP4}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--render", action="store_true")
    args = ap.parse_args()
    with open(TIMELINE_PATH, encoding="utf-8") as f:
        tl = json.load(f)
    if args.preview:
        render_preview(tl)
    if args.render:
        render_full(tl)


if __name__ == "__main__":
    main()
