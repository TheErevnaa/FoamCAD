# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2480: CAD.REVOLVE's axis point and direction, the parts that need no FoamCAD (plain CPython).

`revolve_axis_base_check.py` builds the revolutions under FoamCADCmd.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})


def _stub(name):
    module = sys.modules.get(name) or _STUBS.stubs.get(name)
    if module is None:
        module = types.ModuleType(name)
        _STUBS.stubs[name] = module  # BUG-2453: in sys.modules only while this module imports and runs
    return module


_stub("FoamApp").ActiveDocument = None
_gui = _stub("FoamGui")
if not hasattr(_gui, "Selection"):
    _gui.Selection = types.SimpleNamespace(getSelection=lambda: [], getSelectionEx=lambda: [])

with _STUBS:
    from foamcad.facade import Quantity  # noqa: E402
    from foamcad.facade.param_spec import SPEC  # noqa: E402
    from foamcad.facade.params import DECLARED  # noqa: E402
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def mm(v):
    return Quantity(float(v), "mm")


class Schema(unittest.TestCase):
    def test_axis_base_is_declared(self):
        self.assertIn("axis_base", DECLARED["CAD.REVOLVE"])
        self.assertIn("base", DECLARED["CAD.REVOLVE"])  # still the solid or Body the revolve is added to

    def test_axis_base_takes_a_point_of_lengths(self):
        spec = SPEC["CAD.REVOLVE"]["axis_base"].type
        self.assertTrue(spec.accepts([mm(30), mm(0), mm(0)]))
        self.assertFalse(spec.accepts([mm(30), mm(0)]))
        self.assertFalse(spec.accepts("Body"))
        self.assertIn("Base.x", SPEC["CAD.REVOLVE"]["axis_base"].description)

    def test_axis_takes_a_direction_as_well_as_the_names(self):
        spec = SPEC["CAD.REVOLVE"]["axis"].type
        for value in ("X", "z", "V_Axis", "auto", "Axis0", "Rod.Edge3", [0, 0, 1], [1.0, 0.0, 1.0]):
            with self.subTest(value=value):
                self.assertTrue(spec.accepts(value))
        for value in ([0, 1], [0, 0, 1, 0], "W"):
            with self.subTest(value=value):
                self.assertFalse(spec.accepts(value))


class PanelAxis(unittest.TestCase):
    """The Revolve form's Axis choice, Axis direction and Axis point become `axis` / `axis_base`."""

    def test_a_world_axis_through_a_point(self):
        values = commands.revolve_axis_choice({"axis": "Z", "axis_point": (30.0, 0.0, 0.0),
                                               "axis_direction": (0.0, 0.0, 1.0), "axis_ref": ""})
        self.assertEqual(values["axis"], "Z")
        self.assertEqual([float(q.value) for q in values["axis_base"]], [30.0, 0.0, 0.0])
        self.assertEqual({str(q.unit) for q in values["axis_base"]}, {"mm"})

    def test_a_direction(self):
        values = commands.revolve_axis_choice({"axis": commands.AXIS_DIRECTION, "axis_direction": (1.0, 0.0, 1.0),
                                               "axis_point": (25.0, 0.0, 0.0)})
        self.assertEqual(values["axis"], [1.0, 0.0, 1.0])
        self.assertEqual([float(q.value) for q in values["axis_base"]], [25.0, 0.0, 0.0])
        with self.assertRaisesRegex(ValueError, "Axis direction"):
            commands.revolve_axis_choice({"axis": commands.AXIS_DIRECTION, "axis_direction": None})

    def test_the_origin_and_a_fixed_axis_send_no_point(self):
        self.assertEqual(commands.revolve_axis_choice({"axis": "X", "axis_point": (0.0, 0.0, 0.0)}), {"axis": "X"})
        for axis in ("V_Axis", "H_Axis", "auto"):
            with self.subTest(axis=axis):
                self.assertEqual(commands.revolve_axis_choice({"axis": axis, "axis_point": (30.0, 0.0, 0.0)}),
                                 {"axis": axis})
        values = commands.revolve_axis_choice({"axis": commands.PICKED_AXIS, "axis_ref": "Rod.Edge3",
                                               "axis_point": (30.0, 0.0, 0.0)})
        self.assertEqual(values, {"axis": "Rod.Edge3"})

    def test_a_picked_axis_is_the_reference_a_typed_one_gives(self):
        """A datum line pick ('DL.Line', the element a datum's view gives) is the typed 'DL.Edge1' (the line's
        one edge, what revolve_axis_base_check builds about); an edge or a sketch line pick is itself."""
        for picked, typed in (("DL.Line", "DL.Edge1"), ("Other.Edge1", "Other.Edge1"),
                              ("AxSk.Edge1", "AxSk.Edge1")):
            with self.subTest(picked=picked):
                values = commands.revolve_axis_choice({"axis": commands.PICKED_AXIS, "axis_ref": picked})
                self.assertEqual(values, {"axis": typed})
                self.assertEqual(commands.axis_edge_ref(typed), typed)

    def test_the_axis_edge_box_takes_a_datum_line_pick(self):
        from Gui.pick_list import PickList, Slot, kind_of  # noqa: PLC0415

        self.assertEqual(kind_of("DL.Line"), "Line")
        model = PickList([Slot("axis_ref", "Axis edge", ("Edge", "Line"), 1)])
        self.assertEqual(model.add_to("axis_ref", "DL.Line"), "axis_ref")


