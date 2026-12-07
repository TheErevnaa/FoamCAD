"""BUG-3693: a component whose part file moved away (an App::Link that did not restore) is named in the assembly
DOF report, its relations are skipped and listed, and it is not counted as a free body (plain CPython + numpy)."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import assembly_diagnostics as dx  # noqa: E402


class _Matrix:
    def __init__(self):
        for r in range(1, 4):
            for c in range(1, 5):
                setattr(self, "A%d%d" % (r, c), 1.0 if r == c else 0.0)


class _Placement:
    def toMatrix(self):
        return _Matrix()


class _Obj:
    def __init__(self, name, type_id, **attrs):
        self.Name = self.Label = name
        self.TypeId = type_id
        self.Placement = _Placement()
        self.__dict__.update(attrs)


def _assembly():
    housing = _Obj("Housing", "App::Link", LinkedObject=object())
    shaft = _Obj("Shaft", "App::Link", LinkedObject=None)  # part file moved away: link not restored
    ground = _Obj("GroundedJoint", "App::FeaturePython", ObjectToGround=housing)
    joint = _Obj("R3", "App::FeaturePython", JointType="Cylindrical",
                 Reference1=(shaft, ["Face1"]), Reference2=(housing, ["Face2"]),
                 Placement1=_Placement(), Placement2=_Placement())
    group = _Obj("Joints", "Assembly::JointGroup", Group=[ground, joint])
    return _Obj("Assembly", "Assembly::AssemblyObject", Group=[group, housing, shaft])


class MissingPart(unittest.TestCase):
    def setUp(self):
        fake = types.ModuleType("UtilsAssembly")
        fake.getJcsGlobalPlc = lambda placement, ref: _Placement()
        self._saved = sys.modules.get("UtilsAssembly")
        sys.modules["UtilsAssembly"] = fake

    def tearDown(self):
        if self._saved is None:
            sys.modules.pop("UtilsAssembly", None)
        else:
            sys.modules["UtilsAssembly"] = self._saved

    def test_missing_part_is_named_and_its_relation_skipped(self):
        report = dx.analyze_assembly(_assembly())
        self.assertEqual(report["missing_parts"], ["Shaft"])
        self.assertEqual(report["missing_part_joints"], ["R3"])
        self.assertIn("R3", report["broken_joints"])
        self.assertIn("part file missing: Shaft (relations skipped: R3)", report["message"])
        self.assertNotIn("unconnected to ground: Shaft", report["message"])


if __name__ == "__main__":
    unittest.main()
