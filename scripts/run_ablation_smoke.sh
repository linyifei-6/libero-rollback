#!/usr/bin/env bash
# Ablation smoke test: dump post-injection states, then replay them under four
# conditions (base / static / arm / cold) with video, on one GPU.
#
#   GPU=5 MAX_PARALLEL=3 scripts/run_ablation_smoke.sh
#
# Stage 1: one process per case (parallel) with --dump-state.
# Stage 2: one process per condition (each runs all cases sequentially).
# The results are reviewed with scripts/build_ablation_report.py.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${PY:-/home/ubuntu/whj/work/venvs/openpi/.venv/bin/python}"
POLICY="${POLICY:-pi05}"
POLICY_PY="${POLICY_PY:-$PY}"
POLICY_CKPT="${POLICY_CKPT:-${PI05_CHECKPOINT:-/home/ubuntu/whj/work/ckpt/pi05_libero}}"
POLICY_CONFIG="${POLICY_CONFIG:-pi05_libero}"
POLICY_EXTRA="${POLICY_EXTRA:-}"
LIBERO_HOME="${LIBERO_HOME:-/home/ubuntu/whj/work/assets/LIBERO}"
GPU="${GPU:-5}"
MAX_PARALLEL="${MAX_PARALLEL:-4}"
MEM_FRACTION="${MEM_FRACTION:-0.40}"
ROOT="${ROOT:-$REPO_ROOT/experiments/runs/ablation-smoke-$(date +%Y%m%d-%H%M%S)}"
SEED="${SEED:-0}"
INIT_ROW="${INIT_ROW:-0}"

DEFAULT_CASES=(
  b-goal-t000-g-l0
  b-object-t000-g-l0
  b-spatial-t000-g-l0
  b-l10-t000-s1-l0
  b-l10-t000-s2-l0
)
DEFAULT_C0_CASES=(
  b-goal-t000-c0
  b-object-t000-c0
  b-spatial-t000-c0
  b-l10-t000-c0
)

if [[ -n "${CASES_OVERRIDE:-}" ]]; then
  IFS=' ' read -r -a CASES <<< "$CASES_OVERRIDE"
else
  CASES=("${DEFAULT_CASES[@]}")
fi
if [[ -n "${C0_CASES_OVERRIDE:-}" ]]; then
  IFS=' ' read -r -a C0_CASES <<< "$C0_CASES_OVERRIDE"
else
  C0_CASES=("${DEFAULT_C0_CASES[@]}")
fi

export CUDA_DEVICE_ORDER="${CUDA_DEVICE_ORDER:-PCI_BUS_ID}"
export CUDA_VISIBLE_DEVICES="$GPU"
export MUJOCO_GL="${MUJOCO_GL:-egl}"
# pi05's XLA BFC pool is sized from *currently available* memory, so a second
# process on the same card gets a much smaller pool and OOMs during load.  The
# platform allocator allocates on demand and lets two workers share GPU 5.
export XLA_PYTHON_CLIENT_ALLOCATOR="${XLA_PYTHON_CLIENT_ALLOCATOR:-platform}"
export XLA_PYTHON_CLIENT_MEM_FRACTION="$MEM_FRACTION"
# albumentations (used by some adapters) tries to fetch version info at import;
# with DNS down it retries for minutes and stalls model loading.
export NO_ALBUMENTATIONS_UPDATE="${NO_ALBUMENTATIONS_UPDATE:-1}"
# JAX GPU reductions are not bit-deterministic by default; without this a
# dynamic episode does not reproduce itself across processes (and R-warm can
# never match it).  Ignored by torch-only models.
if [[ -z "${XLA_FLAGS:-}" ]]; then
  export XLA_FLAGS="--xla_gpu_deterministic_ops"
fi
export PYTHONPATH="$REPO_ROOT/src${PYTHONPATH:+:$PYTHONPATH}"

mkdir -p "$ROOT/logs"

COMMON=(
  --policy "$POLICY"
  --checkpoint "$POLICY_CKPT"
  --libero-home "$LIBERO_HOME"
  --video
  --max-steps 600
  --repair-window 600
  --seed "$SEED"
  --init-row "$INIT_ROW"
  --no-resume
)
if [[ -n "$POLICY_CONFIG" ]]; then
  COMMON+=(--config-name "$POLICY_CONFIG")
fi
if [[ -n "$POLICY_EXTRA" ]]; then
  read -r -a _extra <<< "$POLICY_EXTRA"
  COMMON+=("${_extra[@]}")
fi

PIDS=()

