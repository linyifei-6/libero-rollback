#!/usr/bin/env bash
# Formal main-table run: B (442) + C (180) x init rows 0/1/2 for the core models.
#
#   MODELS="pi05 molmoact2 dm05" GPU=5 scripts/run_formal_3init.sh
#
# One lane runs its models sequentially; each (model, init) is split into N
# shards that run in parallel on the same GPU.  Output layout:
#   <root>/<model>/b/r<init>/[<suite>/]s<i>/episodes.jsonl
#   <root>/<model>/c/r<init>/[<suite>/]s<i>/episodes.jsonl
set -uo pipefail
suite=""

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GPU="${GPU:-5}"
INITS="${INITS:-0 1 2}"
SEED="${SEED:-0}"
VIDEO="${VIDEO:-0}"
MODELS="${MODELS:-pi05 molmoact2 dm05}"
ROOT_BASE="${ROOT_BASE:-$REPO_ROOT/experiments/formal-3init-$(date +%Y%m%d-%H%M%S)}"
B_MATRIX="$REPO_ROOT/dataset/matrices/libero-rollback/completion-rollback.csv"
C_MATRIX="$REPO_ROOT/dataset/matrices/libero-rollback/in-execution-rollback.csv"
LIBERO_HOME="${LIBERO_HOME:-/home/ubuntu/whj/work/assets/LIBERO}"

mkdir -p "$ROOT_BASE"
echo "=== formal 3-init $(date -Is) root=$ROOT_BASE gpu=$GPU models=$MODELS inits=$INITS ==="

