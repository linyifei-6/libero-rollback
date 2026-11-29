#!/usr/bin/env bash
# Wait until the five non-SmolVLA models have their full 1,866 episodes, then run
# SmolVLA last on GPU5 (the user asked for SmolVLA to be the final model).
set -uo pipefail
ROOT="${1:?usage: run_smolvla_after.sh <formal-root>}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODELS="xiaomi cosmos dit4dit himem"

while :; do
  ok=1
  for m in $MODELS; do
    n=$(find "$ROOT/$m" -name summary.json 2>/dev/null | wc -l)
    if [[ "$n" -lt 1866 ]]; then
      ok=0
      break
    fi
  done
  [[ "$ok" == "1" ]] && break
  sleep 300
done
sleep 60
cd "$REPO_ROOT"
GPU=5 ROOT_BASE="$ROOT" MODELS="smolvla" bash scripts/run_formal_3init.sh
