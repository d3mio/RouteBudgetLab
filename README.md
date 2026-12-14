# RouteBudget Lab

**Interruption-Aware Adaptive Macro-Prefix Resumption and Live Constraint Validation for Preempted Anytime MAPF-LNS**

- **Author:** P. G. Disas Sethnada (Informatics Institute of Technology / University of Westminster)
- **Research Implementation Revision:** `80088338` (`review/supervisor-20261212`, finalized on `github/final-release`)
- **License:** MIT (`LICENSE`); vendored upstream code licenses preserved under `third_party/`

RouteBudget Lab implements a C++17 resumable Large Neighborhood Search (MAPF-LNS) engine for Multi-Agent Path Finding under cooperative wall-clock and node-expansion slices. Instead of discarding completed agent trajectories when a repair slice is preempted, RouteBudget Lab retains bounded macro-prefix checkpoints (`K <= 2`), schedules stalled checkpoints with Interruption-Aware Adaptive Resumption (**IAR**, `STOP_AWARE_RESUME`), validates awakened prefixes via Two-Stage Conservative Constraint Validation, and verifies exported routes with both a C++ validator (`rbl_validate`) and an independent pure-Python checker (`scripts/independent_paths.py`).

---

## Repository Structure

```text
RouteBudgetLab/
├── CMakeLists.txt                   # C++17 build & 14 CTest definitions
├── cmake/                           # CMake helper modules
├── src/
│   ├── engine/                      # Resumable LNS engine, checkpoints (K<=2), IAR scheduler, Stage 2 validator, BALANCE adapter, gated closure
│   ├── profiler/                    # CLI benchmark drivers (rbl_profile_partial_acceptance, eval_runner, etc.)
│   └── validator/                   # C++ MAPF plan validator (rbl_validate)
├── third_party/
│   ├── anytime-mapf/                # Vendored upstream Anytime MAPF-LNS / BALANCE core + license.txt + UPSTREAM_FILES.sha256
│   └── eigen/                       # Vendored Eigen headers (including Eigen/Core) + COPYING.*
├── tests/                           # 14 CTest C++ suites + 34 Pytest Python tests + fixtures (including deliberate invalid-swap fixture)
├── scripts/                         # Independent Python validator, 678-run runner, analysis/plotting, headline recomputation
├── configs/                         # Experiment configs & FROZEN_STUDY_PROTOCOL_20261212.json (.sha256)
├── data/                            # Moving AI Lab MAPF maps, scenarios & dataset_manifest.json
├── results/
│   ├── EVIDENCE_INDEX.md            # Study inventory, full SHA-256 digests, archive instructions & Algorithm 2 audit notes
│   ├── 2026-12-12_678_run_study/    # 678-run VERIFIED_RESULTS.csv, cohort CSVs, SUMMARY_STATS.json, protocol & build/test logs
│   ├── demo_replays/                # 10 verified 12 Dec warehouse replays + replays_index.json
│   ├── ieee_access_final/           # Historical 240-run 4-map summary CSV & audit records
│   └── phase7* / 2026-11-02_*       # Compact prior-exposure manifests and pilot summaries
├── viewer/                          # Local zero-dependency HTML5 Canvas 2D replay viewer (viewer/server.py)
├── run_demo.sh                      # Matched 100-robot warehouse demo (restart vs FIFO vs IAR) + dual validation
├── verify_all.sh                    # Clean Release build + CTest + Pytest + archived headline stats check
├── reproduce_evaluation.sh          # Recompute archived 678-run headline comparisons & verify protocol SHA-256
├── requirements.txt                 # Python dependencies
└── LICENSE
```

---

## Prerequisites (macOS Apple Silicon / Linux)

- **C++ Toolchain:** C++17 compiler (Apple Clang / GCC / Clang), `cmake >= 3.16`, Boost (`program_options`, `system`, `filesystem`; on macOS: `brew install cmake boost`)
- **Eigen:** Vendored under `third_party/eigen/` (no external Eigen install required)
- **Python:** Python `>= 3.10` with packages in `requirements.txt`:
  ```bash
  pip install -r requirements.txt
  ```

---

## Verified Commands (macOS M3 / Fresh Checkout)

### 1. Clean Release Build
```bash
cmake -S . -B build/release -DCMAKE_BUILD_TYPE=Release
cmake --build build/release -j 4
```

### 2. Run CTest (14/14) and Pytest (34/34) Against Fresh Binaries
```bash
ctest --test-dir build/release --output-on-failure
RBL_BUILD_DIR="$PWD/build/release" python3 -m pytest tests/ -v
```
*(Or run `./verify_all.sh` to build, run all CTest + Pytest suites, and verify the archived 678-run headline statistics.)*

