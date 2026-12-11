#!/usr/bin/env bash
# Build the isolated RTMDet-Ins-tiny environment (mmdet 3.3 + compiled mmcv 2.1).
#
# This compiles mmcv from source for the shared torch 2.6/cu124 stack: there is
# no prebuilt mmcv wheel for cu124 on OpenMMLab's index.  Expect ~10 minutes of
# CPU work with MAX_JOBS parallel nvcc jobs.
#
#   bash experiments/edge_perception/setup_rtmdet_env.sh
set -euo pipefail

HOST_PROXY="${HOST_PROXY:-http://192.168.9.114:7890}"
export http_proxy="$HOST_PROXY" https_proxy="$HOST_PROXY"
export no_proxy="${no_proxy:-localhost,127.0.0.1,::1,192.168.0.0/16}"

VENV="${EDGE_MMDET_VENV:-$HOME/whj/venvs/edge-mmdet}"
BASE_PY="${EDGE_BASE_PYTHON:-/home/ubuntu/xzy/env/bin/python}"
DIST="${EDGE_DIST:-$HOME/whj/edge-dist/rtmdet}"
WEIGHTS="$DIST/rtmdet-ins_tiny_8xb32-300e_coco.pth"
WEIGHTS_URL="https://download.openmmlab.com/mmdetection/v3.0/rtmdet/rtmdet-ins_tiny_8xb32-300e_coco/rtmdet-ins_tiny_8xb32-300e_coco_20221130_151727-ec670f7e.pth"
CUDA_HOME="${CUDA_HOME:-/usr/local/cuda-12.4}"
ARCH_LIST="${TORCH_CUDA_ARCH_LIST:-7.0;8.0;9.0}"
JOBS="${MAX_JOBS:-16}"
INDEX="${PIP_INDEX:-https://mirrors.aliyun.com/pypi/simple}"

echo "[rtmdet] venv: $VENV"
rm -rf "$VENV"
"$BASE_PY" -m venv --system-site-packages "$VENV"

echo "[rtmdet] installing mmengine + mmdet (deps) from $INDEX"
"$VENV/bin/python" -m pip install -q --timeout 120 --retries 5 -i "$INDEX" \
  "mmengine==0.10.7" "mmdet==3.3.0"

echo "[rtmdet] compiling mmcv 2.1.0 against torch (CUDA_HOME=$CUDA_HOME)"
CUDA_HOME="$CUDA_HOME" TORCH_CUDA_ARCH_LIST="$ARCH_LIST" MAX_JOBS="$JOBS" \
  "$VENV/bin/python" -m pip install --no-build-isolation --no-cache-dir "mmcv==2.1.0"

mkdir -p "$DIST"
if [ ! -f "$WEIGHTS" ]; then
  echo "[rtmdet] downloading weights"
  curl -L --fail --max-time 300 --noproxy "" -o "$WEIGHTS.tmp" "$WEIGHTS_URL"
  mv "$WEIGHTS.tmp" "$WEIGHTS"
fi

echo "[rtmdet] verifying"
"$VENV/bin/python" - <<'PY'
import mmcv, mmcv._ext, mmdet, torch
from mmdet.apis import init_detector
print(f"torch={torch.__version__} mmcv={mmcv.__version__} mmdet={mmdet.__version__}")
PY
echo "[rtmdet] done. Use: ./run.sh --backend rtmdet ..."
