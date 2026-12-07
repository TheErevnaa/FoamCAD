# SPDX-License-Identifier: LGPL-2.1-or-later
"""A2-07 / A4-11: a loose result stores its creating record (Operation + Params) for the feature editor (no FoamCAD)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import replay_feature as rf  # noqa: E402
from foamcad.facade.envelope import EntityRef, Quantity  # noqa: E402
from foamcad.facade.params import DECLARED  # noqa: E402


class FakeObject:
    """Just enough of a document object: dynamic properties, TypeId, Visibility."""

    def __init__(self, name, type_id="Part::Feature", visible=True, props=()):
        self.Name, self.TypeId, self.Visibility = name, type_id, visible
        self.PropertiesList = ["Label", "Shape", *props]
        self.modes = {}

    def addProperty(self, _kind, name, _group, _doc, _attr=0):
        self.PropertiesList.append(name)

    def setEditorMode(self, name, mode):
        self.modes[name] = mode

    def getTypeIdOfProperty(self, _name):
        return "App::PropertyString"


class FakeDoc:
    def __init__(self):
        self.objects = {}

    def add(self, obj):
        self.objects[obj.Name] = obj
        return obj

    def getObject(self, name):
        return self.objects.get(name)


def run(op, params, *made, modifies=()):
    """Run ``op``'s wrapped handler; the inner handler creates ``made`` and modifies ``modifies`` (FakeObjects)."""
    doc = FakeDoc()
    for obj in modifies:
        doc.add(obj)

    def inner(ctx):
        for obj in made:
            ctx.created.append(EntityRef("object", doc.add(obj).Name))
        for obj in modifies:
            ctx.modified.append(EntityRef("object", obj.Name))

    ctx = SimpleNamespace(document=doc, created=[], modified=[],
                          command=SimpleNamespace(command_id=op, params=params))
    rf.recording(op, inner)(ctx)
    return made


def sample(op):
    """Every declared parameter of ``op`` with a plain value, plus an undeclared key and a None."""
    given = {key: f"Body.Face{i + 1}" for i, key in enumerate(sorted(DECLARED[op]))}
    given["depth" if "depth" in given else sorted(given)[0]] = Quantity(4.0, "mm")
    return {**given, "not_declared_xyz": 1, sorted(given)[-1]: None}


