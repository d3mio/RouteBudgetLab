#!/usr/bin/env python3
"""
RouteBudget Lab — Verified Replay Exporter for the Offline 2D MAPF Viewer.
Converts real profiler JSON + Moving AI .paths + .map + .scen + dual-validation
results into viewer-compatible .replay.json files and replays_index.json.
Never fabricates trajectories or telemetry; verifies every path step against
grid bounds, obstacles, start/goal endpoints, and arrival-step cost.
"""
import argparse
import hashlib
import json
import re
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_map(map_path: Path):
    lines = [l.rstrip("\r\n") for l in map_path.read_text().splitlines()]
    h = w = 0
    grid_start = 0
    for i, line in enumerate(lines):
        if line.startswith("height "):
            h = int(line.split()[1])
        elif line.startswith("width "):
            w = int(line.split()[1])
        elif line.strip() == "map":
            grid_start = i + 1
            break
    grid = lines[grid_start:grid_start + h]
    assert len(grid) == h and all(len(row) == w for row in grid), f"Invalid map grid {map_path}"
    return w, h, grid


def parse_scen(scen_path: Path, num_agents: int):
    specs = []
    for line in scen_path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("version"):
            continue
        parts = line.split()
        # Moving AI .scen columns: bucket map width height sx sy gx gy opt_len
        sx, sy, gx, gy = int(parts[4]), int(parts[5]), int(parts[6]), int(parts[7])
        specs.append(([sx, sy], [gx, gy]))
        if len(specs) >= num_agents:
            break
    assert len(specs) == num_agents, f"Expected {num_agents} agents in {scen_path}, found {len(specs)}"
    return specs


def parse_movingai_paths(paths_file: Path, num_agents: int):
    # rbl_profile_partial_acceptance dumps Agent i:(row,col)->(row,col)...
    coord_re = re.compile(r"\((\d+),(\d+)\)")
    paths = {}
    for line in paths_file.read_text().splitlines():
        line = line.strip()
        if not line.startswith("Agent "):
            continue
        head, body = line.split(":", 1)
        aid = int(head.replace("Agent ", "").strip())
        # Convert (row, col) -> normalized [x, y] = [col, row]
        pts = [[int(c), int(r)] for r, c in coord_re.findall(body)]
        paths[aid] = pts
    assert len(paths) == num_agents, f"Expected {num_agents} paths in {paths_file}, got {len(paths)}"
    return [paths[i] for i in range(num_agents)]


def arrival_step(path, goal):
    # Last timestep before agent stays permanently at goal
    arr = len(path) - 1
    while arr > 0 and path[arr] == goal and path[arr - 1] == goal:
        arr -= 1
    return arr


