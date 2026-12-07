# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3766 (PLAN-027 step 11 lane A): a failed Combine on a body whose faces cross where the other body meets it
names the crossing and its route, not "rotate or move one operand". Plain CPython: the kernel is doubled."""
import inspect
import unittest
from types import SimpleNamespace
from unittest import mock

from _module_stubs import patch_modules
from foamcad.cad import crossing, handlers


class _Box:
    def __init__(self, touches=True):
        self.touches, self.DiagonalLength = touches, 100.0

    def enlarge(self, _value):
        pass

    def intersect(self, _other):
        return self.touches


class _Face:
    def __init__(self, gap, near=True):
        self.gap, self.BoundBox = gap, _Box(near)

    def distToShape(self, _other):  # noqa: N802 - FreeCAD API
        return (self.gap, None, None)


class _Obj:
    def __init__(self, name, faces):
        self.Name = self.Label = name
        self.Shape = SimpleNamespace(Faces=faces, BoundBox=_Box(), isNull=lambda: False)


_PART = SimpleNamespace(Compound=lambda shapes: SimpleNamespace(BoundBox=_Box()))


class TestCombineCrossing(unittest.TestCase):
    def test_only_the_faces_the_other_body_touches_are_checked(self):
        base = _Obj("Airframe", [_Face(0.0), _Face(5.0), _Face(0.0, near=False), _Face(0.0)])
        seen = []
        with patch_modules({"Part": _PART}), \
                mock.patch.object(crossing, "stored", return_value=None), \
                mock.patch.object(crossing, "local_crossing",
                                  side_effect=lambda shape, idx, check: seen.append(idx) or True):
            self.assertTrue(handlers._contact_crossing(base, [_Obj("Thicken", [])]))
        self.assertEqual(seen, [[1, 4]])   # Face2 is 5 mm away, Face3's box misses the tool

    def test_a_stored_verdict_runs_no_check(self):
        base = _Obj("Airframe", [_Face(0.0)])
        with patch_modules({"Part": _PART}), \
                mock.patch.object(crossing, "stored", return_value=crossing.CLEAN), \
                mock.patch.object(crossing, "local_crossing", side_effect=AssertionError("no check")):
            self.assertFalse(handlers._contact_crossing(base, [_Obj("Thicken", [])]))

    def test_a_check_that_cannot_run_keeps_the_old_refusal(self):
        base = _Obj("Airframe", [_Face(0.0)])
        with patch_modules({"Part": _PART}), \
                mock.patch.object(crossing, "stored", return_value=None), \
                mock.patch.object(crossing, "local_crossing", side_effect=RuntimeError("kernel")):
            self.assertFalse(handlers._contact_crossing(base, [_Obj("Thicken", [])]))

    def test_the_boolean_refusal_asks_it_after_the_stored_verdicts(self):
        source = inspect.getsource(handlers._boolean_of)
        self.assertLess(source.index("crossing_step(operand"), source.index("_contact_crossing(operand"))
        self.assertLess(source.index("_contact_crossing(operand"), source.index("Booleans often fail"))


if __name__ == "__main__":
    unittest.main()
