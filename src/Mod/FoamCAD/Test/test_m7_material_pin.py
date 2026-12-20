# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 D-B091-6: the ops that paint a library colour run in process, so undo removes the colour (plain CPython)."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from foamcad.facade.envelope import ExecutionMode  # noqa: E402
from foamcad.sched import scheduler as sched  # noqa: E402


class MaterialPinTest(unittest.TestCase):
    def test_material_ops_are_pinned(self):
        s = object.__new__(sched.Scheduler)
        s._is_instant = lambda _id: False
        for cid in ("CAD.MATERIAL.SET", "CAD.PART.PROPERTIES.SET"):
            command = types.SimpleNamespace(command_id=cid, mode=ExecutionMode.EXECUTE)
            self.assertEqual(s.classify(command), "pinned", cid)


if __name__ == "__main__":
    unittest.main()
