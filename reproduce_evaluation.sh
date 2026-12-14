#!/usr/bin/env bash
# reproduce_evaluation.sh - Recompute archived 678-run paper tables & verify protocol SHA-256.
# Pass --full-figures [OUT_DIR] to also regenerate all 6 paper figures and full summary JSONs.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "${REPO_ROOT}"

python3 scripts/recompute_headline_stats.py

if [[ "${1:-}" == "--full-figures" ]]; then
  FIG_WORK="${2:-/tmp/rbl_reproduced_analysis}"
  mkdir -p "${FIG_WORK}"
  cp results/2026-12-12_678_run_study/VERIFIED_RESULTS.csv "${FIG_WORK}/"
  python3 scripts/analyze_and_plot_supervisor.py "${FIG_WORK}"
  echo "Regenerated full summaries & figures in: ${FIG_WORK}"
fi
