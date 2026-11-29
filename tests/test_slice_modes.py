#!/usr/bin/env python3
"""
Tests for v2 slice enforcement modes (combined, timer / --clock-only-slice, expansion),
explicit stop-reason counters, checkpoint save/update counters, and dual validation
(C++ rbl_validate + independent pure-Python scripts/independent_paths.py).
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import independent_paths
from safe_validator import validate_plan_file


def find_binary(name: str) -> Path:
    candidates = []
    if os.environ.get("RBL_BUILD_DIR"):
        candidates.append(Path(os.environ["RBL_BUILD_DIR"]) / name)
    candidates.extend([
        REPO_ROOT / "build" / "reconcile_release" / name,
        REPO_ROOT / "build" / "release" / name,
    ])
    for c in candidates:
        if c.exists():
            return c
    raise AssertionError(f"Could not find compiled binary {name}; set RBL_BUILD_DIR")


class TestSliceModesAndDualValidation(unittest.TestCase):
    def setUp(self):
        self.profiler = find_binary("rbl_profile_partial_acceptance")
        self.validator = find_binary("rbl_validate")
        self.map_path = REPO_ROOT / "data" / "sample" / "random-32-32-20.map"
        self.scen_path = REPO_ROOT / "data" / "sample" / "random-32-32-20-random-1.scen"
        self.assertTrue(self.map_path.exists())
        self.assertTrue(self.scen_path.exists())

    def _run_profiler(self, tmp: Path, extra_args):
        out_json = tmp / "run.json"
        out_paths = tmp / "final.paths"
        cmd = [
            str(self.profiler),
            "--map", str(self.map_path),
            "--scen", str(self.scen_path),
            "--agents", "30",
            "--budget", "0.25",
            "--slice", "0.002",
            "--neighborhood-size", "8",
            "--seed", "0",
            "--policy", "RESUMPTION_NO_PA",
            "--dump-final-paths", str(out_paths),
            "--output", str(out_json),
        ] + extra_args
        p = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, f"Profiler failed: {p.stderr}\n{p.stdout}")
        data = json.loads(out_json.read_text())
        # Dual validation: C++ rbl_validate + pure-Python independent_paths
        cpp_res = validate_plan_file(
            self.map_path, self.scen_path, 30, out_paths,
            reported_cost=data["final_cost"], coords_xy=False,
            validator_bin=self.validator,
        )
        self.assertTrue(cpp_res["is_valid"], f"C++ validator failed: {cpp_res}")
        py_res = independent_paths.validate_files(
            self.map_path, self.scen_path, 30, out_paths,
            coords_xy=False, reported_cost=data["final_cost"],
        )
        self.assertEqual(py_res["status"], "VALID", f"Pure-Python validator failed: {py_res}")
        self.assertEqual(cpp_res["independent_sum_of_costs"], py_res["independent_sum_of_costs"])
        return data

    def test_timer_only_mode_disables_expansion_cap(self):
        with tempfile.TemporaryDirectory() as d:
            data = self._run_profiler(Path(d), ["--slice-mode", "timer"])
            self.assertEqual(data["slice_mode"], "timer")
            self.assertIsNone(data["configured_expansion_cap"])
            self.assertEqual(data["stopped_expansion_cap"], 0)
            self.assertTrue(data["plan_valid"])

    def test_clock_only_alias_sets_timer_mode(self):
        with tempfile.TemporaryDirectory() as d:
            data = self._run_profiler(Path(d), ["--clock-only-slice"])
            self.assertEqual(data["slice_mode"], "timer")
            self.assertIsNone(data["configured_expansion_cap"])
            self.assertEqual(data["stopped_expansion_cap"], 0)

    def test_expansion_only_mode_disables_clock_slice_and_tracks_saves(self):
        with tempfile.TemporaryDirectory() as d:
            data = self._run_profiler(Path(d), ["--slice-mode", "expansion", "--expansion-cap", "120"])
            self.assertEqual(data["slice_mode"], "expansion")
            self.assertEqual(data["configured_expansion_cap"], 120)
            self.assertEqual(data["stopped_clock_slice"], 0)
            self.assertGreater(data["stopped_expansion_cap"], 0)
            self.assertGreater(data["checkpoints_saved"], 0)
            self.assertGreater(data["resumed_actions_count"], 0)

    def test_combined_mode_default(self):
        with tempfile.TemporaryDirectory() as d:
            data = self._run_profiler(Path(d), ["--slice-mode", "combined"])
            self.assertEqual(data["slice_mode"], "combined")
            self.assertEqual(data["configured_expansion_cap"], 200)
            self.assertTrue(data["plan_valid"])

    def test_invalid_slice_mode_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.run([
                str(self.profiler),
                "--map", str(self.map_path),
                "--scen", str(self.scen_path),
                "--agents", "10",
                "--slice-mode", "not_a_mode",
                "--output", str(Path(d) / "x.json"),
            ], capture_output=True, text=True)
            self.assertEqual(p.returncode, 2)


if __name__ == "__main__":
    unittest.main()
