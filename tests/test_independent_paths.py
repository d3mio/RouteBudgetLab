#!/usr/bin/env python3
"""Unit tests for the genuinely independent pure-Python trajectory checker."""
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import independent_paths as ip


SIMPLE_GRID = [
    "....",
    ".@..",
    "....",
]


class TestIndependentPurePythonValidator(unittest.TestCase):
    def test_valid_plan_and_trailing_wait_arrival_cost(self):
        # Agent 0: (0,0)->(1,0)->(2,0) arrives at t=2 (extra wait at goal does not add cost)
        # Agent 1: (0,2)->(1,2)->(2,2)->(3,2) arrives at t=3
        specs = [((0, 0), (2, 0)), ((0, 2), (3, 2))]
        paths = [
            [(0, 0), (1, 0), (2, 0), (2, 0)],
            [(0, 2), (1, 2), (2, 2), (3, 2)],
        ]
        rep = ip.check_plan(4, 3, SIMPLE_GRID, specs, paths, reported_cost=5)
        self.assertEqual(rep["status"], "VALID")
        self.assertEqual(rep["independent_sum_of_costs"], 5)
        self.assertEqual(rep["sum_of_path_lengths"], 6)
        self.assertTrue(rep["cost_matches_independent_arrival"])

    def test_rejects_wall_obstacle(self):
        # (1,1) is '@' wall
        specs = [((0, 1), (2, 1))]
        paths = [[(0, 1), (1, 1), (2, 1)]]
        rep = ip.check_plan(4, 3, SIMPLE_GRID, specs, paths)
        self.assertEqual(rep["status"], "INVALID_PLAN")
        self.assertIn("OBSTACLE", rep["issue_counts"])

    def test_rejects_illegal_diagonal_or_jump_move(self):
        specs = [((0, 0), (2, 2))]
        paths = [[(0, 0), (1, 0), (2, 2)]]
        rep = ip.check_plan(4, 3, SIMPLE_GRID, specs, paths)
        self.assertEqual(rep["status"], "INVALID_PLAN")
        self.assertIn("ILLEGAL_MOVE", rep["issue_counts"])

    def test_rejects_vertex_collision(self):
        specs = [((0, 0), (2, 0)), ((2, 2), (0, 2))]
        paths = [
            [(0, 0), (1, 0), (2, 0)],
            [(2, 2), (1, 0), (0, 2)],  # collides at (1,0) at t=1 (plus illegal jump)
        ]
        rep = ip.check_plan(4, 3, SIMPLE_GRID, specs, paths)
        self.assertEqual(rep["status"], "INVALID_PLAN")
        self.assertIn("VERTEX_COLLISION", rep["issue_counts"])

    def test_rejects_head_on_edge_swap(self):
        specs = [((0, 0), (1, 0)), ((1, 0), (0, 0))]
        paths = [
            [(0, 0), (1, 0)],
            [(1, 0), (0, 0)],
        ]
        rep = ip.check_plan(4, 3, SIMPLE_GRID, specs, paths)
        self.assertEqual(rep["status"], "INVALID_PLAN")
        self.assertIn("EDGE_SWAP", rep["issue_counts"])

    def test_rejects_post_parking_stay_at_goal_collision(self):
        # Agent 0 parks at (2,0) at t=1; Agent 1 passes through (2,0) at t=3
        specs = [((1, 0), (2, 0)), ((0, 0), (3, 0))]
        paths = [
            [(1, 0), (2, 0)],
            [(0, 0), (0, 0), (1, 0), (2, 0), (3, 0)],
        ]
        rep = ip.check_plan(4, 3, SIMPLE_GRID, specs, paths)
        self.assertEqual(rep["status"], "INVALID_PLAN")
        self.assertIn("STAY_AT_GOAL_COLLISION", rep["issue_counts"])

    def test_rejects_wrong_reported_cost(self):
        specs = [((0, 0), (1, 0))]
        paths = [[(0, 0), (1, 0)]]
        rep = ip.check_plan(4, 3, SIMPLE_GRID, specs, paths, reported_cost=99)
        self.assertEqual(rep["status"], "INVALID_PLAN")
        self.assertIn("COST_MISMATCH", rep["issue_counts"])

    def test_validates_checked_in_real_solver_fixture(self):
        real_dir = REPO_ROOT / "tests" / "fixtures" / "real"
        rep = ip.validate_files(
            real_dir / "random-32-32-20.map",
            real_dir / "random-32-32-20-random-1.scen",
            50,
            real_dir / "baseline_50agents_seed0.paths",
            coords_xy=False,
            reported_cost=1147,
        )
        self.assertEqual(rep["status"], "VALID")
        self.assertEqual(rep["independent_sum_of_costs"], 1147)


if __name__ == "__main__":
    unittest.main()