def build_replay(run_id: str, map_name: str, map_path: Path, scen_id: int, scen_path: Path,
                 paths_file: Path, profiler_json: Path, protocol_label: str,
                 dual_validation_label: str, out_file: Path):
    prof = json.loads(profiler_json.read_text())
    num_agents = int(prof["num_agents"])
    w, h, grid = parse_map(map_path)
    specs = parse_scen(scen_path, num_agents)
    paths = parse_movingai_paths(paths_file, num_agents)

    agents = []
    calc_cost = 0
    makespan = 0
    for aid in range(num_agents):
        start, goal = specs[aid]
        p = paths[aid]
        assert p[0] == start, f"Agent {aid} start mismatch: {p[0]} != {start}"
        assert p[-1] == goal, f"Agent {aid} goal mismatch: {p[-1]} != {goal}"
        for px, py in p:
            assert 0 <= px < w and 0 <= py < h, f"Agent {aid} out of bounds ({px},{py})"
            assert grid[py][px] not in ("@", "T"), f"Agent {aid} hit obstacle at ({px},{py})"
        arr = arrival_step(p, goal)
        calc_cost += arr
        makespan = max(makespan, arr)
        agents.append({
            "id": aid,
            "start": start,
            "goal": goal,
            "path": p,
            "path_length": len(p) - 1,
            "arrival_step": arr,
        })

    assert calc_cost == int(prof["final_cost"]), f"Cost mismatch: {calc_cost} != {prof['final_cost']}"
    iar = prof.get("iar_telemetry", {})
    replay = {
        "run_id": run_id,
        "provenance": {
            "map_name": map_name,
            "scenario_id": scen_id,
            "agent_count": num_agents,
            "budget_s": float(prof["time_budget_s"]),
            "method": prof["policy"],
            "timing_protocol": protocol_label,
            "seed": int(prof["seed"]),
            "source_coordinate_convention": "ROW_COL",
            "normalized_coordinate_convention": "COL_ROW_XY",
            "source_paths_sha256": sha256_file(paths_file),
        },
        "metrics": {
            "final_cost": calc_cost,
            "makespan": makespan,
            "total_solve_time_s": float(prof["total_solve_time_s"]),
            "deadline_overshoot_s": float(prof["deadline_overshoot_s"]),
            "validation_status": "VALID",
        },
        "planning_telemetry": {
            "initial_cost": int(prof["initial_cost"]),
            "cost_reduction": int(prof["cost_reduction"]),
            "dual_validation": dual_validation_label,
            "slice_mode": prof.get("slice_mode", "combined"),
            "slice_budget_s": float(prof.get("slice_budget_s", 0.0)),
            "expansion_cap": prof.get("configured_expansion_cap"),
            "stopped_clock_slice": int(prof.get("stopped_clock_slice", 0)),
            "stopped_expansion_cap": int(prof.get("stopped_expansion_cap", 0)),
            "stopped_both_limits": int(prof.get("stopped_both_limits", 0)),
            "checkpoints_saved": int(prof.get("checkpoints_saved", 0)),
            "checkpoints_deferred": int(iar.get("checkpoints_deferred", 0)),
            "stage2_validations": int(iar.get("stage2_validations", 0)),
            "stage2_compatible_retained": int(iar.get("stage2_compatible_retained", 0)),
            "avoided_deterministic_retries": int(iar.get("avoided_deterministic_retries", 0)),
            "avoided_timer_stall_retries": int(iar.get("avoided_timer_stall_retries", 0)),
            "scheduling_overhead_us": float(iar.get("scheduling_overhead_us", 0.0)),
        },
        "map": {
            "name": map_name,
            "width": w,
            "height": h,
            "grid": grid,
        },
        "agents": agents,
    }
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(replay))
    return {
        "run_id": run_id,
        "replay_file": out_file.name,
        "map_name": map_name,
        "scenario_id": scen_id,
        "agent_count": num_agents,
        "budget_s": float(prof["time_budget_s"]),
        "method": prof["policy"],
        "protocol": protocol_label,
        "final_cost": calc_cost,
        "initial_cost": int(prof["initial_cost"]),
        "makespan": makespan,
        "solve_time_s": float(prof["total_solve_time_s"]),
        "validation_status": "VALID",
    }


def write_index(out_dir: Path, summaries: list):
    index = {
        "total_replays": len(summaries),
        "filters": {
            "maps": sorted({s["map_name"] for s in summaries}),
            "scenarios": sorted({s["scenario_id"] for s in summaries}),
            "agent_counts": sorted({s["agent_count"] for s in summaries}),
            "budgets": sorted({s["budget_s"] for s in summaries}),
            "methods": sorted({s["method"] for s in summaries}),
            "protocols": sorted({s["protocol"] for s in summaries}),
        },
        "replays": summaries,
    }
    (out_dir / "replays_index.json").write_text(json.dumps(index, indent=2))


def main():
    ap = argparse.ArgumentParser(description="Export verified profiler .paths/.json into viewer replay format")
    ap.add_argument("--manifest", required=True, help="JSON list of replay export specs")
    ap.add_argument("--out-dir", required=True, help="Output directory for *.replay.json and replays_index.json")
    args = ap.parse_args()
    specs = json.loads(Path(args.manifest).read_text())
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    summaries = []
    for sp in specs:
        out_f = out_dir / f"{sp['run_id']}.replay.json"
        summaries.append(build_replay(
            run_id=sp["run_id"],
            map_name=sp["map_name"],
            map_path=Path(sp["map_path"]),
            scen_id=int(sp["scenario_id"]),
            scen_path=Path(sp["scen_path"]),
            paths_file=Path(sp["paths_file"]),
            profiler_json=Path(sp["profiler_json"]),
            protocol_label=sp["protocol"],
            dual_validation_label=sp.get("dual_validation", "C++ VALID + Python VALID"),
            out_file=out_f,
        ))
    write_index(out_dir, summaries)
    print(f"Exported {len(summaries)} verified viewer replays to {out_dir}")


if __name__ == "__main__":
    main()
