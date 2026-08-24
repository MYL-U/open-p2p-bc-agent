#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T2 independent recompute check (course D6).

Independently recompute keyboard agreement rate and mouse Pearson r straight
from predictions_full.jsonl + annotation.proto. This script does NOT import
scripts/evaluate.py and uses a pure-Python Pearson implementation, so it
shares no code path with the script under test.

Usage (server, inside the repo uv environment):
  /root/.local/bin/uv run python scripts/recompute_check.py \
      --predictions predictions/predictions_full.jsonl \
      --dataset dataset \
      --reference metrics/metrics_full.json \
      --threshold 0.001

Exit code 0  -> all diffs below threshold (pass)
Exit code 1  -> some metric differs beyond threshold (fail)
"""
from __future__ import annotations

import argparse
import json
import os
import sys


def pearson(xs, ys):
    """Pure-Python Pearson correlation; None when <2 points or zero variance."""
    n = len(xs)
    if n < 2:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    cov = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    vx = sum((a - mx) ** 2 for a in xs)
    vy = sum((b - my) ** 2 for b in ys)
    if vx == 0.0 or vy == 0.0:
        return None
    return cov / (vx * vy) ** 0.5


def import_protos():
    try:
        from elefant.data.proto import video_annotation_pb2
        return video_annotation_pb2
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "Cannot import elefant proto modules. Run inside the repo uv "
            f"environment. Original error: {exc}"
        ) from exc


def find_protos(root: str):
    out = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            if name.endswith(".proto"):
                out.append(os.path.join(dirpath, name))
    out.sort()
    return out


def build_annotation_index(root: str, proto_mod):
    index = {}
    for path in find_protos(root):
        ann = proto_mod.VideoAnnotation()
        with open(path, "rb") as fh:
            ann.ParseFromString(fh.read())
        vid = None
        try:
            vid = ann.metadata.id
        except Exception:  # noqa: BLE001
            vid = None
        if not vid:
            vid = os.path.basename(os.path.dirname(path))
        index[vid] = ann
    return index


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--predictions", required=True)
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--reference", required=True,
                    help="metrics JSON produced by scripts/evaluate.py")
    ap.add_argument("--threshold", type=float, default=0.001,
                    help="max absolute difference to pass (default 0.001 = 0.1%%)")
    args = ap.parse_args(argv)

    proto_mod = import_protos()
    ann_index = build_annotation_index(args.dataset, proto_mod)

    rows = []
    with open(args.predictions, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))

    valid = 0
    key_hit = 0
    key_total = 0
    dxs, dys, lxs, lys = [], [], [], []
    for rec in rows:
        vid = rec.get("video_id")
        ann = ann_index.get(vid)
        if ann is None:
            continue
        idx = rec.get("frame_index")
        if not isinstance(idx, int) or idx < 0 or idx >= len(ann.frame_annotations):
            continue
        if not rec.get("is_known") or rec.get("error"):
            continue
        fa = ann.frame_annotations[idx]
        ua = fa.user_action
        ann_keys = sorted(set(ua.keyboard.keys))
        pred_keys = sorted(set(rec.get("pred_keyboard") or []))
        valid += 1
        key_total += 1
        key_hit += int(pred_keys == ann_keys)
        pm = rec.get("pred_mouse") or {}
        dx, dy = pm.get("delta_x"), pm.get("delta_y")
        lx = ua.mouse.mouse_delta_px.x if ua.mouse.HasField("mouse_delta_px") else 0
        ly = ua.mouse.mouse_delta_px.y if ua.mouse.HasField("mouse_delta_px") else 0
        if dx is not None and lx is not None:
            dxs.append(dx)
            dys.append(dy)
            lxs.append(lx)
            lys.append(ly)

    recomputed = {
        "valid_frames": valid,
        "keyboard_agreement_rate": (key_hit / key_total) if key_total else None,
        "keyboard_agreed_frames": key_hit,
        "keyboard_frames": key_total,
        "mouse_pearson_x": pearson(dxs, lxs) if dxs else None,
        "mouse_pearson_y": pearson(dys, lys) if dys else None,
        "mouse_frames": len(dxs),
    }

    with open(args.reference, "r", encoding="utf-8") as fh:
        ref = json.load(fh)

    if "valid_frames" not in ref and "frame_counts" in ref:
        ref["valid_frames"] = ref["frame_counts"]["valid_frames"]

    fields = [
        "keyboard_agreement_rate",
        "mouse_pearson_x",
        "mouse_pearson_y",
        "keyboard_agreed_frames",
        "keyboard_frames",
        "mouse_frames",
        "valid_frames",
    ]
    print("metric,recomputed,reference,abs_diff,pass")
    ok = True
    for f in fields:
        rv = recomputed.get(f)
        rf = ref.get(f)
        diff = abs((rv or 0.0) - (rf or 0.0))
        passed = diff <= args.threshold
        ok = ok and passed
        print(f"{f},{rv},{rf},{diff:.9f},{'PASS' if passed else 'FAIL'}")
    print("RESULT:", "PASS" if ok else "FAIL", "(threshold=%.4f)" % args.threshold)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
