#!/usr/bin/env bash
# Start HiMem on GPU4 only after FastWAM finishes, so the two never share the
# GPU (FastWAM alone is ~36 GB; HiMem needs ~24 GB per worker).
set -uo pipefail
ROOT="${1:?usage: run_himem_after_fastwam.sh <formal-root>}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
while :; do
  n=$(find "$ROOT/fastwam" -name summary.json 2>/dev/null | wc -l)
  [[ "$n" -ge 1866 ]] && break
  sleep 120
done
sleep 60
cd "$REPO_ROOT"
GPU=4 ROOT_BASE="$ROOT" MODELS="himem" bash scripts/run_formal_3init.sh
