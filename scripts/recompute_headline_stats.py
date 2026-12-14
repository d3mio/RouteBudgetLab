#!/usr/bin/env python3
"""
Independently recompute the 678-run headline comparisons, Stage 2 lifecycle
totals, Algorithm 2 reason-aware divergence counts, and frozen protocol SHA-256
directly from results/2026-12-12_678_run_study/VERIFIED_RESULTS.csv.
"""

import argparse
import csv
import hashlib
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STUDY_DIR = REPO_ROOT / "results" / "2026-12-12_678_run_study"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def compare_pair(rows, cohort_filter, policy_a, policy_b, regime_filter=None):
    by_task = defaultdict(dict)
    for r in rows:
        if r["cohort"] != cohort_filter:
            continue
        if regime_filter is not None and r["regime"] not in regime_filter:
            continue
        by_task[r["task_key"]][r["policy"]] = r

    diffs = []
    wins = ties = losses = 0
    for tk, pm in sorted(by_task.items()):
        if policy_a not in pm or policy_b not in pm:
            continue
        ra, rb = pm[policy_a], pm[policy_b]
        assert ra["initial_plan_sha256"] == rb["initial_plan_sha256"], (
            f"Initial plan hash mismatch on {tk}: {policy_a} vs {policy_b}"
        )
        assert int(ra["initial_cost"]) == int(rb["initial_cost"]), (
            f"Initial cost mismatch on {tk}: {policy_a} vs {policy_b}"
        )
        diff = int(ra["cost_at_deadline"]) - int(rb["cost_at_deadline"])
        diffs.append(diff)
        if diff < 0:
            wins += 1
        elif diff == 0:
            ties += 1
        else:
            losses += 1

    return {
        "n": len(diffs),
        "wins": wins,
        "ties": ties,
        "losses": losses,
        "wtl": f"{wins}/{ties}/{losses}",
        "mean_diff": round(sum(diffs) / len(diffs), 2) if diffs else 0.0,
        "median_diff": round(float(statistics.median(diffs)), 2) if diffs else 0.0,
    }


