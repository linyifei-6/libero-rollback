#!/usr/bin/env bash
# GR00T N1.7 ablation, one LIBERO suite at a time (each suite ships its own ckpt).
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GPU="${GPU:-5}"
MAX_PARALLEL="${MAX_PARALLEL:-2}"
BASE="${BASE:-$REPO_ROOT/experiments/runs/ablation-groot-$(date +%Y%m%d-%H%M%S)}"

PY_GROOT="/home/ubuntu/miniconda3/envs/cx/bin/python"
PYPATH="/home/ubuntu/whj/work/pylibs/sim312:/home/ubuntu/whj/work/pylibs/lr070deps312:/home/ubuntu/whj/work/pylibs/lerobot070"
CKPT_ROOT="/home/ubuntu/whj/work/ckpt/groot_lerobot"

declare -A CASES=(
  [goal]="b-goal-t000-g-l0 b-goal-t000-g-l1-d03 b-goal-t000-g-l1-d06"
  [object]="b-object-t000-g-l0 b-object-t000-g-l1-d06 b-object-t000-g-l2-r30"
  [spatial]="b-spatial-t000-g-l0 b-spatial-t000-g-l1-d06"
  [l10]="b-l10-t000-s1-l0 b-l10-t000-s2-l0"
)
declare -A C0S=(
  [goal]="b-goal-t000-c0"
  [object]="b-object-t000-c0"
  [spatial]="b-spatial-t000-c0"
  [l10]="b-l10-t000-c0"
)
declare -A CKPT_SUFFIX=(
  [goal]="libero_goal"
  [object]="libero_object"
  [spatial]="libero_spatial"
  [l10]="libero_10"
)

mkdir -p "$BASE"
echo "=== groot ablation $(date -Is) base=$BASE gpu=$GPU workers=$MAX_PARALLEL ==="

for suite in goal object spatial l10; do
  echo "[groot] $suite start $(date -Is)"
  GPU="$GPU" \
  MAX_PARALLEL="$MAX_PARALLEL" \
  ROOT="$BASE/groot-$suite" \
  POLICY="groot_lerobot" \
  POLICY_PY="$PY_GROOT" \
  POLICY_CKPT="$CKPT_ROOT/${CKPT_SUFFIX[$suite]}" \
  POLICY_CONFIG="pi05_libero" \
  POLICY_EXTRA="" \
  PYTHONPATH="$PYPATH" \
  NO_ALBUMENTATIONS_UPDATE=1 \
  CASES_OVERRIDE="${CASES[$suite]}" \
  C0_CASES_OVERRIDE="${C0S[$suite]}" \
  PY="/home/ubuntu/whj/work/venvs/openpi/.venv/bin/python" \
  bash "$REPO_ROOT/scripts/run_ablation_smoke.sh" >> "$BASE/$suite.log" 2>&1
  echo "[groot] $suite done rc=$? $(date -Is)"
done
echo "=== groot ablation done $(date -Is) ==="
