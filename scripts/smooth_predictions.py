#!/usr/bin/env python3
"""Temporal de-bursting of predicted keyboard actions (course D9 add-on, optional).

Motivation
----------
The keyboard agreement metric requires the predicted key SET to equal the
annotated key SET on *every* frame (see scripts/evaluate.py). Human key presses
persist across many frames (e.g. 'w' is held for dozens of frames), while the
150M model decodes by sampling, so its output shows isolated single-frame
flips that are mostly sampling noise. A 3-frame majority vote per video
replaces such isolated flips with their neighbours' value, which exploits the
temporal persistence prior of real gameplay.

What is (and is NOT) changed
----------------------------
- Only the ``pred_keyboard`` field of each JSONL row is rewritten.
- ``pred_mouse`` and every other field are preserved untouched, so the mouse
  Pearson metrics keep the original data and the smoothed file stays fully
  compatible with ``scripts/evaluate.py``.
- Frames with ``pred_keyboard == null`` are left unchanged (evaluate.py filters
  unknown/error frames before scoring).
- Rows are written back in their original file order.

Usage (server, inside the repo uv environment)
----------------------------------------------
    uv run python scripts/smooth_predictions.py \\
        --input predictions/predictions_full.jsonl \\
        --output predictions/predictions_full_smooth.jsonl

    uv run python scripts/evaluate.py \\
        --predictions predictions/predictions_full_smooth.jsonl \\
        --dataset dataset --output metrics/metrics_full_smooth.json --per-video

Mouse smoothing (optional, off by default)
------------------------------------------
    uv run python scripts/smooth_predictions.py \\
        --input predictions/predictions_full.jsonl \\
        --output predictions/predictions_full_smooth.jsonl \\
        --smooth-mouse 3

``--smooth-mouse W`` applies a centred W-frame moving average to
``pred_mouse.delta_x`` / ``pred_mouse.delta_y`` per video (W=3 when the value
is omitted). It suppresses per-frame sampling/quantisation noise in the mouse
deltas; the keyboard de-bursting runs regardless. Frames with
``pred_mouse == null`` are left untouched. Note the smoothed deltas are no
longer per-frame deltas, so the mouse Pearson result compares smoothed
deltas -- report it as an additional experiment, not as the main metric.

Add ``--dry-run`` to only print the stats without writing the output file.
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
                   help="smoothed predictions JSONL output path")
    p.add_argument("--rounds", type=int, default=3,
                   help="number of de-burst passes (default: 3)")
    p.add_argument("--smooth-mouse", nargs="?", type=int, const=3, default=None,
                   metavar="W",
                   help="also smooth pred_mouse.delta_x/delta_y with a W-frame "
                        "centred moving average (default W=3; off unless given)")
    p.add_argument("--dry-run", action="store_true",
                   help="print stats only, do not write the output file")
    return p


def keys_sig(keys):
    """Canonical signature of a key set; None stays None."""
    if keys is None:
        return None
    return tuple(sorted(set(keys)))


def deburst(seq, rounds):
    """Return (new_keys_list, changed_indexes) for one video's key list.

    A 3-frame majority vote: when neighbours are equal and the middle frame
    differs, the middle frame adopts the neighbours' value. Repeated passes
    also clean up longer bursts (e.g. 0 1 0 1 0).
    """
    n = len(seq)
    if n < 3:
        return seq, []
    changed = set()
    for _ in range(max(1, rounds)):
        for i in range(1, n - 1):
            prev = seq[i - 1]
            cur = seq[i]
            nxt = seq[i + 1]
            sp, sc, sn = keys_sig(prev), keys_sig(cur), keys_sig(nxt)
            if sp is None or sc is None or sn is None:
                continue  # never touch null frames
            if sp == sn and sc != sp:
                seq[i] = list(prev) if isinstance(prev, list) else prev
                changed.add(i)
    return seq, sorted(changed)


def smooth_mouse(seq, window):
    """Return (new_vals, changed_indexes) for one video's list of pred_mouse.

    Centred moving average over delta_x/delta_y; ``None`` entries are skipped
    (kept as None) and the window shrinks at the boundaries. Other fields of
    the mouse object (scroll, buttons) are preserved as-is.
    """
    if window < 1:
        return seq, []
    half = window // 2
    n = len(seq)
    new_vals = [None] * n
    for i in range(n):
        cur = seq[i]
        if cur is None or ("delta_x" not in cur and "delta_y" not in cur):
            continue
        lo = max(0, i - half)
        hi = min(n, i + half + 1)
        xs, ys, cnt = 0.0, 0.0, 0
        for j in range(lo, hi):
            m = seq[j]
            if m is None:
                continue
            dx = m.get("delta_x")
            dy = m.get("delta_y")
            if isinstance(dx, (int, float)):
                xs += dx
                cnt += 1
            if isinstance(dy, (int, float)):
                ys += dy
        if cnt == 0:
            continue
        new = dict(cur)
        if isinstance(cur.get("delta_x"), (int, float)):
            new["delta_x"] = xs / cnt
        if isinstance(cur.get("delta_y"), (int, float)):
            new["delta_y"] = ys / cnt
        new_vals[i] = new

    changed_idx = []
    for i in range(n):
        if seq[i] is None or new_vals[i] is None:
            continue
        a, b = seq[i], new_vals[i]
        if a.get("delta_x") != b.get("delta_x") or a.get("delta_y") != b.get("delta_y"):
            changed_idx.append(i)
    return new_vals, sorted(changed_idx)


def main(argv=None) -> int:
    args = build_arg_parser().parse_args(argv)
    if args.rounds < 1:
        print(f"error: --rounds must be >= 1 (got {args.rounds})", file=sys.stderr)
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
    per_video = {}
    sample = []  # (video_id, frame_index, before, after) for manual inspection
    for vid in sorted(groups):
        idxs = sorted(groups[vid], key=lambda i: rows[i]["frame_index"])
        seq = [rows[i].get("pred_keyboard") for i in idxs]
        new_seq, ch = deburst(seq, args.rounds)
        for pos, i in enumerate(idxs):
            before = rows[i].get("pred_keyboard")
            after = new_seq[pos]
            if keys_sig(before) != keys_sig(after):
                rows[i]["pred_keyboard"] = after
                changed_frames += 1
                if len(sample) < 5:
                    sample.append((vid, rows[i]["frame_index"], before, after))
        per_video[vid] = len(ch)

    mouse_changed_frames = 0
    mouse_per_video = {}
    if args.smooth_mouse:
        for vid in sorted(groups):
            idxs = sorted(groups[vid], key=lambda i: rows[i]["frame_index"])
            seq = [rows[i].get("pred_mouse") for i in idxs]
            new_seq, ch = smooth_mouse(seq, args.smooth_mouse)
            ch_set = set(ch)
            for pos, i in enumerate(idxs):
                if pos in ch_set and new_seq[pos] is not None:
                    rows[i]["pred_mouse"] = new_seq[pos]
            mouse_changed_frames += len(ch)
            mouse_per_video[vid] = len(ch)

    aligned_total = max(1, sum(len(v) for v in groups.values()))
    stats = {
        "input_rows": len(rows),
        "aligned_rows": sum(len(v) for v in groups.values()),
        "videos": len(groups),
        "changed_frames": changed_frames,
        "changed_ratio": round(changed_frames / aligned_total, 4),
        "rounds": args.rounds,
        "per_video": per_video,
    }
    if args.smooth_mouse:
        stats["mouse_window"] = args.smooth_mouse
        stats["mouse_changed_frames"] = mouse_changed_frames
        stats["mouse_changed_ratio"] = round(mouse_changed_frames / aligned_total, 4)
        stats["mouse_changed_per_video"] = mouse_per_video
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
