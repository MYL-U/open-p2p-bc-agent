#!/usr/bin/env bash
# run_refine.sh — one-shot: suppress short-held predicted keys, then evaluate,
# printing a baseline vs refined comparison.
#
# Usage (run on the GPU server inside the repo):
#   bash run_refine.sh                                # default input: greedy predictions, fallback to full
#   bash run_refine.sh /path/to/repo                  # explicit repo path
#   bash run_refine.sh /path/to/repo predictions/predictions_greedy.jsonl 5
#                                                     # repo, input file, min-duration K
#
# Produces:
#   predictions/<base>_refine.jsonl   refined predictions
#   metrics/<base>_refine_baseline.json
#   metrics/<base>_refine.json
set -euo pipefail

REPO_DIR="${1:-/root/workspace/open-p2p}"
cd "$REPO_DIR"
IN="${2:-predictions/predictions_greedy.jsonl}"
if [ ! -f "$IN" ]; then
  IN="predictions/predictions_full.jsonl"
fi
if [ ! -f "$IN" ]; then
  echo "error: no predictions found under $REPO_DIR" >&2
  exit 1
fi
MIN="${3:-3}"

UV_BIN="$(command -v uv || true)"
if [ -z "$UV_BIN" ] && [ -x /root/.local/bin/uv ]; then
  UV_BIN=/root/.local/bin/uv
fi
if [ -z "$UV_BIN" ]; then
  echo "error: uv not found (checked PATH and /root/.local/bin/uv)" >&2
  exit 1
fi

BASE_NAME="$(basename "$IN" .jsonl)"
OUT="predictions/${BASE_NAME}_refine.jsonl"
MET_BASE="metrics/${BASE_NAME}_refine_baseline.json"
MET_REF="metrics/${BASE_NAME}_refine.json"

echo "==> repo:   $REPO_DIR"
echo "==> input:  $IN"
echo "==> refine: min-duration=$MIN -> $OUT"
"$UV_BIN" run python scripts/refine_predictions.py \
  --input "$IN" --output "$OUT" --min-duration "$MIN"

echo "==> [1/2] baseline evaluate"
"$UV_BIN" run python scripts/evaluate.py \
  --predictions "$IN" --dataset dataset --output "$MET_BASE" --per-video

echo "==> [2/2] refined evaluate"
"$UV_BIN" run python scripts/evaluate.py \
  --predictions "$OUT" --dataset dataset --output "$MET_REF" --per-video

echo "==> comparison"
IN="$IN" OUT="$OUT" MET_BASE="$MET_BASE" MET_REF="$MET_REF" "$UV_BIN" run python - <<'PY'
import json
import os


def load(p):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return None


b, r = load(os.environ["MET_BASE"]), load(os.environ["MET_REF"])
if b is None or r is None:
    print("  (metrics missing, cannot compare)")
    raise SystemExit(0)

bk = b.get("keyboard_agreement_rate")
rk = r.get("keyboard_agreement_rate")


def pct(v):
    return "n/a" if v is None else f"{v*100:6.2f}%"


print(f"  keyboard baseline : {pct(bk)}  ({b.get('keyboard_agreed_frames', '?')}/{b.get('keyboard_frames', '?')})")
print(f"  keyboard refined  : {pct(rk)}  ({r.get('keyboard_agreed_frames', '?')}/{r.get('keyboard_frames', '?')})")
if bk is not None and rk is not None:
    print(f"  delta             : {(rk-bk)*100:+.2f} pp")
for vid, vb in sorted((b.get("per_video") or {}).items()):
    vr = (r.get("per_video") or {}).get(vid) or {}
    print(f"    video {vid[:8]}...  base = {pct(vb.get('keyboard_agreement_rate'))}   refine = {pct(vr.get('keyboard_agreement_rate'))}")
print(f"  baseline metrics  : {os.environ['MET_BASE']}")
print(f"  refined metrics   : {os.environ['MET_REF']}")
print(f"  refined preds     : {os.environ['OUT']}")
PY
