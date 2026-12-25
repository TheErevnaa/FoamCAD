# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, owner decision D3: a joint keeps the relation, flip and connectors the user chose.

BUG-3685, 3688, 3689, 3690, 3692, 3697, 3918, 3920 (plain CPython; fails on 855f4634c9).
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

from foamcad.cad import assembly_diagnostics as AD  # noqa: E402
from foamcad.cad import assembly_mates as AM  # noqa: E402
from foamcad.cad import assembly_operations as AO  # noqa: E402
from foamcad.cad import joint_data  # noqa: E402


class _Joint:
    """A native joint without connectors: only its properties."""

    JointType, Distance, Label = "Distance", 0.0, "R1"

    def __init__(self, **values):
        self.PropertiesList = []
        self.__dict__.update(values)

    def addProperty(self, _type, name, *_rest):
        self.PropertiesList.append(name)

    def setEditorMode(self, *_args):
        pass


class Stored(unittest.TestCase):
    def test_the_choice_is_kept_and_not_inferred_again(self):
        joint = _Joint()
        joint_data.remember(joint, "Tangent", flip=True)
        joint.Distance = 5.0  # a later edit or solve does not change what the joint is
        self.assertEqual(joint_data.mate_of(joint), "Tangent")
        self.assertTrue(joint_data.flip_of(joint))
        self.assertIn('"version": 1', joint.FoamCADMate)

    def test_a_distance_held_on_one_axis_is_shown_as_a_distance(self):
        joint = _Joint(JointType="Cylindrical", Label="J")  # BUG-4972
        self.assertEqual(joint_data.shown_type(joint), "Cylindrical")
        joint_data.remember(joint, "Distance")
        self.assertEqual(joint_data.shown_type(joint), "Distance")
        joint_data.remember(joint, "Concentric")
        self.assertEqual(joint_data.shown_type(joint), "Cylindrical")

    def test_a_newer_record_is_read_but_not_rewritten(self):
        raw = '{"version": 9, "mate": "Cam", "flip": false}'
        joint = _Joint(FoamCADMate=raw)
        self.assertEqual(joint_data.mate_of(joint), "Cam")
        joint_data.update(joint, mate="Tangent")
        joint_data.remember(joint, "Tangent")
        self.assertEqual(joint.FoamCADMate, raw)

    def test_a_damaged_record_reads_as_missing(self):
        for raw in ("", "{", "[]", '{"mate": 3}'):
            self.assertIsNone(joint_data.load(raw))

    def test_an_old_file_infers_the_shared_native_type_only(self):
        infer = joint_data.infer_mate
        self.assertEqual(infer("Distance", ("plane", "plane"), 0.0), "Coincident")
        self.assertEqual(infer("Distance", ("plane", "plane"), 4.0), "Distance")
        self.assertEqual(infer("Distance", ("plane", "cylinder"), 0.0), "Tangent")
        self.assertEqual(infer("Distance", ("plane", "plane"), 3.0, "Symmetric_sym1"), "Symmetric")
        self.assertEqual(infer("Parallel", ("plane", "plane")), "Parallel")


def _plane(z, normal=(0.0, 0.0, 1.0), x=0.0):
    return {"kind": "plane", "origin": (x, 0.0, z), "dir": normal, "radius": None, "concave": False}


class Connectors(unittest.TestCase):
    """BUG-3918: after a source edit a connector follows its face, or is lost; it is never another face."""

    def test_a_renumbered_face_is_found_by_its_geometry(self):
        found = joint_data.follow(_plane(10), "Face20", {"Face20": _plane(3, (0.0, 1.0, 0.0)), "Face21": _plane(10)})
        self.assertEqual(found, {"status": "moved", "element": "Face21"})

    def test_a_broken_name_is_repaired(self):
        found = joint_data.follow(_plane(10), "?Face20", {"Face20": _plane(10)})
        self.assertEqual(found, {"status": "moved", "element": "Face20"})

    def test_a_pulled_face_is_still_that_face(self):
        self.assertEqual(joint_data.follow(_plane(10), "Face20", {"Face20": _plane(15)})["status"], "followed")

    def test_another_direction_is_lost(self):
        found = joint_data.follow(_plane(10), "Face20", {"Face20": _plane(10, (0.0, 1.0, 0.0))})
        self.assertEqual(found, {"status": "lost", "element": None})


_EYE = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]


