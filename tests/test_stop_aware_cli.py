#!/usr/bin/env python3
"""
End-to-end CLI tests for Interruption-Aware Resumption (STOP_AWARE_RESUME),
STALL_ONLY_RESUME, STOP_AWARE_NO_COOLDOWN, STOP_AWARE_DISCARD_ON_CHANGE,
STOP_AWARE_ADAPTIVE_K, ADAPTIVE_K_ONLY, event trace export (--dump-events),
and dual C++ + pure-Python independent validation.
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
    raise AssertionError(f"Missing binary {name}; set RBL_BUILD_DIR")


class TestStopAwareCLI(unittest.TestCase):
    def setUp(self):
        self.profiler = find_binary("rbl_profile_partial_acceptance")
        self.validator = find_binary("rbl_validate")
        self.map_path = REPO_ROOT / "data" / "validation" / "maps" / "warehouse-10-20-10-2-2.map"
        self.scen_path = REPO_ROOT / "data" / "validation" / "scenarios" / "warehouse-10-20-10-2-2-random-1.scen"

    def _run_policy(self, tmp: Path, policy: str, extra=None):
        out_json = tmp / f"{policy}.json"
        out_paths = tmp / f"{policy}.paths"
        cmd = [
            str(self.profiler),
            "--map", str(self.map_path),
            "--scen", str(self.scen_path),
            "--agents", "50",
            "--budget", "0.25",
            "--slice", "0.005",
            "--slice-mode", "combined",
            "-k", "8",
            "--seed", "0",
            "--policy", policy,
            "--dump-final-paths", str(out_paths),
            "--output", str(out_json),
        ] + (extra or [])
        p = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, f"{policy} failed: {p.stderr}\n{p.stdout}")
        data = json.loads(out_json.read_text())
        cpp_res = validate_plan_file(
            self.map_path, self.scen_path, 50, out_paths,
            reported_cost=data["final_cost"], coords_xy=False,
            validator_bin=self.validator,
        )
        self.assertTrue(cpp_res["is_valid"], f"C++ validator failed for {policy}: {cpp_res}")
        py_res = independent_paths.validate_files(
            self.map_path, self.scen_path, 50, out_paths,
            coords_xy=False, reported_cost=data["final_cost"],
        )
        self.assertEqual(py_res["status"], "VALID", f"Pure-Python validator failed for {policy}: {py_res}")
        self.assertEqual(cpp_res["independent_sum_of_costs"], py_res["independent_sum_of_costs"])
        self.assertEqual(data["cost_at_deadline"], data["final_cost"])
        return data

    def test_all_new_policies_dual_validate_and_emit_iar_telemetry(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            for pol in [
                "STALL_ONLY_RESUME",
                "REASON_BLIND_DEFER",
                "STOP_AWARE_RESUME",
                "STOP_AWARE_NO_COOLDOWN",
                "STOP_AWARE_DISCARD_ON_CHANGE",
                "STOP_AWARE_ADAPTIVE_K",
                "ADAPTIVE_K_ONLY",
            ]:
                data = self._run_policy(tmp, pol)
                self.assertIn("iar_telemetry", data)
                self.assertIn("peak_checkpoint_memory_bytes", data)
                self.assertIn("makespan", data)
                self.assertTrue(data["deadline_matches_final_plan"])
                self.assertEqual(len(data["deadline_plan_fnv64"]), 16)
                self.assertIn("reason_aware_divergent_decisions", data["iar_telemetry"])
                self.assertIn("stage2_retained_committed", data["iar_telemetry"])
                self.assertGreater(data["makespan"], 0)
                self.assertGreater(data["peak_checkpoint_memory_bytes"], 0)

    def test_balance_selectors_dual_validate(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            for sel in ["balance", "balance_bilevel"]:
                data = self._run_policy(tmp, "STOP_AWARE_RESUME", ["--selector", sel])
                self.assertEqual(data["selector"], sel)
                self.assertIn("balance_selector", data)
                self.assertGreater(data["balance_selector"]["total_selections"], 0)
                self.assertTrue(data["deadline_matches_final_plan"])

    def test_event_trace_dump_and_live_deferrals(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            ev_path = tmp / "events.json"
            data = self._run_policy(tmp, "STOP_AWARE_RESUME", ["--dump-events", str(ev_path)])
            self.assertTrue(ev_path.is_file())
            evs = json.loads(ev_path.read_text())
            self.assertGreater(len(evs), 0)
            self.assertIn("stop_reason", evs[0])
            self.assertIn("deterministic_repeat_risk", evs[0])
            self.assertGreater(data["iar_telemetry"]["checkpoints_deferred"], 0)


if __name__ == "__main__":
    unittest.main()
