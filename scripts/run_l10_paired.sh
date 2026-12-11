#!/usr/bin/env bash
set -u

cd /home/ubuntu/whj/workspace/libero-rollback || exit 1
gpu="$1"
anchor="$2"
task="$3"
shift 3
work_dir=/home/ubuntu/whj/work
export LIBERO_HOME="$work_dir/assets/LIBERO"
export PI05_CHECKPOINT="$work_dir/ckpt/pi05_libero"
export MUJOCO_GL=egl OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
export TOKENIZERS_PARALLELISM=false NO_ALBUMENTATIONS_UPDATE=1
export CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$gpu"
export XLA_PYTHON_CLIENT_ALLOCATOR=platform XLA_FLAGS=--xla_gpu_deterministic_ops
export PYTHONPATH="$PWD/experiments:$PWD/src:$LIBERO_HOME"

target=both
if [[ "$task" == 276 ]]; then target=g; fi
case_id="b-l10-t${task}-${target}-l0"
source_root="${L10_SOURCE_ROOT:-runs/2026-12-11-l10-coverage}"
root="${L10_PAIRED_ROOT:-runs/2026-12-11-l10-paired-$anchor}"
camera_atoms="${L10_CAMERA_ATOMS:-runs/2026-12-11-l10-hardcase-paired/camera_atoms.pt}"
mkdir -p "$root"
for row in "$@"; do
    source="$source_root/$row/l10/$case_id/seed-$((4000 + row))"
    episode="$root/$row/l10/$case_id/seed-$((4000 + row))"
    if [[ ! -f "$source/state/injection.json" || -f "$episode/paired-verification.json" ]]; then
        continue
    fi
    extra=()
    if [[ "$anchor" == touch ]]; then
        extra+=(--touch-checkpoint runs/2026-12-11-round1/touch.pt)
    fi
    "$work_dir/venvs/openpi/.venv/bin/python" scripts/paired_l10_prefix.py \
        --source "$source" --output "$root/$row" \
        --camera-atoms "$camera_atoms" \
        --anchor "$anchor" "${extra[@]}" > "$root/$row-$task.log" 2>&1
    printf '%s,%s,%s\n' "$row" "$task" "$?" >> "$root/exits-$gpu.csv"
done
