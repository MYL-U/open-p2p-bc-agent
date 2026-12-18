#!/usr/bin/env bash
# quick_demo.sh — 少量帧快速演示：键盘一致率 + 鼠标皮尔逊相关系数 + 对照图。
#
# 与 run_all.sh 的区别：
#   - 只采集每视频前 N 帧（默认 10，toy 3 视频共约 30 帧），约 1-2 分钟完成；
#   - 输出：键盘一致率、鼠标皮尔逊相关系数、每视频 "Human vs Model" 对照图。
#
# ⚠ 少量帧指标样本极小、且推理是随机采样，波动很大，
#    仅供演示链路可用与出图，不具备统计意义；
#    正式结论请用全量采集产物评测（见 docs/05-演示说明.md 第 3-5 步 / run_all.sh）。
#
# Usage (在 GPU 服务器仓库内运行):
#   bash scripts/quick_demo.sh                      # 每视频 10 帧
#   bash scripts/quick_demo.sh /path/to/repo        # 指定仓库路径
#   bash scripts/quick_demo.sh --frames-per-video 20 --samples 5
#
# Options:
#   --frames-per-video N   每视频采集帧数 (默认 10)
#   --samples N            每视频渲染对照图张数 (默认 4，需 <= frames-per-video)
#   --output-dir DIR       对照图输出目录 (默认 assets/comparison_quick)
#   --keep-server          结束后保留推理服务 (默认：本脚本启动的服务会被停止)
set -euo pipefail

REPO_DIR="/root/workspace/open-p2p"
if [ $# -gt 0 ] && [ "${1#-}" = "$1" ]; then
  REPO_DIR="$1"
  shift
fi
cd "$REPO_DIR"

FPV=10
SAMPLES=4
OUT_DIR="assets/comparison_quick"
KEEP_SERVER=0
while [ $# -gt 0 ]; do
  case "$1" in
    --frames-per-video) FPV="$2"; shift ;;
    --samples) SAMPLES="$2"; shift ;;
    --output-dir) OUT_DIR="$2"; shift ;;
    --keep-server) KEEP_SERVER=1 ;;
    *) echo "unknown option: $1" >&2; exit 1 ;;
  esac
  shift
done

UDS="/tmp/uds.recap"
CKPT="checkpoints/150M/checkpoint-step=00500000.ckpt"
CFG="config/policy_model/150M_random_test.yaml"
PRED="predictions/predictions_quick.jsonl"
MET="metrics/metrics_quick.json"

# 定位 uv（PATH 或 /root/.local/bin/uv）
UV_BIN="$(command -v uv || true)"
if [ -z "$UV_BIN" ] && [ -x /root/.local/bin/uv ]; then
  UV_BIN=/root/.local/bin/uv
fi
if [ -z "$UV_BIN" ]; then
  echo "error: uv not found (checked PATH and /root/.local/bin/uv)" >&2
  exit 1
fi

# 定位真正包含 <uuid>/192x192.mp4 的 toy 数据根（可能为 dataset/ 或 dataset/dataset/）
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

echo "==> repo: $REPO_DIR"
echo "==> uv:   $UV_BIN"
echo "==> ds:   $DS"
echo "==> quick sample: ${FPV} frames per video"

# ---------- 1. 启动或复用推理服务 ----------
STARTED_SRV=0
if [ -S "$UDS" ]; then
  echo "==> reuse running inference server ($UDS)"
else
  if [ ! -f "$CKPT" ]; then
    echo "error: checkpoint not found: $CKPT (download weights first)" >&2
    exit 1
  fi
  echo "==> starting inference server, log: inference_quick.log"
  nohup "$UV_BIN" run python elefant/policy_model/inference.py \
    --config "$CFG" --checkpoint_path "$CKPT" --no-compile \
    > inference_quick.log 2>&1 < /dev/null &
  SRV_PID=$!
  STARTED_SRV=1
  echo "==> waiting for $UDS (server pid $SRV_PID) ..."
  for _ in $(seq 1 120); do
    [ -S "$UDS" ] && break
    sleep 2
  done
  if [ ! -S "$UDS" ]; then
    echo "error: inference server did not come up (see inference_quick.log)" >&2
    exit 1
  fi
