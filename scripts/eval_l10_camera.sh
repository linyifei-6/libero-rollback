#!/usr/bin/env bash
set -u

cd /home/ubuntu/whj/workspace/libero-rollback || exit 1
gpu="$1"
run_dir="$2"
checkpoint="$3"
shift 3
work_dir=/home/ubuntu/whj/work
export LIBERO_HOME="$work_dir/assets/LIBERO"
export PI05_CHECKPOINT="$work_dir/ckpt/pi05_libero"
export MUJOCO_GL=egl OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
export TOKENIZERS_PARALLELISM=false NO_ALBUMENTATIONS_UPDATE=1
export CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$gpu"
export XLA_PYTHON_CLIENT_ALLOCATOR=platform XLA_FLAGS=--xla_gpu_deterministic_ops
export PYTHONPATH="$PWD/experiments:$PWD/src:$LIBERO_HOME"

mkdir -p "$run_dir"
for task in "$@"; do
    target=both
    if [[ "$task" == 276 ]]; then target=g; fi
    case_id="b-l10-t${task}-${target}-l0"
    episode="$run_dir/l10/$case_id/seed-4047"
    if [[ -f "$episode/summary.json" ]]; then continue; fi
    extra=()
    if [[ "$task" == 000 ]]; then
        extra+=(--touch-checkpoint runs/2026-12-11-round1/touch.pt)
        if [[ "$run_dir" == *touch* ]]; then extra+=(--use-touch-anchor); fi
    fi
    if [[ "${L10_USE_GRIPPER_ANCHOR:-0}" == 1 ]]; then
        extra+=(--use-gripper-anchor)
    fi
    "$work_dir/venvs/openpi/.venv/bin/python" -m reanchor \
        --protocol AC --case "$case_id" --policy pi05 --backend camera \
        --camera-atoms "$checkpoint" --observation-trigger \
        --record-prefix --dump-ground-truth --delay-steps 100 \
        --init-row 47 --seed 4047 --output "$run_dir" "${extra[@]}" \
        > "$run_dir/${task}.log" 2>&1
    printf '%s,%s\n' "$task" "$?" >> "$run_dir/exits-$gpu.csv"
done
