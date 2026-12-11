#!/usr/bin/env bash
# Rebuild the edge-perception environment from the network (via host proxy).
#
# Idempotent: re-running recreates the venv, reinstalls the pinned deps and
# re-verifies the weights. Everything stays under $HOME (no sudo needed).
#
#   bash experiments/edge_perception/setup_env.sh
#
# Overridable: HOST_PROXY, EDGE_VENV, EDGE_BASE_PYTHON, EDGE_DIST, PIP_INDEX.
set -euo pipefail

HOST_PROXY="${HOST_PROXY:-http://192.168.9.114:7890}"
export http_proxy="$HOST_PROXY" https_proxy="$HOST_PROXY"
export no_proxy="${no_proxy:-localhost,127.0.0.1,::1,192.168.0.0/16}"

VENV="${EDGE_VENV:-$HOME/whj/venvs/edge-percept}"
BASE_PY="${EDGE_BASE_PYTHON:-/home/ubuntu/xzy/env/bin/python}"
DIST="${EDGE_DIST:-$HOME/whj/edge-dist}"
WEIGHTS="$DIST/yolo11n-seg.pt"
WEIGHTS_URL="https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n-seg.pt"
WEIGHTS_SHA="55ed65c56c91713d23e8402371c6c49a6fd84f257f7dce452e8d70e41dcbe152"
WEIGHTS_BYTES=6182636
INDEX="${PIP_INDEX:-https://mirrors.aliyun.com/pypi/simple}"

echo "[setup] proxy: $HOST_PROXY"
curl -sS -o /dev/null --max-time 8 --noproxy "" -x "$HOST_PROXY" \
     https://pypi.org/simple/six/ \
  || { echo "[setup] proxy unreachable: $HOST_PROXY" >&2; exit 2; }

echo "[setup] recreating venv: $VENV (base: $BASE_PY)"
rm -rf "$VENV"
"$BASE_PY" -m venv --system-site-packages "$VENV"

echo "[setup] installing pinned deps from $INDEX"
# --no-deps on purpose: torch/torchvision/cv2 (+numpy) come from xzy/env through
# --system-site-packages; opencv-python would otherwise shadow opencv-python-headless.
"$VENV/bin/python" -m pip install -q --timeout 120 --retries 5 -i "$INDEX" --no-deps \
  "ultralytics==8.4.231" \
  "polars==2.0.0" \
  "ultralytics-thop==2.2.5" \
  "nvidia-ml-py==13.615.71"

# polars 2.x splits the engine into a ~52 MB runtime wheel. Through the host proxy
# a long body can stall mid-stream, so fetch it with resumable curl and check the
# published sha256 instead of relying on one pip connection.
RUNTIME_WHL="polars_runtime_32-2.0.0-cp310-abi3-manylinux_2_17_x86_64.manylinux2014_x86_64.whl"
RUNTIME_SHA="0d6ac584ea2b38913784db943879412380d92e28ab9cb88e20a77ba71ba3f911"
RUNTIME_URL="https://files.pythonhosted.org/packages/83/88/e9fecfd49159da92f54ff2445883577a0f1bc195da53ecc9535c458d55dd/$RUNTIME_WHL"
RUNTIME_PATH="${TMPDIR:-/tmp}/$RUNTIME_WHL"
if [ ! -f "$RUNTIME_PATH" ] || [ "$(sha256sum "$RUNTIME_PATH" | cut -d' ' -f1)" != "$RUNTIME_SHA" ]; then
  echo "[setup] downloading $RUNTIME_WHL (resumable)"
  for _ in $(seq 1 40); do
    curl -sSL -C - --max-time 240 --speed-limit 20480 --speed-time 25 --noproxy "" \
         -o "$RUNTIME_PATH" "$RUNTIME_URL" || true
    [ "$(sha256sum "$RUNTIME_PATH" 2>/dev/null | cut -d' ' -f1)" = "$RUNTIME_SHA" ] && break
  done
fi
[ "$(sha256sum "$RUNTIME_PATH" | cut -d' ' -f1)" = "$RUNTIME_SHA" ] \
  || { echo "[setup] polars runtime sha256 mismatch" >&2; exit 1; }
"$VENV/bin/python" -m pip install -q --no-deps "$RUNTIME_PATH"

echo "[setup] weights: $WEIGHTS"
mkdir -p "$DIST"
if [ -f "$WEIGHTS" ] && [ "$(sha256sum "$WEIGHTS" | cut -d' ' -f1)" = "$WEIGHTS_SHA" ]; then
  echo "[setup] weights already present and verified"
else
  curl -L --fail --max-time 300 --noproxy "" -o "$WEIGHTS.tmp" "$WEIGHTS_URL"
  mv "$WEIGHTS.tmp" "$WEIGHTS"
fi

actual_sha=$(sha256sum "$WEIGHTS" | cut -d' ' -f1)
actual_bytes=$(stat -c%s "$WEIGHTS")
[ "$actual_sha" = "$WEIGHTS_SHA" ] || { echo "[setup] sha256 mismatch: $actual_sha" >&2; exit 1; }
[ "$actual_bytes" = "$WEIGHTS_BYTES" ] || { echo "[setup] size mismatch: $actual_bytes" >&2; exit 1; }
echo "[setup] weights verified ($actual_bytes B, sha256 $actual_sha)"

echo "[setup] verifying imports"
"$VENV/bin/python" - <<'PY'
import cv2, torch, ultralytics, polars, pynvml, thop
print(f"torch={torch.__version__} cuda={torch.cuda.is_available()} "
      f"cv2={cv2.__version__} ultralytics={ultralytics.__version__} "
      f"polars={polars.__version__}")
PY

echo "[setup] done."
echo "[setup] next: ./run.sh smoke --video <video.mp4> --device 0"
