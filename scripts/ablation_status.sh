#!/usr/bin/env bash
# One-screen progress table for an ablation sweep root (used by hourly reports).
#
#   scripts/ablation_status.sh experiments/runs/ablation-sweep-20261127-...
set -uo pipefail

ROOT="${1:?usage: ablation_status.sh <sweep-root>}"
printf '%-14s %5s %5s %5s %5s %5s %5s  %s\n' model dyn base static arm cold warm  report
for d in "$ROOT"/*/; do
  [[ -d "$d" ]] || continue
  model="$(basename "$d")"
  [[ "$model" == *.log ]] && continue
  count() {
    local name="$1"
    find "$d/$name" -name summary.json 2>/dev/null | wc -l
  }
  dyn=$(count dyn-all)
  base=$(count base)
  static=$(count static)
  arm=$(count arm)
  cold=$(count cold)
  warm=$(count warm)
  report="-"
  [[ -f "$d/report/index.html" ]] && report="yes"
  printf '%-14s %5s %5s %5s %5s %5s %5s  %s\n' \
    "$model" "$dyn" "$base" "$static" "$arm" "$cold" "$warm" "$report"
done
echo
echo "expected per model: dyn 8, base 4, static/arm/cold/warm 8 each"
echo "running processes: $(pgrep -fc 'run_b_matrix[.]py' || true)"