class CreatingRecord(unittest.TestCase):
    def test_each_operation_stores_exactly_the_declared_parameters_given(self):
        for op in rf.RECORDED_OPERATIONS:
            with self.subTest(op=op):
                params = sample(op)
                (obj,) = run(op, params, FakeObject("Result"))
                self.assertEqual(obj.Operation, op)
                record = json.loads(obj.Params)
                self.assertEqual(set(record), {"params"})
                expected = {k for k, v in params.items() if k in DECLARED[op] and v is not None}
                self.assertEqual(set(record["params"]), expected)
                self.assertEqual(json.loads(json.dumps(record)), record)
                self.assertEqual(rf._decode(record["params"])[next(k for k, v in params.items()
                                                                   if isinstance(v, Quantity))], Quantity(4.0, "mm"))
                self.assertEqual(obj.modes, {"Operation": 1, "Params": 1})

    def test_picks_and_picked_points_are_kept_as_given(self):
        keep = {"ref": "Trimmed.Face2", "point": [1.0, 2.0, 3.0]}
        (obj,) = run("CAD.HOLE", {"base": "Box", "face": "Box.Face6", "diameter": Quantity(5, "mm"),
                                  "position": [keep]}, FakeObject("Hole"))
        params = json.loads(obj.Params)["params"]
        self.assertEqual(params["face"], "Box.Face6")
        self.assertEqual(params["position"], [keep])
        self.assertEqual(params["diameter"], {"__quantity__": [5.0, "mm"]})

    def test_absolute_paths_and_shapes_are_left_out(self):
        (obj,) = run("CAD.HOLE", {"base": "Box", "face": "C:\\models\\x.step", "thread": "/tmp/t",
                                  "depth": object()}, FakeObject("Hole"))
        self.assertEqual(json.loads(obj.Params)["params"], {"base": "Box"})

    def test_the_first_visible_created_object_is_the_result(self):
        tool, result, extra = FakeObject("Tool", visible=False), FakeObject("Cut"), FakeObject("Other")
        run("CAD.POCKET", {"base": "Box"}, tool, result, extra)
        self.assertEqual(getattr(result, "Operation", None), "CAD.POCKET")
        self.assertFalse(hasattr(tool, "Operation") or hasattr(extra, "Operation"))

    def test_partdesign_and_existing_records_are_not_stamped(self):
        pd = FakeObject("Pad", type_id="PartDesign::Pad")
        run("CAD.PAD", {"profile": "Sketch"}, pd)
        self.assertFalse(hasattr(pd, "Operation"))
        replay = FakeObject("Boss", props=("Operation", "Params"))
        self.assertFalse(rf.stamp_record(replay, "CAD.HOLE", {}))
        self.assertFalse(hasattr(replay, "Params"))

    def test_nothing_created_stores_nothing(self):
        self.assertEqual(run("CAD.LOFT", {"target": "Loft"}), ())

    def recorded_loft(self):
        loft = FakeObject("Loft", type_id="Part::Loft")
        rf.stamp_record(loft, "CAD.LOFT", {"sections": ["A", "B"], "ruled": False, "name": "Loft"})
        return loft

    def test_a_re_run_in_place_rewrites_the_record_of_the_feature_it_updated(self):
        loft = self.recorded_loft()
        run("CAD.LOFT", {"target": "Loft", "ruled": True, "normalize": True}, modifies=(loft,))
        self.assertEqual(loft.Operation, "CAD.LOFT")
        self.assertEqual(json.loads(loft.Params)["params"],
                         {"sections": ["A", "B"], "ruled": True, "normalize": True, "name": "Loft"})

    def test_a_re_run_in_place_records_a_result_that_had_no_record(self):
        loft = FakeObject("Loft", type_id="Part::Loft")  # made before the record existed
        run("CAD.LOFT", {"target": "Loft", "normalize": True}, modifies=(loft,))
        self.assertEqual(json.loads(loft.Params)["params"], {"normalize": True})

    def test_a_feature_modified_in_passing_keeps_its_record(self):
        hole = FakeObject("Drill")
        rf.stamp_record(hole, "CAD.HOLE", {"base": "Box", "diameter": Quantity(4, "mm")})
        before = hole.Params
        loft = self.recorded_loft()
        run("CAD.LOFT", {"target": "Loft", "ruled": True}, modifies=(hole, loft))
        self.assertEqual(hole.Params, before)  # not named by target=
        other = FakeObject("Other", props=())
        rf.stamp_record(other, "CAD.SURFACE.FILL", {"name": "Other"})
        before = other.Params
        run("CAD.LOFT", {"target": "Other", "ruled": True}, modifies=(other,))
        self.assertEqual((other.Operation, other.Params), ("CAD.SURFACE.FILL", before))  # another op's record

    def test_a_target_that_is_a_pick_is_not_a_re_run(self):
        curve = FakeObject("Body")
        run("CAD.CURVE.INTERSECT", {"a": "S1", "target": "Body"}, modifies=(curve,))
        self.assertFalse(hasattr(curve, "Operation"))

    def edit(self, op, params, *objects, refuse=False):
        """Run ``op``'s invalidating wrapper over a document holding ``objects``."""
        doc = FakeDoc()
        for obj in objects:
            doc.add(obj)

        def inner(_ctx):
            if refuse:
                raise ValueError("refused")

        ctx = SimpleNamespace(document=doc, created=[], modified=[],
                              command=SimpleNamespace(command_id=op, params=params))
        rf.invalidating(op, inner)(ctx)

    def curve(self, name):
        obj = FakeObject(name, type_id="Part::FeaturePython")
        rf.stamp_record(obj, "CAD.CURVE.CREATE", {"kind": "spline", "name": name})
        return obj

    def test_an_edit_clears_the_record_of_its_target(self):
        for op, target in (("CAD.CURVE.EDIT", "Spline"), ("CAD.SURFACE.EDIT", "Spline.Face1")):
            with self.subTest(op=op):
                spline, other = self.curve("Spline"), self.curve("Other")
                kept = other.Params
                self.edit(op, {"target": target, "action": "move_poles"}, spline, other)
                self.assertEqual((spline.Operation, spline.Params), ("", ""))
                self.assertEqual((other.Operation, other.Params), ("CAD.CURVE.CREATE", kept))

    def test_a_refused_edit_keeps_the_record(self):
        spline = self.curve("Spline")
        kept = spline.Params
        with self.assertRaises(ValueError):
            self.edit("CAD.CURVE.EDIT", {"target": "Spline"}, spline, refuse=True)
        self.assertEqual((spline.Operation, spline.Params), ("CAD.CURVE.CREATE", kept))

    def test_a_target_with_no_record_or_a_replay_record_is_unchanged(self):
        plain = FakeObject("Plain")
        self.edit("CAD.CURVE.EDIT", {"target": "Plain"}, plain)
        self.assertFalse(hasattr(plain, "Operation"))
        replay = FakeObject("Boss", props=("Operation", "Params"))
        replay.Operation, replay.Params, replay.Proxy = "CAD.BOSS", "{}", rf.ReplayFeature.__new__(rf.ReplayFeature)
        self.edit("CAD.CURVE.EDIT", {"target": "Boss"}, replay)
        self.assertEqual(replay.Operation, "CAD.BOSS")

    def test_register_records_wraps_only_the_listed_operations(self):
        other = object()
        facade = SimpleNamespace(_handlers={op: (lambda ctx: None) for op in rf.RECORDED_OPERATIONS})
        facade._handlers["CAD.BOX"] = other
        rf.register_records(facade)
        self.assertIs(facade._handlers["CAD.BOX"], other)
        for op in rf.RECORDED_OPERATIONS:
            self.assertTrue(hasattr(facade._handlers[op], "__wrapped__"), op)
        self.assertFalse(any(op in facade._handlers for op in rf.INVALIDATES))  # not bound here: not added

    def test_every_recorded_operation_is_declared(self):
        self.assertFalse([op for op in rf.RECORDED_OPERATIONS if op not in DECLARED])


if __name__ == "__main__":
    unittest.main()
