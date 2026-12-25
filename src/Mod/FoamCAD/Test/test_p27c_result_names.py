# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, owner decision D4: the name of a body a command produces.

BUG-3784, 3550, 3561, 3574, 3634, 3705, 3608 (plain CPython; the module does not exist on f201d41351).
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

from foamcad.facade import result_names as rn  # noqa: E402
from foamcad.facade.dispatch import iter_top_level_objects  # noqa: E402
from foamcad.query.read_models import _shape_type  # noqa: E402


class _Doc:
    def __init__(self):
        self.Objects = []

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


class _Obj:
    TypeId = "Part::Feature"

    def __init__(self, doc, name, label=None, solids=1, **links):
        self.Document, self.Name, self.Label, self.Visibility = doc, name, label or name, True
        self.Shape = types.SimpleNamespace(Solids=[1] * solids)
        self.PropertiesList, self.InList, self.OutList = [], [], []
        doc.Objects.append(self)
        for key, value in links.items():
            setattr(self, key, value)
            for item in value if isinstance(value, list) else [value]:
                item.InList.append(self)
                self.OutList.append(item)

    def isDerivedFrom(self, kind):
        return kind == "Part::Feature"

    def getParentGeoFeatureGroup(self):
        return None

    def addProperty(self, _type, name, *_rest):
        self.PropertiesList.append(name)

    def setEditorMode(self, *_args):
        pass


def _run(doc, before, command="DIRECT.PULL.PLANAR", deleted=(), **params):
    created = [types.SimpleNamespace(kind="object", identifier=o.Name) for o in doc.Objects if o.Name not in before]
    inventory = {o.Name: {"label": o.Label} for o in doc.Objects}
    ctx = types.SimpleNamespace(
        document=doc, command=types.SimpleNamespace(command_id=command, params=params), created=created,
        deleted=list(deleted), revision=types.SimpleNamespace(body_inventory=inventory))
    rn.name_results(ctx, set(before))
    for name, row in inventory.items():
        assert row["label"] == doc.getObject(name).Label
    return [o.Label for o in doc.Objects]


class Modify(unittest.TestCase):
    def test_the_result_keeps_the_body_name(self):
        doc = _Doc()
        motor = _Obj(doc, "Part__Feature", "MotorFL")
        pull = _Obj(doc, "Pull", Base=motor)
        self.assertEqual(_run(doc, ["Part__Feature"]), ["MotorFL original", "MotorFL"])
        _Obj(doc, "Fillet", Base=pull)
        self.assertEqual(_run(doc, ["Part__Feature", "Pull"]), ["MotorFL original", "Pull", "MotorFL"])

    def test_combine_merge_keeps_the_base_name(self):
        doc = _Doc()
        arm, shell = _Obj(doc, "Box", "ArmRR"), _Obj(doc, "Box001", "Shell")
        _Obj(doc, "Fusion", Shapes=[arm, shell])
        self.assertEqual(_run(doc, ["Box", "Box001"], "CAD.BOOLEAN.FUSE"), ["ArmRR original", "Shell", "ArmRR"])

    def test_a_result_in_two_steps_takes_the_first_body(self):
        doc = _Doc()
        arm = _Obj(doc, "Box", "Arm")
        raw = _Obj(doc, "Cut_Raw", Base=arm)
        _Obj(doc, "Cut", Base=raw)
        self.assertEqual(_run(doc, ["Box"], "CAD.BOOLEAN.CUT"), ["Arm original", "Cut_Raw", "Arm"])

    def test_an_asked_name_and_a_label_of_its_own_stay(self):
        doc = _Doc()
        _Obj(doc, "Asked", Base=_Obj(doc, "Box", "Arm"))
        self.assertEqual(_run(doc, ["Box"], name="Asked"), ["Arm", "Asked"])
        doc = _Doc()
        _Obj(doc, "Cut", "Bracket", Base=_Obj(doc, "Box", "Arm"))
        self.assertEqual(_run(doc, ["Box"]), ["Arm", "Bracket"])

    def test_a_batch_step_that_names_its_result_keeps_the_name(self):
        """BUG-4877: a re-edit re-runs CAD.POCKET in a CAD.BATCH; "Recess" became "Base"."""
        def steps(name):
            return [{"id": "s1", "operation": "CAD.DELETE", "params": {"objects": ["Old"]}},
                    {"id": "s2", "operation": "CAD.POCKET", "params": {"base": "Box", "name": name}}]
        doc = _Doc()
        _Obj(doc, "Recess", Base=_Obj(doc, "Box", "Arm"))
        self.assertEqual(_run(doc, ["Box"], "CAD.BATCH", steps=steps("Recess")), ["Arm", "Recess"])
        doc = _Doc()
        _Obj(doc, "Arm001", Base=_Obj(doc, "Box", "Arm"))
        self.assertEqual(_run(doc, ["Box"], "CAD.BATCH", steps=steps("Arm")), ["Arm original", "Arm"])

    def test_a_sketch_gives_no_name(self):
        doc = _Doc()
        _Obj(doc, "Extrude", Base=_Obj(doc, "Sketch", solids=0))
        self.assertEqual(_run(doc, ["Sketch"]), ["Sketch", "Extrude"])

    def test_deleting_the_result_gives_the_name_back(self):
        doc = _Doc()
        motor = _Obj(doc, "Part__Feature", "MotorFL")
        pull = _Obj(doc, "Pull", Base=motor)
        _run(doc, ["Part__Feature"])
        doc.Objects.remove(pull)
        motor.InList.clear()
        self.assertEqual(_run(doc, ["Part__Feature"], "CAD.DELETE", deleted=["Pull"]), ["MotorFL"])


