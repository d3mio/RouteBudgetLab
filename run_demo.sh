#!/usr/bin/env bash
# run_demo.sh - Matched 100-robot warehouse demonstration with shared initial plan,
# dual C++ and pure-Python route validation, and deliberate invalid-fixture rejection.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR="${RBL_BUILD_DIR:-${REPO_ROOT}/build/release}"
OUT_DIR="${RBL_DEMO_OUT_DIR:-/tmp/rbl_demo_out}"

MAP="${REPO_ROOT}/data/training/maps/warehouse-10-20-10-2-1.map"
SCEN="${REPO_ROOT}/data/training/scenarios/warehouse-10-20-10-2-1-random-15.scen"
INVALID_FIXTURE="${REPO_ROOT}/tests/fixtures/deliberately_invalid_swap.paths"

mkdir -p "${OUT_DIR}"

if [[ ! -x "${BUILD_DIR}/rbl_profile_partial_acceptance" || ! -x "${BUILD_DIR}/rbl_validate" ]]; then
  echo "=== [1/5] Building Release binaries in ${BUILD_DIR} ==="
  cmake -S "${REPO_ROOT}" -B "${BUILD_DIR}" -DCMAKE_BUILD_TYPE=Release
  cmake --build "${BUILD_DIR}" -j 4 --target rbl_profile_partial_acceptance rbl_validate
else
  echo "=== [1/5] Using existing Release binaries in ${BUILD_DIR} ==="
fi

echo ""
echo "=== [2/5] Generating shared initial plan (warehouse-10-20-10-2-1, random-15, N=100) ==="
"${BUILD_DIR}/rbl_profile_partial_acceptance" \
  --map "${MAP}" --scen "${SCEN}" --agents 100 --budget 0.02 --slice 0.005 \
  --policy DISCARD_NO_PA \
  --dump-init-paths "${OUT_DIR}/shared.init" \
  --output "${OUT_DIR}/init_gen.json" >/dev/null

INIT_SHA="$(shasum -a 256 "${OUT_DIR}/shared.init" | awk '{print $1}')"
echo "Shared initial plan SHA-256: ${INIT_SHA}"

echo ""
echo "=== [3/5] Running matched restart (DISCARD), FIFO, and IAR (timer-only 0.5 ms, B=1.0 s, k=8, seed=101) ==="
for POL in DISCARD_NO_PA RESUMPTION_NO_PA STOP_AWARE_RESUME; do
  "${BUILD_DIR}/rbl_profile_partial_acceptance" \
    --map "${MAP}" --scen "${SCEN}" --agents 100 --budget 1.0 \
    --slice 0.0005 --slice-mode timer -k 8 --seed 101 --policy "${POL}" \
    --load-init-paths "${OUT_DIR}/shared.init" \
    --dump-final-paths "${OUT_DIR}/${POL}.paths" \
    --output "${OUT_DIR}/${POL}.json" >/dev/null
done

echo ""
echo "=== [4/5] Dual-validating exported deadline plans (C++ rbl_validate + Pure-Python independent_paths.py) ==="
printf "%-20s | %8s | %11s | %8s | %8s | %8s | %s\n" \
  "Policy" "InitSoC" "DeadlineSoC" "Saved" "Resumed" "Accepted" "DualValidation"
printf -- "-----------------------------------------------------------------------------------------------\n"

for POL in DISCARD_NO_PA RESUMPTION_NO_PA STOP_AWARE_RESUME; do
  read -r INIT_COST DL_COST FINAL_COST RESUMED ACCEPTED <<<"$(python3 -c "
import json
d = json.load(open('${OUT_DIR}/${POL}.json'))
print(d['initial_cost'], d['cost_at_deadline'], d['final_cost'], d['resumed_actions_count'], d['accepted_repairs'])
")"
  SAVED=$((INIT_COST - DL_COST))
  "${BUILD_DIR}/rbl_validate" --map "${MAP}" --scen "${SCEN}" --agents 100 \
    --paths "${OUT_DIR}/${POL}.paths" --reported-cost "${DL_COST}" \
    --json "${OUT_DIR}/${POL}_cpp_val.json" >/dev/null
  python3 "${REPO_ROOT}/scripts/independent_paths.py" --map "${MAP}" --scen "${SCEN}" --agents 100 \
    --paths "${OUT_DIR}/${POL}.paths" --reported-cost "${DL_COST}" >/dev/null
  printf "%-20s | %8d | %11d | %8d | %8d | %8d | C++ VALID & Python VALID (%d)\n" \
    "${POL}" "${INIT_COST}" "${DL_COST}" "${SAVED}" "${RESUMED}" "${ACCEPTED}" "${DL_COST}"
done

echo ""
echo "=== [5/5] Verifying deliberate invalid-swap fixture is rejected by both validators ==="
CPP_REJECTED=0
PY_REJECTED=0
if ! "${BUILD_DIR}/rbl_validate" --map "${MAP}" --scen "${SCEN}" --agents 100 \
     --paths "${INVALID_FIXTURE}" --json "${OUT_DIR}/bad_cpp_val.json" >/dev/null 2>&1; then
  CPP_REJECTED=1
fi
if ! python3 "${REPO_ROOT}/scripts/independent_paths.py" --map "${MAP}" --scen "${SCEN}" --agents 100 \
     --paths "${INVALID_FIXTURE}" >/dev/null 2>&1; then
  PY_REJECTED=1
fi

if [[ "${CPP_REJECTED}" -eq 1 && "${PY_REJECTED}" -eq 1 ]]; then
  echo "Invalid fixture rejection: PASS (both C++ rbl_validate and pure-Python independent_paths.py rejected)"
else
  echo "ERROR: Invalid fixture was not rejected by both validators (cpp=${CPP_REJECTED}, py=${PY_REJECTED})" >&2
  exit 1
fi

echo ""
echo "Demo outputs saved to: ${OUT_DIR}"
