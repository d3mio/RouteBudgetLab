# RouteBudget Lab — Evidence & Reproducibility Index

This file maps every experimental study cited in the **RouteBudget Lab** IEEE Access manuscript to:
1. What is tracked directly inside this Git repository (enough to build, run all 14 CTests & 34 Pytests, run a dual-validated 100-robot demo, launch the 2D viewer, and recompute every headline table), and
2. Where the multi-hundred-megabyte raw trajectory/JSON archives live in the local archival handover (`RouteBudgetLabFinal/`).

---

## 1. Primary Study: 2026-12-12 678-Run Evaluation (`review/supervisor-20261212` @ `80088338`)

| Artifact | Repo-Relative Path | Exact Full SHA-256 / Coverage |
|---|---|---|
| Frozen Study Protocol | `configs/FROZEN_STUDY_PROTOCOL_20261212.json` (and copy in `results/2026-12-12_678_run_study/`) | `5306e07820ad3ef39e9d1d3855cef837e4246cc0e9c70208fc5630664163d471` |
| Run-Level Verified Table | `results/2026-12-12_678_run_study/VERIFIED_RESULTS.csv` | **678/678** unique runs, **678/678** dual-valid (C++ `rbl_validate` + pure-Python `scripts/independent_paths.py`), **678/678** `deadline_matches_final_plan=True` |
| Cohort Sub-Tables | `results/2026-12-12_678_run_study/cohort_{A_core_384,B_secondary_90,C_balance_204}.csv` | Cohort A (`384`), Cohort B (`90`: B1 gated `24`, B2 k=4 `36`, B3 B=2s `18`, B4 adaptive-k `12`), Cohort C (`204`: C1 fixed-k `180`, C2 bi-level `24`) |
| Statistical Summary & Claims | `results/2026-12-12_678_run_study/{SUMMARY_STATS.json,PAIRWISE_COMPARISONS.csv,CLAIM_EVIDENCE.csv}` | Exact match to paper tables (verified by `python3 scripts/recompute_headline_stats.py`) |
| Build, Sanitizer & Test Logs | `results/2026-12-12_678_run_study/logs/` | Release 14/14 CTest, Debug 14/14 CTest, ASan+UBSan 14/14 CTest, Pytest 34/34, runner execution log *(personal host path prefixes redacted to `<LOCAL_WORKSPACE>`; verbatim host logs live in external archive)* |
| Execution Environment | `results/2026-12-12_678_run_study/EXECUTION_ENVIRONMENT.json` | Apple M3, macOS, Apple clang, CMake, Boost, Python |
| Demo Replays (10 Verified Runs) | `results/demo_replays/` (`replays_index.json` + 10 `.replay.json`) | 5 policies × 2 warehouse benchmarks (`warehouse-10-20-10-2-1` `s15` timer `0.5 ms`; `warehouse-20-40-10-2-1` `s16` combined `5 ms / 500 exp`) |

### Checks Runnable Directly From This Repository
- Clean CMake Release build, `ctest` (14/14), and `pytest` (34/34) via `./verify_all.sh`.
- Fresh matched 100-robot warehouse demo with shared initial plan, dual C++ + pure-Python validation, and invalid-fixture rejection via `./run_demo.sh`.
- Offline 2D replay viewer over the 10 curated replays via `python3 viewer/server.py --port 8765`.
- Independent recomputation of all headline paired comparisons, Stage 2 totals, repeated expansions, Algorithm 2 counts, and frozen protocol SHA-256 via `python3 scripts/recompute_headline_stats.py`.

### Checks Requiring the Separate External Raw Archive (`RouteBudgetLabFinal/`)
Large per-run `.paths` files (678 files, ~60 MB), raw per-run JSONs (2,034 files), shared initial plans, and legacy Nov/Oct pilot raw dumps (~827 MB) are archived externally in `RouteBudgetLabFinal/03_Experiments_and_Results/` (rather than tracked in Git):
- **External 678-run raw trajectories & JSONs:** `RouteBudgetLabFinal/03_Experiments_and_Results/2026-12-12_678_run_study/{raw,paths,shared_init_plans}/`
- **Re-validating all 678 archived `.paths` files against `VERIFIED_RESULTS.csv`:** supply the external archive path to `scripts/independent_paths.py` and `build/release/rbl_validate` iterating over `final_paths_sha256` and `cost_at_deadline` in `VERIFIED_RESULTS.csv`.

