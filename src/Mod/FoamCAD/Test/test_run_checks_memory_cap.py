"""BUG-3996: run_checks caps each check's commit and stops cleanly when the machine runs out of it.

On 2026-11-24 the full run exhausted the machine's ~148 GB commit limit. Nothing bounded one check's
memory, nothing recorded any check's peak, and after the machine ran dry every later check "failed"
with paging-file errors until Popen itself raised WinError 1455 and the runner died.
"""

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("run_checks_memcap", MODULE / "Distribution" / "run_checks.py")
run_checks = importlib.util.module_from_spec(_SPEC)
with patch.dict(os.environ):  # BUG-2452: run_checks sets FOAMCAD_VERIFY_INCREMENTAL as it imports
    _SPEC.loader.exec_module(run_checks)

MiB = 2 ** 20
PROV = {"source_revision": "x", "source_revision_short": "x", "branch": "b", "dirty": False}


class MemoryCapTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "job memory limits are Windows job objects")
    def test_a_tree_past_its_cap_is_refused_measured_and_named(self):
        # A child that tries to commit 1 GiB inside a 256 MiB cap: the kernel refuses it.
        argv = [sys.executable, "-c", "b = bytearray(1024 * 1024 * 1024); print('allocated')"]
        proc, notes = run_checks.run_tree(argv, dict(os.environ), timeout=120, step=0.5,
                                          memory_bytes=256 * MiB)
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("allocated", proc.stdout)
        self.assertIn("MemoryError", proc.stderr)
        self.assertIsNotNone(proc.peak_memory)
        self.assertGreaterEqual(proc.peak_memory, 0.95 * 256 * MiB)
        self.assertTrue(any(n.startswith("memory cap:") for n in notes), notes)

    def test_an_uncapped_small_tree_reports_its_peak_and_no_note(self):
        proc, notes = run_checks.run_tree([sys.executable, "-c", "print('ok')"], dict(os.environ),
                                          timeout=120, step=0.5, memory_bytes=1024 * MiB)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(notes, [])
        if os.name == "nt":
            self.assertGreater(proc.peak_memory, 0)


class CommitFloorTests(unittest.TestCase):
    def test_floor_refusal(self):
        GiB = 2 ** 30
        self.assertEqual(run_checks.commit_floor_refusal(None, 8), "")       # unreadable: never refuse
        self.assertEqual(run_checks.commit_floor_refusal(20 * GiB, 8), "")
        self.assertEqual(run_checks.commit_floor_refusal(1 * GiB, 0), "")    # floor off
        self.assertIn("below the 8 GiB floor", run_checks.commit_floor_refusal(1 * GiB, 8))

    def test_free_commit_is_read_on_windows(self):
        free = run_checks.free_commit_bytes()
        if os.name == "nt":
            self.assertGreater(free, 0)
        else:
            self.assertIsNone(free)

    def _main(self, **patches):
        with tempfile.TemporaryDirectory() as temporary:
            out = Path(temporary) / "evidence.json"
            with patch.object(run_checks, "find_foamcadcmd", return_value=Path("FoamCADCmd.exe")), \
                    patch.object(run_checks, "find_pixi_env", return_value=None), \
                    patch.object(run_checks, "build_env", return_value={}), \
                    patch.object(run_checks, "provenance", return_value=PROV), \
                    patch.object(run_checks, "run_units") as units, \
                    patch.object(run_checks, "run_native") as native, \
                    patch.multiple(run_checks, **patches), contextlib.redirect_stdout(io.TextIOWrapper(io.BytesIO(), encoding="utf-8")):
                rc = run_checks.main(["--filter", "_check.py", "--skip-build-check", "--json", str(out)])
                units.assert_not_called()
                native.assert_not_called()
            return rc, json.loads(out.read_text(encoding="utf-8"))

    def test_low_commit_stops_the_run_before_the_next_check(self):
        def never(*_a, **_k):
            raise AssertionError("a check started on a machine out of commit")
        rc, evidence = self._main(free_commit_bytes=lambda: 2 ** 30, run_check=never)
        self.assertEqual(rc, 1)
        self.assertFalse(evidence["overall_ok"])
        self.assertIn("below the", evidence["machine_abort"])
        self.assertEqual(len(evidence["checks"]), 1)
        self.assertGreater(len(evidence["checks"][0]["not_run"]), 1)
        self.assertTrue(any("machine abort" in r for r in evidence["baseline_refusals"]))

    def test_a_child_that_cannot_start_ends_the_run_instead_of_crashing_it(self):
        def no_commit(*_a, **_k):
            raise OSError(22, "The paging file is too small for this operation to complete", None, 1455)
        rc, evidence = self._main(free_commit_bytes=lambda: None, run_check=no_commit)
        self.assertEqual(rc, 1)
        self.assertIn("could not start the check", evidence["machine_abort"])


if __name__ == "__main__":
    unittest.main()
