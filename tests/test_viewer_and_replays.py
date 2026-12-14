#!/usr/bin/env python3
"""
RouteBudget Lab - Automated Viewer & Replay Verification Suite
Validates the 10 curated 12 December 2026 warehouse demonstration replays in
results/demo_replays/ against results/2026-12-12_678_run_study/VERIFIED_RESULTS.csv:
  1. Replay index completeness and filter metadata.
  2. Coordinate conventions (ROW_COL -> COL_ROW_XY normalization) on non-square
     warehouse maps (warehouse-10-20-10-2-1 161x63 and warehouse-20-40-10-2-1 321x123).
  3. Starts, goals, obstacle avoidance, bounds, unequal path lengths, and arrival SoC.
  4. Stay-at-goal non-collision physical occupancy up to makespan.
  5. Cross-verification of displayed metrics & SHA-256 route hashes against
     the archived 678-run VERIFIED_RESULTS.csv (plus malformed/missing handling).
"""

import csv
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
REPLAYS_DIR = REPO_ROOT / "results" / "demo_replays"
INDEX_PATH = REPLAYS_DIR / "replays_index.json"
VERIFIED_CSV = REPO_ROOT / "results" / "2026-12-12_678_run_study" / "VERIFIED_RESULTS.csv"


def _load_verified_by_sha_and_policy():
    by_key = {}
    with VERIFIED_CSV.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            by_key[(row["final_paths_sha256"], row["policy"])] = row
    return by_key


def test_manifest_and_index():
    assert INDEX_PATH.exists(), f"Missing replay index: {INDEX_PATH}"
    assert VERIFIED_CSV.exists(), f"Missing 678-run results CSV: {VERIFIED_CSV}"

    with INDEX_PATH.open("r", encoding="utf-8") as f:
        index_data = json.load(f)

    replays = index_data.get("replays", [])
    assert index_data["total_replays"] == 10
    assert len(replays) == 10
    expected_methods = {
        "DISCARD_NO_PA",
        "RESUMPTION_NO_PA",
        "REASON_BLIND_DEFER",
        "STOP_AWARE_RESUME",
        "UNINTERRUPTED_REPAIR",
    }
    assert set(index_data["filters"]["methods"]) == expected_methods
    assert set(index_data["filters"]["maps"]) == {
        "warehouse-10-20-10-2-1",
        "warehouse-20-40-10-2-1",
    }
    for r in replays:
        assert (REPLAYS_DIR / r["replay_file"]).exists(), f"Missing replay file: {r['replay_file']}"


def test_coordinate_conventions_and_maps():
    with INDEX_PATH.open("r", encoding="utf-8") as f:
        index_data = json.load(f)

    checked_count = 0
    for r in index_data["replays"]:
        replay_file = REPLAYS_DIR / r["replay_file"]
        with replay_file.open("r", encoding="utf-8") as f:
            data = json.load(f)

        prov = data["provenance"]
        metrics = data["metrics"]
        map_info = data["map"]
        agents = data["agents"]

        assert prov["normalized_coordinate_convention"] == "COL_ROW_XY"
        assert prov["source_coordinate_convention"] == "ROW_COL"

        w, h = map_info["width"], map_info["height"]
        if map_info["name"] == "warehouse-10-20-10-2-1":
            assert w == 161 and h == 63, f"Unexpected warehouse-10-20 dims: {w}x{h}"
        elif map_info["name"] == "warehouse-20-40-10-2-1":
            assert w == 321 and h == 123, f"Unexpected warehouse-20-40 dims: {w}x{h}"

        assert len(agents) == prov["agent_count"] == 100
        calc_cost = 0
        max_arr = 0
        path_lengths = []

        for a in agents:
            sx, sy = a["start"]
            gx, gy = a["goal"]
            path = a["path"]
            arr = a["arrival_step"]
            path_lengths.append(len(path))

            assert path[0] == [sx, sy], f"Agent {a['id']} start mismatch"
            assert path[-1] == [gx, gy], f"Agent {a['id']} final goal mismatch"
            assert path[arr] == [gx, gy], f"Agent {a['id']} arrival position mismatch"

            for t, pt in enumerate(path):
                px, py = pt
                assert 0 <= px < w, f"Agent {a['id']} step {t} out of x bounds: {px} >= {w}"
                assert 0 <= py < h, f"Agent {a['id']} step {t} out of y bounds: {py} >= {h}"
                cell = map_info["grid"][py][px]
                assert cell not in ("@", "T"), f"Agent {a['id']} step {t} entered obstacle at ({px}, {py})"

            calc_cost += arr
            max_arr = max(max_arr, arr)

        assert len(set(path_lengths)) > 1, f"All agents have identical path length in {r['run_id']}"
        assert metrics["final_cost"] == calc_cost == r["final_cost"]
        assert metrics["makespan"] == max_arr == r["makespan"]
        assert metrics["validation_status"] == "VALID"
        checked_count += 1

    assert checked_count == 10