---

## 2. Historical & Prior-Exposure Evidence Retained in Repository

| Study | Repo-Relative Path | Purpose |
|---|---|---|
| Historical 240-Run Study (commit `7b1ef55b`) | `results/ieee_access_final/` | 4-map 240-run CSV (`unseen_per_run.csv`) and summaries cited in the paper's historical context & exposure disclosure. *(Original 240 `.paths` were never retained in Git.)* |
| Phase 7 & Prior Map Exposure | `results/phase7_manifest.json`, `results/phase7_summary.json`, `results/phase7/*.json` | Documents October 2026 prior exposure of the 4 historical maps (`ost003d`, `random-64-64-20`, `room-64-64-8`, `warehouse-20-40-10-2-1`). |
| Corrected November 2026 Pilots | `results/2026-11-02_corrected_{primary,selective}_analysis_{01,02,03}/` | Compact pilot analysis tables supporting earlier development/gating records. |
| Offline Partial-Acceptance Audit | `results/partial_acceptance_offline/offline_opportunity_summary.json`, `results/partial_recovery_perturbation.json`, `results/pilot_summary.json`, `results/baseline_smoke/` | Compact historical summaries of partial-acceptance opportunity audits and early baselines. |

---

## 3. Audit Notes & Paper-to-Code Reconciliation

1. **Frozen Protocol SHA-256 Digest Reconciliation:**
   - The actual full SHA-256 digest of `FROZEN_STUDY_PROTOCOL_20261212.json` (and `FROZEN_STUDY_PROTOCOL_20261212.sha256`) is:
     `5306e07820ad3ef39e9d1d3855cef837e4246cc0e9c70208fc5630664163d471` (suffix **`4163d471`**).
   - Earlier abbreviated summaries in the 12 December manuscript text wrote `5306e078...c91ad75` due to a suffix transcription error; the exact verified digest above supersedes that abbreviation.

2. **Algorithm 2 Expansion-Only Deadline Guard & 4,898 Eviction Count Audit (Commit `80088338` Preserved Unchanged):**
   - In `VERIFIED_RESULTS.csv` (Cohort A `STOP_AWARE_RESUME`), `reason_aware_divergent_decisions` sums to **4,932** (`combined_5ms_500`) and **4,898** (`expansion_500`), matching the manuscript prose exactly.
   - `avoided_deterministic_retries` sums to **4,950** (`combined_5ms_500`) and **4,916** (`expansion_500`) — 18 higher in each regime because `src/engine/rbl_stop_aware_scheduler.hpp:294` increments `reason_aware_divergent_decisions` **only** when `cp->deferred_count < config.max_deferrals` (the exact cases where matched `REASON_BLIND_DEFER` would have granted a retry instead of evicting). The pseudocode in Manuscript Algorithm 2 Line 13 omits the explicit `if c.defer_cnt < 2` guard on `divergent_decisions++`.
   - In `src/profiler/profile_partial_acceptance.cpp:463-465`, `selectSlot()` receives `slice_budget_s` (CLI default `0.005` s) even under `--slice-mode expansion` (where `effective_slice_s = 1e9`), and `classifyCheckpoint()` (`rbl_stop_aware_scheduler.hpp:160-163`) checks `INSUFFICIENT_BUDGET` (`remaining_global_s < 1.5 * slice_s`) **before** `REPEATED_UNCHANGED_DETERMINISTIC` (`rbl_stop_aware_scheduler.hpp:285-292`). Consequently, `deadline_guard_skips = 58` fired in `expansion_500`, whereas Manuscript Algorithm 2 displays the deterministic-stall check (Line 12) before the `B_rem < 1.5 * tau_slice` guard (Line 14).
   - **Code Preservation Decision:** The engine implementation is preserved byte-for-byte from `80088338` so this repository reproduces the 678-run dataset faithfully; any future scheduler guard adjustment should be committed on a separate branch after re-running experiments.