resolve() {
  local model="$1"
  P_PYPATH=""
  P_ENV=""
  P_SUITES=""
  P_EXTRA=""
  P_CFG="pi05_libero"
  case "$model" in
    pi05)
      P_PY="/home/ubuntu/whj/work/venvs/openpi/.venv/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/pi05_libero"; P_WORKERS=4 ;;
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
    openvla_oft)
      P_PY="/home/ubuntu/whj/work/venvs/openvla_oft_exact/openvla-oft-env/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/openvla_oft"
      P_EXTRA="--workspace /home/ubuntu/whj/work/third_party/openvla-oft"
      P_SUITES="goal object spatial l10"; P_WORKERS=2 ;;
    groot_lerobot)
      P_PY="/home/ubuntu/miniconda3/envs/cx/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/groot_lerobot/libero_sim"
      P_PYPATH="/home/ubuntu/whj/work/pylibs/sim312:/home/ubuntu/whj/work/pylibs/lr070deps312:/home/ubuntu/whj/work/pylibs/lerobot070"
      P_ENV="NO_ALBUMENTATIONS_UPDATE=1"
      P_SUITES="goal object spatial l10"; P_WORKERS=2 ;;
    smolvla)
      P_PY="/home/ubuntu/whj/work/venvs/smolvla/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/smolvla-eval"
      P_EXTRA="--prompt-style task_name"; P_WORKERS=3 ;;
    xiaomi)
      P_PY="/home/ubuntu/whj/work/venvs/smolvla/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/xiaomi_robotics_0"; P_WORKERS=3 ;;
    himem)
      P_PY="/home/ubuntu/whj/work/venvs/lightwam/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/himem_wam/himem-wam_libero.pt"
      P_EXTRA="--workspace /home/ubuntu/whj/work/third_party/HiMem-WAM"
      P_ENV="NO_ALBUMENTATIONS_UPDATE=1"; P_WORKERS=2 ;;
    cosmos)
      P_PY="/home/ubuntu/whj/work/third_party/cosmos-policy/.venv/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/cosmos_policy/Cosmos-Policy-LIBERO-Predict2-2B.pt"
      P_EXTRA="--workspace /home/ubuntu/whj/work/third_party/cosmos-policy"
      P_ENV="COSMOS_VAE_PTH=/home/ubuntu/whj/work/ckpt/cosmos_policy/Wan2.1_VAE.pth COSMOS_T5_ALIAS=/home/ubuntu/whj/workspace/libero-rollback/experiments/matrices/cosmos_instruction_alias.json NO_ALBUMENTATIONS_UPDATE=1"
      P_WORKERS=2 ;;
    dit4dit)
      P_PY="/home/ubuntu/miniconda3/envs/cx/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/dit4dit/dit4dit_libero"
      P_PYPATH="/home/ubuntu/whj/work/pylibs/sim312:/home/ubuntu/whj/work/pylibs/lr070deps312:/home/ubuntu/whj/work/pylibs/dit4dit_vae035:/home/ubuntu/whj/work/third_party/DiT4DiT"
      P_ENV="NO_ALBUMENTATIONS_UPDATE=1"; P_WORKERS=2 ;;
    xvla)
      P_PY="/home/ubuntu/whj/work/venvs/smolvla/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/xvla-eval-official"
      P_WORKERS=3 ;;
    vla_jepa_lr)
      P_PY="/home/ubuntu/miniconda3/envs/cx/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/vla_jepa_lerobot-eval"
      P_PYPATH="/home/ubuntu/whj/work/pylibs/sim312:/home/ubuntu/whj/work/pylibs/lr070deps312:/home/ubuntu/whj/work/pylibs/lerobot070"
      P_POLICY="vla_jepa_lerobot"
      P_ENV="NO_ALBUMENTATIONS_UPDATE=1"; P_WORKERS=3 ;;
    lightwam)
      P_PY="/home/ubuntu/whj/work/venvs/lightwam/bin/python"
      P_CKPT=""
      P_EXTRA="--workspace /home/ubuntu/whj/work/third_party/Light-WAM"
      P_SUITES="goal object spatial l10"
      P_ENV="DIFFSYNTH_MODEL_BASE_PATH=/home/ubuntu/whj/work/ckpt/lightwam/checkpoints DIFFSYNTH_SKIP_DOWNLOAD=true DIFFSYNTH_DOWNLOAD_SOURCE=modelscope NO_ALBUMENTATIONS_UPDATE=1"; P_WORKERS=2 ;;
    fastwam)
      P_PY="/home/ubuntu/miniconda3/envs/cx/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/fastwam-eval"
      P_PYPATH="/home/ubuntu/whj/work/pylibs/sim312:/home/ubuntu/whj/work/pylibs/lr070deps312:/home/ubuntu/whj/work/pylibs/lerobot070"
      P_ENV="NO_ALBUMENTATIONS_UPDATE=1"; P_WORKERS=1 ;;
    *) echo "[formal] unknown model $model" >&2; return 1 ;;
  esac
  return 0
}

