# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4278 (PLAN-027 step 11 lane A, edge part): Pull on an edge of a PartDesign Body was always "no change".

DIRECT.PULL.EDGE_ROUND on a Body adds a PartDesign Fillet on its tip, and the Body then shows that Fillet. The
no-change rule (D20) compared the Body's shape with the created Fillet's, the same shape, so every edge pull on a
Body (REPRO-4277-4278 case3edge, PD_box's chamfer edge) was undone and its preview drew the body unchanged.
Plain CPython.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.facade.dispatch import Facade  # noqa: E402
from foamcad.facade.envelope import EntityRef  # noqa: E402


class _Shape(SimpleNamespace):
    def isNull(self):
        return False


def _shape(volume, faces, edges):
    box = SimpleNamespace(XMin=0.0, YMin=0.0, ZMin=0.0, XMax=40.0, YMax=30.0, ZMax=20.0, DiagonalLength=55.0)
    return _Shape(Faces=[1] * faces, Edges=[1] * edges, Volume=volume, Area=5200.0, BoundBox=box, Placement=(0, 0),
                  Vertexes=[])


class PartDesignRoundIsAChange(unittest.TestCase):
    def setUp(self):
        self.before = _shape(23940.0, 7, 15)                 # PD_box: Box + Chamfer
        rounded = _shape(23939.3546, 8, 18)                  # + Fillet r 1 on the chamfer edge
        self.body = SimpleNamespace(Name="PD_box", Label="PD_box", Shape=rounded)
        self.fillet = SimpleNamespace(Name="Fillet", Label="Fillet", Shape=rounded,
                                      getParentGeoFeatureGroup=lambda: self.body)
        objects = {"PD_box": self.body, "Fillet": self.fillet}
        self.fake = SimpleNamespace(_document=SimpleNamespace(getObject=objects.get))
        self.ctx = SimpleNamespace(
            command=SimpleNamespace(command_id="DIRECT.PULL.EDGE_ROUND",
                                    params={"base": "PD_box", "edges": [9], "radius": 1.0}),
            created=[EntityRef("object", "Fillet")], modified=[EntityRef("object", "PD_box")], deleted=[])

    def test_a_fillet_on_the_body_is_a_change(self):
        before = SimpleNamespace(get=lambda name: self.before if name == "PD_box" else None)
        self.assertEqual(Facade._noop_rule(self.fake, self.ctx, before), "")

    def test_a_feature_that_left_the_body_as_it_was_is_still_no_change(self):
        same = SimpleNamespace(get=lambda name: self.body.Shape if name == "PD_box" else None)
        self.assertIn("No change", Facade._noop_rule(self.fake, self.ctx, same))

    def test_a_created_body_outside_a_group_is_judged_as_before(self):
        # a Part feature (no group): the base against the new object, as before
        self.fillet.getParentGeoFeatureGroup = lambda: None
        self.fillet.Shape = self.body.Shape
        before = SimpleNamespace(get=lambda name: self.before)
        self.assertIn("No change", Facade._noop_rule(self.fake, self.ctx, before))


if __name__ == "__main__":
    unittest.main()
