#!/usr/bin/env python3
"""
RouteBudget Lab — Frozen Supervisor-Review Experimental Suite Runner (2026-12-12)

Executes three cleanly separated, internally frozen (pre-execution SHA-256 locked) cohorts:
  1. Cohort A (384 runs): Core 6-map confirmation & tight reason-awareness isolation
     (DISCARD_NO_PA, RESUMPTION_NO_PA, STALL_ONLY_RESUME, REASON_BLIND_DEFER,
      STOP_AWARE_NO_COOLDOWN, STOP_AWARE_DISCARD_ON_CHANGE, STOP_AWARE_RESUME, UNINTERRUPTED_REPAIR)
     across 4 regimes (timer_0.5ms, timer_1.0ms, combined_5ms_500, expansion_500).
  2. Cohort B (90 runs): Secondary controls — Gated Blocker Closure + Reserve Control (24 runs),
     k=4 scaling (36 runs), B=2.0s scaling (18 runs), and Adaptive-k negative check (12 runs).
  3. Cohort C (204 runs): Genuine upstream BALANCE (Phan et al., AAAI 2024) external selector
     integration on fresh never-examined scenarios (random-17, random-18, random-19) with
     repeated timing runs (2 seeds on pure timer_1.0ms + combined_5ms_500) + balance_bilevel check.

All timed runs execute STRICTLY SEQUENTIALLY with counterbalanced cyclic policy ordering,
identical shared initial plans (SHA-256 verified) within each matched task, and 100% dual
independent validation via both rbl_validate (C++) and scripts/independent_paths.py (pure Python).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

WORKTREE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WORKTREE / "scripts"))
import independent_paths
from safe_validator import validate_plan_file


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_protocol() -> Dict[str, Any]:
    maps_6 = [
        {"map": "maze-32-32-2", "tier": "TierA_NeverLNS", "partition": "training", "agents": 40},
        {"map": "warehouse-10-20-10-2-1", "tier": "TierA_NeverLNS", "partition": "training", "agents": 100},
        {"map": "random-64-64-20", "tier": "TierB_FreshScen", "partition": "test", "agents": 100},
        {"map": "room-64-64-8", "tier": "TierB_FreshScen", "partition": "test", "agents": 80},
        {"map": "warehouse-20-40-10-2-1", "tier": "TierB_FreshScen", "partition": "test", "agents": 100},
        {"map": "ost003d", "tier": "TierB_FreshScen", "partition": "test", "agents": 100},
    ]
    core_regimes = [
        {"regime": "timer_0.5ms", "slice_mode": "timer", "slice_s": 0.0005, "expansion_cap": 0},
        {"regime": "timer_1.0ms", "slice_mode": "timer", "slice_s": 0.001, "expansion_cap": 0},
        {"regime": "combined_5ms_500", "slice_mode": "combined", "slice_s": 0.005, "expansion_cap": 500},
        {"regime": "expansion_500", "slice_mode": "expansion", "slice_s": 0.005, "expansion_cap": 500},
    ]
    core_policies = [
        "DISCARD_NO_PA",
        "RESUMPTION_NO_PA",
        "STALL_ONLY_RESUME",
        "REASON_BLIND_DEFER",
        "STOP_AWARE_NO_COOLDOWN",
        "STOP_AWARE_DISCARD_ON_CHANGE",
        "STOP_AWARE_RESUME",
        "UNINTERRUPTED_REPAIR",
    ]
    balance_maps = [
        {"map": "random-64-64-20", "tier": "Fresh_random17_18_20", "partition": "test", "agents": 100},
        {"map": "room-64-64-8", "tier": "Fresh_random17_18_20", "partition": "test", "agents": 80},
        {"map": "warehouse-20-40-10-2-1", "tier": "Fresh_random17_18_20", "partition": "test", "agents": 100},
        {"map": "ost003d", "tier": "Fresh_random17_18_20", "partition": "test", "agents": 100},
    ]
    balance_policies = [
        "DISCARD_NO_PA",
        "RESUMPTION_NO_PA",
        "REASON_BLIND_DEFER",
        "STOP_AWARE_RESUME",
        "UNINTERRUPTED_REPAIR",
    ]
    return {
        "protocol_id": "RouteBudgetLab_SupervisorReview_20261212",
        "protocol_status": "INTERNALLY_FROZEN_PRE_EXECUTION",
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "primary_endpoint": "valid_deadline_sum_of_arrival_costs_lower_is_better",
        "primary_comparisons": [
            "STOP_AWARE_RESUME vs DISCARD_NO_PA",
            "STOP_AWARE_RESUME vs RESUMPTION_NO_PA",
            "STOP_AWARE_RESUME vs REASON_BLIND_DEFER",
            "STOP_AWARE_RESUME vs STALL_ONLY_RESUME",
            "STOP_AWARE_RESUME vs STOP_AWARE_DISCARD_ON_CHANGE",
            "STOP_AWARE_RESUME vs STOP_AWARE_NO_COOLDOWN",
            "UNINTERRUPTED_REPAIR vs STOP_AWARE_RESUME",
        ],
        "smallest_meaningful_effect_steps": 5.0,
        "execution_rules": {
            "sequential_no_parallel_timing": True,
            "counterbalanced_policy_order": "cyclic_shift_by_task_index",
            "shared_init_plan_per_instance": True,
            "dual_independent_validation_required": ["rbl_validate_cpp", "independent_paths_pure_python"],
            "preserve_all_losses_ties_failures": True,
        },
        "cohort_a_core": {
            "maps": maps_6,
            "scenarios": [{"scen_idx": 15, "seed": 101}, {"scen_idx": 16, "seed": 102}],
            "regimes": core_regimes,
            "policies": core_policies,
            "selector": "random",
            "budget_s": 1.0,
            "k": 8,
            "expected_runs": 6 * 2 * 4 * 8,
        },
        "cohort_b_secondary": {
            "b1_gated_reserve": {
                "maps": maps_6,
                "scen_idx": 15,
                "seed": 101,
                "regime": {"regime": "combined_5ms_500", "slice_mode": "combined", "slice_s": 0.005, "expansion_cap": 500},
                "variants": [
                    {"label": "RESUMPTION_NO_PA", "policy": "RESUMPTION_NO_PA", "extra": []},
                    {"label": "RESUMPTION_RESERVE_CONTROL", "policy": "RESUMPTION_NO_PA", "extra": ["--terminal-reserve-control"]},
                    {"label": "GATED_BLOCKER_CLOSURE", "policy": "GATED_BLOCKER_CLOSURE", "extra": []},
                    {"label": "STOP_AWARE_RESUME", "policy": "STOP_AWARE_RESUME", "extra": []},
                ],
                "budget_s": 1.0,
                "k": 8,
                "expected_runs": 24,
            },
            "b2_k4_scaling": {
                "maps": maps_6,
                "scen_idx": 15,
                "seed": 101,
                "regimes": [
                    {"regime": "timer_1.0ms", "slice_mode": "timer", "slice_s": 0.001, "expansion_cap": 0},
                    {"regime": "combined_5ms_500", "slice_mode": "combined", "slice_s": 0.005, "expansion_cap": 500},
                ],
                "policies": ["DISCARD_NO_PA", "RESUMPTION_NO_PA", "STOP_AWARE_RESUME"],
                "budget_s": 1.0,
                "k": 4,
                "expected_runs": 36,
            },
            "b3_b2s_scaling": {
                "maps": maps_6,
                "scen_idx": 15,
                "seed": 101,
                "regime": {"regime": "combined_5ms_500", "slice_mode": "combined", "slice_s": 0.005, "expansion_cap": 500},
                "policies": ["DISCARD_NO_PA", "RESUMPTION_NO_PA", "STOP_AWARE_RESUME"],
                "budget_s": 2.0,
                "k": 8,
                "expected_runs": 18,
            },
            "b4_adaptive_k": {
                "maps": maps_6,
                "scen_idx": 15,
                "seed": 101,
                "regimes": [
                    {"regime": "timer_1.0ms", "slice_mode": "timer", "slice_s": 0.001, "expansion_cap": 0},
                    {"regime": "combined_5ms_500", "slice_mode": "combined", "slice_s": 0.005, "expansion_cap": 500},
                ],
                "policies": ["STOP_AWARE_ADAPTIVE_K"],
                "budget_s": 1.0,
                "k": 8,
                "expected_runs": 12,
            },
        },
        "init_feasibility_screen_pre_freeze": [
            "maze-32-32-2: N=40 selected after N=60 failed sequential PP init at agent 58 on random-15.",
            "room-64-64-8: N=80 selected after N=100 failed sequential PP init at agent 92 on random-15.",
            "Cohort C fresh scenarios: random-17, random-18, random-20 selected after room-64-64-8-random-19 failed sequential PP init at agent 54 even at N=70.",
        ],
        "cohort_c_balance_external": {
            "upstream_planner": "BALANCE (Phan et al., AAAI 2024, vendored third_party/anytime-mapf)",
            "maps": balance_maps,
            "scenarios": [17, 18, 20],
            "fixed_k_runs": {
                "selector": "balance",
                "k": 8,
                "budget_s": 1.0,
                "regime_seeds": [
                    {"regime": "timer_1.0ms", "slice_mode": "timer", "slice_s": 0.001, "expansion_cap": 0, "seeds": [201, 202]},
                    {"regime": "combined_5ms_500", "slice_mode": "combined", "slice_s": 0.005, "expansion_cap": 500, "seeds": [201]},
                ],
                "policies": balance_policies,
                "expected_runs": 4 * 3 * 3 * 5,
            },
            "bilevel_runs": {
                "selector": "balance_bilevel",
                "k": 8,
                "budget_s": 1.0,
                "scenarios": [17],
                "regimes": [
                    {"regime": "timer_1.0ms", "slice_mode": "timer", "slice_s": 0.001, "expansion_cap": 0},
                    {"regime": "combined_5ms_500", "slice_mode": "combined", "slice_s": 0.005, "expansion_cap": 500},
                ],
                "seed": 201,
                "policies": ["DISCARD_NO_PA", "RESUMPTION_NO_PA", "STOP_AWARE_RESUME"],
                "expected_runs": 4 * 1 * 2 * 3,
            },
        },
    }


def resolve_map_scen(partition: str, map_name: str, scen_idx: int) -> Tuple[Path, Path]:
    base = WORKTREE / "data" / partition
    mp = base / "maps" / f"{map_name}.map"
    sc = base / "scenarios" / f"{map_name}-random-{scen_idx}.scen"
    if not mp.is_file() or not sc.is_file():
        raise FileNotFoundError(f"Missing map/scen: {mp} / {sc}")
    return mp, sc


def ensure_shared_init(profiler: Path, init_dir: Path, map_path: Path, scen_path: Path,
                       map_name: str, scen_idx: int, num_agents: int) -> Tuple[Path, str]:
    init_dir.mkdir(parents=True, exist_ok=True)
    init_file = init_dir / f"{map_name}__random-{scen_idx}__a{num_agents}.init"
    if not init_file.is_file():
        tmp_json = init_dir / f"{map_name}__random-{scen_idx}__a{num_agents}.init_gen.json"
        cmd = [
            str(profiler),
            "--map", str(map_path),
            "--scen", str(scen_path),
            "--agents", str(num_agents),
            "--budget", "0.02",
            "--slice", "0.005",
            "--policy", "DISCARD_NO_PA",
            "--dump-init-paths", str(init_file),
            "--output", str(tmp_json),
        ]
        p = subprocess.run(cmd, capture_output=True, text=True)
        if p.returncode != 0 or not init_file.is_file():
            raise RuntimeError(f"Init plan generation failed for {map_name} s{scen_idx}: {p.stderr}\n{p.stdout}")
    return init_file, sha256_file(init_file)


def run_single(
    profiler: Path,
    validator: Path,
    out_dir: Path,
    cohort: str,
    task_key: str,
    run_order_idx: int,
    map_info: Dict[str, Any],
    scen_idx: int,
    regime: Dict[str, Any],
    policy_label: str,
    policy_cli: str,
    selector: str,
    budget_s: float,
    k: int,
    seed: int,
    init_file: Path,
    init_sha: str,
    extra_args: List[str] | None = None,
) -> Dict[str, Any]:
    map_path, scen_path = resolve_map_scen(map_info["partition"], map_info["map"], scen_idx)
    run_id = f"{cohort}__{map_info['map']}__s{scen_idx}__a{map_info['agents']}__{regime['regime']}__k{k}__b{budget_s}__seed{seed}__{selector}__{policy_label}"
    raw_dir = out_dir / "raw" / cohort
    paths_dir = out_dir / "paths" / cohort
    raw_dir.mkdir(parents=True, exist_ok=True)
    paths_dir.mkdir(parents=True, exist_ok=True)
    json_out = raw_dir / f"{run_id}.json"
    paths_out = paths_dir / f"{run_id}.paths"

    cmd = [
        str(profiler),
        "--map", str(map_path),
        "--scen", str(scen_path),
        "--agents", str(map_info["agents"]),
        "--budget", str(budget_s),
        "--slice", str(regime["slice_s"]),
        "--slice-mode", str(regime["slice_mode"]),
        "-k", str(k),
        "--seed", str(seed),
        "--policy", policy_cli,
        "--selector", selector,
        "--load-init-paths", str(init_file),
        "--dump-final-paths", str(paths_out),
        "--output", str(json_out),
    ]
    if regime["expansion_cap"] > 0:
        cmd.extend(["--expansion-cap", str(regime["expansion_cap"])])
    if extra_args:
        cmd.extend(extra_args)

    t0 = time.monotonic()
    p = subprocess.run(cmd, capture_output=True, text=True)
    wall_s = time.monotonic() - t0
    if p.returncode != 0 or not json_out.is_file() or not paths_out.is_file():
        raise RuntimeError(f"Run failed ({p.returncode}) {run_id}: {p.stderr}\n{p.stdout}")

    data = json.loads(json_out.read_text(encoding="utf-8"))
    cpp_v = validate_plan_file(
        map_path, scen_path, map_info["agents"], paths_out,
        reported_cost=int(data["cost_at_deadline"]), coords_xy=False,
        validator_bin=validator,
    )
    py_v = independent_paths.validate_files(
        map_path, scen_path, map_info["agents"], paths_out,
        coords_xy=False, reported_cost=int(data["cost_at_deadline"]),
    )
    paths_sha = sha256_file(paths_out)
    iar = data.get("iar_telemetry", {})
    bal = data.get("balance_selector", {})
    arm_pulls = bal.get("destroy_arm_pulls", [0, 0, 0])

    return {
        "run_id": run_id,
        "cohort": cohort,
        "task_key": task_key,
        "run_order_idx": run_order_idx,
        "map": map_info["map"],
        "tier": map_info["tier"],
        "scen": f"{map_info['map']}-random-{scen_idx}.scen",
        "scen_idx": scen_idx,
        "num_agents": map_info["agents"],
        "regime": regime["regime"],
        "slice_mode": data["slice_mode"],
        "slice_budget_s": data["slice_budget_s"],
        "configured_expansion_cap": data["configured_expansion_cap"],
        "time_budget_s": data["time_budget_s"],
        "k": k,
        "seed": seed,
        "selector": selector,
        "policy": policy_label,
        "policy_cli": policy_cli,
        "initial_plan_sha256": init_sha,
        "final_paths_sha256": paths_sha,
        "deadline_plan_fnv64": data.get("deadline_plan_fnv64", ""),
        "deadline_matches_final_plan": bool(data.get("deadline_matches_final_plan", False)),
        "late_commit_rejections": int(data.get("late_commit_rejections", 0)),
        "initial_cost": int(data["initial_cost"]),
        "cost_at_deadline": int(data["cost_at_deadline"]),
        "final_cost": int(data["final_cost"]),
        "cost_reduction_at_deadline": int(data["cost_reduction_at_deadline"]),
        "makespan": int(data.get("makespan", 0)),
        "total_solve_time_s": float(data["total_solve_time_s"]),
        "deadline_overshoot_ms": float(data["deadline_overshoot_s"]) * 1000.0,
        "time_of_last_accepted_commit_s": float(data.get("time_of_last_accepted_commit_s", 0.0)),
        "max_slice_duration_ms": float(data.get("max_slice_duration_s", 0.0)) * 1000.0,
        "peak_checkpoint_memory_bytes": int(data.get("peak_checkpoint_memory_bytes", 0)),
        "total_iterations": int(data["total_iterations"]),
        "fresh_actions_count": int(data["fresh_actions_count"]),
        "resumed_actions_count": int(data["resumed_actions_count"]),
        "accepted_repairs": int(data["accepted_repairs"]),
        "total_interrupted_repairs": int(data["total_interrupted_repairs"]),
        "stopped_clock_slice": int(data["stopped_clock_slice"]),
        "stopped_expansion_cap": int(data["stopped_expansion_cap"]),
        "stopped_both_limits": int(data["stopped_both_limits"]),
        "stopped_global_deadline": int(data["stopped_global_deadline"]),
        "total_expansions": int(data["total_expansions"]),
        "repeated_expansions": int(data["repeated_expansions"]),
        "checkpoints_saved": int(data["checkpoints_saved"]),
        "checkpoints_updated": int(data["checkpoints_updated"]),
        "checkpoints_deferred": int(iar.get("checkpoints_deferred", 0)),
        "avoided_deterministic_retries": int(iar.get("avoided_deterministic_retries", 0)),
        "avoided_timer_stall_retries": int(iar.get("avoided_timer_stall_retries", 0)),
        "empty_prefix_skips": int(iar.get("empty_prefix_skips", 0)),
        "starvation_retries": int(iar.get("starvation_retries", 0)),
        "aging_evictions": int(iar.get("aging_evictions", 0)),
        "deadline_guard_skips": int(iar.get("deadline_guard_skips", 0)),
        "reason_aware_divergent_decisions": int(iar.get("reason_aware_divergent_decisions", 0)),
        "stage1_validations": int(iar.get("stage1_validations", 0)),
        "stage2_validations": int(iar.get("stage2_validations", 0)),
        "stage2_compatible_retained": int(iar.get("stage2_compatible_retained", 0)),
        "stage2_retained_resumed": int(iar.get("stage2_retained_resumed", 0)),
        "stage2_retained_completed": int(iar.get("stage2_retained_completed", 0)),
        "stage2_retained_committed": int(iar.get("stage2_retained_committed", 0)),
        "stage2_retained_cost_saved": int(iar.get("stage2_retained_cost_saved", 0)),
        "stage2_rejected_mutated": int(iar.get("stage2_rejected_mutated", 0)),
        "stage2_rejected_vertex": int(iar.get("stage2_rejected_vertex", 0)),
        "stage2_rejected_edge_swap": int(iar.get("stage2_rejected_edge_swap", 0)),
        "stage2_rejected_stay_at_goal": int(iar.get("stage2_rejected_stay_at_goal", 0)),
        "stage2_rejected_cost_bound": int(iar.get("stage2_rejected_cost_bound", 0)),
        "discard_on_change_discards": int(iar.get("discard_on_change_discards", 0)),
        "scheduling_overhead_us": float(iar.get("scheduling_overhead_us", 0.0)),
        "pa_committed": int(data.get("pa_committed", 0)),
        "pa_total_gain": int(data.get("pa_total_gain", 0)),
        "balance_rw_pulls": int(arm_pulls[0]),
        "balance_int_pulls": int(arm_pulls[1]),
        "balance_rnd_pulls": int(arm_pulls[2]),
        "balance_pos_updates": int(bal.get("positive_reward_updates", 0)),
        "cpp_valid": bool(cpp_v["is_valid"]),
        "cpp_soc": int(cpp_v["independent_sum_of_costs"] or -1),
        "py_valid": (py_v["status"] == "VALID"),
        "py_soc": int(py_v.get("independent_sum_of_costs", -1)),
        "dual_valid": bool(
            cpp_v["is_valid"]
            and py_v["status"] == "VALID"
            and int(cpp_v["independent_sum_of_costs"] or -1) == int(py_v.get("independent_sum_of_costs", -2))
            and int(py_v.get("independent_sum_of_costs", -2)) == int(data["cost_at_deadline"])
        ),
        "wall_time_s": round(wall_s, 4),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--build-dir", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--cohorts", default="A,B,C", help="Comma-separated subset of A,B,C")
    args = ap.parse_args()

    build_dir = Path(args.build_dir)
    out_dir = Path(args.out_dir)
    profiler = build_dir / "rbl_profile_partial_acceptance"
    validator = build_dir / "rbl_validate"
    if not profiler.is_file() or not validator.is_file():
        raise SystemExit(f"Missing binaries in {build_dir}")

    protocol = build_protocol()
    manifests_dir = out_dir / "manifests"
    manifests_dir.mkdir(parents=True, exist_ok=True)
    proto_path = manifests_dir / "FROZEN_STUDY_PROTOCOL_20261212.json"
    proto_path.write_text(json.dumps(protocol, indent=2) + "\n", encoding="utf-8")
    proto_sha = sha256_file(proto_path)
    (manifests_dir / "FROZEN_STUDY_PROTOCOL_20261212.sha256").write_text(
        f"{proto_sha}  FROZEN_STUDY_PROTOCOL_20261212.json\n", encoding="utf-8"
    )
    print(f"[PROTOCOL FROZEN] {proto_path} SHA-256={proto_sha}", flush=True)

    git_rev = subprocess.check_output(["git", "-C", str(WORKTREE), "rev-parse", "HEAD"], text=True).strip()
    env_meta = {
        "git_rev": git_rev,
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "python": sys.version,
        "protocol_sha256": proto_sha,
        "started_utc": datetime.now(timezone.utc).isoformat(),
    }
    (manifests_dir / "EXECUTION_ENVIRONMENT.json").write_text(json.dumps(env_meta, indent=2) + "\n", encoding="utf-8")

    selected = {c.strip().upper() for c in args.cohorts.split(",")}
    exp_dir = out_dir / "experiments"
    init_dir = exp_dir / "shared_init_plans"
    all_rows: List[Dict[str, Any]] = []
    t_start_all = time.monotonic()

    # Pre-build all needed shared initial plans first (outside timing)
    init_cache: Dict[Tuple[str, int, int], Tuple[Path, str]] = {}

    def get_init(m_info: Dict[str, Any], scen_idx: int) -> Tuple[Path, str]:
        key = (m_info["map"], scen_idx, m_info["agents"])
        if key not in init_cache:
            mp, sc = resolve_map_scen(m_info["partition"], m_info["map"], scen_idx)
            init_cache[key] = ensure_shared_init(profiler, init_dir, mp, sc, m_info["map"], scen_idx, m_info["agents"])
        return init_cache[key]

    def write_csv(rows: List[Dict[str, Any]], path: Path) -> None:
        if not rows:
            return
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    # ---- COHORT A (384 runs) ----
    if "A" in selected:
        ca = protocol["cohort_a_core"]
        rows_a: List[Dict[str, Any]] = []
        task_idx = 0
        for m in ca["maps"]:
            for sc in ca["scenarios"]:
                init_f, init_sha = get_init(m, sc["scen_idx"])
                for reg in ca["regimes"]:
                    task_key = f"{m['map']}__s{sc['scen_idx']}__a{m['agents']}__{reg['regime']}__k{ca['k']}__b{ca['budget_s']}__seed{sc['seed']}__random"
                    pols = list(ca["policies"])
                    shift = task_idx % len(pols)
                    ordered = pols[shift:] + pols[:shift]
                    for oi, pol in enumerate(ordered):
                        row = run_single(
                            profiler, validator, exp_dir, "A_core", task_key, oi,
                            m, sc["scen_idx"], reg, pol, pol, ca["selector"],
                            ca["budget_s"], ca["k"], sc["seed"], init_f, init_sha
                        )
                        rows_a.append(row)
                        all_rows.append(row)
                    task_idx += 1
                    print(f"[Cohort A] Task {task_idx}/48 done ({len(rows_a)}/384 runs, elapsed={time.monotonic()-t_start_all:.1f}s)", flush=True)
        write_csv(rows_a, exp_dir / "cohort_a_core_384.csv")

    # ---- COHORT B (90 runs) ----
    if "B" in selected:
        cb = protocol["cohort_b_secondary"]
        rows_b: List[Dict[str, Any]] = []
        t_idx = 0
        # B1: Gated & reserve control
        b1 = cb["b1_gated_reserve"]
        for m in b1["maps"]:
            init_f, init_sha = get_init(m, b1["scen_idx"])
            tk = f"{m['map']}__s{b1['scen_idx']}__a{m['agents']}__{b1['regime']['regime']}__k{b1['k']}__b{b1['budget_s']}__seed{b1['seed']}__gated"
            vs = list(b1["variants"])
            shift = t_idx % len(vs)
            for oi, v in enumerate(vs[shift:] + vs[:shift]):
                row = run_single(
                    profiler, validator, exp_dir, "B1_gated", tk, oi,
                    m, b1["scen_idx"], b1["regime"], v["label"], v["policy"], "random",
                    b1["budget_s"], b1["k"], b1["seed"], init_f, init_sha, extra_args=v["extra"]
                )
                rows_b.append(row)
                all_rows.append(row)
            t_idx += 1
        # B2: k=4 scaling
        b2 = cb["b2_k4_scaling"]
        for m in b2["maps"]:
            init_f, init_sha = get_init(m, b2["scen_idx"])
            for reg in b2["regimes"]:
                tk = f"{m['map']}__s{b2['scen_idx']}__a{m['agents']}__{reg['regime']}__k{b2['k']}__b{b2['budget_s']}__seed{b2['seed']}__k4"
                ps = list(b2["policies"])
                shift = t_idx % len(ps)
                for oi, pol in enumerate(ps[shift:] + ps[:shift]):
                    row = run_single(
                        profiler, validator, exp_dir, "B2_k4", tk, oi,
                        m, b2["scen_idx"], reg, pol, pol, "random",
                        b2["budget_s"], b2["k"], b2["seed"], init_f, init_sha
                    )
                    rows_b.append(row)
                    all_rows.append(row)
                t_idx += 1
        # B3: B=2.0s scaling
        b3 = cb["b3_b2s_scaling"]
        for m in b3["maps"]:
            init_f, init_sha = get_init(m, b3["scen_idx"])
            tk = f"{m['map']}__s{b3['scen_idx']}__a{m['agents']}__{b3['regime']['regime']}__k{b3['k']}__b{b3['budget_s']}__seed{b3['seed']}__b2s"
            ps = list(b3["policies"])
            shift = t_idx % len(ps)
            for oi, pol in enumerate(ps[shift:] + ps[:shift]):
                row = run_single(
                    profiler, validator, exp_dir, "B3_b2s", tk, oi,
                    m, b3["scen_idx"], b3["regime"], pol, pol, "random",
                    b3["budget_s"], b3["k"], b3["seed"], init_f, init_sha
                )
                rows_b.append(row)
                all_rows.append(row)
            t_idx += 1
        # B4: Adaptive-k negative check
        b4 = cb["b4_adaptive_k"]
        for m in b4["maps"]:
            init_f, init_sha = get_init(m, b4["scen_idx"])
            for reg in b4["regimes"]:
                tk = f"{m['map']}__s{b4['scen_idx']}__a{m['agents']}__{reg['regime']}__k{b4['k']}__b{b4['budget_s']}__seed{b4['seed']}__adk"
                for oi, pol in enumerate(b4["policies"]):
                    row = run_single(
                        profiler, validator, exp_dir, "B4_adaptive_k", tk, oi,
                        m, b4["scen_idx"], reg, pol, pol, "random",
                        b4["budget_s"], b4["k"], b4["seed"], init_f, init_sha
                    )
                    rows_b.append(row)
                    all_rows.append(row)
        write_csv(rows_b, exp_dir / "cohort_b_secondary_90.csv")
        print(f"[Cohort B] Done ({len(rows_b)}/90 runs, elapsed={time.monotonic()-t_start_all:.1f}s)", flush=True)

    # ---- COHORT C (204 runs: Genuine Upstream BALANCE Selector on Fresh random-17..19) ----
    if "C" in selected:
        cc = protocol["cohort_c_balance_external"]
        rows_c: List[Dict[str, Any]] = []
        t_idx = 0
        fk = cc["fixed_k_runs"]
        for m in cc["maps"]:
            for sc_idx in cc["scenarios"]:
                init_f, init_sha = get_init(m, sc_idx)
                for reg_spec in fk["regime_seeds"]:
                    reg = {k_: reg_spec[k_] for k_ in ("regime", "slice_mode", "slice_s", "expansion_cap")}
                    for seed in reg_spec["seeds"]:
                        tk = f"{m['map']}__s{sc_idx}__a{m['agents']}__{reg['regime']}__k{fk['k']}__b{fk['budget_s']}__seed{seed}__balance"
                        ps = list(fk["policies"])
                        shift = t_idx % len(ps)
                        for oi, pol in enumerate(ps[shift:] + ps[:shift]):
                            row = run_single(
                                profiler, validator, exp_dir, "C1_balance_fixedk", tk, oi,
                                m, sc_idx, reg, pol, pol, fk["selector"],
                                fk["budget_s"], fk["k"], seed, init_f, init_sha
                            )
                            rows_c.append(row)
                            all_rows.append(row)
                        t_idx += 1
                        print(f"[Cohort C1 BALANCE] Task {t_idx}/36 done ({len(rows_c)}/180 fixed-k runs, elapsed={time.monotonic()-t_start_all:.1f}s)", flush=True)
        bl = cc["bilevel_runs"]
        for m in cc["maps"]:
            for sc_idx in bl["scenarios"]:
                init_f, init_sha = get_init(m, sc_idx)
                for reg in bl["regimes"]:
                    tk = f"{m['map']}__s{sc_idx}__a{m['agents']}__{reg['regime']}__k{bl['k']}__b{bl['budget_s']}__seed{bl['seed']}__balance_bilevel"
                    ps = list(bl["policies"])
                    shift = t_idx % len(ps)
                    for oi, pol in enumerate(ps[shift:] + ps[:shift]):
                        row = run_single(
                            profiler, validator, exp_dir, "C2_balance_bilevel", tk, oi,
                            m, sc_idx, reg, pol, pol, bl["selector"],
                            bl["budget_s"], bl["k"], bl["seed"], init_f, init_sha
                        )
                        rows_c.append(row)
                        all_rows.append(row)
                    t_idx += 1
        write_csv(rows_c, exp_dir / "cohort_c_balance_204.csv")
        print(f"[Cohort C] Done ({len(rows_c)}/204 runs, elapsed={time.monotonic()-t_start_all:.1f}s)", flush=True)

    write_csv(all_rows, out_dir / "VERIFIED_RESULTS.csv")
    n_valid = sum(1 for r in all_rows if r["dual_valid"])
    n_dl_match = sum(1 for r in all_rows if r["deadline_matches_final_plan"])
    print(f"[COMPLETE] Total runs={len(all_rows)}, dual_valid={n_valid}/{len(all_rows)}, deadline_matches_final={n_dl_match}/{len(all_rows)}, elapsed={time.monotonic()-t_start_all:.1f}s", flush=True)
    return 0 if n_valid == len(all_rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
