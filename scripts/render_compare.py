#!/usr/bin/env python3
"""Render side-by-side "human annotation vs model prediction" comparison frames.

Runs inside the repo uv environment on the GPU server. For each toy video,
samples a few frames, extracts the corresponding raw frame, and produces a
side-by-side PNG with the human label on the left and the model prediction on
the right.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def import_protos():
    try:
        from elefant.data.proto import video_annotation_pb2  # noqa: F401
        return video_annotation_pb2
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "Cannot import elefant proto modules. Run inside the repo uv "
            f"environment. Original error: {exc}"
        ) from exc


def find_videos(root: str):
    out = {}
    for d in sorted(Path(root).iterdir()):
        if not d.is_dir():
            continue
        if (d / "192x192.mp4").exists() and (d / "annotation.proto").exists():
            out[d.name] = d
    return out


def load_predictions(path: str):
    groups = {}
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            groups.setdefault(rec["video_id"], []).append(rec)
    for vid in groups:
        groups[vid].sort(key=lambda r: r["frame_index"])
    return groups


def load_annotation(video_dir: Path, proto_mod):
    path = video_dir / "annotation.proto"
    ann = proto_mod.VideoAnnotation()
    with open(path, "rb") as fh:
        ann.ParseFromString(fh.read())
    return ann


def extract_frame(video_path: Path, frame_index: int, out_path: Path):
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(video_path),
        "-vf", f"select=eq(n\\,{frame_index})",
        "-vsync", "vfr", "-q:v", "2", "-vframes", "1", str(out_path),
    ]
    subprocess.run(cmd, check=True)


def _fmt_keys(keys):
    return "+".join(sorted(set(keys))) or "none"


def _arrow(draw, x0, y0, dx, dy, color, scale=0.25, max_len=24):
    mag = math.hypot(dx, dy)
    if mag == 0:
        return
    ux, uy = dx / mag, dy / mag
    length = min(mag * scale, max_len)
    x1, y1 = x0 + ux * length, y0 + uy * length
    draw.line([(x0, y0), (x1, y1)], fill=color, width=2)
    ang = math.atan2(y1 - y0, x1 - x0)
    ah = 6
    draw.line(
        [(x1, y1), (x1 - ah * math.cos(ang - 0.5), y1 - ah * math.sin(ang - 0.5))],
        fill=color, width=2,
    )
    draw.line(
        [(x1, y1), (x1 - ah * math.cos(ang + 0.5), y1 - ah * math.sin(ang + 0.5))],
        fill=color, width=2,
    )


def _load_font(size: int):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "C:/Windows/Fonts/arial.ttf",
    ]
    for c in candidates:
        try:
            return ImageFont.truetype(c, size)
        except Exception:
            continue
    return ImageFont.load_default()


def render(video_dir: Path, rec, fa, out_path: Path):
    video_path = video_dir / "192x192.mp4"
    with tempfile.TemporaryDirectory() as tmp:
        frame_png = Path(tmp) / "frame.png"
        extract_frame(video_path, rec["frame_index"], frame_png)
        img = Image.open(frame_png).convert("RGB")

    # upscale for readability
    scale = 2
    img = img.resize((img.width * scale, img.height * scale), Image.Resampling.LANCZOS)
    w, h = img.size

    canvas = Image.new("RGB", (w * 2 + 4, h + 40), (32, 32, 32))
    canvas.paste(img, (0, 40))
    canvas.paste(img, (w + 4, 40))
    draw = ImageDraw.Draw(canvas)
    font = _load_font(12)

    ua = fa.user_action
    ann_keys = _fmt_keys(ua.keyboard.keys)
    ann_mouse = ua.mouse
    if ann_mouse.HasField("mouse_delta_px"):
        adx, ady = ann_mouse.mouse_delta_px.x, ann_mouse.mouse_delta_px.y
    else:
        adx, ady = 0, 0

    pred_keys = _fmt_keys(rec.get("pred_keyboard") or [])
    pm = rec.get("pred_mouse") or {}
    pdx, pdy = pm.get("delta_x", 0), pm.get("delta_y", 0)

    draw.text((4, 2), f"Human  keys={ann_keys} dx={adx} dy={ady}", fill=(255, 255, 255), font=font)
    draw.text((w + 8, 2), f"Model  keys={pred_keys} dx={pdx} dy={pdy}", fill=(0, 255, 128), font=font)

    cx, cy = w // 2, h // 2 + 40
    _arrow(draw, cx, cy, adx, ady, (255, 255, 255))
    _arrow(draw, cx + w + 4, cy, pdx, pdy, (0, 255, 128))

    canvas.save(out_path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--dataset", required=True, help="toy dataset root with <uuid>/192x192.mp4")
    parser.add_argument("--predictions", required=True, help="predictions JSONL")
    parser.add_argument("--output-dir", required=True, help="where to write comparison PNGs")
    parser.add_argument("--samples-per-video", type=int, default=4)
    args = parser.parse_args(argv)

    proto_mod = import_protos()
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    videos = find_videos(args.dataset)
    preds = load_predictions(args.predictions)

    rendered = 0
    for vid, rows in preds.items():
        if vid not in videos:
            print(f"[skip] no video dir for {vid}", file=sys.stderr)
            continue
        ann = load_annotation(videos[vid], proto_mod)
        n = len(rows)
        positions = [i / max(1, args.samples_per_video - 1) for i in range(args.samples_per_video)]
        indices = sorted(set(max(0, min(n - 1, int(n * p))) for p in positions))
        for i in indices:
            rec = rows[i]
            idx = rec["frame_index"]
            if idx >= len(ann.frame_annotations):
                print(f"[skip] frame {idx} out of range for {vid}", file=sys.stderr)
                continue
            out = out_dir / f"{vid}_f{idx:06d}.png"
            render(videos[vid], rec, ann.frame_annotations[idx], out)
            print("rendered", out)
            rendered += 1

    print(f"done: {rendered} comparison frames in {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
