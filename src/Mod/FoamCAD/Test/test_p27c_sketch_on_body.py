# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, BUG-3616: a sketch on a Body's face keeps following that face when it is padded.

Pad of a sketch made on a face of a PartDesign Body made a new empty Body (body_for did not look at the sketch's
support), and moving the sketch into a Body dropped its attachment: "Sketch001 was attached outside Body; it is now
fixed in place inside the Body and no longer follows Pad". The pad now goes into the Body the sketch rests on, and
the sketch follows the same face of the Body's tip, with an offset that keeps it where it was (headless on
bodies.foamcad K03_extrude and K03_extrude_tilt: +180 mm3 on the face, no warning). Plain CPython; fails on
21d7f747c2.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from foamcad.cad import partdesign  # noqa: E402


class _Shift:
    """A translation along X, enough for the placement algebra here."""

    def __init__(self, x=0.0):
        self.x = float(x)

    def inverse(self):
        return _Shift(-self.x)

    def multiply(self, other):
        return _Shift(self.x + other.x)


def _body():
    body = types.SimpleNamespace(TypeId="PartDesign::Body", Name="Body", BaseFeature=None, Placement=_Shift(0),
                                 Group=[], InList=[], getParentGeoFeatureGroup=lambda: None)
    tip = types.SimpleNamespace(TypeId="PartDesign::Pad", Name="Pad", InList=[], getParentGeoFeatureGroup=lambda: body)
    body.Tip = tip
    body.addObject = lambda obj: setattr(obj, "parent", body)
    return body, tip


def _sketch(support, where=230.0):
    sketch = types.SimpleNamespace(TypeId="Sketcher::SketchObject", Name="Sketch", InList=[], MapMode="FlatFace",
                                   AttachmentSupport=support, AttachmentOffset=None, Placement=_Shift(where),
                                   parent=None)
    sketch.getParentGeoFeatureGroup = lambda: sketch.parent
    sketch.getGlobalPlacement = lambda: sketch.Placement

    def position_by_support():  # the tip's face puts the sketch origin at x = 200, then the offset
        sketch.Placement = _Shift(200.0).multiply(sketch.AttachmentOffset)
    sketch.positionBySupport = position_by_support
    return sketch


class SketchOnBody(unittest.TestCase):
    def test_the_pad_goes_into_the_body_the_sketch_rests_on(self):
        body, _tip = _body()
        sketch = _sketch([(body, ("Face6",))])
        self.assertIs(partdesign._attached_body(sketch), body)
        sketch.MapMode = "Deactivated"
        self.assertIsNone(partdesign._attached_body(sketch))

    def test_the_sketch_follows_the_tip_face_where_it_was(self):
        body, tip = _body()
        sketch = _sketch([(body, ("Face6",))])
        ctx = types.SimpleNamespace(warnings=[], modified=[], command=types.SimpleNamespace(command_id="CAD.PAD"))
        with mock.patch("foamcad.cad.handlers._foamcad",
                        return_value=types.SimpleNamespace(Placement=lambda: _Shift(0))):
            partdesign.adopt_profile(ctx, body, sketch)
        self.assertEqual(sketch.AttachmentSupport, [(tip, ("Face6",))])
        self.assertEqual(sketch.MapMode, "FlatFace")
        self.assertEqual(sketch.Placement.x, 230.0)
        self.assertEqual(ctx.warnings, [])


if __name__ == "__main__":
    unittest.main()
