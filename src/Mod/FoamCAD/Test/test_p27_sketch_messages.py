# SPDX-License-Identifier: LGPL-2.1-or-later
"""Sketch messages, PLAN-027 lane D.

BUG-3586: a redundant constraint was shown as "in conflict" on the status chip.
BUG-3594: "redundant constraints 40 (Distance)" named a number the user cannot find; the value is shown now.
BUG-3593: a developer message ("Please report!") reached the user when drawing.
BUG-3603: an over-constraining dimension was refused as "Negative datum values are not valid" (source guard:
the message is built in the Sketcher module, not reachable from plain CPython).
"""
import re
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({_name: types.ModuleType(_name) for _name in ("FoamApp", "FoamGui")})
with _STUBS:
    from Gui import draw_session, sketch_status_chip  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _status(**kw):
    base = {"state": "over", "dof": 0, "conflicting": (), "malformed": (), "redundant": ()}
    base.update(kw)
    return base


class ChipCountsApart(unittest.TestCase):
    def test_redundant_alone_is_not_in_conflict(self):
        text = sketch_status_chip.model(_status(redundant=(40,)))["text"]
        self.assertEqual(text, "Over-defined - 1 redundant constraint")

    def test_both_kinds(self):
        text = sketch_status_chip.model(_status(conflicting=(3, 4), redundant=(4, 7)))["text"]
        self.assertEqual(text, "Over-defined - 2 constraints in conflict, 1 redundant")


class ReportNamesTheValue(unittest.TestCase):
    def test_distance_and_angle_values(self):
        constraints = [types.SimpleNamespace(Type="Distance", Name="", Value=25.0),
                       types.SimpleNamespace(Type="Angle", Name="tilt", Value=0.7853981633974483),
                       types.SimpleNamespace(Type="Coincident", Name="", Value=0.0)]
        sketch = types.SimpleNamespace(Label="S", Name="S", Constraints=constraints, ConflictingConstraints=[],
                                       RedundantConstraints=[1, 2, 3], PartiallyRedundantConstraints=[],
                                       MalformedConstraints=[])
        _level, text, _ = draw_session.solver_report(sketch)
        self.assertIn("1 (Distance, 25 mm)", text)
        self.assertIn("2 (tilt, Angle, 45 deg)", text)
        self.assertIn("3 (Coincident)", text)


class SetDatumMessage(unittest.TestCase):
    def test_negative_only_for_a_negative_value(self):
        source = (Path(__file__).resolve().parents[2] / "Sketcher" / "App" / "SketchObjectPyImp.cpp").read_text(
            encoding="utf-8")
        self.assertRegex(source, r"err == -4 && Datum < 0\)\s*\{\s*str << \"Negative datum")
        self.assertIn("the sketch would be over-constrained", source)
        self.assertRegex(source, r"err == -5 && Datum == 0\)\s*\{\s*str << \"Zero is not")

    def test_failed_solve_on_a_valid_index_is_not_an_invalid_index(self):
        """Replay R708: -1 from a failed solve of a redundant dimension read 'Invalid constraint index: 3'.
        The runtime proof is Test/bug3603_setdatum_overconstrained_check.py."""
        source = (Path(__file__).resolve().parents[2] / "Sketcher" / "App" / "SketchObjectPyImp.cpp").read_text(
            encoding="utf-8")
        self.assertRegex(source, r"err == -1 && Index >= 0 && Index < sketch->Constraints.getSize\(\)\s*"
                                 r"&& \(sketch->getLastHasRedundancies\(\)")


class AutoConstraintMessage(unittest.TestCase):
    """BUG-3593: drawing in a sketch that already holds a redundancy showed "... Please report!"."""

    def test_plain_words(self):
        source = (Path(__file__).resolve().parents[2] / "Sketcher" / "Gui" / "DrawSketchDefaultHandler.h").read_text(
            encoding="utf-8")
        self.assertNotIn("Please report!", source)
        self.assertIn("The sketch already has a redundant constraint", source)


if __name__ == "__main__":
    unittest.main()
