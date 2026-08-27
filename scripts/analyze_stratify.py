#!/usr/bin/env python3
"""Stratified keyboard-agreement analysis (course D9 add-on, optional).

Splits the full-frame keyboard metrics into frames where the human pressed a
key ("action frames") and frames where the human pressed nothing ("idle
frames"), to locate where the ~33% baseline is actually lost.

Per stratum (and overall, as a cross-check with evaluate.py):
- frames / agreed / agreement rate (pred key SET == annotated key SET)
- model false-positive rate  (human idle, model still predicted keys)
- model miss rate            (human pressed, model predicted nothing)
- partial-mismatch count     (human pressed, model pressed, sets differ)

Also emits a 2x2 confusion table (human idle/action x pred idle/action).

Frame alignment and filtering are identical to scripts/evaluate.py:
- `error` non-null rows are skipped, `is_known == false` rows are skipped,
  `frame_index >= len(frame_annotations)` rows are skipped.

Usage (server, inside the repo uv environment):
    uv run python scripts/analyze_stratify.py \
        --predictions predictions/predictions_full.jsonl \
        --dataset dataset \
        --output metrics/metrics_stratify.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--predictions", required=True,
                   help="predictions JSONL produced by scripts/collect_predictions.py")
    p.add_argument("--dataset", required=True,
                   help="toy dataset root used to find *.proto annotations")
    p.add_argument("--output", default="metrics/metrics_stratify.json",
                   help="metrics JSON output path (default: metrics/metrics_stratify.json)")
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


def empty_bucket():
    return {
        "frames": 0,
        "agreed": 0,
        "human_idle_pred_idle": 0,
        "human_idle_pred_action": 0,
        "human_action_pred_idle": 0,
        "human_action_pred_action": 0,
    }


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

    overall = empty_bucket()
    per_video = {}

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
        human_action = bool(ann_keys)
        pred_action = bool(pred_keys)

        cell = None
        if not human_action and not pred_action:
            cell = "human_idle_pred_idle"
        elif not human_action and pred_action:
            cell = "human_idle_pred_action"
        elif human_action and not pred_action:
            cell = "human_action_pred_idle"
        else:
            cell = "human_action_pred_action"

        bucket = overall
        bucket["frames"] += 1
        bucket[cell] += 1
        if pred_keys == ann_keys:
            bucket["agreed"] += 1

        pv = per_video.setdefault(vid, empty_bucket())
        pv["frames"] += 1
        pv[cell] += 1
        if pred_keys == ann_keys:
            pv["agreed"] += 1

    def summarize(bucket, label):
        n = bucket["frames"]
        if n == 0:
            return None
        idle = bucket["human_idle_pred_idle"] + bucket["human_idle_pred_action"]
        action = bucket["human_action_pred_idle"] + bucket["human_action_pred_action"]
        fp = bucket["human_idle_pred_action"]
        miss = bucket["human_action_pred_idle"]
        # agreed lives in human_action_pred_action + human_idle_pred_idle; the
        # partial-mismatch count is the action-action cell minus the part of
        # `agreed` that comes from that cell (the idle-idle part is not a
        # mismatch).
        agreed_from_action = max(0, bucket["agreed"] - bucket["human_idle_pred_idle"])
        partial = max(0, bucket["human_action_pred_action"] - agreed_from_action)
        return {
            "label": label,
            "frames": n,
            "agreed": bucket["agreed"],
            "rate": round(bucket["agreed"] / n, 4),
            "human_idle_frames": idle,
            "human_action_frames": action,
            "model_fp_frames": fp,
            "model_fp_rate": round(fp / idle, 4) if idle else None,
            "model_miss_frames": miss,
            "model_miss_rate": round(miss / action, 4) if action else None,
            "partial_mismatch_frames": partial,
            "partial_mismatch_rate": round(partial / action, 4) if action else None,
        }

    ov = summarize(overall, "overall")
    idle = summarize(
        {"frames": overall["human_idle_pred_idle"] + overall["human_idle_pred_action"],
         "agreed": overall["human_idle_pred_idle"],
         "human_idle_pred_idle": overall["human_idle_pred_idle"],
         "human_idle_pred_action": overall["human_idle_pred_action"],
         "human_action_pred_idle": 0, "human_action_pred_action": 0},
        "idle_frames",
    )
    # idle-idle frames are always agreed, so the rest of `agreed` comes from the
    # action-action cell (clamped to that cell's size).
    action_agreed = max(0, overall["agreed"] - overall["human_idle_pred_idle"])
    action_agreed = min(action_agreed, overall["human_action_pred_action"])
    action = summarize(
        {"frames": overall["human_action_pred_idle"] + overall["human_action_pred_action"],
         "agreed": action_agreed,
         "human_idle_pred_idle": 0, "human_idle_pred_action": 0,
         "human_action_pred_idle": overall["human_action_pred_idle"],
         "human_action_pred_action": overall["human_action_pred_action"]},
        "action_frames",
    )

    metrics = {
        "frame_counts": {
            "predictions_rows": len(rows),
            "valid_frames": overall["frames"],
        },
        "overall": ov,
        "idle_frames": idle,
        "action_frames": action,
        "confusion": {
            "human_idle_pred_idle": overall["human_idle_pred_idle"],
            "human_idle_pred_action": overall["human_idle_pred_action"],
            "human_action_pred_idle": overall["human_action_pred_idle"],
            "human_action_pred_action": overall["human_action_pred_action"],
        },
        "per_video": {vid: summarize(b, vid) for vid, b in sorted(per_video.items())},
    }

    def rate_str(s): return f"{s['rate']*100:7.2f}%" if s and s["rate"] is not None else "     n/a"

    print(f"  {'stratum':<16}{'frames':>8}{'agreed':>8}{'rate':>10}")
    for name in ("overall", "idle_frames", "action_frames"):
        s = metrics[name]
        if s:
            print(f"  {name:<16}{s['frames']:>8}{s['agreed']:>8}{rate_str(s):>10}")
    print("  confusion: idle-idle / idle->action / action->idle / action->action = "
          f"{overall['human_idle_pred_idle']} / {overall['human_idle_pred_action']} / "
          f"{overall['human_action_pred_idle']} / {overall['human_action_pred_action']}")
    if idle:
        print(f"  idle_frames:   model fp rate = {idle['model_fp_rate']:.1%} "
              f"({idle['model_fp_frames']} frames)")
    if action:
        print(f"  action_frames: model miss rate = {action['model_miss_rate']:.1%} "
              f"({action['model_miss_frames']} frames), partial mismatch = "
              f"{action['partial_mismatch_frames']} "
              f"({action['partial_mismatch_rate']:.1%})")
    for vid, s in metrics["per_video"].items():
        if s:
            print(f"  video {vid[:8]}...  frames={s['frames']} rate={rate_str(s)}")

    out_dir = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(out_dir, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(metrics, fh, ensure_ascii=False, indent=2)
    print(f"written: {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
