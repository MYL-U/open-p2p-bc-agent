#!/usr/bin/env python3
"""Short-held-key suppression for predicted keyboard actions (course follow-up).

Motivation
----------
``scripts/evaluate.py`` scores a frame as AGREED only when the predicted key
SET equals the annotated key SET. Stratified analysis of the toy predictions
showed that most errors are NOT "the model cannot press keys" (action frames
are 81.8% covered) but "pressing keys when it should not" plus "pressing a
superset of keys":
- idle frames (human holds no key): 58.2% false-positive rate; 92.4% of the
  9273 spurious keys are WASD movement keys;
- non-idle frames: 29.8% are SUPERSET errors (the prediction adds keys the
  human never held; the biggest cell of the confusion matrix is human=1 key,
  predicted=2 keys).

Real humans hold movement keys for many frames (at 60 fps a 300 ms key press
is 18 frames), while model noise tends to appear as isolated short-lived key
events. This script removes any key held for fewer than K consecutive frames,
which suppresses exactly that kind of noise.

What is (and is NOT) changed
----------------------------
- Only ``pred_keyboard`` is rewritten; ``pred_mouse`` and every other field are
  preserved, so the output stays fully compatible with ``scripts/evaluate.py``.
- Frames with ``pred_keyboard == null`` are never touched.
- The filter uses ONLY prediction-side temporal information (no annotation
  peeking), so this is a legitimate output-side post-filter, not label leakage.

Usage (server, inside the repo uv environment)
----------------------------------------------
    uv run python scripts/refine_predictions.py \\
        --input predictions/predictions_greedy.jsonl \\
        --output predictions/predictions_greedy_refine.jsonl

    uv run python scripts/evaluate.py \\
        --predictions predictions/predictions_greedy_refine.jsonl \\
        --dataset dataset --output metrics/metrics_greedy_refine.json --per-video

Only target WASD keys:
    uv run python scripts/refine_predictions.py \\
        --input predictions/predictions_greedy.jsonl \\
        --output predictions/predictions_greedy_refine_wasd.jsonl \\
        --keys w a s d

Sweep K without writing files (recommended: K=2,3,4,5, keep the best):
    for K in 2 3 4 5; do
      uv run python scripts/refine_predictions.py \\
        --input predictions/predictions_greedy.jsonl \\
        --output /tmp/out.$K.jsonl --min-duration $K --dry-run
    done

``--dry-run`` prints the stats (changed frames / removed key events) but does
not write the output file. ``--min-duration K`` defaults to 3.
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
    p.add_argument("--input", required=True,
                   help="predictions JSONL produced by scripts/collect_predictions.py")
    p.add_argument("--output", required=True,
                   help="refined predictions JSONL output path")
    p.add_argument("--min-duration", type=int, default=3, metavar="K",
                   help="remove keys held for fewer than K consecutive frames "
                        "(default: 3)")
    p.add_argument("--keys", nargs="*", default=None, metavar="KEY",
                   help="only filter these keys (default: all keys)")
    p.add_argument("--dry-run", action="store_true",
                   help="print stats only, do not write the output file")
    return p


def key_sig(keys):
    """Canonical signature of a key set; None stays None."""
    if keys is None:
        return None
    return tuple(sorted(set(keys)))


def refine_keys(seq, min_dur, key_filter):
    """Return (new_seq, removed_count) for one video's pred_keyboard list.

    For every key, frames where the key is held form runs. Any run shorter
    than ``min_dur`` consecutive frames has the key removed from each of those
    frames. ``None`` entries never participate.
    """
    new_seq = [list(v) if isinstance(v, list) else v for v in seq]
    if min_dur < 1:
        return new_seq, 0

    all_keys = set()
    for v in seq:
        if isinstance(v, list):
            all_keys.update(str(k) for k in v)
    if key_filter:
        all_keys &= {str(k) for k in key_filter}

    removed = 0
    n = len(seq)
    for key in sorted(all_keys):
        start = None
        for i in range(n + 1):
            held = i < n and isinstance(seq[i], list) and key in seq[i]
            if held and start is None:
                start = i
            if not held and start is not None:
                if i - start < min_dur:
                    for j in range(start, i):
                        if isinstance(new_seq[j], list) and key in new_seq[j]:
                            new_seq[j].remove(key)
                            removed += 1
                start = None
    return new_seq, removed


def main(argv=None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.min_duration < 1:
        print(f"error: --min-duration must be >= 1 (got {args.min_duration})",
              file=sys.stderr)
        return 1

    try:
        with open(args.input, "r", encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh if line.strip()]
    except FileNotFoundError:
        print(f"error: predictions file not found: {args.input}", file=sys.stderr)
        return 1
    except json.JSONDecodeError as exc:
        print(f"error: invalid JSONL in {args.input}: {exc}", file=sys.stderr)
        return 1
    if not rows:
        print("error: empty predictions file", file=sys.stderr)
        return 1

    # Group row indexes by video_id; keep original file order for writing back.
    groups = {}
    for i, rec in enumerate(rows):
        vid = rec.get("video_id")
        idx = rec.get("frame_index")
        if not isinstance(vid, str) or not isinstance(idx, int) or idx < 0:
            continue  # cannot align, leave untouched
        groups.setdefault(vid, []).append(i)

    changed_frames = 0
    removed_keys = 0
    per_video = {}
    sample = []  # (video_id, frame_index, before, after) for manual inspection
    for vid in sorted(groups):
        idxs = sorted(groups[vid], key=lambda i: rows[i]["frame_index"])
        seq = [rows[i].get("pred_keyboard") for i in idxs]
        new_seq, removed = refine_keys(seq, args.min_duration, args.keys)
        removed_keys += removed
        for pos, i in enumerate(idxs):
            before = rows[i].get("pred_keyboard")
            after = new_seq[pos]
            if key_sig(before) != key_sig(after):
                rows[i]["pred_keyboard"] = after
                changed_frames += 1
                if len(sample) < 5:
                    sample.append((vid, rows[i]["frame_index"], before, after))
        per_video[vid] = removed

    aligned_total = max(1, sum(len(v) for v in groups.values()))
    stats = {
        "input_rows": len(rows),
        "aligned_rows": sum(len(v) for v in groups.values()),
        "videos": len(groups),
        "min_duration": args.min_duration,
        "keys": sorted({str(k) for k in args.keys}) if args.keys else "all",
        "changed_frames": changed_frames,
        "changed_ratio": round(changed_frames / aligned_total, 4),
        "removed_key_events": removed_keys,
        "per_video_removed": per_video,
    }
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    for vid, fi, before, after in sample:
        print(f"[sample] {vid} frame {fi}: {before} -> {after}", file=sys.stderr)

    if args.dry_run:
        return 0

    out_dir = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(out_dir, exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as fh:
        for rec in rows:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"written: {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
