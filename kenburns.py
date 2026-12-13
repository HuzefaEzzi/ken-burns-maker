#!/usr/bin/env python3
"""
Ken Burns Maker
Turns a markdown timing table into a Final Cut Pro project (.fcpxml) where
every image already has its own random move (zoom in/out, pans, drifts) and
video clips are placed as they are.

Usage:
    python3 kenburns.py timings.md [--fps 30] [--seed 7] [--strength normal]

Timing file format (any markdown table; extra columns are ignored):

    | File          | Seconds | Effect   |
    |---------------|---------|----------|
    | 01-hook.png   | 4.5     |          |
    | 02-brain.png  | 6       | zoom-in  |
    | 03-flow.mp4   | 5       |          |

File names are looked up next to the timing file (or in an "images"
subfolder). The Effect column is optional; leave it empty for a random move.
"""

import argparse
import os
import random
import re
import struct
import subprocess
import sys
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".heic", ".tif", ".tiff", ".webp", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v"}

# Move definitions: (start scale, start pos x, y) -> (end scale, end pos x, y)
# Position is in percent of frame height, +y is up (FCPXML convention).
# Values are scaled by the strength setting.
EFFECTS = {
    "zoom-in":         ((1.00, 0, 0),   (1.18, 0, 0)),
    "zoom-out":        ((1.18, 0, 0),   (1.00, 0, 0)),
    "pan-left":        ((1.15, 9, 0),   (1.15, -9, 0)),
    "pan-right":       ((1.15, -9, 0),  (1.15, 9, 0)),
    "pan-up":          ((1.15, 0, -5),  (1.15, 0, 5)),
    "pan-down":        ((1.15, 0, 5),   (1.15, 0, -5)),
    "zoom-in-left":    ((1.05, 4, 0),   (1.22, -6, 1)),
    "zoom-in-right":   ((1.05, -4, 0),  (1.22, 6, -1)),
    "zoom-out-up":     ((1.22, 0, -4),  (1.05, 0, 2)),
    "drift-diagonal":  ((1.15, -6, -3), (1.18, 6, 3)),
}
STRENGTH = {"subtle": 0.6, "normal": 1.0, "strong": 1.4}
SUPPORTED_FPS = (24, 25, 30, 50, 60)


# ---------------------------------------------------------------- parsing

def parse_table(md_path):
    rows = []
    header = None
    with open(md_path, encoding="utf-8") as f:
        for lineno, raw in enumerate(f, 1):
            line = raw.strip()
            if not line.startswith("|"):
                continue
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                continue  # separator row
            low = [c.lower() for c in cells]
            if header is None and any(c in ("file", "image", "filename", "file name", "clip") for c in low):
                header = low
                continue
            if header is None:
                header = ["file", "seconds", "effect"]
            def col(*names):
                for n in names:
                    if n in header:
                        i = header.index(n)
                        return cells[i] if i < len(cells) else ""
                return ""
            name = col("file", "image", "filename", "file name", "clip") or cells[0]
            secs = col("seconds", "duration", "secs", "length", "time")
            if not secs and len(cells) > 1:
                secs = cells[1]
            effect = col("effect", "move", "animation").lower()
            name = name.strip("`*_ ")
            if not name:
                continue
            m = re.search(r"\d+(?:\.\d+)?", secs or "")
            if not m:
                raise SystemExit(f"Line {lineno}: no seconds given for '{name}'.")
            rows.append({"file": name, "seconds": float(m.group()), "effect": effect, "line": lineno})
    if not rows:
        raise SystemExit("No rows found. The timing file needs a markdown table with File and Seconds columns.")
    return rows


def find_file(name, base_dir):
    for d in (base_dir, os.path.join(base_dir, "images"), os.path.join(base_dir, "clips")):
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return os.path.abspath(p)
    # tolerate a missing extension
    stem = os.path.splitext(name)[0]
    for d in (base_dir, os.path.join(base_dir, "images"), os.path.join(base_dir, "clips")):
        if os.path.isdir(d):
            for f in os.listdir(d):
                if os.path.splitext(f)[0] == stem and os.path.splitext(f)[1].lower() in IMAGE_EXT | VIDEO_EXT:
                    return os.path.abspath(os.path.join(d, f))
    return None


# ---------------------------------------------------------------- media info