class Mobility(unittest.TestCase):
    def _dof(self, joint, local2=None, world=None):
        bodies = [{"name": "A", "label": "A", "grounded": True, "world": _EYE},
                  {"name": "B", "label": "B", "grounded": False, "world": world or _EYE}]
        joint = dict({"name": "J", "label": "J", "body1": "A", "body2": "B", "local1": _EYE,
                      "local2": local2 or _EYE}, **joint)
        return AD.analyze(bodies, [joint])["dof"]

    def test_a_fixed_joint_on_opposed_faces_removes_all_freedom(self):
        flipped = [[1, 0, 0, 0], [0, -1, 0, 0], [0, 0, -1, 0], [0, 0, 0, 1]]  # BUG-3697: counted 2
        self.assertEqual(self._dof({"type": "Fixed"}, local2=flipped), 0)
        self.assertEqual(self._dof({"type": "Fixed"}), 0)

    def test_a_tangent_removes_freedom(self):
        lying = [[0, 0, 1, 0], [0, 1, 0, 0], [-1, 0, 0, 5], [0, 0, 0, 1]]  # axis along X, 5 mm above the plane
        joint = {"type": "Distance", "distance_geometry": "plane-cylinder", "distance": 0.0, "radius": 5.0}
        self.assertEqual(self._dof(joint, world=lying), 4)  # BUG-3690: 6
        joint = {"type": "Distance", "distance_geometry": "plane-sphere", "distance": 0.0, "radius": 5.0}
        self.assertEqual(self._dof(joint, world=lying), 5)


class _Pose:
    def __init__(self, x):
        self.x = x

    def copy(self):
        return _Pose(self.x)

    def isSame(self, other, tol):
        return abs(self.x - other.x) <= tol


class Solver(unittest.TestCase):
    def test_the_native_undo_is_dropped_before_a_joint_is_made(self):
        # BUG-3685 / 3689: JointObject.Joint() starts with undoSolve(), which put back the poses of the last solve
        for name, start in (("assembly_mates.py", "def _new_joint("), ("assembly_operations.py", "def create_joint(")):
            text = (_MODULE / "foamcad" / "cad" / name).read_text(encoding="utf-8")
            block = text[text.index(start):]
            self.assertLess(block.index("forget_undo(assembly)"), block.index("JointObject.Joint(joint"))
        called = []
        AO.forget_undo(types.SimpleNamespace(clearUndo=lambda: called.append(1)))
        self.assertEqual(called, [1])

    def test_the_refusal_names_flip(self):
        plane = AM.describe_kind("plane", (0, 0, 0), (0, 0, 1))
        self.assertIn("tick Flip", AM._refusal_hint("Coincident", plane, plane))
        self.assertIn("clear Flip", AM._refusal_hint("Coincident", plane, plane, True))

    def _moved(self, asked, solved, broken=()):
        target = types.SimpleNamespace(Label="Shaft", Placement=_Pose(asked))
        doc = types.SimpleNamespace(getObject=lambda name: types.SimpleNamespace(Label=name))

        def solve(_enable):
            target.Placement = _Pose(solved)
            return 0
        fixed = types.SimpleNamespace(ObjectToGround=types.SimpleNamespace(Name="Base"))  # nothing is held without one
        assembly = types.SimpleNamespace(solve=solve, Document=doc, Group=[
            types.SimpleNamespace(TypeId="Assembly::JointGroup", Group=[fixed])])
        kept, AO.violated = AO.violated, lambda _assembly: list(broken)
        try:
            ctx = types.SimpleNamespace(command=types.SimpleNamespace(command_id="DIRECT.MOVE.BODY"))
            AO.hold_relations(ctx, target, assembly, ["R3"], [])
        finally:
            AO.violated = kept

    def test_a_move_against_a_joint_is_refused_by_name(self):
        self._moved(10, 10)
        with self.assertRaisesRegex(Exception, "Shaft cannot go there while R3 holds it"):
            self._moved(10, 0)
        with self.assertRaisesRegex(Exception, "while R4 holds it"):
            self._moved(10, 10, broken=["R4"])


class Replace(unittest.TestCase):
    def test_a_lost_connector_keeps_its_frame_until_it_is_picked_again(self):
        from foamcad.cad import assembly_tools as AT
        joints = [types.SimpleNamespace(Name=n, Suppressed=False, Detach1=False, Detach2=False) for n in ("A", "B")]
        held = AT.hold_joints([(joint, 1, None, None, "Face1") for joint in joints])
        self.assertTrue(all(j.Suppressed and j.Detach1 and j.Detach2 for j in joints))  # BUG-3692: not recomputed
        AT.release_joints(held, ["B"])
        self.assertFalse(joints[0].Suppressed or joints[0].Detach1 or joints[0].Detach2)
        self.assertTrue(joints[1].Detach1 and joints[1].Detach2)


class Cards(unittest.TestCase):
    def test_a_reference_edit_keeps_the_chosen_type(self):
        text = (_MODULE / "Gui" / "commands_assembly_mates.py").read_text(encoding="utf-8")
        block = text[text.index("def mate_card("):text.index("class AssemblyMate(")]
        self.assertNotIn("textChanged.connect(lambda _t: (state.update(manual=False)", block)


if __name__ == "__main__":
    unittest.main()
