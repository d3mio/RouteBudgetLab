#!/usr/bin/env python3
"""
independent_paths.py — Genuinely independent pure-Python MAPF plan & cost verifier.

Zero C++ binary calls, zero shared solver code. Parses Moving AI .map, .scen,
and RouteBudget Lab / Moving AI .paths files directly in Python and checks:
  1. Start/goal matching, distinct starts/goals, and passable start/goal cells
  2. Grid bounds and obstacle/wall avoidance at every timestep
  3. Legal 4-connected cardinal or wait moves (Manhattan distance <= 1)
  4. Vertex collisions at every timestep 0..makespan
  5. Opposite-direction (head-on) edge-swap collisions between t and t+1
  6. Stay-at-goal occupancy collisions after any robot reaches/parks at its goal
  7. Authoritative arrival-cost Sum-of-Costs (trailing waits at goal do not add cost)
     and exact match against --reported-cost when supplied.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PASSABLE = {".", "G", "S"}


def parse_map(text: str) -> Tuple[int, int, List[str]]:
    lines = [l.rstrip("\r\n") for l in text.splitlines()]
    if len(lines) < 4 or not lines[0].startswith("type"):
        raise ValueError("Invalid .map header")
    h_tok = lines[1].split()
    w_tok = lines[2].split()
    if len(h_tok) != 2 or h_tok[0] != "height" or len(w_tok) != 2 or w_tok[0] != "width":
        raise ValueError("Invalid height/width lines in .map")
    height, width = int(h_tok[1]), int(w_tok[1])
    if lines[3] != "map" or len(lines) - 4 != height:
        raise ValueError(f"Expected {height} map rows, found {len(lines) - 4}")
    rows = lines[4:]
    for y, row in enumerate(rows):
        if len(row) != width:
            raise ValueError(f"Map row {y} length {len(row)} != {width}")
    return width, height, rows


def parse_scen(text: str, num_agents: int) -> List[Tuple[Tuple[int, int], Tuple[int, int]]]:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines or not lines[0].startswith("version"):
        raise ValueError("Invalid .scen header")
    specs: List[Tuple[Tuple[int, int], Tuple[int, int]]] = []
    for line in lines[1:]:
        parts = line.split()
        if len(parts) != 9:
            raise ValueError(f"Expected 9 columns in .scen, found {len(parts)}")
        sx, sy, gx, gy = int(parts[4]), int(parts[5]), int(parts[6]), int(parts[7])
        specs.append(((sx, sy), (gx, gy)))
        if len(specs) == num_agents:
            break
    if len(specs) < num_agents:
        raise ValueError(f"Scenario has only {len(specs)} agents, requested {num_agents}")
    return specs


def parse_paths(text: str, num_agents: int, coords_xy: bool = False) -> List[List[Tuple[int, int]]]:
    if not text.strip():
        raise ValueError("Path file is empty")
    if not text.endswith("\n"):
        raise ValueError("Path file missing trailing newline (possibly truncated)")
    lines = [l.rstrip("\r\n") for l in text.splitlines() if l.strip()]
    if len(lines) != num_agents:
        raise ValueError(f"Expected {num_agents} agent lines, found {len(lines)}")
    paths: List[List[Tuple[int, int]]] = []
    for expected_id, line in enumerate(lines):
        if not line.startswith("Agent ") or ":" not in line:
            raise ValueError(f"Malformed agent line {expected_id}: {line[:40]}")
        head, body = line.split(":", 1)
        aid = int(head[6:].strip())
        if aid != expected_id:
            raise ValueError(f"Expected Agent {expected_id}, found Agent {aid}")
        tokens = [tok for tok in body.split("->") if tok]
        if not tokens:
            raise ValueError(f"Agent {aid} has empty path")
        agent_path: List[Tuple[int, int]] = []
        for tok in tokens:
            if not (tok.startswith("(") and tok.endswith(")")):
                raise ValueError(f"Malformed coordinate {tok!r} for agent {aid}")
            a_str, b_str = tok[1:-1].split(",", 1)
            a, b = int(a_str), int(b_str)
            # MovingAI internal coordinate convention is (x=col, y=row)
            cell = (a, b) if coords_xy else (b, a)
            agent_path.append(cell)
        paths.append(agent_path)
    return paths


def arrival_cost(path: List[Tuple[int, int]], goal: Tuple[int, int]) -> int:
    last_not_goal = -1
    for t, cell in enumerate(path):
        if cell != goal:
            last_not_goal = t
    return last_not_goal + 1


def check_plan(
    width: int,
    height: int,
    grid_rows: List[str],
    specs: List[Tuple[Tuple[int, int], Tuple[int, int]]],
    paths: List[List[Tuple[int, int]]],
    reported_cost: Optional[int] = None,
) -> Dict[str, object]:
    issues: List[Dict[str, str]] = []
    issue_counts: Dict[str, int] = {}

    def add_issue(code: str, detail: str) -> None:
        issue_counts[code] = issue_counts.get(code, 0) + 1
        if issue_counts[code] <= 5:
            issues.append({"code": code, "detail": detail})

    def in_bounds(x: int, y: int) -> bool:
        return 0 <= x < width and 0 <= y < height

    def is_free(x: int, y: int) -> bool:
        return in_bounds(x, y) and grid_rows[y][x] in PASSABLE

    m = len(specs)
    if len(paths) != m:
        add_issue("AGENT_COUNT", f"paths={len(paths)} != specs={m}")
        return {"status": "INVALID_PLAN", "issues": issues, "issue_counts": issue_counts}

    seen_starts, seen_goals = set(), set()
    for i, (st, gl) in enumerate(specs):
        if not is_free(*st):
            add_issue("START_BLOCKED_OR_OOB", f"agent {i} start {st}")
        if not is_free(*gl):
            add_issue("GOAL_BLOCKED_OR_OOB", f"agent {i} goal {gl}")
        if st in seen_starts:
            add_issue("DUPLICATE_START", f"agent {i} start {st}")
        seen_starts.add(st)
        if gl in seen_goals:
            add_issue("DUPLICATE_GOAL", f"agent {i} goal {gl}")
        seen_goals.add(gl)

    arrivals: List[int] = []
    sum_path_lengths = 0
    makespan = 0
    for i, (p, (st, gl)) in enumerate(zip(paths, specs)):
        if not p:
            add_issue("EMPTY_PATH", f"agent {i}")
            arrivals.append(0)
            continue
        if p[0] != st:
            add_issue("WRONG_START", f"agent {i} starts at {p[0]} != {st}")
        if p[-1] != gl:
            add_issue("GOAL_NOT_REACHED", f"agent {i} ends at {p[-1]} != {gl}")
        for t, (x, y) in enumerate(p):
            if not in_bounds(x, y):
                add_issue("OUT_OF_BOUNDS", f"agent {i} t={t} ({x},{y})")
            elif not is_free(x, y):
                add_issue("OBSTACLE", f"agent {i} t={t} ({x},{y})")
            if t > 0:
                px, py = p[t - 1]
                dist = abs(x - px) + abs(y - py)
                if dist > 1:
                    add_issue("ILLEGAL_MOVE", f"agent {i} t={t-1}->{t} dist={dist}")
        arrivals.append(arrival_cost(p, gl))
        sum_path_lengths += len(p) - 1
        makespan = max(makespan, len(p) - 1)

    # Spatio-temporal conflict scan (0..makespan) with stay-at-goal semantics
    def pos(i: int, t: int) -> Tuple[int, int]:
        p = paths[i]
        return p[t] if t < len(p) else p[-1]

    for t in range(makespan + 1):
        occ: Dict[Tuple[int, int], int] = {}
        for i in range(m):
            c = pos(i, t)
            if c in occ:
                other = occ[c]
                code = "STAY_AT_GOAL_COLLISION" if (t >= arrivals[other] or t >= arrivals[i]) else "VERTEX_COLLISION"
                add_issue(code, f"t={t} cell={c} agents=({other},{i})")
            else:
                occ[c] = i
        if t < makespan:
            for i in range(m):
                u = pos(i, t)
                v = pos(i, t + 1)
                if u == v:
                    continue
                other = occ.get(v)
                if other is not None and other != i and pos(other, t + 1) == u:
                    if i < other:
                        add_issue("EDGE_SWAP", f"t={t}->{t+1} {u}<->{v} agents=({i},{other})")

    soc = sum(arrivals)
    if reported_cost is not None and soc != reported_cost:
        add_issue("COST_MISMATCH", f"reported={reported_cost} != independent_arrival_soc={soc}")

    status = "VALID" if not issue_counts else "INVALID_PLAN"
    report: Dict[str, object] = {
        "status": status,
        "validator": "pure_python_independent_paths",
        "agents": m,
        "independent_sum_of_costs": soc,
        "sum_of_path_lengths": sum_path_lengths,
        "makespan": makespan,
        "issue_counts": issue_counts,
        "issues": issues,
    }
    if reported_cost is not None:
        report["reported_cost"] = reported_cost
        report["cost_matches_independent_arrival"] = (soc == reported_cost)
    return report


def validate_files(
    map_path: str | Path,
    scen_path: str | Path,
    num_agents: int,
    paths_path: str | Path,
    coords_xy: bool = False,
    reported_cost: Optional[int] = None,
) -> Dict[str, object]:
    for label, p in [("map", map_path), ("scen", scen_path), ("paths", paths_path)]:
        if not Path(p).is_file():
            return {"status": "MISSING", "validator": "pure_python_independent_paths", "issues": [{"code": "MISSING", "detail": f"missing {label}: {p}"}]}
    try:
        width, height, grid_rows = parse_map(Path(map_path).read_text(encoding="utf-8"))
        specs = parse_scen(Path(scen_path).read_text(encoding="utf-8"), num_agents)
        paths = parse_paths(Path(paths_path).read_text(encoding="utf-8"), num_agents, coords_xy=coords_xy)
    except Exception as exc:
        return {"status": "MALFORMED", "validator": "pure_python_independent_paths", "issues": [{"code": "MALFORMED", "detail": str(exc)}]}
    return check_plan(width, height, grid_rows, specs, paths, reported_cost=reported_cost)


def main() -> int:
    ap = argparse.ArgumentParser(description="Independent pure-Python MAPF plan validator.")
    ap.add_argument("--map", required=True)
    ap.add_argument("--scen", required=True)
    ap.add_argument("--agents", type=int, required=True)
    ap.add_argument("--paths", required=True)
    ap.add_argument("--coords", choices=["rc", "xy"], default="rc")
    ap.add_argument("--reported-cost", type=int, default=None)
    ap.add_argument("--json", dest="json_out", default=None)
    args = ap.parse_args()

    rep = validate_files(
        args.map, args.scen, args.agents, args.paths,
        coords_xy=(args.coords == "xy"),
        reported_cost=args.reported_cost,
    )
    out = json.dumps(rep)
    print(out)
    if args.json_out:
        Path(args.json_out).write_text(out + "\n", encoding="utf-8")
    return 0 if rep["status"] == "VALID" else 1


if __name__ == "__main__":
    raise SystemExit(main())
