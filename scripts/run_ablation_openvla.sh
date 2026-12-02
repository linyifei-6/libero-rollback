#!/usr/bin/env bash
# OpenVLA-OFT ablation, one LIBERO suite at a time.
#
# The 4-suite checkpoint exposes a different unnorm key per suite and the runner
# does not call ``set_suite`` mid-run, so each suite gets its own pipeline and
# its own unnorm key (resolved from the single-suite case list).
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GPU="${GPU:-5}"
MAX_PARALLEL="${MAX_PARALLEL:-2}"
BASE="${BASE:-$REPO_ROOT/experiments/runs/ablation-openvla-$(date +%Y%m%d-%H%M%S)}"

PY_OPENVLA="/home/ubuntu/whj/work/venvs/openvla_oft_exact/openvla-oft-env/bin/python"
CKPT="/home/ubuntu/whj/work/ckpt/openvla_oft"
WORKSPACE="/home/ubuntu/whj/work/third_party/openvla-oft"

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

mkdir -p "$BASE"
echo "=== openvla ablation $(date -Is) base=$BASE gpu=$GPU workers=$MAX_PARALLEL ==="

for suite in goal object spatial l10; do
  echo "[openvla] $suite start $(date -Is)"
  GPU="$GPU" \
  MAX_PARALLEL="$MAX_PARALLEL" \
  ROOT="$BASE/openvla_oft-$suite" \
  POLICY="openvla_oft" \
  POLICY_PY="$PY_OPENVLA" \
  POLICY_CKPT="$CKPT" \
  POLICY_CONFIG="pi05_libero" \
  POLICY_EXTRA="--workspace $WORKSPACE" \
  CASES_OVERRIDE="${CASES[$suite]}" \
  C0_CASES_OVERRIDE="${C0S[$suite]}" \
  PY="/home/ubuntu/whj/work/venvs/openpi/.venv/bin/python" \
  bash "$REPO_ROOT/scripts/run_ablation_smoke.sh" >> "$BASE/$suite.log" 2>&1
  echo "[openvla] $suite done rc=$? $(date -Is)"
done
echo "=== openvla ablation done $(date -Is) ==="