def image_size(path):
    try:
        with open(path, "rb") as f:
            head = f.read(26)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                w, h = struct.unpack(">II", head[16:24])
                return w, h
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    b = f.read(1)
                    while b and b != b"\xff":
                        b = f.read(1)
                    while b == b"\xff":
                        b = f.read(1)
                    if not b:
                        break
                    marker = b[0]
                    if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        f.read(3)
                        h, w = struct.unpack(">HH", f.read(4))
                        return w, h
                    seglen = struct.unpack(">H", f.read(2))[0]
                    f.seek(seglen - 2, 1)
    except Exception:
        pass
    # macOS fallback
    try:
        out = subprocess.run(["sips", "-g", "pixelWidth", "-g", "pixelHeight", path],
                             capture_output=True, text=True, timeout=10).stdout
        w = int(re.search(r"pixelWidth: (\d+)", out).group(1))
        h = int(re.search(r"pixelHeight: (\d+)", out).group(1))
        return w, h
    except Exception:
        return 1920, 1080


def video_info(path):
    """Returns (duration seconds or None, width, height, has_audio)."""
    dur, w, h, audio = None, 1280, 720, True
    try:  # macOS Spotlight metadata, no installs needed
        out = subprocess.run(["mdls", "-name", "kMDItemDurationSeconds", "-name", "kMDItemPixelWidth",
                              "-name", "kMDItemPixelHeight", "-name", "kMDItemAudioChannelCount", path],
                             capture_output=True, text=True, timeout=10).stdout
        def num(key):
            m = re.search(key + r"\s*=\s*([\d.]+)", out)
            return float(m.group(1)) if m else None
        dur = num("kMDItemDurationSeconds")
        w = int(num("kMDItemPixelWidth") or w)
        h = int(num("kMDItemPixelHeight") or h)
        ch = num("kMDItemAudioChannelCount")
        if ch is not None:
            audio = ch > 0
    except Exception:
        pass
    if dur is None:
        try:  # ffprobe, if installed
            out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                  "format=duration:stream=codec_type,width,height", "-of", "default=nw=1", path],
                                 capture_output=True, text=True, timeout=20).stdout
            m = re.search(r"duration=([\d.]+)", out)
            dur = float(m.group(1)) if m else None
            mw, mh = re.search(r"width=(\d+)", out), re.search(r"height=(\d+)", out)
            if mw and mh:
                w, h = int(mw.group(1)), int(mh.group(1))
            audio = "codec_type=audio" in out
        except Exception:
            pass
    return dur, w, h, audio


# ---------------------------------------------------------------- moves

def pick_effects(rows, rng):
    names = list(EFFECTS)
    chosen, last, bag = [], None, []
    for r in rows:
        if r["kind"] != "image":
            chosen.append(None)
            continue
        if r["effect"] in EFFECTS:
            e = r["effect"]
        elif r["effect"] in ("none", "still", "static"):
            e = "none"
        else:
            # shuffle-bag: every move gets used before any repeats, never twice in a row
            if not bag:
                bag = names[:]
                rng.shuffle(bag)
                if bag[0] == last and len(bag) > 1:
                    bag[0], bag[1] = bag[1], bag[0]
            e = bag.pop(0)
        chosen.append(e)
        last = e
    return chosen



# ---------------------------------------------------------------- render mode

def find_ffmpeg():
    import shutil
    for c in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg",
              os.path.join(os.path.dirname(os.path.abspath(__file__)), "ffmpeg")):
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    raise SystemExit("Clip mode needs ffmpeg, which isn't installed. In Terminal run:\n"
                     "  brew install ffmpeg\n(If you don't have Homebrew, see brew.sh.) Then try again.")


def render_clip(ffmpeg, img, out, eff, k, frames, fps):
    """Renders one image as a 1080p clip with the move baked in.
    Works on a 3x canvas so the motion is smooth (no pixel jitter)."""
    W, H = 5760, 3240
    if eff == "none":
        (s0, x0, y0), (s1, x1, y1) = (1, 0, 0), (1, 0, 0)
    else:
        (s0, x0, y0), (s1, x1, y1) = EFFECTS[eff]
    s0, s1 = 1 + (s0 - 1) * k, 1 + (s1 - 1) * k
    x0, y0, x1, y1 = x0 * k, y0 * k, x1 * k, y1 * k
    n = max(frames - 1, 1)
    p = f"(on/{n})"
    z = f"({s0}+({s1}-{s0})*{p})"
    px = f"({x0}+({x1}-{x0})*{p})"
    py = f"({y0}+({y1}-{y0})*{p})"
    # FCP convention: position = % of frame height, +x moves image right, +y moves it up
    x = f"iw/2-iw/{z}/2-{px}/100*ih/{z}"
    y = f"ih/2-ih/{z}/2+{py}/100*ih/{z}"
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},"
          f"zoompan=z='{z}':x='{x}':y='{y}':d={frames}:s=1920x1080:fps={fps},"
          f"setsar=1,format=yuv420p")
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", img, "-vf", vf, "-frames:v", str(frames),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", "-r", str(fps),
           "-movflags", "+faststart", out]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"Rendering {os.path.basename(img)} failed:\n{r.stderr[-800:]}")
    return out


