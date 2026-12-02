#!/usr/bin/env bash
# Supplementary ablation at three inits: 8 cases x 6 arms x init 0/1/2.
#
#   MODELS="pi05 molmoact2 vlajepa dm05" GPU=4 scripts/run_ablation_3init.sh
#
# Runs on an idle GPU (e.g. GPU4) while the formal main table finishes.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GPU="${GPU:-4}"
MODELS="${MODELS:-pi05 molmoact2 vlajepa dm05}"
INITS="${INITS:-0 1 2}"
BASE="${BASE:-$REPO_ROOT/experiments/runs/ablation-3init-$(date +%Y%m%d-%H%M%S)}"

CASES="b-goal-t000-g-l0 b-object-t000-g-l0 b-spatial-t000-g-l0 b-l10-t000-s1-l0 b-l10-t000-s2-l0 b-object-t000-g-l1-d06 b-object-t000-g-l2-r30 b-spatial-t000-g-l1-d06"
C0S="b-goal-t000-c0 b-object-t000-c0 b-spatial-t000-c0 b-l10-t000-c0"

mkdir -p "$BASE"
echo "=== ablation 3-init $(date -Is) base=$BASE gpu=$GPU models=$MODELS inits=$INITS ==="

resolve() {
  local model="$1"
  P_PYPATH=""
  P_ENV=""
  P_EXTRA=""
  case "$model" in
    pi05)
      P_PY="/home/ubuntu/whj/work/venvs/openpi/.venv/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/pi05_libero"; P_WORKERS=3 ;;
    vlajepa)
      P_PY="/home/ubuntu/whj/work/venvs/vlajepa/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/vlajepa/LIBERO/checkpoints/VLA-JEPA-LIBERO.pt"
      P_EXTRA="--workspace /home/ubuntu/whj/work/third_party/VLA-JEPA"; P_WORKERS=3 ;;
    molmoact2)
      P_PY="/home/ubuntu/miniconda3/envs/cx/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/molmoact2-eval"
      P_PYPATH="/home/ubuntu/whj/work/pylibs/sim312:/home/ubuntu/whj/work/pylibs/lr070deps312:/home/ubuntu/whj/work/pylibs/lerobot070"
      P_WORKERS=2 ;;
    dm05)
      P_PY="/home/ubuntu/miniconda3/envs/cx/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/dm05"
      P_PYPATH="/home/ubuntu/whj/work/pylibs/sim312:/home/ubuntu/whj/work/pylibs/opendm:/home/ubuntu/whj/work/pylibs/opendm_tf553:/home/ubuntu/whj/work/third_party/opendm"
      P_ENV="NO_ALBUMENTATIONS_UPDATE=1"; P_WORKERS=2 ;;
    *) echo "[abl3] unknown model $model" >&2; return 1 ;;
  esac
  return 0
}

for model in $MODELS; do
  resolve "$model" || continue
  for init in $INITS; do
    root="$BASE/$model-i$init"
    echo "[abl3] $model init$init start $(date -Is) workers=$P_WORKERS"
    env $P_ENV GPU="$GPU" MAX_PARALLEL="$P_WORKERS" ROOT="$root" \
      POLICY="$model" POLICY_PY="$P_PY" POLICY_CKPT="$P_CKPT" \
      POLICY_CONFIG="pi05_libero" POLICY_EXTRA="$P_EXTRA" \
      PYTHONPATH="$P_PYPATH" INIT_ROW="$init" \
      CASES_OVERRIDE="$CASES" C0_CASES_OVERRIDE="$C0S" \
      PY="/home/ubuntu/whj/work/venvs/openpi/.venv/bin/python" \
      bash "$REPO_ROOT/scripts/run_ablation_smoke.sh" > "$BASE/$model-i$init.log" 2>&1
    echo "[abl3] $model init$init done rc=$? $(date -Is)"
  done
done
echo "=== ablation 3-init done $(date -Is) target=$BASE ==="
