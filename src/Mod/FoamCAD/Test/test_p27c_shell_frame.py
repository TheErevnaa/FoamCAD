# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, BUG-3714: Shell of K07_fused Face3 differed with the body's orientation (plain CPython).

Part::Thickness fails on K07 (a box fused with a cylinder), so the shell falls back to a closed offset built from
the fuse's operands (boolean tree). K07_fused_r90 / _tilt hold their turn in the MultiFuse's own Placement, not in
the operands, and the rebuilt core did not take it: headless on fixtures/bodies.foamcad DIRECT.SHELL gave 8620.61
aligned, 11171.26 r90 and a refusal on tilt. With the node placed like the boolean it rebuilds, all three give
8620.61. Fails on e6aba94bbe (the node kept the identity).
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

_MODULE = Path(__file__).resolve().parents[1]
if str(_MODULE) not in sys.path:
    sys.path.insert(0, str(_MODULE))

from foamcad.cad import closed_shell  # noqa: E402


class _Doc:
    def __init__(self):
        self.made = []

    def addObject(self, type_id, name):
        obj = types.SimpleNamespace(TypeId=type_id, Name=name, Placement="identity")
        self.made.append(obj)
        return obj


class BooleanTreeFrame(unittest.TestCase):
    def test_the_rebuilt_fuse_and_cut_take_the_booleans_placement(self):
        a = types.SimpleNamespace(TypeId="Part::Box", Name="A", Placement="a")
        b = types.SimpleNamespace(TypeId="Part::Cylinder", Name="B", Placement="b")
        fuse = types.SimpleNamespace(TypeId="Part::MultiFuse", Name="K07", Shapes=[a, b], Placement="turned")
        cut = types.SimpleNamespace(TypeId="Part::Cut", Name="C", Base=fuse, Tool=b, Placement="cut-pose")
        doc = _Doc()
        with patch.object(closed_shell, "_attempt", return_value=None), \
                patch.object(closed_shell.OperandFuse, "setup", lambda *a, **k: None):
            node = closed_shell._tree(doc, cut, -2.0, "Shell_Closed", [], lambda o: None)
        self.assertEqual(node.Placement, "cut-pose")
        self.assertEqual(node.Base.Placement, "turned")
        self.assertEqual([o.Placement for o in doc.made if o.TypeId == "Part::Offset"], ["identity"] * 3)


if __name__ == "__main__":
    unittest.main()