def render_all(rows, effects, k, fps, clips_dir):
    from concurrent.futures import ThreadPoolExecutor
    ffmpeg = find_ffmpeg()
    os.makedirs(clips_dir, exist_ok=True)
    jobs = []
    for i, (r, eff) in enumerate(zip(rows, effects), 1):
        if r["kind"] != "image":
            continue
        frames = max(1, round(r["seconds"] * fps))
        stem = os.path.splitext(os.path.basename(r["path"]))[0]
        out = os.path.join(clips_dir, f"{i:03d}_{stem}.mp4")
        jobs.append((r, (ffmpeg, r["path"], out, eff, k, frames, fps)))
    workers = max(1, min(4, (os.cpu_count() or 4) // 2))
    with ThreadPoolExecutor(workers) as ex:
        futs = [(r, ex.submit(render_clip, *a)) for r, a in jobs]
        for r, f in futs:
            r["rendered"] = f.result()

# ---------------------------------------------------------------- fcpxml

def build(md_path, fps, seed, strength, output=None, clips=False):
    if fps not in SUPPORTED_FPS:
        raise SystemExit(f"fps must be one of {SUPPORTED_FPS}")
    base = os.path.dirname(os.path.abspath(md_path))
    rows = parse_table(md_path)

    missing = []
    for r in rows:
        r["path"] = find_file(r["file"], base)
        if not r["path"]:
            missing.append(f"  line {r['line']}: {r['file']}")
            continue
        ext = os.path.splitext(r["path"])[1].lower()
        r["kind"] = "video" if ext in VIDEO_EXT else "image"
        if r["kind"] == "video" and not r["path"].endswith("_1080p.mp4"):
            # use the AI-upscaled copy if one was made with upscale.py
            stem = os.path.splitext(r["path"])[0].replace("_720p", "")
            up = stem + "_1080p.mp4"
            if os.path.isfile(up) and up != r["path"]:
                r["path"] = up
    if missing:
        raise SystemExit("These files were not found next to the timing file:\n" + "\n".join(missing))

    rng = random.Random(seed)
    effects = pick_effects(rows, rng)
    k = STRENGTH[strength]
    title = os.path.splitext(os.path.basename(md_path))[0]
    if clips:
        render_all(rows, effects, k, fps, os.path.join(base, title + " clips"))

    def t(frames):
        return f"{frames}/{fps}s" if frames else "0s"

    res, spine = [], []
    res.append(f'<format id="r1" name="FFVideoFormat1080p{fps}" frameDuration="1/{fps}s" '
               f'width="1920" height="1080" colorSpace="1-1-1 (Rec. 709)"/>')
    next_id = 2
    asset_ids = {}
    offset = 0
    report = []

    for r, eff in zip(rows, effects):
        frames = max(1, round(r["seconds"] * fps))
        path = r.get("rendered") or r["path"]
        src = "file://" + quote(path)
        name = os.path.splitext(os.path.basename(path))[0]

        if path not in asset_ids:
            if r.get("rendered"):
                fid, aid = f"r{next_id}", f"r{next_id + 1}"
                next_id += 2
                res.append(f'<format id="{fid}" name="FFVideoFormat1080p{fps}" frameDuration="1/{fps}s" '
                           f'width="1920" height="1080" colorSpace="1-1-1 (Rec. 709)"/>')
                res.append(f'<asset id="{aid}" name={quoteattr(name)} start="0s" duration="{t(frames)}" '
                           f'hasVideo="1" format="{fid}" videoSources="1">'
                           f'<media-rep kind="original-media" src={quoteattr(src)}/></asset>')
                asset_ids[path] = (aid, frames, False)
            elif r["kind"] == "image":
                w, h = image_size(path)
                fid, aid = f"r{next_id}", f"r{next_id + 1}"
                next_id += 2
                res.append(f'<format id="{fid}" name="FFVideoFormatRateUndefined" width="{w}" height="{h}" '
                           f'colorSpace="1-1-1 (Rec. 709)"/>')
                res.append(f'<asset id="{aid}" name={quoteattr(name)} start="0s" duration="0s" hasVideo="1" '
                           f'format="{fid}" videoSources="1">'
                           f'<media-rep kind="original-media" src={quoteattr(src)}/></asset>')
                asset_ids[path] = (aid, None, False)
            else:
                dur, w, h, audio = video_info(path)
                fid, aid = f"r{next_id}", f"r{next_id + 1}"
                next_id += 2
                dur_frames = round(dur * fps) if dur else frames
                # no name/frame rate: Final Cut reads the clip's real rate from the file
                res.append(f'<format id="{fid}" width="{w}" height="{h}" colorSpace="1-1-1 (Rec. 709)"/>')
                audio_attrs = ' hasAudio="1" audioSources="1" audioChannels="2" audioRate="48000"' if audio else ""
                res.append(f'<asset id="{aid}" name={quoteattr(name)} start="0s" duration="{t(dur_frames)}" '
                           f'hasVideo="1" format="{fid}" videoSources="1"{audio_attrs}>'
                           f'<media-rep kind="original-media" src={quoteattr(src)}/></asset>')
                asset_ids[path] = (aid, dur_frames, audio)

        aid, src_frames, audio = asset_ids[path]

        if r.get("rendered"):
            spine.append(f'<asset-clip ref="{aid}" offset="{t(offset)}" name={quoteattr(name)} start="0s" '
                         f'duration="{t(frames)}"/>')
            report.append(f"{r['seconds']:>6g}s  {eff:<15} {os.path.basename(path)}")
        elif r["kind"] == "image":
            conform = '<adjust-conform type="fill"/>'
            if eff == "none":
                transform = ""
            else:
                (s0, x0, y0), (s1, x1, y1) = EFFECTS[eff]
                s0, s1 = 1 + (s0 - 1) * k, 1 + (s1 - 1) * k
                x0, y0, x1, y1 = x0 * k, y0 * k, x1 * k, y1 * k
                transform = (
                    f'<adjust-transform position="{x0:g} {y0:g}" scale="{s0:g} {s0:g}">'
                    f'<param name="position"><keyframeAnimation>'
                    f'<keyframe time="0s" value="{x0:g} {y0:g}" curve="linear"/>'
                    f'<keyframe time="{t(frames)}" value="{x1:g} {y1:g}" curve="linear"/>'
                    f'</keyframeAnimation></param>'
                    f'<param name="scale"><keyframeAnimation>'
                    f'<keyframe time="0s" value="{s0:g} {s0:g}" curve="linear"/>'
                    f'<keyframe time="{t(frames)}" value="{s1:g} {s1:g}" curve="linear"/>'
                    f'</keyframeAnimation></param>'
                    f'</adjust-transform>')
            spine.append(f'<video ref="{aid}" offset="{t(offset)}" name={quoteattr(name)} start="0s" '
                         f'duration="{t(frames)}">{conform}{transform}</video>')
            report.append(f"{r['seconds']:>6g}s  {eff:<15} {os.path.basename(path)}")
        else:
            if src_frames and frames > src_frames:
                frames = src_frames
                report.append(f"{frames / fps:>6g}s  {'(video)':<15} {os.path.basename(path)}  "
                              f"[clip is shorter than the table, used its full length]")
            else:
                report.append(f"{r['seconds']:>6g}s  {'(video)':<15} {os.path.basename(path)}")
            spine.append(f'<asset-clip ref="{aid}" offset="{t(offset)}" name={quoteattr(name)} start="0s" '
                         f'duration="{t(frames)}"><adjust-conform type="fill"/></asset-clip>')
        offset += frames

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'
        '<fcpxml version="1.10">\n<resources>\n' + "\n".join(res) + '\n</resources>\n'
        f'<event name={quoteattr(title)}>\n'
        f'<project name={quoteattr(title + " (Ken Burns)")}>\n'
        f'<sequence format="r1" duration="{t(offset)}" tcStart="0s" tcFormat="NDF" '
        f'audioLayout="stereo" audioRate="48k">\n<spine>\n' + "\n".join(spine) +
        '\n</spine>\n</sequence>\n</project>\n</event>\n</fcpxml>\n'
    )
    out = output or os.path.join(base, title + (" timeline.fcpxml" if clips else ".fcpxml"))
    with open(out, "w", encoding="utf-8") as f:
        f.write(xml)
    total = offset / fps
    summary = (f"Made {os.path.basename(out)}: {len(rows)} items, "
               f"{int(total // 60)}:{total % 60:04.1f} long, seed {seed}.")
    return out, summary, report


def main():
    ap = argparse.ArgumentParser(description="Markdown timing table -> Final Cut Pro project with Ken Burns moves")
    ap.add_argument("timing_file")
    ap.add_argument("--fps", type=int, default=30, help="project frame rate (24, 25, 30, 50, 60). Default 30")
    ap.add_argument("--seed", type=int, default=None, help="same seed = same moves again")
    ap.add_argument("--strength", choices=list(STRENGTH), default="normal", help="how big the moves are")
    ap.add_argument("-o", "--output", help="where to write the .fcpxml")
    ap.add_argument("--clips", action="store_true",
                    help="render every image as a moving 1080p clip (for DaVinci Resolve or any editor)")
    a = ap.parse_args()
    seed = a.seed if a.seed is not None else random.randint(1, 9999)
    out, summary, report = build(a.timing_file, a.fps, seed, a.strength, a.output, a.clips)
    print(summary)
    print("\n".join(report))
    print(out)


if __name__ == "__main__":
    main()