launch() {
  local name="$1"
  shift
  # Slot throttling without relying on job control (scripts run with job
  # control disabled, where ``jobs -rp`` is empty and every job would start at
  # once -> GPU OOM).
  while :; do
    local alive=()
    local pid
    for pid in "${PIDS[@]:-}"; do
      [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null && alive+=("$pid")
    done
    PIDS=("${alive[@]}")
    (( ${#PIDS[@]} < MAX_PARALLEL )) && break
    wait -n 2>/dev/null || true
  done
  echo "[launch] $name"
  "$@" > "$ROOT/logs/$name.log" 2>&1 &
  PIDS+=($!)
}

suite_of() {
  case "$1" in
    b-goal-*) echo goal ;;
    b-object-*) echo object ;;
    b-spatial-*) echo spatial ;;
    b-l10-*) echo l10 ;;
  esac
}

echo "=== ablation smoke $(date -Is) ==="
echo "root=$ROOT gpu=$GPU parallel=$MAX_PARALLEL mem=$MEM_FRACTION cases=${#CASES[@]}"
nvidia-smi --query-gpu=index,memory.used,memory.total --format=csv,noheader | sed -n "$((GPU + 1))p" || true

# ---------------------------------------------------------------- stage 1
echo "=== stage 1: dump post-injection state ==="
for case_id in "${CASES[@]}"; do
  launch "dump-$case_id" \
    "$POLICY_PY" "$REPO_ROOT/scripts/run_b_matrix.py" "${COMMON[@]}" \
    --case-ids "$case_id" --dump-state \
    --output "$ROOT/dyn/$case_id"
done
wait
echo "=== stage 1 done $(date -Is) ==="

# Consolidate <case>.npz lookup: <root>/<suite>/<case_id>/seed-<seed>/state/...
mkdir -p "$ROOT/dyn-all"
for case_id in "${CASES[@]}"; do
  suite="$(suite_of "$case_id")"
  mkdir -p "$ROOT/dyn-all/$suite"
  cp -r "$ROOT/dyn/$case_id/$suite/$case_id" "$ROOT/dyn-all/$suite/" 2>/dev/null || true
done

echo "=== build static targets ==="
"$PY" "$REPO_ROOT/scripts/build_static_targets_from_dumps.py" \
  "$ROOT/dyn-all" --output "$ROOT/static-targets.json"

# ---------------------------------------------------------------- stage 2
echo "=== stage 2: base / static / arm / cold / warm ==="
launch base \
  "$POLICY_PY" "$REPO_ROOT/scripts/run_b_matrix.py" "${COMMON[@]}" \
  --case-ids "${C0_CASES[@]}" \
  --output "$ROOT/base"

launch static \
  "$POLICY_PY" "$REPO_ROOT/scripts/run_b_matrix.py" "${COMMON[@]}" \
  --case-ids "${CASES[@]}" \
  --static-init --static-targets "$ROOT/static-targets.json" \
  --settle-after-injection 10 \
  --output "$ROOT/static"

launch arm \
  "$POLICY_PY" "$REPO_ROOT/scripts/run_b_matrix.py" "${COMMON[@]}" \
  --case-ids "${CASES[@]}" \
  --replay-state "$ROOT/dyn-all" --replay-mode arm \
  --output "$ROOT/arm"

launch cold \
  "$POLICY_PY" "$REPO_ROOT/scripts/run_b_matrix.py" "${COMMON[@]}" \
  --case-ids "${CASES[@]}" \
  --replay-state "$ROOT/dyn-all" --replay-mode cold \
  --output "$ROOT/cold"

launch warm \
  "$POLICY_PY" "$REPO_ROOT/scripts/run_b_matrix.py" "${COMMON[@]}" \
  --case-ids "${CASES[@]}" \
  --replay-state "$ROOT/dyn-all" --replay-mode warm \
  --output "$ROOT/warm"

wait
echo "=== stage 2 done $(date -Is) ==="

# ---------------------------------------------------------------- report
"$PY" "$REPO_ROOT/scripts/build_ablation_report.py" \
  --condition dynamic="$ROOT/dyn-all" \
  --condition base="$ROOT/base" \
  --condition static="$ROOT/static" \
  --condition arm="$ROOT/arm" \
  --condition cold="$ROOT/cold" \
  --condition warm="$ROOT/warm" \
  --seed "$SEED" \
  --output "$ROOT/report/index.html"

echo "=== done $(date -Is) ==="
echo "report: $ROOT/report/index.html"
echo "logs:   $ROOT/logs"
