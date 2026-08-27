#!/usr/bin/env python3
"""Partial-mismatch structure analysis for keyboard predictions.

For frames where the human pressed a key AND the model pressed keys but the
sets differ (the largest agreement gap), classify each frame by how the
model's key set relates to the human's:
  - subset     model pressed only a sub-set of human keys (under-press)
  - superset   model pressed a super-set (extra / wrong extra keys)
  - overlap    intersection non-empty, but neither subset nor superset
  - disjoint   intersection empty (model pressed entirely wrong keys)
Also dumps the model's key distribution on idle-frame false positives and
a |human keys| x |pred keys| count matrix.

Frame alignment/filtering is identical to scripts/analyze_stratify.py.

Usage (server, inside the repo uv environment):
    uv run python scripts/analyze_mismatch.py \
        --predictions predictions/predictions_full.jsonl \
        --dataset dataset \
        --output metrics/metrics_mismatch.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--predictions", required=True,
                   help="predictions JSONL produced by scripts/collect_predictions.py")
    p.add_argument("--dataset", required=True,
                   help="toy dataset root used to find *.proto annotations")
    p.add_argument("--output", default="metrics/metrics_mismatch.json",
                   help="metrics JSON output path (default: metrics/metrics_mismatch.json)")
    return p


def import_protos():
    try:
        from elefant.data.proto import video_annotation_pb2  # noqa: F401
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


def annotation_index(anns_root: str, proto_mod):
    index = {}
    for proto_path in find_protos(anns_root):
        ann = proto_mod.VideoAnnotation()
        try:
            with open(proto_path, "rb") as fh:
                ann.ParseFromString(fh.read())
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] unparsable annotation {proto_path}: {exc}", file=sys.stderr)
            continue
        vid = None
        try:
            vid = ann.metadata.id
        except Exception:  # noqa: BLE001
            vid = None
        if not vid:
            vid = os.path.basename(os.path.dirname(proto_path))
        if vid in index:
            print(f"[warn] duplicate video_id {vid!r}: keeping first", file=sys.stderr)
            continue
        index[vid] = (proto_path, ann)
    return index


def main(argv=None) -> int:
    args = build_arg_parser().parse_args(argv)
    proto_mod = import_protos()

    try:
        with open(args.predictions, "r", encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
    except FileNotFoundError:
        print(f"error: predictions file not found: {args.predictions}", file=sys.stderr)
        return 1

    ann_index = annotation_index(args.dataset, proto_mod)
    if not ann_index:
        print(f"error: no annotations found under {args.dataset}", file=sys.stderr)
        return 1

    mismatch = Counter()      # relation -> count
    matrix = Counter()        # (len(human), len(pred)) -> count
    fp_keys = Counter()       # keys predicted on idle frames (human pressed nothing)
    valid_frames = 0

    for rec in rows:
        vid = rec.get("video_id")
        if vid not in ann_index:
            continue
        _path, ann = ann_index[vid]
        idx = rec.get("frame_index")
        if idx is None or not isinstance(idx, int) or idx < 0:
            continue
        if idx >= len(ann.frame_annotations):
            continue
        fa = ann.frame_annotations[idx]
        if not rec.get("is_known"):
            continue
        if rec.get("error"):
            continue

        ua = fa.user_action
        ann_keys = sorted(set(ua.keyboard.keys))
        pred_keys = sorted(set(rec.get("pred_keyboard") or []))
        valid_frames += 1
        human = set(ann_keys)
        pred = set(pred_keys)

        if not human and pred:
            # idle-frame false positive: dump which keys the model vomits
            for k in pred:
                fp_keys[k] += 1
            continue
        if not human or not pred:
            continue  # agreed-idle or miss, not a partial mismatch
        if pred == human:
            continue  # agreed action frame

        matrix[(len(human), len(pred))] += 1
        inter = human & pred
        if pred < human:
            mismatch["subset (pred is a proper sub-set)"] += 1
        elif human < pred:
            mismatch["superset (pred is a proper super-set)"] += 1
        elif inter:
            mismatch["overlap (neither subset nor superset)"] += 1
        else:
            mismatch["disjoint (no common keys)"] += 1

    metrics = {
        "valid_frames": valid_frames,
        "partial_mismatch": sum(mismatch.values()),
        "relations": {k: v for k, v in mismatch.items()},
        "relation_rates": {
            k: round(v / sum(mismatch.values()), 4) if sum(mismatch.values()) else None
            for k, v in mismatch.items()
        },
        "size_matrix": {
            f"{nh}x{np}": matrix[(nh, np)]
            for nh, np in sorted(matrix, key=lambda t: (t[0], t[1]))
        },
        "idle_fp_total": sum(fp_keys.values()),
        "idle_fp_key_counts": {k: v for k, v in fp_keys.most_common(20)},
    }

    tot = sum(mismatch.values())
    print(f"  valid frames = {valid_frames}, partial mismatch frames = {tot}")
    print(f"  {'relation':<38}{'frames':>10}{'share':>10}")
    for k, v in mismatch.most_common():
        print(f"  {k:<38}{v:>10}{v/tot:>10.1%}")
    print("  size matrix (|human| x |pred|):")
    for (nh, np), v in sorted(matrix.items(), key=lambda t: (t[0][0], t[0][1])):
        print(f"    human {nh} x pred {np}: {v:>7} frames")
    print(f"  idle-fp total keys = {sum(fp_keys.values())}, top keys:")
    for k, v in fp_keys.most_common(10):
        print(f"    {k!r}: {v}")

    out_dir = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(out_dir, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(metrics, fh, ensure_ascii=False, indent=2)
    print(f"written: {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
