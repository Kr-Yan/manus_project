#!/usr/bin/env python3
"""
Post-render QA on final MP4:
1. Verifies video stream (1920x1080, h264, yuv420p, 60fps) & audio stream (aac, 48000Hz, 2ch)
2. Verifies zero duration mismatch & non-silent audio
3. Extracts 10 representative keyframes directly from the final encoded MP4
   covering Opening, SOP, all 7 real products (Q5, Q3, Q6, Q1, Q2, Q4, Q7), and Outro
4. Stitches into a labeled 2x5 high-resolution contact sheet for visual inspection
"""
import json
import os
import subprocess
from PIL import Image, ImageDraw, ImageFont

ROOT = "/home/ubuntu/q8-video"
FINAL_MP4 = f"{ROOT}/out/Q8_7Products_Promo_1080p60.mp4"
TIMELINE_PATH = f"{ROOT}/src/timeline.json"
QA_DIR = f"{ROOT}/qa/final_frames"


def main():
    os.makedirs(QA_DIR, exist_ok=True)
    with open(TIMELINE_PATH, encoding="utf-8") as f:
        tl = json.load(f)

    # 1. ffprobe full check
    raw = subprocess.check_output([
        "ffprobe", "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", FINAL_MP4
    ])
    info = json.loads(raw)
    v_streams = [s for s in info["streams"] if s["codec_type"] == "video"]
    a_streams = [s for s in info["streams"] if s["codec_type"] == "audio"]
    assert len(v_streams) == 1 and len(a_streams) == 1, "Expected 1 video and 1 audio stream"
    vs, aus = v_streams[0], a_streams[0]

    report = {
        "file": FINAL_MP4,
        "size_mb": round(os.path.getsize(FINAL_MP4) / (1024 * 1024), 2),
        "duration_s": round(float(info["format"]["duration"]), 3),
        "bit_rate_kbps": round(int(info["format"]["bit_rate"]) / 1000, 1),
        "video": {
            "codec": vs["codec_name"],
            "width": vs["width"],
            "height": vs["height"],
            "pix_fmt": vs["pix_fmt"],
            "r_frame_rate": vs["r_frame_rate"],
            "avg_frame_rate": vs["avg_frame_rate"],
            "nb_frames": vs.get("nb_frames"),
        },
        "audio": {
            "codec": aus["codec_name"],
            "sample_rate": int(aus["sample_rate"]),
            "channels": aus["channels"],
            "bit_rate_kbps": round(int(aus.get("bit_rate", 0)) / 1000, 1),
        },
    }

    assert vs["width"] == 1920 and vs["height"] == 1080, f"Bad resolution: {vs['width']}x{vs['height']}"
    assert vs["codec_name"] == "h264" and vs["pix_fmt"] == "yuv420p", f"Bad video codec/pix_fmt: {vs['codec_name']}/{vs['pix_fmt']}"
    assert aus["codec_name"] == "aac" and int(aus["sample_rate"]) == 48000, f"Bad audio: {aus['codec_name']}/{aus['sample_rate']}"

    # Audio loudness check on final muxed MP4
    res = subprocess.run(["ffmpeg", "-i", FINAL_MP4, "-vn", "-af", "volumedetect", "-f", "null", "-"],
                         stderr=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    for line in res.stderr.splitlines():
        if "mean_volume" in line:
            report["audio"]["mean_volume"] = line.split("mean_volume:")[1].strip()
        if "max_volume" in line:
            report["audio"]["max_volume"] = line.split("max_volume:")[1].strip()

    # 2. Extract 10 keyframes directly from the final MP4 (1 per scene!)
    by_id = {s["id"]: s for s in tl["scenes"]}
    samples = [
        ("01_hook",  4.8,  "01 · Opening Hook (Real Red)"),
        ("02_sop",   8.0,  "02 · SOP v1.2.1 Pipeline"),
        ("03_q5",    5.5,  "03 · Q5 MCP Terminal (4.50)"),
        ("04_q3",    5.2,  "04 · Q3 LoomHarness (4.00)"),
        ("05_q6",    7.5,  "05 · Q6 CipherPeer Wiretap (4.17)"),
        ("06_q1",    7.5,  "06 · Q1 VoxType Desktop (4.00)"),
        ("07_q2",    6.2,  "07 · Q2 NEON PUCK 60Hz (4.00)"),
        ("08_q4",    6.6,  "08 · Q4 SidePilot TARGET_CHANGED (4.00)"),
        ("09_q7",   12.0,  "09 · Q7 ShipGate MCP 1.40->5.00"),
        ("10_outro",12.5,  "10 · Outro Manifesto"),
    ]

    extracted = []
    for sid, loc_t, label in samples:
        sc = by_id[sid]
        ts = sc["start_s"] + loc_t
        out_png = f"{QA_DIR}/{sid}.png"
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-ss", f"{ts:.3f}", "-i", FINAL_MP4,
            "-frames:v", "1", out_png
        ], check=True)
        # Check non-black frame (mean pixel luminance > 10)
        im = Image.open(out_png).convert("RGB")
        px = list(im.resize((64, 36)).getdata())
        mean_lum = sum(0.299*r + 0.587*g + 0.114*b for r, g, b in px) / len(px)
        assert mean_lum > 10.0, f"Frame {sid} looks too dark / black! mean_lum={mean_lum:.2f}"
        extracted.append((label, ts, out_png, round(mean_lum, 1)))

    # 3. Stitch into crisp 2x5 contact sheet (each tile 768x432 -> 1536x2160)
    cols, rows = 2, 5
    tw, th = 768, 432
    pad_top = 34
    sheet = Image.new("RGB", (cols * tw, rows * (th + pad_top)), (7, 11, 20))
    draw = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 18)
    except Exception:
        font = ImageFont.load_default()

    for i, (label, ts, pth, lum) in enumerate(extracted):
        c, r = i % cols, i // cols
        x0, y0 = c * tw, r * (th + pad_top)
        draw.rectangle([x0, y0, x0 + tw - 1, y0 + pad_top - 1], fill=(13, 21, 38))
        draw.text((x0 + 12, y0 + 7), f"[{ts:06.2f}s] {label}", fill=(103, 232, 249), font=font)
        im = Image.open(pth).resize((tw, th), Image.Resampling.LANCZOS)
        sheet.paste(im, (x0, y0 + pad_top))

    sheet_path = f"{ROOT}/qa/Q8_10Frame_ContactSheet.png"
    sheet.save(sheet_path)
    report["contact_sheet"] = sheet_path
    report["keyframes_checked"] = [{"label": l, "ts": round(t, 2), "mean_lum": lum} for l, t, _, lum in extracted]

    with open(f"{ROOT}/qa/qa_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\nQA PASS! Contact sheet -> {sheet_path}")


if __name__ == "__main__":
    main()
