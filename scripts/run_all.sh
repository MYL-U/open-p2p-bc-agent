#!/usr/bin/env bash
# run_all.sh — one-shot metrics + comparison frames.
# Produces, from a predictions JSONL:
#   1) keyboard agreement rate    (evaluate.py)
#   2) mouse Pearson correlation  (evaluate.py, rho_x / rho_y)
#   3) side-by-side comparison PNGs (render_compare.py)
#
# Usage (run on the GPU server inside the repo):
#   bash run_all.sh                        # use existing predictions_full.jsonl
#   bash run_all.sh /path/to/repo          # explicit repo path
#   bash run_all.sh --collect              # full pipeline: start server + collect + metrics + frames
#
# Options:
#   --collect             collect predictions first (starts the inference server if needed)
#   --predictions FILE    predictions JSONL to use (default predictions/predictions_full.jsonl;
#                         with --collect defaults to predictions/predictions_oneclick.jsonl)
#   --max-frames N        limit frames when collecting (0 = all, default)
#   --samples N           comparison frames per video (default 4)
#   --output-dir DIR      comparison PNG output dir (default assets/comparison)
#   --no-render           skip comparison frames
set -euo pipefail

REPO_DIR="/root/workspace/open-p2p"
if [ $# -gt 0 ] && [ "${1#-}" = "$1" ]; then
  REPO_DIR="$1"
  shift
fi
cd "$REPO_DIR"

COLLECT=0
NO_RENDER=0
PRED=""
MAX_FRAMES=0
SAMPLES=4
OUT_DIR="assets/comparison"

while [ $# -gt 0 ]; do
  case "$1" in
    --collect)      COLLECT=1 ;;
    --no-render)    NO_RENDER=1 ;;
    --predictions)  PRED="$2"; shift ;;
    --max-frames)   MAX_FRAMES="$2"; shift ;;
    --samples)      SAMPLES="$2"; shift ;;
    --output-dir)   OUT_DIR="$2"; shift ;;
    *) echo "unknown option: $1" >&2; exit 1 ;;
  esac
  shift
done

UDS="/tmp/uds.recap"
CKPT="checkpoints/150M/checkpoint-step=00500000.ckpt"
CFG="config/policy_model/150M_random_test.yaml"

# locate the dataset root that actually contains <uuid>/192x192.mp4 dirs
# (toy data may sit at dataset/ or dataset/dataset/)
pick_ds() {
  for d in "$REPO_DIR/dataset/dataset" "$REPO_DIR/dataset"; do
    if find "$d" -maxdepth 2 -name "192x192.mp4" 2>/dev/null | head -1 | grep -q .; then
      echo "$d"
      return 0
    fi
  done
  echo "$REPO_DIR/dataset"
}
DS="$(pick_ds)"
DS="${DS#$REPO_DIR/}"

if [ "$COLLECT" = 1 ] && [ -z "$PRED" ]; then
  PRED="predictions/predictions_oneclick.jsonl"
fi
[ -n "$PRED" ] || PRED="predictions/predictions_full.jsonl"

UV_BIN="$(command -v uv || true)"
if [ -z "$UV_BIN" ] && [ -x /root/.local/bin/uv ]; then
  UV_BIN=/root/.local/bin/uv
fi
if [ -z "$UV_BIN" ]; then
  echo "error: uv not found (checked PATH and /root/.local/bin/uv)" >&2
  exit 1
fi
echo "==> repo: $REPO_DIR"
echo "==> uv:   $UV_BIN"
echo "==> ds:   $DS"
echo "==> pred: $PRED"

# ---------- optional: collect predictions ----------
if [ "$COLLECT" = 1 ]; then
  if [ -S "$UDS" ]; then
    echo "==> inference server already up ($UDS), reusing it"
  else
    if [ ! -f "$CKPT" ]; then
      echo "error: checkpoint not found: $CKPT (download weights first)" >&2
      exit 1
    fi
    echo "==> starting inference server (greedy sampling), log: inference_oneclick.log"
    nohup "$UV_BIN" run python elefant/policy_model/inference.py \
      --config "$CFG" --checkpoint_path "$CKPT" --no-compile \
      > inference_oneclick.log 2>&1 < /dev/null &
    echo "==> waiting for $UDS ..."
    for _ in $(seq 1 120); do
      [ -S "$UDS" ] && break
      sleep 2
    done
    if [ ! -S "$UDS" ]; then
      echo "error: inference server did not come up (see inference_oneclick.log)" >&2
      exit 1
    fi
  fi

  EXTRA=""
  [ "$MAX_FRAMES" -gt 0 ] && EXTRA="--max-frames $MAX_FRAMES"
  echo "==> collecting predictions -> $PRED (this can take ~2h for the full toy dataset)"
  # shellcheck disable=SC2086
  "$UV_BIN" run python scripts/collect_predictions.py \
    --dataset "$DS" --uds-path "$UDS" --output "$PRED" --seed 42 $EXTRA
fi

# ---------- guard: predictions must exist ----------
if [ ! -f "$PRED" ]; then
  echo "error: $PRED not found (run with --collect, or pass --predictions <file>)" >&2
  exit 1
fi

MET="metrics/metrics_oneclick.json"
echo "==> [1/2] evaluate (keyboard agreement + mouse Pearson)"
"$UV_BIN" run python scripts/evaluate.py \
  --predictions "$PRED" --dataset "$DS" --output "$MET" --per-video

if [ "$NO_RENDER" != 1 ]; then
  echo "==> [2/2] render comparison frames ($SAMPLES per video) -> $OUT_DIR"
  "$UV_BIN" run python scripts/render_compare.py \
    --dataset "$DS" --predictions "$PRED" \
    --output-dir "$OUT_DIR" --samples-per-video "$SAMPLES"
fi

# ---------- summary ----------
echo "==> summary"
PRED="$PRED" MET="$MET" OUT_DIR="$OUT_DIR" "$UV_BIN" run python - <<'PY'
import glob
import json
import os

met_path = os.environ["MET"]
m = json.load(open(met_path, encoding="utf-8"))
fc = m.get("frame_counts", {})
kbd_rate = m.get("keyboard_agreement_rate")
kbd_s = f"{kbd_rate*100:6.2f}%" if kbd_rate is not None else "     n/a"
px, py = m.get("mouse_pearson_x"), m.get("mouse_pearson_y")
rho_s = f"rho_x = {px:.4f}   rho_y = {py:.4f}" if px is not None and py is not None else "n/a"
print(f"  predictions        : {os.environ['PRED']} ({fc.get('predictions_rows', '?')} rows)")
print(f"  keyboard agreement : {kbd_s}  ({m.get('keyboard_agreed_frames', '?')}/{m.get('keyboard_frames', '?')})")
print(f"  mouse Pearson      : {rho_s}")
for vid, v in m.get("per_video", {}).items():
    rate = v.get("keyboard_agreement_rate")
    rate_s = f"{rate*100:6.2f}%" if rate is not None else "     n/a"
    print(f"    video {vid[:8]}...  kbd = {rate_s}   frames = {v.get('keyboard_frames')}")
od = os.environ["OUT_DIR"]
imgs = sorted(glob.glob(os.path.join(od, "*.png")))
print(f"  comparison frames  : {len(imgs)} PNGs in {od}")
for p in imgs:
    print(f"    {p}")
print(f"  metrics file       : {met_path}")
PY