fi

# ---------- 2. 逐视频各采前 FPV 帧（保证 3 个视频都有帧） ----------
echo "==> collecting ${FPV} frames per video -> $PRED"
rm -f "$PRED"
FOUND=0
for vdir in "$DS"/*/; do
  [ -f "$vdir/annotation.proto" ] || continue
  [ -f "$vdir/192x192.mp4" ] || continue
  vid="$(basename "$vdir")"
  echo "    video ${vid:0:8}..."
  "$UV_BIN" run python scripts/collect_predictions.py \
    --dataset "$vdir" --uds-path "$UDS" \
    --output "$PRED" --append --max-frames "$FPV"
  FOUND=$((FOUND + 1))
done
if [ "$FOUND" -eq 0 ]; then
  echo "error: no <uuid>/annotation.proto + 192x192.mp4 under $DS" >&2
  exit 1
fi

# ---------- 3. 评测（键盘一致率 + 鼠标皮尔逊） ----------
echo "==> [1/2] evaluate (keyboard agreement + mouse Pearson)"
"$UV_BIN" run python scripts/evaluate.py \
  --predictions "$PRED" --dataset "$DS" --output "$MET" --per-video

# ---------- 4. 渲染 "Human vs Model" 对照图 ----------
echo "==> [2/2] render comparison frames ($SAMPLES per video) -> $OUT_DIR"
"$UV_BIN" run python scripts/render_compare.py \
  --dataset "$DS" --predictions "$PRED" \
  --output-dir "$OUT_DIR" --samples-per-video "$SAMPLES"

# ---------- 5. 摘要 ----------
PRED="$PRED" MET="$MET" OUT_DIR="$OUT_DIR" "$UV_BIN" run python - <<'PY'
import glob
import json
import os

m = json.load(open(os.environ["MET"], encoding="utf-8"))
fc = m.get("frame_counts", {})
kbd = m.get("keyboard_agreement_rate")
kbd_s = f"{kbd*100:.2f}%" if kbd is not None else "n/a"
px, py = m.get("mouse_pearson_x"), m.get("mouse_pearson_y")
rho_s = f"rho_x={px:.4f} rho_y={py:.4f}" if px is not None and py is not None else "n/a"
print(f"  predictions     : {os.environ['PRED']} ({fc.get('predictions_rows', '?')} rows)")
print(f"  keyboard agree  : {kbd_s}  ({m.get('keyboard_agreed_frames', '?')}/{m.get('keyboard_frames', '?')})")
print(f"  mouse Pearson   : {rho_s}")
for vid, v in m.get("per_video", {}).items():
    r = v.get("keyboard_agreement_rate")
    r_s = f"{r*100:.2f}%" if r is not None else "n/a"
    print(f"    video {vid[:8]}...  kbd = {r_s}   frames = {v.get('keyboard_frames')}")
od = os.environ["OUT_DIR"]
imgs = sorted(glob.glob(os.path.join(od, "*.png")))
print(f"  comparison PNGs : {len(imgs)} in {od}")
for p in imgs:
    print(f"    {p}")
print(f"  metrics file    : {os.environ['MET']}")
PY

# ---------- 6. 停止由本脚本启动的服务 ----------
if [ "$KEEP_SERVER" = 0 ] && [ "$STARTED_SRV" = 1 ]; then
  echo "==> stopping inference server started by this script (pid $SRV_PID)"
  kill "$SRV_PID" 2>/dev/null || true
  sleep 1
  if pgrep -f "policy_model/inference" > /dev/null 2>&1; then
    echo "    note: child processes may still run; check with: pgrep -af inference.py"
  fi
fi
echo "==> done"