def main():
    ap = argparse.ArgumentParser(description="Recompute 678-run RouteBudget Lab headline statistics")
    ap.add_argument("--study-dir", type=Path, default=DEFAULT_STUDY_DIR,
                    help="Directory containing VERIFIED_RESULTS.csv and SUMMARY_STATS.json")
    args = ap.parse_args()

    study_dir = args.study_dir.resolve()
    results_csv = study_dir / "VERIFIED_RESULTS.csv"
    summary_json = study_dir / "SUMMARY_STATS.json"
    protocol_json = study_dir / "FROZEN_STUDY_PROTOCOL_20261212.json"
    protocol_sha_file = study_dir / "FROZEN_STUDY_PROTOCOL_20261212.sha256"

    with results_csv.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    ref = json.loads(summary_json.read_text(encoding="utf-8"))

    # 1. Verify frozen protocol SHA-256
    actual_proto_sha = sha256_file(protocol_json)
    recorded_proto_sha = protocol_sha_file.read_text(encoding="utf-8").strip().split()[0]
    assert actual_proto_sha == recorded_proto_sha, (
        f"Protocol SHA mismatch: actual={actual_proto_sha} vs sha256 file={recorded_proto_sha}"
    )
    print(f"Frozen protocol: {protocol_json.name}")
    print(f"Verified full SHA-256: {actual_proto_sha}")

    # 2. Verify row counts and dual validation
    total_runs = len(rows)
    unique_run_ids = len({r["run_id"] for r in rows})
    dual_valid = sum(1 for r in rows if r["dual_valid"] == "True")
    dl_match_final = sum(1 for r in rows if r["deadline_matches_final_plan"] == "True")
    assert total_runs == 678 and unique_run_ids == 678
    assert dual_valid == 678 and dl_match_final == 678
    print(f"Total runs: {total_runs} (unique={unique_run_ids}, dual_valid={dual_valid}/{total_runs}, deadline==final={dl_match_final}/{total_runs})")

    # 3. Verify cohort counts
    cohort_counts = defaultdict(int)
    for r in rows:
        cohort_counts[r["cohort"]] += 1
    for k, v in sorted(cohort_counts.items()):
        assert ref["cohort_counts"][k] == v

    # 4. Verify all headline paired comparisons
    checks = [
        ("Core Pooled (n=48)", "core_pooled", "IAR_vs_DISCARD", "A_core", "STOP_AWARE_RESUME", "DISCARD_NO_PA", None),
        ("Core Pooled (n=48)", "core_pooled", "IAR_vs_FIFO", "A_core", "STOP_AWARE_RESUME", "RESUMPTION_NO_PA", None),
        ("Core Pooled (n=48)", "core_pooled", "IAR_vs_REASON_BLIND", "A_core", "STOP_AWARE_RESUME", "REASON_BLIND_DEFER", None),
        ("Core Pooled (n=48)", "core_pooled", "IAR_vs_STALL_ONLY", "A_core", "STOP_AWARE_RESUME", "STALL_ONLY_RESUME", None),
        ("Core Pooled (n=48)", "core_pooled", "IAR_vs_DOC", "A_core", "STOP_AWARE_RESUME", "STOP_AWARE_DISCARD_ON_CHANGE", None),
        ("Core Pooled (n=48)", "core_pooled", "UNINT_vs_IAR", "A_core", "UNINTERRUPTED_REPAIR", "STOP_AWARE_RESUME", None),
        ("Pure Timer (n=24)", "core_timer", "IAR_vs_DISCARD", "A_core", "STOP_AWARE_RESUME", "DISCARD_NO_PA", {"timer_0.5ms", "timer_1.0ms"}),
        ("Pure Timer (n=24)", "core_timer", "IAR_vs_FIFO", "A_core", "STOP_AWARE_RESUME", "RESUMPTION_NO_PA", {"timer_0.5ms", "timer_1.0ms"}),
        ("Pure Timer (n=24)", "core_timer", "IAR_vs_REASON_BLIND", "A_core", "STOP_AWARE_RESUME", "REASON_BLIND_DEFER", {"timer_0.5ms", "timer_1.0ms"}),
        ("BALANCE Fixed-k (n=36)", "balance_fixedk_pooled", "IAR_vs_DISCARD", "C1_balance_fixedk", "STOP_AWARE_RESUME", "DISCARD_NO_PA", None),
        ("BALANCE Fixed-k (n=36)", "balance_fixedk_pooled", "IAR_vs_FIFO", "C1_balance_fixedk", "STOP_AWARE_RESUME", "RESUMPTION_NO_PA", None),
        ("BALANCE Fixed-k (n=36)", "balance_fixedk_pooled", "IAR_vs_REASON_BLIND", "C1_balance_fixedk", "STOP_AWARE_RESUME", "REASON_BLIND_DEFER", None),
        ("BALANCE Fixed-k (n=36)", "balance_fixedk_pooled", "UNINT_vs_IAR", "C1_balance_fixedk", "UNINTERRUPTED_REPAIR", "STOP_AWARE_RESUME", None),
    ]

    print(f"\n{'Scope':24s} | {'Comparison':20s} | {'n':3s} | {'W/T/L':9s} | {'MeanDiff':9s} | {'MedDiff':8s} | Status")
    print("-" * 96)
    for scope_label, sec, key, cohort, pa, pb, rfilt in checks:
        got = compare_pair(rows, cohort, pa, pb, rfilt)
        exp = ref[sec][key]
        ok = (
            got["n"] == exp["n"]
            and got["wtl"] == exp["wtl"]
            and abs(got["mean_diff"] - exp["mean_diff"]) < 1e-6
            and abs(got["median_diff"] - exp["median_diff"]) < 1e-6
        )
        status = "EXACT MATCH" if ok else f"MISMATCH (ref={exp['wtl']}, mean={exp['mean_diff']})"
        print(
            f"{scope_label:24s} | {key:20s} | {got['n']:3d} | {got['wtl']:9s} | "
            f"{got['mean_diff']:+9.2f} | {got['median_diff']:+8.2f} | {status}"
        )
        if not ok:
            sys.exit(1)

    # 5. Audit Algorithm 2 divergence, Stage 2 lifecycle, and repeated expansions (Cohort A)
    iar_a = [r for r in rows if r["cohort"] == "A_core" and r["policy"] == "STOP_AWARE_RESUME"]
    fifo_a = [r for r in rows if r["cohort"] == "A_core" and r["policy"] == "RESUMPTION_NO_PA"]
    rb_a = [r for r in rows if r["cohort"] == "A_core" and r["policy"] == "REASON_BLIND_DEFER"]

    div_comb = sum(int(r["reason_aware_divergent_decisions"]) for r in iar_a if r["regime"] == "combined_5ms_500")
    div_exp = sum(int(r["reason_aware_divergent_decisions"]) for r in iar_a if r["regime"] == "expansion_500")
    det_comb = sum(int(r["avoided_deterministic_retries"]) for r in iar_a if r["regime"] == "combined_5ms_500")
    det_exp = sum(int(r["avoided_deterministic_retries"]) for r in iar_a if r["regime"] == "expansion_500")
    dl_exp = sum(int(r["deadline_guard_skips"]) for r in iar_a if r["regime"] == "expansion_500")
    s2_checks = sum(int(r["stage2_validations"]) for r in iar_a)
    s2_retained = sum(int(r["stage2_compatible_retained"]) for r in iar_a)
    s2_committed = sum(int(r["stage2_retained_committed"]) for r in iar_a)
    s2_saved = sum(int(r["stage2_retained_cost_saved"]) for r in iar_a)
    rep_fifo = sum(int(r["repeated_expansions"]) for r in fifo_a)
    rep_rb = sum(int(r["repeated_expansions"]) for r in rb_a)
    rep_iar = sum(int(r["repeated_expansions"]) for r in iar_a)

    print(f"\nAlgorithm 2 Audit (Cohort A STOP_AWARE_RESUME):")
    print(f"  reason_aware_divergent_decisions: combined={div_comb}, expansion_500={div_exp}")
    print(f"  avoided_deterministic_retries:    combined={det_comb}, expansion_500={det_exp}")
    print(f"  deadline_guard_skips (expansion): {dl_exp} (active via CLI default slice_budget_s=5ms)")
    print(f"Stage 2 Lifecycle: validations={s2_checks}, retained={s2_retained}, committed={s2_committed}, cost_saved={s2_saved}")
    print(f"Repeated Expansions: FIFO={rep_fifo:,}, REASON_BLIND={rep_rb:,}, IAR={rep_iar:,} (IAR vs FIFO: {(1 - rep_iar/rep_fifo)*100:.2f}%)")
    print("\nALL RECOMPUTATION & PROTOCOL HASH CHECKS PASSED.")


if __name__ == "__main__":
    main()