class _V:
    """Just enough of FoamApp.Vector for the drawn axis."""

    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __sub__(self, o):
        return _V(self.x - o.x, self.y - o.y, self.z - o.z)

    @property
    def Length(self):  # noqa: N802 - FoamCAD API
        return (self.x ** 2 + self.y ** 2 + self.z ** 2) ** 0.5

    def normalize(self):
        n = self.Length
        return _V(self.x / n, self.y / n, self.z / n)


class _Move:
    """A translation, as the container frame (`getGlobalPlacement() * Placement.inverse()`)."""

    def __init__(self, dx=0.0):
        self.dx = dx
        self.Rotation = types.SimpleNamespace(multVec=lambda v: _V(v.x, v.y, v.z))

    def multiply(self, _other):
        return self

    def inverse(self):
        return self

    def multVec(self, v):
        return _V(v.x + self.dx, v.y, v.z)


class DrawnPickedAxis(unittest.TestCase):
    """BUG-2539: a PartDesign::Line datum is an infinite edge (no end points); its axis is still drawn."""

    def line(self, edge):
        obj = types.SimpleNamespace(getSubObject=lambda sub: edge if sub == "Edge1" else None,
                                    getGlobalPlacement=lambda: _Move(5.0), Placement=_Move(5.0))
        doc = types.SimpleNamespace(getObject=lambda name: obj if name == "DL" else None)
        app = sys.modules["FoamApp"]
        saved = (getattr(app, "ActiveDocument", None), getattr(app, "Vector", None))
        app.ActiveDocument, app.Vector = doc, _V
        try:
            return commands.revolve_axis_line(None, {"axis": commands.PICKED_AXIS, "axis_ref": "DL.Line"})
        finally:
            app.ActiveDocument, app.Vector = saved

    def test_an_infinite_datum_edge_draws_through_its_location(self):
        Line = type("Line", (), {})  # noqa: N806 - the curve type the code reads by name
        curve = Line()
        curve.Location, curve.Direction = _V(30, 0, 0), _V(0, 0, 2)
        point, direction = self.line(types.SimpleNamespace(Curve=curve, Vertexes=[]))
        self.assertEqual((point.x, point.y, point.z), (35.0, 0.0, 0.0))
        self.assertEqual((direction.x, direction.y, direction.z), (0.0, 0.0, 1.0))

    def test_a_bounded_edge_still_draws_between_its_ends(self):
        LineSegment = type("LineSegment", (), {})  # noqa: N806
        ends = [types.SimpleNamespace(Point=_V(30, 0, 0)), types.SimpleNamespace(Point=_V(30, 10, 0))]
        point, direction = self.line(types.SimpleNamespace(Curve=LineSegment(), Vertexes=ends))
        self.assertEqual((point.x, direction.y), (35.0, 1.0))


if __name__ == "__main__":
    unittest.main()
