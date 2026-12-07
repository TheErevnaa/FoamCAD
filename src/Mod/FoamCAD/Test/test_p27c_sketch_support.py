# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, BUG-3825 / BUG-3810: a sketch on a body face does not take the body out of the model.

A sketch links its support (AttachmentSupport) and projected edges. `_consumes` counted every link of a feature
without a record as consuming, so after New Sketch or Project Curve on K01_box the inventory listed the body as not
top level (headless: CAD.SKETCH.CREATE on K01_box Face6 removed K01_box from the top level), and CAD.DELETE with
operands would have taken the body along with the sketch (plain CPython; fails on fe6aa80c1e).
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.facade.dispatch import _consumes, iter_top_level_objects  # noqa: E402


def _obj(name, kinds, in_list=()):
    return types.SimpleNamespace(Name=name, TypeId=kinds[0], InList=list(in_list), PropertiesList=[],
                                 Visibility=True, isDerivedFrom=lambda kind: kind in kinds)


class SketchSupport(unittest.TestCase):
    def test_a_sketch_does_not_consume_its_support(self):
        sketch = _obj("Sketch", ("Sketcher::SketchObject", "Part::Part2DObject", "Part::Feature"))
        box = _obj("K01_box", ("Part::Box", "Part::Feature"), [sketch])
        self.assertFalse(_consumes(sketch, box))
        doc = types.SimpleNamespace(Objects=[box, sketch])
        self.assertEqual([o.Name for o in iter_top_level_objects(doc)], ["K01_box", "Sketch"])

    def test_a_feature_still_consumes_its_operand(self):
        cut = _obj("Cut", ("Part::Cut", "Part::Feature"))
        box = _obj("K01_box", ("Part::Box", "Part::Feature"), [cut])
        self.assertTrue(_consumes(cut, box))


if __name__ == "__main__":
    unittest.main()
