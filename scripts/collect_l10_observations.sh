#!/usr/bin/env bash
set -u

cd /home/ubuntu/whj/workspace/libero-rollback || exit 1
run_dir=${L10_RUN_DIR:-runs/2026-12-11-l10-coverage}
work_dir=/home/ubuntu/whj/work
export LIBERO_HOME="$work_dir/assets/LIBERO"
export PI05_CHECKPOINT="$work_dir/ckpt/pi05_libero"
export MUJOCO_GL=egl OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
export TOKENIZERS_PARALLELISM=false NO_ALBUMENTATIONS_UPDATE=1
export CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$1"
export XLA_PYTHON_CLIENT_ALLOCATOR=platform XLA_FLAGS=--xla_gpu_deterministic_ops
export PYTHONPATH="$PWD/experiments:$PWD/src:$LIBERO_HOME"

gpu="$1"
shift
mkdir -p "$run_dir"
for row in ${L10_ROWS:-40 41 42 43 44}; do
    for task in "$@"; do
        target=both
        if [[ "$task" == 276 ]]; then target=g; fi
        case_id="b-l10-t${task}-${target}-l0"
        episode="$run_dir/$row/l10/$case_id/seed-$((4000 + row))"
        if [[ -f "$episode/summary.json" ]]; then continue; fi
        log="$run_dir/${row}-${task}.log"
        "$work_dir/venvs/openpi/.venv/bin/python" -m reanchor \
            --protocol AC --case "$case_id" --policy pi05 --backend unknown \
            --observation-trigger --record-prefix --dump-ground-truth \
            --delay-steps 100 --init-row "$row" --seed "$((4000 + row))" \
            --output "$run_dir/$row" > "$log" 2>&1
        printf '%s,%s,%s\n' "$row" "$task" "$?" >> "$run_dir/exits-$gpu.csv"
    done
done