ckpt_for_suite() {
  local model="$1" suite="$2" ckpt="$3"
  if [[ "$model" == "lightwam" ]]; then
    local d="$suite"
    [[ "$suite" == "l10" ]] && d="10"
    local f
    f=$(ls /home/ubuntu/whj/work/ckpt/lightwam/lightwam_libero_$d/checkpoints/weights/*.pt 2>/dev/null | head -1)
    echo "$f"
  elif [[ "$model" == "groot_lerobot" ]]; then
    local suffix="$suite"
    [[ "$suite" == "l10" ]] && suffix="libero_10" || suffix="libero_$suite"
    echo "/home/ubuntu/whj/work/ckpt/groot_lerobot/$suffix"
  else
    echo "$ckpt"
  fi
}

shard_cmd() {
  # $1 phase (b|c), $2 init, $3 suite, $4 shard index, $5 shard count, $6 output
  local phase="$1" init="$2" suite="$3" sidx="$4" scount="$5" out="$6"
  local suite_flag=()
  [[ -n "$suite" ]] && suite_flag=(--suites "$suite")
  local video_flag=(--no-video)
  [[ "$VIDEO" == "1" ]] && video_flag=(--video)
  local ckpt
  ckpt="$(ckpt_for_suite "$MODEL" "$suite" "$P_CKPT")"
  local extra=()
  [[ -n "$P_EXTRA" ]] && read -r -a extra <<< "$P_EXTRA"
  if [[ "$phase" == "b" ]]; then
    env $P_ENV CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$GPU" MUJOCO_GL=egl \
      PYTHONPATH="${P_PYPATH:+$P_PYPATH:}$REPO_ROOT/src" \
      NO_ALBUMENTATIONS_UPDATE=1 XLA_FLAGS="${XLA_FLAGS:---xla_gpu_deterministic_ops}" \
      XLA_PYTHON_CLIENT_ALLOCATOR=platform \
      "$P_PY" "$REPO_ROOT/scripts/run_b_matrix.py" \
      --policy "${P_POLICY:-$MODEL}" --checkpoint "$ckpt" --config-name "$P_CFG" \
      --libero-home "$LIBERO_HOME" --matrix "$B_MATRIX" \
      --init-row "$init" --seed "$SEED" \
      --shard-index "$sidx" --shard-count "$scount" \
      --resume "${video_flag[@]}" "${suite_flag[@]}" "${extra[@]}" \
      --output "$out"
  else
    env $P_ENV CUDA_DEVICE_ORDER=PCI_BUS_ID CUDA_VISIBLE_DEVICES="$GPU" MUJOCO_GL=egl \
      PYTHONPATH="${P_PYPATH:+$P_PYPATH:}$REPO_ROOT/src" \
      NO_ALBUMENTATIONS_UPDATE=1 XLA_FLAGS="${XLA_FLAGS:---xla_gpu_deterministic_ops}" \
      XLA_PYTHON_CLIENT_ALLOCATOR=platform \
      "$P_PY" "$REPO_ROOT/scripts/run_window_matrix.py" \
      --policy "${P_POLICY:-$MODEL}" --checkpoint "$ckpt" --config-name "$P_CFG" \
      --libero-home "$LIBERO_HOME" --matrix "$C_MATRIX" --matrix-kind C \
      --init-row "$init" --seed "$SEED" \
      --shard-index "$sidx" --shard-count "$scount" \
      --resume "${video_flag[@]}" "${extra[@]}" \
      --output "$out"
  fi
}

run_group() {
  local phase="$1" init="$2" suite="$3" model_root="$4"
  local pids=()
  local n="$P_WORKERS"
  local base="$model_root/$phase/r$init"
  [[ -n "$suite" ]] && base="$base/$suite"
  local i
  for ((i = 0; i < n; i++)); do
    local out="$base/s$i"
    mkdir -p "$out"
    local tag="$phase-r$init-${suite:-all}-s$i"
    echo "[formal] $MODEL $tag start $(date -Is)"
    shard_cmd "$phase" "$init" "$suite" "$i" "$n" "$out" \
      > "$model_root/logs/$tag.log" 2>&1 &
    pids+=($!)
  done
  local status=0
  for pid in "${pids[@]}"; do
    wait "$pid" || status=1
  done
  echo "[formal] $MODEL $phase r$init ${suite:-all} done $(date -Is) status=$status"
  return "$status"
}

for MODEL in $MODELS; do
  resolve "$MODEL" || continue
  model_root_dir="$ROOT_BASE/$MODEL"
  mkdir -p "$model_root_dir/logs"
  echo "[formal] $MODEL start $(date -Is) workers=$P_WORKERS suites=${P_SUITES:-all}"

  for init in $INITS; do
    if [[ -z "$P_SUITES" ]]; then
      run_group b "$init" "" "$model_root_dir" || return 1
      run_group c "$init" "" "$model_root_dir" || return 1
    else
      for suite in $P_SUITES; do
        run_group b "$init" "$suite" "$model_root_dir" || return 1
        # C is l10-only; the l10 suite run covers it.
        [[ "$suite" == "l10" ]] && run_group c "$init" "l10" "$model_root_dir" || return 1
      done
    fi
  done
  echo "[formal] $MODEL done $(date -Is)"
done

echo "=== formal lane done $(date -Is) target=$ROOT_BASE ==="
