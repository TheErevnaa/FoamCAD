# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 CHK3: run_checks gives the unit suite and the native modules room for their measured time (BUG-4007).

The 1c0a7f836c full run hit the 1800 s cap of both stages (units TIMEOUT; native 84/97 modules, 13 never ran) while
the unit suite takes 1008 s alone on a full checkout and the native modules took 1554 s on 074ce3c760: under 1.2x
headroom on a shared machine. Plain CPython.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

DIST = Path(__file__).resolve().parents[1] / "Distribution"
sys.path.insert(0, str(DIST))

import run_checks  # noqa: E402

UNITS_ALONE_S = 1008  # 12989 tests, MERGE4/suite2-9ddbe34e85.log
NATIVE_ALONE_S = 1554  # 97 modules, 941 tests, release-evidence-partial-20261122-191913.json


class StageBudgets(unittest.TestCase):
    def test_each_stage_has_twice_its_measured_time(self):
        self.assertGreaterEqual(run_checks.UNITS_TIMEOUT, 2 * UNITS_ALONE_S)
        self.assertGreaterEqual(run_checks.NATIVE_TIMEOUT, 2 * NATIVE_ALONE_S)

    def test_the_command_line_defaults_are_those_budgets(self):
        source = (DIST / "run_checks.py").read_text(encoding="utf-8")
        self.assertIn('"--units-timeout", type=int, default=UNITS_TIMEOUT', source)
        self.assertIn('"--native-timeout", type=int, default=NATIVE_TIMEOUT', source)


if __name__ == "__main__":
    unittest.main()