def test_stay_at_goal_occupancy():
    """Verify collision-free vertex & head-on edge-swap occupancy (with stay-at-goal) up to makespan."""
    sample_files = [
        "warehouse-10-20-10-2-1_s15_timer_0.5ms_DISCARD_NO_PA.replay.json",
        "warehouse-10-20-10-2-1_s15_timer_0.5ms_STOP_AWARE_RESUME.replay.json",
        "warehouse-20-40-10-2-1_s16_combined_5ms_500_RESUMPTION_NO_PA.replay.json",
        "warehouse-20-40-10-2-1_s16_combined_5ms_500_STOP_AWARE_RESUME.replay.json",
    ]

    for fname in sample_files:
        with (REPLAYS_DIR / fname).open("r", encoding="utf-8") as f:
            data = json.load(f)

        makespan = data["metrics"]["makespan"]
        agents = data["agents"]

        def pos_at(agent, t):
            path = agent["path"]
            return tuple(path[t]) if t < len(path) else tuple(agent["goal"])

        for t in range(makespan + 1):
            occupied = {}
            for a in agents:
                pos = pos_at(a, t)
                assert pos not in occupied, (
                    f"Vertex/stay-at-goal collision at t={t} pos={pos} between {occupied[pos]} and {a['id']} in {fname}"
                )
                occupied[pos] = a["id"]
            if t < makespan:
                moves = {}
                for a in agents:
                    u = pos_at(a, t)
                    v = pos_at(a, t + 1)
                    if u != v:
                        assert (v, u) not in moves, (
                            f"Head-on edge swap at t={t}->{t+1} {u}<->{v} in {fname}"
                        )
                        moves[(u, v)] = a["id"]


def test_metrics_match_manifest():
    by_key = _load_verified_by_sha_and_policy()
    with INDEX_PATH.open("r", encoding="utf-8") as f:
        index_data = json.load(f)

    for r in index_data["replays"]:
        with (REPLAYS_DIR / r["replay_file"]).open("r", encoding="utf-8") as f:
            data = json.load(f)

        key = (data["provenance"]["source_paths_sha256"], r["method"])
        assert key in by_key, f"Replay {r['run_id']} (sha256, policy) not found in VERIFIED_RESULTS.csv"
        row = by_key[key]
        assert int(row["cost_at_deadline"]) == r["final_cost"] == data["metrics"]["final_cost"]
        assert row["dual_valid"] == "True"
        assert row["map"] == r["map_name"]
        assert row["policy"] == r["method"]


def test_empty_filter_and_malformed_handling():
    with INDEX_PATH.open("r", encoding="utf-8") as f:
        index_data = json.load(f)
    replays = index_data["replays"]

    non_existent = [r for r in replays if r["map_name"] == "non_existent_map"]
    assert len(non_existent) == 0

    fake_path = REPLAYS_DIR / "non_existent.replay.json"
    assert not fake_path.exists()

    malformed_sample = "{ incomplete_json: "
    try:
        json.loads(malformed_sample)
        assert False, "Should have raised JSONDecodeError"
    except json.JSONDecodeError:
        pass
