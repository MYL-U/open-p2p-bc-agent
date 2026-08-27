#!/usr/bin/env bash
# One-shot: de-burst predicted keyboard (+ optional mouse smoothing) then re-evaluate.
# Fixes the "not found" class of errors by cd-ing into the repo and using uv run.
#
# Usage:
#   bash run_smooth.sh                 # assumes repo at /root/workspace/open-p2p
#   bash run_smooth.sh /path/to/repo   # explicit repo path
#
# Optional env overrides (defaults shown):
#   IN=predictions/predictions_full.jsonl
#   OUT_K=predictions/predictions_full_smooth.jsonl
#   OUT_KM=predictions/predictions_full_smooth_mouse.jsonl
#   BASE_MET=metrics/metrics_full.json     # baseline metrics file for the comparison table
set -euo pipefail

REPO_DIR="${1:-/root/workspace/open-p2p}"
cd "$REPO_DIR"

IN="${IN:-predictions/predictions_full.jsonl}"
OUT_K="${OUT_K:-predictions/predictions_full_smooth.jsonl}"
OUT_KM="${OUT_KM:-predictions/predictions_full_smooth_mouse.jsonl}"
DS="${DS:-dataset}"
MET_K="${MET_K:-metrics/metrics_full_smooth.json}"
MET_KM="${MET_KM:-metrics/metrics_full_smooth_mouse.json}"
BASE_MET="${BASE_MET:-metrics/metrics_full.json}"

echo "==> repo dir: $REPO_DIR"
if [ ! -f scripts/smooth_predictions.py ]; then
  echo "error: scripts/smooth_predictions.py not found under $REPO_DIR" >&2
  exit 1
fi

UV_BIN="$(command -v uv || true)"
if [ -z "$UV_BIN" ] && [ -x /root/.local/bin/uv ]; then
  UV_BIN=/root/.local/bin/uv
fi
if [ -z "$UV_BIN" ]; then
  echo "error: uv not found (checked PATH and /root/.local/bin/uv)" >&2
  exit 1
fi
echo "==> uv: $UV_BIN"

if [ ! -f "$IN" ]; then
  echo "error: $IN not found under $REPO_DIR" >&2
  exit 1
fi

echo "==> 1/4 keyboard de-burst (rounds=3)"
"$UV_BIN" run python scripts/smooth_predictions.py --input "$IN" --output "$OUT_K" --rounds 3

echo "==> 2/4 keyboard de-burst + mouse moving-average (window=3)"
"$UV_BIN" run python scripts/smooth_predictions.py --input "$IN" --output "$OUT_KM" --rounds 3 --smooth-mouse 3

echo "==> 3/4 evaluate smoothed (keyboard only)"
"$UV_BIN" run python scripts/evaluate.py --predictions "$OUT_K" --dataset "$DS" --output "$MET_K"

echo "==> 4/4 evaluate smoothed (keyboard + mouse)"
"$UV_BIN" run python scripts/evaluate.py --predictions "$OUT_KM" --dataset "$DS" --output "$MET_KM"

echo "==> comparison (baseline: $BASE_MET)"
BASE_MET="$BASE_MET" MET_K="$MET_K" MET_KM="$MET_KM" "$UV_BIN" run python - <<'PY'
import json, os, sys

def load(p):
    try:
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)
    except OSError as exc:
        print(f"  (missing baseline/output: {p} -> {exc})", file=sys.stderr)
        return None

base = load(os.environ["BASE_MET"])
k    = load(os.environ["MET_K"])
km   = load(os.environ["MET_KM"])

def pct(v): return f"{v*100:6.2f}%" if v is not None else "     n/a"
def num(v): return f"{v:12.4f}" if v is not None else "         n/a"

rows = [
    ("keyboard_agreement", "keyboard_agreement_rate", pct),
    ("mouse_pearson_x",    "mouse_pearson_x",          num),
    ("mouse_pearson_y",    "mouse_pearson_y",          num),
]
print(f"  {'metric':<20}{'baseline':>14}{'kbd_smooth':>14}{'kbd+mouse':>14}")
for label, key, fmt in rows:
    print(f"  {label:<20}"
          f"{fmt(base[key] if base else None):>14}"
          f"{fmt(k[key] if k else None):>14}"
          f"{fmt(km[key] if km else None):>14}")
PY

echo "==> outputs written:"
ls -l "$OUT_K" "$OUT_KM" "$MET_K" "$MET_KM"
