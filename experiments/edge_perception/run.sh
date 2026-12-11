#!/usr/bin/env bash
# Launcher for the edge-perception baseline.
#
# Environment (built online through the host proxy, see docs/edge-env-setup.md):
#   ~/whj/venvs/edge-percept  venv created with --system-site-packages from
#                             /home/ubuntu/xzy/env, so torch/torchvision/cv2 are
#                             shared instead of duplicated; ultralytics is
#                             installed from PyPI into the venv.
#   ~/whj/edge-dist/yolo11n-seg.pt   YOLO11n-seg weights (sha256 55ed65c5…be152)
#
# Override the interpreter with EDGE_PYTHON=... if needed.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"

VENV_PY="$HOME/whj/venvs/edge-percept/bin/python"
MMDET_PY="$HOME/whj/venvs/edge-mmdet/bin/python"

# `--backend rtmdet` runs in the isolated MMDetection environment; YOLO stays in
# the ultralytics venv.
BACKEND="yolo"
_prev=""
for _arg in "$@"; do
    if [ "$_prev" = "--backend" ]; then BACKEND="$_arg"; fi
    _prev="$_arg"
done

if [ -n "${EDGE_PYTHON:-}" ]; then
    PY="$EDGE_PYTHON"
elif [ "$BACKEND" = "rtmdet" ] && [ -x "$MMDET_PY" ]; then
    PY="$MMDET_PY"
elif [ -x "$VENV_PY" ]; then
    PY="$VENV_PY"
else
    # Fallback to the pre-proxy offline layout (xzy/env + ~/whj/edge-deps).
    PY="/home/ubuntu/xzy/env/bin/python"
    export PYTHONPATH="$HOME/whj/edge-deps${PYTHONPATH:+:$PYTHONPATH}"
fi

# Keep a single CUDA enumeration order: with PCI_BUS_ID, device 0 is the V100,
# matching the numbers in docs/edge-perception-report-20261209.md.
export CUDA_DEVICE_ORDER="${CUDA_DEVICE_ORDER:-PCI_BUS_ID}"
export PYTHONPATH="$REPO/experiments${PYTHONPATH:+:$PYTHONPATH}"

exec "$PY" -m edge_perception "$@"
