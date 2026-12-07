# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A3-03 / A3-07: the Sketch Fillet and Sketch Chamfer docks.

A3-07: the dock stays open after a fillet/chamfer (picks cleared, value kept); once one has been
applied, each further complete pick is applied at once; Done applies what is picked and closes.
A3-03: a typed value is remembered when the dock closes, not dropped.
Chamfer's `apply` reports through `then` (the Receipt rule): it read `.succeeded` off what `invoke`
returned, which is a pending Receipt when the command runs in a worker.

The live half is the chamfer part of `sketch_dxf_a1_gui_check.py` and R1-B38 in `d7_sketch_gui_check.py`.

Runs without FoamCAD.
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins exist while this module runs, not for every module discover runs after it
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove



def _source(name):
    return (_MODULE / "Gui" / name).read_text(encoding="utf-8")


def _function(source, name):
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(source, node)
    raise AssertionError(name)


class TestTheDocksStayAndRemember(unittest.TestCase):
    def check_dock(self, name, param):
        show = _function(_source(name), "show")
        commit = _function(show, "commit")
        finish = _function(show, "finish")
        refresh = _function(show, "refresh")
        # stays open: a success clears the picks and arms the tool; only Done (close_after) closes
        self.assertIn("armed[0] = True", commit)
        self.assertIn("FoamGui.Selection.clearSelection()", commit)
        self.assertIn("if close_after and (result is None or result.succeeded):", commit)
        self.assertEqual(commit.count("finish()"), 2)  # Done while busy, Done after the result
        self.assertIn("lambda *_: commit(close_after=True)", show)
        # a complete pick applies at once once armed, never while one is running
        self.assertIn("if armed[0] and not busy[0]", refresh)
        self.assertIn("commit()", refresh)
        # a typed value outlives the dock
        self.assertIn('SetFloat("%s"' % param, finish)
        self.assertIn("typed_invalid[0] or rejected_key[0]", finish)
        # a late result never writes into a closed dock
        applied = _function(commit, "applied")
        self.assertLess(applied.index("if closed[0]:"), applied.index("status.setText(text)"))

    def test_fillet(self):
        self.check_dock("sketch_fillet.py", "SketchFilletRadius")

    def test_chamfer(self):
        self.check_dock("sketch_chamfer.py", "SketchChamferDistance")


class _Receipt:
    """What `invoke` returns for a command routed to a worker: no result yet."""

    def __init__(self):
        self.then = None


class TestChamferApplyFollowsTheReceiptRule(unittest.TestCase):
    def setUp(self):
        self.saved = {k: sys.modules.get(k) for k in ("FoamApp", "FoamGui", "Gui.commands", "Gui.sketch_chamfer",
                                                       "Gui.sketch_fillet")}
        sys.modules["FoamApp"] = types.ModuleType("FoamApp")
        sys.modules["FoamGui"] = types.ModuleType("FoamGui")
        self.calls = []
        self.returned = _Receipt()
        commands = types.ModuleType("Gui.commands")

        def invoke(command_id, then=None, **params):
            self.calls.append((command_id, params))
            if self.returned is not None:
                self.returned.then = then
            return self.returned

        commands.invoke = invoke
        sys.modules["Gui.commands"] = commands
        sys.modules.pop("Gui.sketch_chamfer", None)
        sys.modules.pop("Gui.sketch_fillet", None)
        import Gui.sketch_chamfer as chamfer  # noqa: PLC0415
        self.chamfer = chamfer
        self.picked = ([0, 1], "2 lines picked")
        chamfer.chamfer_lines = lambda _sketch: self.picked
        self.sketch = types.SimpleNamespace(Name="Sketch")
        self.got = []

    def tearDown(self):
        for key, module in self.saved.items():
            if module is None:
                sys.modules.pop(key, None)
            else:
                sys.modules[key] = module

    def then(self, result, text):
        self.got.append((result, text))

    def test_a_pending_receipt_reports_when_it_ends(self):
        returned = self.chamfer.apply(self.sketch, 2.0, 2.0, self.then)
        self.assertIs(returned, self.returned)
        self.assertEqual(self.got, [])  # nothing read off the pending receipt
        self.assertEqual(self.calls[0][0], "CAD.SKETCH.CHAMFER")
        self.assertNotIn("distance2", self.calls[0][1])
        done = types.SimpleNamespace(succeeded=True, message="")
        self.returned.then(done)
        self.assertEqual(self.got, [(done, "chamfered 2 mm")])

    def test_unequal_distances_and_a_refusal(self):
        self.chamfer.apply(self.sketch, 2.0, 3.0, self.then)
        self.assertIn("distance2", self.calls[0][1])
        refused = types.SimpleNamespace(succeeded=False, message="too long")
        self.returned.then(refused)
        self.assertEqual(self.got, [(refused, "refused: too long")])

    def test_distance_and_angle_sends_the_angle(self):
        """PLAN-024 4-C (BUG-2844): the dock's angle mode sends the operation's own `angle`, not a converted
        distance2, so the GUI and an MCP caller send the same parameters."""
        self.chamfer.apply(self.sketch, 2.0, 3.0, self.then, angle_deg=30.0)
        params = self.calls[0][1]
        self.assertNotIn("distance2", params)
        self.assertEqual((params["angle"].value, params["angle"].unit), (30.0, "deg"))
        done = types.SimpleNamespace(succeeded=True, message="")
        self.returned.then(done)
        self.assertEqual(self.got, [(done, "chamfered 2 mm at 30 deg")])

    def test_nothing_picked_reports_why_and_runs_nothing(self):
        self.picked = (None, "Pick a corner (sketch vertex) or two lines")
        self.assertIsNone(self.chamfer.apply(self.sketch, 2.0, 2.0, self.then))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.got, [(None, "Pick a corner (sketch vertex) or two lines")])

    def test_no_document(self):
        self.returned = None
        self.assertIsNone(self.chamfer.apply(self.sketch, 2.0, 2.0, self.then))
        self.assertEqual(self.got, [(None, "no active document")])


