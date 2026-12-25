"""Joint card values, revision inventory and assembly refusals (TI-D-002/002b/011).

Plain CPython: the native joint and document are small stand-ins. The native
behaviour (a Revolute rotating, a Slider translating) is exercised by the
FoamCADCmd probes recorded in the tool-inspection artifacts.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.assembly_operations import (  # noqa: E402
    JOINT_VALUE_FIELDS,
    _apply_joint_values,
    joint_value_fields,
)
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.prep.handlers import revision_create  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402


def context(operation, document=None, inventory=None, **params):
    command = Command(operation, Actor.USER, Source.API, SemanticId.new(IdKind.REVISION),
                      operation + "-test", params)
    revision = types.SimpleNamespace(body_inventory=dict(inventory or {}),
                                     rev_id="rev_test", parent=None)
    return HandlerContext(command=command, revision=revision, regions=types.SimpleNamespace(),
                          policy=types.SimpleNamespace(), document=document)


# A three-class stand-in for FoamCAD's Placement algebra, enough to see which
# component of Offset2 a value lands in.
class Vector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z


class Rotation:
    def __init__(self, yaw=0.0, pitch=0.0, roll=0.0):
        self.ypr = (yaw, pitch, roll)

    def getYawPitchRoll(self):
        return self.ypr


class Placement:
    def __init__(self, other=None):
        self.Base = Vector(other.Base.x, other.Base.y, other.Base.z) if other else Vector()
        self.Rotation = Rotation(*other.Rotation.ypr) if other else Rotation()


class Joint:
    def __init__(self, joint_type):
        self.JointType = joint_type
        self.Offset2 = Placement()
        self.offset_assignments = 0
        self.Proxy = types.SimpleNamespace(getAssembly=lambda _joint: None)

    def __setattr__(self, name, value):
        if name == "Offset2" and "Offset2" in self.__dict__:
            self.__dict__["offset_assignments"] += 1
        super().__setattr__(name, value)


FAKE_FOAMCAD = types.SimpleNamespace(Placement=Placement, Vector=Vector, Rotation=Rotation)


# The joint rule imports Quantity and GeometryError lazily, so resolve them the
# same way: other suite tests reload foamcad modules.
def Quantity(value, unit):
    return importlib.import_module("foamcad.facade.envelope").Quantity(value, unit)


def geometry_error():
    return importlib.import_module("foamcad.cad.handlers").GeometryError


class JointValueTests(unittest.TestCase):
    def apply(self, joint, **params):
        # moving the parts into new limits needs geometry (bug4976_joint_edit_check.py)
        with patch_modules({"FoamApp": FAKE_FOAMCAD}), \
                patch.dict(_apply_joint_values.__globals__, {"_into_limits": lambda *_args: None}):
            _apply_joint_values(context("CAD.ASSEMBLY.JOINT.EDIT", **params), joint)

    def test_fields_follow_the_native_joint_type(self):
        self.assertEqual(joint_value_fields("Revolute"),
                         ("offset", "rotation", "angle_min", "angle_max", "flip"))
        self.assertEqual(joint_value_fields("Slider"),
                         ("offset", "rotation", "length_min", "length_max", "flip"))
        self.assertEqual(joint_value_fields("Angle"), ("angle",))
        self.assertEqual(joint_value_fields("Gears"), ("distance", "distance2"))
        self.assertEqual(set(JOINT_VALUE_FIELDS), {
            "offset", "rotation", "distance", "distance2", "angle",
            "length_min", "length_max", "angle_min", "angle_max", "flip"})

    def test_revolute_rotation_drives_offset2_yaw_in_one_assignment(self):
        joint = Joint("Revolute")
        self.apply(joint, rotation=Quantity(45, "deg"), offset=Quantity(2, "cm"))
        self.assertEqual(joint.Offset2.Rotation.getYawPitchRoll()[0], 45)
        self.assertAlmostEqual(joint.Offset2.Base.z, 20.0)
        self.assertEqual(joint.offset_assignments, 1)

    def test_value_the_type_does_not_solve_is_refused_by_name(self):
        joint = Joint("Revolute")
        with self.assertRaisesRegex(geometry_error(), "Revolute joint has no 'angle'"):
            self.apply(joint, angle=Quantity(30, "deg"))
        self.assertFalse(hasattr(joint, "Angle"))

    def test_bare_numbers_are_refused(self):
        with self.assertRaisesRegex(geometry_error(), "mm Quantity"):
            self.apply(Joint("Slider"), offset=10)

    def test_native_distance_and_angle_props(self):
        distance = Joint("Distance")
        self.apply(distance, distance=Quantity(3, "mm"))
        self.assertEqual(distance.Distance, 3.0)
        angle = Joint("Angle")
        self.apply(angle, angle=Quantity(90, "deg"))
        self.assertEqual(angle.Angle, 90.0)
        with self.assertRaisesRegex(geometry_error(), "must be positive"):
            self.apply(Joint("Gears"), distance=Quantity(-1, "mm"))

    def test_limits_enable_and_clear(self):
        joint = Joint("Slider")
        self.apply(joint, length_min=Quantity(-5, "mm"), length_max=Quantity(15, "mm"))
        self.assertEqual((joint.EnableLengthMin, joint.LengthMin), (True, -5.0))
        self.assertEqual((joint.EnableLengthMax, joint.LengthMax), (True, 15.0))
        self.apply(joint, length_max=None)
        self.assertFalse(joint.EnableLengthMax)
        with self.assertRaises(geometry_error()):
            self.apply(joint, angle_min=Quantity(0, "deg"))

    def test_flip_turns_a_part_only_when_asked(self):
        # turning it needs geometry (p38_mate_flip_check.py)
        joint = Joint("Revolute")
        with patch("foamcad.cad.assembly_mates.flip_part") as flip, \
                patch.dict(_apply_joint_values.__globals__, {"_joint_refs": lambda _joint: ("A.Face1", "B.Face1")}):
            self.apply(joint, flip=False)
            flip.assert_not_called()
            self.apply(joint, flip=True)
        flip.assert_called_once()
        self.assertEqual(flip.call_args.args[1:], (joint, "A.Face1", "B.Face1"))


class Body:
    def __init__(self, name, *, faces=1, in_list=()):
        self.Name = self.Label = name
        self.TypeId = "Part::Feature"
        self.InList = list(in_list)
        self.Shape = types.SimpleNamespace(isNull=lambda: False, Solids=[], Faces=[object()] * faces)


class RevisionInventoryTests(unittest.TestCase):
    def test_branch_inherits_an_independent_copy_of_the_inventory(self):
        graph = RevisionGraph(root_actor="user")
        parent = graph.get(graph.head)
        parent.body_inventory["Box"] = {"type_id": "Part::Box", "label": "Box"}
        child = graph.branch(actor="user")
        self.assertEqual(child.body_inventory, parent.body_inventory)
        # BUG-243: entries are shared copy-on-write; an edit replaces the entry.
        from foamcad.revision.model import update_inventory_entry
        update_inventory_entry(child.body_inventory, "Box", {"label": "Renamed"})
        self.assertEqual(child.body_inventory["Box"]["label"], "Renamed")
        self.assertEqual(parent.body_inventory["Box"]["label"], "Box")

    def test_checkpoint_adds_native_bodies_and_drops_removed_ones(self):
        cut = Body("Cut")
        operand = Body("Operand", in_list=[cut])
        doc = types.SimpleNamespace(Objects=[cut, operand, Body("Empty", faces=0)])
        ctx = context("DOC.REVISION.CREATE", document=doc, label="RC2",
                      inventory={"Gone": {"type_id": "Part::Box", "label": "Gone"},
                                 "Operand": {"type_id": "Part::Box", "label": "Operand"}})
        revision_create(ctx)
        self.assertEqual(sorted(ctx.revision.body_inventory), ["Cut", "Operand"])


class AssemblyWarnTests(unittest.TestCase):
    def test_warn_reaches_the_status_bar(self):
        seen = []
        statusbar = types.ModuleType("Gui.statusbar")
        statusbar.user_warning = statusbar.user_error = seen.append
        fake_gui = types.ModuleType("FoamGui")
        with patch_modules({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": fake_gui,
                                      "Gui.statusbar": statusbar}):
            sys.modules.pop("Gui.assembly_ui", None)
            import Gui.assembly_ui as assembly_ui  # noqa: PLC0415

            assembly_ui.warn("Link has native joints ['Joint']")
        self.assertEqual(seen, ["[FoamCAD] Link has native joints ['Joint']\n"])


if __name__ == "__main__":
    unittest.main()
