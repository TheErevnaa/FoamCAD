# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane B4, owner decision D25 (BUG-3936): the Circular Pattern default axis.

A picked straight or circular edge, or a cylindrical face of another object, gives the axis; otherwise a loose solid
turns about an axis through its centroid (never the world origin), written explicitly as `centre`; a PartDesign
Body keeps its own origin axes. The op reads a circular edge's and a cylindrical face's axis. Stand-ins only; the
live replay is listed in Plan/artifacts/plan-027-20261124/B4/FIXES.md.
"""
import inspect
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import commands  # noqa: E402
    from foamcad.cad import features, partdesign  # noqa: E402
    from foamcad.cad.handlers import GeometryError  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _V:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        if isinstance(x, _V):
            x, y, z = x.x, x.y, x.z
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __sub__(self, other):
        return _V(self.x - other.x, self.y - other.y, self.z - other.z)

    def normalize(self):
        length = (self.x ** 2 + self.y ** 2 + self.z ** 2) ** 0.5
        return _V(self.x / length, self.y / length, self.z / length)

    def tuple(self):
        return (self.x, self.y, self.z)


def _edge(type_id, **kw):
    return types.SimpleNamespace(Curve=types.SimpleNamespace(TypeId=type_id, **kw), **{
        k: v for k, v in kw.items() if k == "Vertexes"})


def _face(kind, **kw):
    return types.SimpleNamespace(Surface=type(kind, (), kw)())


def _document(**objects):
    return types.SimpleNamespace(getObject=lambda name: objects.get(name))


def _solid(**elements):
    return types.SimpleNamespace(Shape=types.SimpleNamespace(getElement=elements.__getitem__))


class AxisPicksTest(unittest.TestCase):
    def setUp(self):
        self.doc = _document(
            Disk=_solid(Edge1=_edge("Part::GeomCircle"), Edge2=_edge("Part::GeomLine"),
                        Edge3=_edge("Part::GeomBSplineCurve"), Face1=_face("Cylinder")),
            Shaft=_solid(Face1=_face("Cylinder"), Face2=_face("Plane"), Face3=_face("Cone")))

    def refs(self, refs, in_body=False):
        with mock.patch.object(commands.FoamApp, "ActiveDocument", self.doc, create=True):
            return commands.circular_axis_refs(refs, "Disk", in_body)

    def test_straight_and_circular_edges_and_other_cylinders(self):
        picks = ["Disk.Edge1", "Disk.Edge2", "Disk.Edge3", "Shaft.Face1", "Shaft.Face2", "Shaft.Face3",
                 "Gone.Edge1", "Disk.Edge9"]
        self.assertEqual(self.refs(picks), ("Disk.Edge1", "Disk.Edge2", "Shaft.Face1", "Shaft.Face3"))

    def test_patterned_solid_face_is_not_an_axis(self):
        self.assertEqual(self.refs(["Disk.Face1"]), ())

    def test_body_takes_edges_only(self):
        self.assertEqual(self.refs(["Shaft.Face1", "Disk.Edge1"], in_body=True), ("Disk.Edge1",))


def _shape(volume, com, box=None):
    return types.SimpleNamespace(Volume=volume, CenterOfMass=_V(*com),
                                 BoundBox=types.SimpleNamespace(Center=_V(*(box or com))))


class CentroidTest(unittest.TestCase):
    def test_far_solid_is_its_own_centre(self):
        self.assertEqual(commands.shapes_centroid([_shape(8.0, (635.0, -20.0, 5.0))]), (635.0, -20.0, 5.0))

    def test_volume_weighted(self):
        self.assertEqual(commands.shapes_centroid([_shape(1.0, (0, 0, 0)), _shape(3.0, (4, 8, 0))]),
                         (3.0, 6.0, 0.0))

    def test_no_volume_uses_box_centre(self):
        self.assertEqual(commands.shapes_centroid([_shape(0.0, (0, 0, 0), box=(2, 2, 2))]), (2.0, 2.0, 2.0))


class CentreParamTest(unittest.TestCase):
    def go(self, axis, centre, in_body):
        values = {"axis": axis, "centre_x": centre[0], "centre_y": centre[1], "centre_z": centre[2]}
        return commands.circular_centre_param(values, in_body)

    def test_loose_world_axis_always_writes_centre(self):
        self.assertEqual(self.go("Z", (0.0, 0.0, 0.0), False)["centre"], [0.0, 0.0, 0.0])
        self.assertEqual(self.go("X", (635.0, 1.0, 2.0), False)["centre"], [635.0, 1.0, 2.0])

    def test_body_keeps_origin_axes(self):
        self.assertNotIn("centre", self.go("Z", (0.0, 0.0, 0.0), True))
        self.assertIn("centre", self.go("Z", (1.0, 0.0, 0.0), True))  # typed: the op says it is refused

    def test_edge_carries_its_own_line(self):
        out = self.go("Disk.Edge1", (5.0, 5.0, 5.0), False)
        self.assertNotIn("centre", out)
        self.assertNotIn("centre_x", out)

    def test_in_part_body(self):
        body = types.SimpleNamespace(TypeId="PartDesign::Body")
        feature = types.SimpleNamespace(TypeId="PartDesign::Pad", getParentGeoFeatureGroup=lambda: body)
        loose = types.SimpleNamespace(TypeId="Part::Feature", getParentGeoFeatureGroup=lambda: None)
        self.assertTrue(commands.in_part_body(body))
        self.assertTrue(commands.in_part_body(feature))
        self.assertFalse(commands.in_part_body(loose))


class FormWiringTest(unittest.TestCase):
    def test_form_uses_the_rules(self):
        source = inspect.getsource(commands.PatternCircular.Activated)
        for call in ("circular_axis_refs(", "LateCentroid(", "circular_centre_param(values, in_body)",
                     "_circular_axis_overlay(dock, base_obj, in_body)"):
            self.assertIn(call, source)

    def test_axis_and_centre_stay_in_view(self):
        source = inspect.getsource(commands.PatternCircular.Activated)
        for name in ('"axis"', '"centre_x"', '"centre_y"', '"centre_z"'):
            line = next(chunk for chunk in source.split("OptionField(")[1:] if chunk.lstrip().startswith(name))
            self.assertNotIn("group=", line.split("),")[0], name)


class OpAxisLineTest(unittest.TestCase):
    """The op turns about a circular edge's or a cylindrical face's own axis, through its centre."""

    def line(self, axis, element):
        ctx = types.SimpleNamespace(command=types.SimpleNamespace(command_id="CAD.PATTERN.CIRCULAR"))
        obj = types.SimpleNamespace(Shape=types.SimpleNamespace(getElement=lambda sub: element))
        with mock.patch.object(features, "_foamcad", lambda: types.SimpleNamespace(Vector=_V)), \
                mock.patch.object(partdesign, "_link_sub", lambda c, ref, what, prefix: (obj, str(ref).split(".")[1])):
            return features._axis_line(ctx, axis)

    def test_world_axis_has_no_point(self):
        direction, point = self.line("z", None)
        self.assertEqual((direction.tuple(), point), ((0.0, 0.0, 1.0), None))

    def test_circular_edge(self):
        edge = _edge("Part::GeomCircle", Axis=_V(0, 0, 2), Center=_V(600, 10, 0))
        direction, point = self.line("Disk.Edge1", edge)
        self.assertEqual((direction.tuple(), point.tuple()), ((0.0, 0.0, 1.0), (600.0, 10.0, 0.0)))

    def test_cylindrical_face(self):
        face = _face("Cylinder", Axis=_V(1, 0, 0), Center=_V(0, 50, 50))
        direction, point = self.line("Shaft.Face1", face)
        self.assertEqual((direction.tuple(), point.tuple()), ((1.0, 0.0, 0.0), (0.0, 50.0, 50.0)))

    def test_straight_edge(self):
        edge = _edge("Part::GeomLine", Vertexes=[types.SimpleNamespace(Point=_V(1, 1, 0)),
                                                 types.SimpleNamespace(Point=_V(1, 1, 4))])
        direction, point = self.line("Disk.Edge2", edge)
        self.assertEqual((direction.tuple(), point.tuple()), ((0.0, 0.0, 1.0), (1.0, 1.0, 0.0)))

    def test_other_curves_refused(self):
        with self.assertRaisesRegex(GeometryError, "not a straight edge, a circular edge or a cylindrical face"):
            self.line("Disk.Edge3", _edge("Part::GeomBSplineCurve"))
        with self.assertRaisesRegex(GeometryError, "cylindrical face"):
            self.line("Shaft.Face2", _face("Plane"))

    def test_both_op_paths_use_it(self):
        self.assertIn("_axis_line(ctx, axis)", inspect.getsource(features.pattern_circular))
        self.assertIn('_axis_line(ctx, params.get("axis", "Z"))', inspect.getsource(features._ext_pattern))


if __name__ == "__main__":
    unittest.main()