class _P:
    def __init__(self, x, y):
        self.x, self.y, self.z = float(x), float(y), 0.0

    def __sub__(self, other):
        return _P(self.x - other.x, self.y - other.y)

    @property
    def Length(self):  # noqa: N802 - FoamCAD API
        return (self.x ** 2 + self.y ** 2) ** 0.5


class TestChamferDistanceAndAngle(unittest.TestCase):
    """A3-07: the cut given by a distance on the first line and its angle to that line."""

    def setUp(self):
        import Gui.sketch_chamfer as chamfer  # noqa: PLC0415

        self.chamfer = chamfer

    def test_second_distance(self):
        d2 = self.chamfer.distance2_for_angle
        self.assertAlmostEqual(d2(2.0, 45.0, 90.0), 2.0)                 # square corner, 45 deg: equal legs
        self.assertAlmostEqual(d2(1.0, 30.0, 90.0), 1.0 / 3 ** 0.5)      # sin 30 / sin 120
        self.assertAlmostEqual(d2(1.0, 60.0, 60.0), 1.0)                 # equilateral cut-off triangle
        for bad in (0.0, 90.0, 120.0):
            with self.assertRaises(ValueError):
                d2(1.0, bad, 90.0)

    def test_corner_angle_from_the_shared_end(self):
        points = {(0, 1): _P(0, 0), (0, 2): _P(10, 0), (1, 1): _P(0, 5), (1, 2): _P(0, 0)}
        sketch = types.SimpleNamespace(getPoint=lambda g, end: points[(g, end)])
        self.assertAlmostEqual(self.chamfer.corner_angle_deg(sketch, [0, 1]), 90.0)
        points[(1, 1)] = _P(5, 5)
        self.assertAlmostEqual(self.chamfer.corner_angle_deg(sketch, [0, 1]), 45.0)
        points[(1, 2)] = _P(3, 3)
        with self.assertRaises(ValueError):
            self.chamfer.corner_angle_deg(sketch, [0, 1])

    def test_the_dock_has_the_mode(self):
        show = _function(_source("sketch_chamfer.py"), "show")
        self.assertIn('"FoamCADSketchChamferByAngle"', show)
        self.assertIn('_expression_spin_box("angle")(body)', show)
        self.assertIn("distance2_for_angle(first, float(angle.value()), corner_angle_deg(sketch, lines))", show)


class TestTheValueFieldsTakeExpressions(unittest.TestCase):
    """A3-10: the radius / distance fields are the 2C.5 expression boxes (arithmetic, units, parameter names),
    without a suffix, which would be evaluated as part of the typed text."""

    def test_fields(self):
        for name, count in (("sketch_fillet.py", 1), ("sketch_chamfer.py", 2)):
            show = _function(_source(name), "show")
            self.assertEqual(show.count('_expression_spin_box("length")(body)'), count, name)
            self.assertNotIn("QDoubleSpinBox", show, name)
            self.assertNotIn("setSuffix", show, name)


if __name__ == "__main__":
    unittest.main()
