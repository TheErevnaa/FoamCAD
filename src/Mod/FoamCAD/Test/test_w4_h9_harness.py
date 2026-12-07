# SPDX-License-Identifier: LGPL-2.1-or-later
"""W4 H-9 harness items, plain CPython: BUG-1741 (native stack default) and BUG-1752 (sliced sessions)."""
import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CampaignNativeStack(unittest.TestCase):
    """BUG-1741: every campaign GUI session runs with FOAMCAD_STALL_NATIVE=1 unless the caller says otherwise."""

    def launched_env(self, preset):
        cc = load(MODULE / "Distribution" / "critical_campaign.py", "w4h9_cc")
        seen = []

        def fake_run(cmd, stdout=None, stderr=None, env=None, timeout=None):
            seen.append(dict(env))
            raise SystemExit  # one session is enough

        import tempfile
        args = mock.Mock(out=tempfile.mkdtemp(prefix="w4h9_cc_"), seed=1, actions=5, only=[], session_seconds=10,
                         max_invalid_fraction=0.25, candidate="", skip_build_check=True, max_sessions=1, replay=None)
        environ = {k: v for k, v in os.environ.items() if k != "FOAMCAD_STALL_NATIVE"}
        environ.update(preset)
        with mock.patch.dict(os.environ, environ, clear=True), mock.patch.object(cc.subprocess, "run", fake_run):
            try:
                cc.launch(args)
            except SystemExit:
                pass
        return seen[0]

    def test_default_is_on(self):
        self.assertEqual(self.launched_env({}).get("FOAMCAD_STALL_NATIVE"), "1")

    def test_an_explicit_value_is_kept(self):
        self.assertEqual(self.launched_env({"FOAMCAD_STALL_NATIVE": "0"}).get("FOAMCAD_STALL_NATIVE"), "0")


class DoneFocusSlices(unittest.TestCase):
    """BUG-1752: FOAMCAD_DF_CHUNK=k/n runs contiguous slices that together cover every row exactly once."""

    def test_slices_partition_the_rows(self):
        module = load(MODULE / "Test" / "w3_m1r2_done_focus_gui_check.py", "w4h9_df")
        rows = len(module.ROWS)
        seen, tails = [], []
        for k in (1, 2, 3):
            with mock.patch.dict(os.environ, {"FOAMCAD_DF_CHUNK": "%d/3" % k}):
                wanted, tail = module.chunk()
            seen.extend(sorted(wanted))
            tails.append(tail)
        self.assertEqual(sorted(seen), list(range(rows)))
        self.assertEqual(tails, [False, False, True])

    def test_unset_runs_everything(self):
        module = load(MODULE / "Test" / "w3_m1r2_done_focus_gui_check.py", "w4h9_df2")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FOAMCAD_DF_CHUNK", None)
            wanted, tail = module.chunk()
        self.assertEqual((sorted(wanted), tail), (list(range(len(module.ROWS))), True))


if __name__ == "__main__":
    unittest.main()
