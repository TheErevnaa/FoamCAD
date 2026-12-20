# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 D-B090-4: QUERY.CAPABILITIES names the facade's operating mode, not the default Standard (plain CPython)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from foamcad.capability.modes import BuildProfile, OperatingMode, resolve  # noqa: E402
from foamcad.query import handlers  # noqa: E402


class QueryModeTest(unittest.TestCase):
    def test_the_facade_policy_reaches_the_read_models(self):
        policy = resolve(BuildProfile.STANDARD, OperatingMode.ADVANCED)
        queries = handlers.query_facade(SimpleNamespace(_policy=policy), register=False)
        self.assertEqual(queries.models._policy.mode, OperatingMode.ADVANCED)

    def test_no_facade_policy_keeps_the_default(self):
        queries = handlers.query_facade(SimpleNamespace(), register=False)
        self.assertEqual(queries.models._policy.mode, OperatingMode.STANDARD)


if __name__ == "__main__":
    unittest.main()
