# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 NS3, BUG-3637 / 3845 / 3870: a dimension edit that breaks a dependent feature is refused, not committed.

CAD.SKETCH.CONSTRAINT.SET and CAD.FEATURE.SET recompute once themselves (to re-attach fillet edges) before the
common `_recompute` check. That check takes the objects broken *before* the command from the document as it is
then, so whatever the edit had just broken (the M5 revolution "Wire is not closed", an M6 fillet "Invalid edge
link", the M11 Hole sketch "subshape not found") counted as broken before it: the edit committed with the Body
stale. Both handlers now take the broken set before the edit and check against it after their own recompute
(plain CPython; fails on 9c2efcde80).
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

from foamcad.cad import features, handlers, sketch_datum, sketch_edit  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.param import handlers as param  # noqa: E402


class _Obj(types.SimpleNamespace):
    def isValid(self):  # noqa: N802 - FreeCAD's name
        return "Invalid" not in self.State


def _doc(*objects):
    doc = types.SimpleNamespace(Objects=list(objects), recompute=mock.Mock())
    doc.getObject = lambda name: next((o for o in doc.Objects if o.Name == name), None)
    return doc


def _ctx(doc, command_id, **params):
    return types.SimpleNamespace(document=doc, modified=[], warnings=[], artifacts=[], regions=None,
                                 command=types.SimpleNamespace(command_id=command_id, params=params))


_QUIET = (mock.patch.object(handlers, "_failure_detail", side_effect=lambda o: f"{o.Name}: broken"),
          mock.patch.object(handlers, "_diagnosis", return_value={}),
          mock.patch.object(handlers, "_loft_faults", return_value={}))


class HonestCommit(unittest.TestCase):
    def setUp(self):
        for patch in _QUIET:
            patch.start()
            self.addCleanup(patch.stop)

    def test_constraint_set_refuses_an_edit_that_opens_the_revolve_profile(self):
        revolution = _Obj(Name="Revolution", State=[])
        fillet = _Obj(Name="Fillet", State=[])
        constraint = types.SimpleNamespace(Type="DistanceX", Driving=True, Value=60.0, Name="")
        sketch = _Obj(Name="Sketch", State=[], TypeId="Sketcher::SketchObject", Constraints=[constraint],
                      addGeometry=lambda *a: None)
        doc = _doc(sketch, revolution, fillet)
        doc.recompute.side_effect = lambda: revolution.State.append("Invalid")
        ctx = _ctx(doc, "CAD.SKETCH.CONSTRAINT.SET", sketch="Sketch", constraint=0, value=Quantity(65.0, "mm"))
        with mock.patch.object(sketch_edit, "_object", return_value=sketch), \
                mock.patch.object(param, "_dressup_snapshot", return_value={"Fillet": ("Revolution", [], None)}), \
                mock.patch.object(param, "_follow_dressup_edges", return_value=[]), \
                mock.patch.object(sketch_datum, "set_datum", side_effect=lambda s, i, v: v), \
                mock.patch.object(sketch_datum, "datum_scale", return_value=1.0), \
                mock.patch.object(sketch_edit, "_finish") as finish:
            with self.assertRaises(GeometryError) as caught:
                sketch_edit.constraint_set_value(ctx)
        self.assertIn("Revolution", str(caught.exception))
        finish.assert_not_called()

    def test_constraint_set_still_commits_when_nothing_new_broke(self):
        old_break = _Obj(Name="Old", State=["Invalid"])
        constraint = types.SimpleNamespace(Type="Distance", Driving=True, Value=9.0, Name="")
        sketch = _Obj(Name="Sketch001", State=[], TypeId="Sketcher::SketchObject", Constraints=[constraint],
                      addGeometry=lambda *a: None)
        doc = _doc(sketch, old_break)
        ctx = _ctx(doc, "CAD.SKETCH.CONSTRAINT.SET", sketch="Sketch001", constraint=0, value=Quantity(11.0, "mm"))
        with mock.patch.object(sketch_edit, "_object", return_value=sketch), \
                mock.patch.object(param, "_dressup_snapshot", return_value={"Fillet": ("Pad", [], None)}), \
                mock.patch.object(param, "_follow_dressup_edges", return_value=[]), \
                mock.patch.object(sketch_datum, "set_datum", side_effect=lambda s, i, v: v), \
                mock.patch.object(sketch_datum, "datum_scale", return_value=1.0), \
                mock.patch.object(sketch_edit, "_finish") as finish:
            sketch_edit.constraint_set_value(ctx)
        finish.assert_called_once()

    def test_feature_set_refuses_an_edit_that_loses_the_hole_sketch_face(self):
        fillet = _Obj(Name="Fillet", State=[])
        hole_sketch = _Obj(Name="HoleSketch", State=[])
        pad = _Obj(Name="Pad002", State=[], InListRecursive=[hole_sketch, fillet])
        doc = _doc(pad, hole_sketch, fillet)
        doc.recompute.side_effect = lambda: hole_sketch.State.append("Invalid")
        ctx = _ctx(doc, "CAD.FEATURE.SET")
        with mock.patch.object(param, "_dressup_snapshot", return_value={"Fillet": ("Pad002", ["Edge1"], None)}), \
                mock.patch.object(param, "_follow_dressup_edges", return_value=[]):
            snapshot = features._dressup_before(ctx, pad)
            already = handlers.invalid_names(doc)
            with self.assertRaises(GeometryError) as caught:
                features._dressup_after(ctx, pad, snapshot, already)
        self.assertIn("HoleSketch", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