class NewBody(unittest.TestCase):
    def test_the_counter_replaces_the_suffix(self):
        doc = _Doc()
        _Obj(doc, "Prop", "PropFR")
        self.assertEqual(rn.next_label(doc, "PropFR"), "PropFR 2")
        _Obj(doc, "Prop001", "PropFR 2")
        self.assertEqual(rn.next_label(doc, "PropFR 2"), "PropFR 3")
        self.assertEqual(rn.stem("PropFR copy 2 copy"), "PropFR")  # BUG-3561
        self.assertEqual(rn.stem("Body001"), "Body001")

    def test_a_pull_to_a_new_body(self):
        doc = _Doc()
        arm = _Obj(doc, "Box", "Arm")
        _Obj(doc, "PullResult", Source=arm).ResultPolicy = "new_body"
        self.assertEqual(_run(doc, ["Box"]), ["Arm", "Arm 2"])

    def test_split_pieces_count_from_one_and_the_split_body_is_not_listed(self):
        doc = _Doc()
        two = _Obj(doc, "Two")
        _Obj(doc, "Two_1")
        _Obj(doc, "Two_2")
        two.Visibility = False
        self.assertEqual(_run(doc, ["Two"], "DIRECT.SPLIT.BODY", base="Two"), ["Two", "Two 1", "Two 2"])
        self.assertEqual([o.Name for o in iter_top_level_objects(doc)], ["Two_1", "Two_2"])  # BUG-3838
        two.Visibility = True
        self.assertEqual(len(list(iter_top_level_objects(doc))), 3)

    def test_copies_use_the_helper(self):
        for name in ("direct/handlers.py", "cad/assembly_tools.py"):
            self.assertIn("next_label(", (_MODULE / "foamcad" / name).read_text(encoding="utf-8"))


class ShapeType(unittest.TestCase):
    def test_a_compound_of_one_solid_is_that_solid(self):
        solid = types.SimpleNamespace(Faces=[1], Edges=[1, 2])
        shape = types.SimpleNamespace(ShapeType="Compound", Solids=[solid], Faces=[1], Edges=[1, 2])
        self.assertEqual(_shape_type(shape, 1), "Solid")  # BUG-3608
        shape.Faces = [1, 2]  # a loose face beside the solid
        self.assertEqual(_shape_type(shape, 1), "Compound")
        self.assertEqual(_shape_type(types.SimpleNamespace(ShapeType="Compound", Solids=[solid] * 2), 2), "Compound")


if __name__ == "__main__":
    unittest.main()