### 3. Run the Matched 100-Robot Warehouse Demo (Restart vs. FIFO vs. IAR)
Generates one shared initial plan (`warehouse-10-20-10-2-1`, `random-15`, `N=100`, `k=8`, `seed=101`, `B=1.0 s`, pure timer slice `0.5 ms`), runs `DISCARD_NO_PA`, `RESUMPTION_NO_PA`, and `STOP_AWARE_RESUME` sequentially, dual-validates every exported deadline plan with `--reported-cost`, and confirms both validators reject `tests/fixtures/deliberately_invalid_swap.paths`:
```bash
./run_demo.sh
```
*(Outputs go to `/tmp/rbl_demo_out` by default; override via `RBL_BUILD_DIR=... RBL_DEMO_OUT_DIR=... ./run_demo.sh`.)*

### 4. Run Both Route Validators Directly With Expected Cost
```bash
MAP="data/training/maps/warehouse-10-20-10-2-1.map"
SCEN="data/training/scenarios/warehouse-10-20-10-2-1-random-15.scen"
PATHS="/tmp/rbl_demo_out/STOP_AWARE_RESUME.paths"
COST="$(python3 -c "import json; print(json.load(open('/tmp/rbl_demo_out/STOP_AWARE_RESUME.json'))['cost_at_deadline'])")"

# C++ validator
./build/release/rbl_validate --map "$MAP" --scen "$SCEN" --agents 100 --paths "$PATHS" --reported-cost "$COST" --json /tmp/rbl_demo_out/cpp_val.json

# Independent pure-Python validator
python3 scripts/independent_paths.py --map "$MAP" --scen "$SCEN" --agents 100 --paths "$PATHS" --reported-cost "$COST"
```

### 5. Launch the Offline 2D Replay Viewer
```bash
python3 viewer/server.py --port 8765
# Open http://127.0.0.1:8765/ in your browser (loads 10 verified replays from results/demo_replays/)
```

### 6. Recompute the Main 678-Run Results Table & Verify Protocol SHA-256
```bash
python3 scripts/recompute_headline_stats.py
# Or regenerate full summary JSONs + 6 paper figures into /tmp/rbl_reproduced_analysis:
./reproduce_evaluation.sh --full-figures /tmp/rbl_reproduced_analysis
```

---

## Primary Results Schema (`results/2026-12-12_678_run_study/VERIFIED_RESULTS.csv`)

Each of the **678** rows (`384` Cohort A core, `90` Cohort B secondary/scaling/recovery, `204` Cohort C BALANCE selector) records:
- **Design & Provenance:** `run_id`, `cohort`, `task_key`, `map`, `tier`, `scen`, `num_agents`, `regime`, `slice_mode`, `slice_budget_s`, `configured_expansion_cap`, `time_budget_s`, `k`, `seed`, `selector`, `policy`, `initial_plan_sha256`, `final_paths_sha256`, `deadline_plan_fnv64`, `deadline_matches_final_plan`
- **Solution Quality & Timing:** `initial_cost`, `cost_at_deadline`, `final_cost`, `cost_reduction_at_deadline`, `makespan`, `total_solve_time_s`, `deadline_overshoot_ms`, `max_slice_duration_ms`, `peak_checkpoint_memory_bytes`, `scheduling_overhead_us`
- **Scheduler, Stage 2 & BALANCE Telemetry:** `stopped_clock_slice`, `stopped_expansion_cap`, `stopped_both_limits`, `repeated_expansions`, `checkpoints_saved`, `checkpoints_deferred`, `avoided_deterministic_retries`, `reason_aware_divergent_decisions`, `deadline_guard_skips`, `stage1_validations`, `stage2_validations`, `stage2_compatible_retained`, `stage2_retained_committed`, `stage2_retained_cost_saved`, `balance_rw_pulls`, `balance_int_pulls`, `balance_rnd_pulls`
- **Dual Validation:** `cpp_valid`, `cpp_soc`, `py_valid`, `py_soc`, `dual_valid`

See [results/EVIDENCE_INDEX.md](results/EVIDENCE_INDEX.md) for the complete study inventory, full frozen protocol SHA-256 (`5306e07820ad3ef39e9d1d3855cef837e4246cc0e9c70208fc5630664163d471`), Algorithm 2 audit notes, and instructions for linking the external raw trajectory archive.

---

## Benchmark Dataset & Upstream Attribution

- **Maps & Scenarios (`data/`):** Moving AI Lab MAPF Benchmarks (<https://movingai.com/benchmarks/mapf.html>)
- **Upstream Anytime MAPF-LNS / BALANCE Core (`third_party/anytime-mapf/`):** Vendored with upstream license (`third_party/anytime-mapf/license.txt`) and file manifest (`UPSTREAM_FILES.sha256`)
- **Eigen (`third_party/eigen/`):** MPL2-licensed header-only library (`EIGEN_MPL2_ONLY`)
