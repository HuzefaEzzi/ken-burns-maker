#!/usr/bin/env python3
"""
Upscale a short 720p clip (e.g. from Google Flow) to 1080p with AI (Real-ESRGAN).

Usage:
    python3 upscale.py clip.mp4 [more clips...] [--model anime|photo]

Rules (on purpose, to keep it fast):
  - input must be 720p (1280x720 or 720 tall)
  - clip must be 6 seconds or shorter
Output: <name>_1080p.mp4 next to the original, audio kept.

How: frames are upscaled 2x (to 1440p) with Real-ESRGAN, then scaled down to
1080p, which looks sharper than a plain 1.5x stretch.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

MAX_SECONDS = 6.0
HERE = os.path.dirname(os.path.abspath(__file__))
MODELS = {
    # realesr-animevideov3: made for illustrated / cartoon video, fast, no flicker
    "anime": ("realesr-animevideov3", 2),
    # realesrgan-x4plus: for photo-real footage, slower (4x then down)
    "photo": ("realesrgan-x4plus", 4),
}


def find_tool(name, extra_dirs=()):
    for c in [shutil.which(name)] + [os.path.join(d, name) for d in extra_dirs]:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def tools():
    brew = ("/opt/homebrew/bin", "/usr/local/bin")
    ffmpeg = find_tool("ffmpeg", brew)
    ffprobe = find_tool("ffprobe", brew)
    if not ffmpeg or not ffprobe:
        raise SystemExit("Upscaling needs ffmpeg. In Terminal run:  brew install ffmpeg")
    esrgan = find_tool("realesrgan-ncnn-vulkan",
                       (os.path.join(HERE, "realesrgan"), os.path.join(HERE, "tools", "realesrgan")))
    if not esrgan:
        raise SystemExit("The AI upscaler isn't installed. Run \"Make the App.command\" again; it downloads it.")
    return ffmpeg, ffprobe, esrgan


def probe(ffprobe, path):
    out = subprocess.run([ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                         capture_output=True, text=True).stdout
    info = json.loads(out or "{}")
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        raise SystemExit(f"{os.path.basename(path)}: no video found in this file.")
    num, den = (v.get("avg_frame_rate") or v.get("r_frame_rate") or "24/1").split("/")
    fps = f"{num}/{den}" if float(den or 1) else "24/1"
    dur = float(info.get("format", {}).get("duration") or v.get("duration") or 0)
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    return int(v["width"]), int(v["height"]), dur, fps, has_audio


def upscale(path, model="anime"):
    ffmpeg, ffprobe, esrgan = tools()
    name = os.path.basename(path)
    w, h, dur, fps, has_audio = probe(ffprobe, path)
    if h != 720:
        raise SystemExit(f"{name}: this is {w}x{h}. Only 720p clips are upscaled for now.")
    if dur > MAX_SECONDS + 0.05:
        raise SystemExit(f"{name}: {dur:.1f}s long. The limit is {MAX_SECONDS:g} seconds.")

    model_name, scale = MODELS[model]
    stem, _ = os.path.splitext(path)
    out = stem.replace("_720p", "") + "_1080p.mp4"
    if os.path.abspath(out) == os.path.abspath(path):
        out = stem + "_upscaled_1080p.mp4"

    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="upscale_") as tmp:
        src, dst = os.path.join(tmp, "in"), os.path.join(tmp, "out")
        os.makedirs(src)
        os.makedirs(dst)
        r = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-fps_mode", "passthrough",
                            os.path.join(src, "%06d.png")], capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"{name}: couldn't read frames.\n{r.stderr[-600:]}")
        r = subprocess.run([esrgan, "-i", src, "-o", dst, "-n", model_name, "-s", str(scale), "-f", "png"],
                           capture_output=True, text=True, cwd=os.path.dirname(esrgan))
        if r.returncode or not os.listdir(dst):
            raise SystemExit(f"{name}: the AI upscaler failed.\n{(r.stderr or r.stdout)[-600:]}")
        cmd = [ffmpeg, "-y", "-v", "error", "-framerate", fps, "-i", os.path.join(dst, "%06d.png")]
        if has_audio:
            cmd += ["-i", path, "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "192k", "-shortest"]
        cmd += ["-vf", "scale=1920:1080:flags=lanczos,format=yuv420p",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-movflags", "+faststart", out]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(f"{name}: couldn't write the 1080p file.\n{r.stderr[-600:]}")
    return out, time.time() - t0


def main():
    ap = argparse.ArgumentParser(description="Upscale 720p clips (6s max) to 1080p with Real-ESRGAN")
    ap.add_argument("clips", nargs="+")
    ap.add_argument("--model", choices=list(MODELS), default="anime",
                    help="anime = illustrated/cartoon look (default), photo = realistic footage")
    a = ap.parse_args()
    done, failed = [], []
    for c in a.clips:
        try:
            out, secs = upscale(c, a.model)
            done.append(f"{os.path.basename(out)} ({secs:.0f}s)")
        except SystemExit as e:
            failed.append(str(e))
    lines = []
    if done:
        lines.append(f"Upscaled {len(done)} clip(s) to 1080p: " + ", ".join(done))
    lines += failed
    print("\n".join(lines))
    sys.exit(1 if failed and not done else 0)


if __name__ == "__main__":
    main()
