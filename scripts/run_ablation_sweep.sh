#!/usr/bin/env bash
# Run the 8-case ablation pipeline for several models sequentially on one GPU.
#
#   MODELS="vlajepa smolvla xiaomi cosmos" GPU=5 scripts/run_ablation_sweep.sh
#
# Each model runs scripts/run_ablation_smoke.sh (6 conditions, 8 cases) into
# $ROOT_BASE/<model>/.  Within a model the pipeline uses its own worker count;
# models run one after another so a single H100 is never oversubscribed.
set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GPU="${GPU:-5}"
MODELS="${MODELS:-vlajepa smolvla xiaomi cosmos}"
ROOT_BASE="${ROOT_BASE:-$REPO_ROOT/experiments/runs/ablation-sweep-$(date +%Y%m%d-%H%M%S)}"

CASES="b-goal-t000-g-l0 b-object-t000-g-l0 b-spatial-t000-g-l0 b-l10-t000-s1-l0 b-l10-t000-s2-l0 b-object-t000-g-l1-d06 b-object-t000-g-l2-r30 b-spatial-t000-g-l1-d06"
C0S="b-goal-t000-c0 b-object-t000-c0 b-spatial-t000-c0 b-l10-t000-c0"

mkdir -p "$ROOT_BASE"
STATUS="$ROOT_BASE/status.tsv"
[[ -f "$STATUS" ]] || printf 'model\tstate\tstart\tend\troot\n' > "$STATUS"

resolve() {
  local model="$1"
  P_PYPATH=""
  P_ENV=""
  case "$model" in
    pi05)
      P_PY="/home/ubuntu/whj/work/venvs/openpi/.venv/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/pi05_libero"
      P_CFG="pi05_libero"; P_EXTRA=""; P_WORKERS=4 ;;
    vlajepa)
      P_PY="/home/ubuntu/whj/work/venvs/vlajepa/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/vlajepa/LIBERO/checkpoints/VLA-JEPA-LIBERO.pt"
      P_CFG="pi05_libero"
      P_EXTRA="--workspace /home/ubuntu/whj/work/third_party/VLA-JEPA"
      P_WORKERS=3 ;;
    smolvla)
      P_PY="/home/ubuntu/whj/work/venvs/smolvla/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/smolvla-eval"
      P_CFG="pi05_libero"; P_EXTRA=""; P_WORKERS=4 ;;
    xiaomi)
      P_PY="/home/ubuntu/whj/work/venvs/smolvla/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/xiaomi_robotics_0"
      P_CFG="pi05_libero"; P_EXTRA=""; P_WORKERS=3 ;;
    dit4dit)
      P_PY="/home/ubuntu/miniconda3/envs/cx/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/dit4dit/dit4dit_libero"
      P_CFG="pi05_libero"
      P_EXTRA=""
      P_PYPATH="/home/ubuntu/whj/work/pylibs/sim312:/home/ubuntu/whj/work/pylibs/lr070deps312:/home/ubuntu/whj/work/pylibs/dit4dit_vae035:/home/ubuntu/whj/work/third_party/DiT4DiT"
      P_WORKERS=2 ;;
    cosmos)
      P_PY="/home/ubuntu/whj/work/third_party/cosmos-policy/.venv/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/cosmos_policy/Cosmos-Policy-LIBERO-Predict2-2B.pt"
      P_CFG="pi05_libero"
      P_EXTRA="--workspace /home/ubuntu/whj/work/third_party/cosmos-policy"
      P_ENV="COSMOS_VAE_PTH=/home/ubuntu/whj/work/ckpt/cosmos_policy/Wan2.1_VAE.pth COSMOS_T5_ALIAS=/home/ubuntu/whj/workspace/libero-rollback/experiments/matrices/cosmos_instruction_alias.json HTTPS_PROXY=http://127.0.0.1:17894 HTTP_PROXY=http://127.0.0.1:17894"
      P_WORKERS=1 ;;
    himem)
      P_PY="/home/ubuntu/whj/work/venvs/lightwam/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/himem_wam/himem-wam_libero.pt"
      P_CFG="pi05_libero"
      P_EXTRA="--workspace /home/ubuntu/whj/work/third_party/HiMem-WAM"
      P_PYPATH=""
      P_WORKERS=2 ;;
    fastwam)
      P_PY="/home/ubuntu/miniconda3/envs/cx/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/fastwam-eval"
      P_CFG="pi05_libero"
      P_EXTRA=""
      P_PYPATH="/home/ubuntu/whj/work/pylibs/sim312:/home/ubuntu/whj/work/pylibs/lr070deps312:/home/ubuntu/whj/work/pylibs/lerobot070"
      P_WORKERS=1 ;;
    dm05)
      P_PY="/home/ubuntu/miniconda3/envs/cx/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/dm05"
      P_CFG="pi05_libero"
      P_EXTRA=""
      P_PYPATH="/home/ubuntu/whj/work/pylibs/sim312:/home/ubuntu/whj/work/pylibs/opendm:/home/ubuntu/whj/work/pylibs/opendm_tf553:/home/ubuntu/whj/work/third_party/opendm"
      P_WORKERS=1 ;;
    molmoact2)
      P_PY="/home/ubuntu/miniconda3/envs/cx/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/molmoact2-eval"
      P_CFG="pi05_libero"
      P_EXTRA=""
      P_PYPATH="/home/ubuntu/whj/work/pylibs/sim312:/home/ubuntu/whj/work/pylibs/lr070deps312:/home/ubuntu/whj/work/pylibs/lerobot070"
      P_WORKERS=2 ;;
    openvla_oft)
      P_PY="/home/ubuntu/whj/work/venvs/openvla/bin/python"
      P_CKPT="/home/ubuntu/whj/work/ckpt/openvla_oft"
      P_CFG="pi05_libero"
      P_EXTRA="--workspace /home/ubuntu/whj/work/third_party/openvla-oft"
      P_WORKERS=2 ;;
    *)
      echo "[sweep] unknown model: $model" >&2
      return 1 ;;
  esac
  return 0
}

