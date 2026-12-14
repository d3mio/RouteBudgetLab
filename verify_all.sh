#!/usr/bin/env bash
# verify_all.sh - Clean Release build, CTest (14/14), Pytest (34/34), and archived headline stats check.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR="${RBL_BUILD_DIR:-${REPO_ROOT}/build/release}"

cd "${REPO_ROOT}"

echo "=== 1. Configuring and building Release targets in ${BUILD_DIR} ==="
cmake -S "${REPO_ROOT}" -B "${BUILD_DIR}" -DCMAKE_BUILD_TYPE=Release
cmake --build "${BUILD_DIR}" -j 4

echo ""
echo "=== 2. Running CTest ==="
ctest --test-dir "${BUILD_DIR}" --output-on-failure

echo ""
echo "=== 3. Running Pytest against freshly built binaries ==="
RBL_BUILD_DIR="${BUILD_DIR}" python3 -m pytest tests/ -v

echo ""
echo "=== 4. Verifying archived 678-run headline statistics & frozen protocol SHA-256 ==="
python3 scripts/recompute_headline_stats.py

echo ""
echo "ALL CHECKS PASSED."
