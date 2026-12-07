# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, BUG-3943: a sketch on a face of a turned PartDesign Body lay on the world XY plane (plain CPython).

The GUI pick of a Body face gives its tip feature (the Pad). The Pad's shape is in the Body's frame, so the sketch,
attached to the Pad's face from outside the Body, sat where the face would be in an unmoved Body. It now attaches to
the same face of the Body. Fails on e6aba94bbe (no body_of_tip, the sketch kept the Pad as support).
Headless check on fixtures/bodies.foamcad (FoamCADCmd): support K03_extrude_tilt_pad Face6 gave a sketch at
Pos (200,200,20) with no rotation; it now matches support Body002 Face6, Pos (-19.95,23.80,34.40) YPR (0,30,30).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
if str(_MODULE) not in sys.path:
    sys.path.insert(0, str(_MODULE))

from foamcad.cad.linked_edit import body_of_tip  # noqa: E402


class _Obj:
    def __init__(self, type_id, parent=None):
        self.TypeId, self.parent = type_id, parent

    def getParentGeoFeatureGroup(self):
        return self.parent


class BodyOfTip(unittest.TestCase):
    def test_the_tip_gives_its_body(self):
        body = _Obj("PartDesign::Body")
        pad = _Obj("PartDesign::Pad", body)
        body.Tip = pad
        self.assertIs(body_of_tip(pad), body)

    def test_others_give_none(self):
        body = _Obj("PartDesign::Body")
        pad, pocket = _Obj("PartDesign::Pad", body), _Obj("PartDesign::Pocket", body)
        body.Tip = pocket
        self.assertIsNone(body_of_tip(pad))  # not the tip: its faces are not the Body's
        self.assertIsNone(body_of_tip(body))
        self.assertIsNone(body_of_tip(_Obj("Part::Box")))

    def test_sketch_create_attaches_to_the_body(self):
        text = (_MODULE / "foamcad" / "cad" / "handlers.py").read_text(encoding="utf-8")
        i = text.index("base_object, face_index = _sketch_support(ctx)")
        block = text[i:text.index("else:", i)]
        self.assertIn("base_object = body_of_tip(base_object) or base_object", block)
        self.assertIn("not params.get(\"context_host\")", block)


if __name__ == "__main__":
    unittest.main()