echo "=== ablation sweep $(date -Is) ==="
echo "root=$ROOT_BASE gpu=$GPU models=$MODELS"

wait_gpu() {
  # Chain safely after an earlier pipeline that is still using the same card.
  while pgrep -f 'scripts/run_b_matrix[.]py' >/dev/null 2>&1; do sleep 20; done
  while :; do
    used=$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits | sed -n "$((GPU + 1))p")
    [[ -z "$used" || "$used" -lt 4000 ]] && break
    sleep 20
  done
}

for model in $MODELS; do
  resolve "$model" || continue
  if [[ "${WAIT_FOR_GPU:-1}" == "1" ]]; then
    wait_gpu
  fi
  root="$ROOT_BASE/$model"
  echo "[sweep] $model start $(date -Is) workers=$P_WORKERS"
  printf '%s\trunning\t%s\t\t%s\n' "$model" "$(date -Is)" "$root" >> "$STATUS"

  env $P_ENV \
  GPU="$GPU" \
  MAX_PARALLEL="$P_WORKERS" \
  ROOT="$root" \
  POLICY="$model" \
  POLICY_PY="$P_PY" \
  POLICY_CKPT="$P_CKPT" \
  POLICY_CONFIG="$P_CFG" \
  POLICY_EXTRA="$P_EXTRA" \
  PYTHONPATH="$P_PYPATH" \
  CASES_OVERRIDE="$CASES" \
  C0_CASES_OVERRIDE="$C0S" \
  PY="/home/ubuntu/whj/work/venvs/openpi/.venv/bin/python" \
  bash "$REPO_ROOT/scripts/run_ablation_smoke.sh" >> "$ROOT_BASE/$model.log" 2>&1
  rc=$?

  printf '%s\tdone(rc=%s)\t\t%s\t%s\n' "$model" "$rc" "$(date -Is)" "$root" >> "$STATUS"
  echo "[sweep] $model done rc=$rc $(date -Is)"
done

echo "=== sweep done $(date -Is) ==="
