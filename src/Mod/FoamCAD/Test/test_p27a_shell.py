# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane A: Shell on real bodies (BUG-3906, BUG-3664, BUG-3821), on plain doubles.

The geometry (the face-by-face wall of ``stack.column_shell``) was probed headless on the PLAN-026 walk
copies; these pin the decisions around it: the self-intersection refusal names the step, the
"try a smaller thickness" hint is given only when a thinner wall builds, and a face whose curvature is
tighter than the wall is named with the thickness that fits.
"""
import unittest
from types import SimpleNamespace

from foamcad.cad import features
from foamcad.direct import handlers, stack


class _Shape:
    def __init__(self, crossing=False, solid=True):
        self.crossing, self.Solids = crossing, ([object()] if solid else [])

    def check(self, bop=False):
        if self.crossing and bop:
            raise ValueError("Shape is invalid: BOPAlgo_SelfIntersect")


def _obj(name, crossing, *inputs):
    return SimpleNamespace(Name=name, Label=name, Shape=_Shape(crossing), OutList=list(inputs))


class TestCrossingStep(unittest.TestCase):
    """BUG-3906: M8's faces cross from its first Fillet on, M10's from the imported body."""

    def test_clean_body_has_no_crossing(self):
        self.assertIsNone(handlers.crossing_step(_obj("Box", False), full=True))

    def test_names_the_earliest_crossing_step(self):
        fusion = _obj("Fusion", False, _obj("Pad", False))
        fillet = _obj("Fillet", True, fusion)
        pull = _obj("PullRadius002", True, _obj("Fillet001", True, fillet))
        text = handlers.crossing_step(pull, full=True)
        self.assertIn("starts at the step Fillet:", text)
        self.assertNotIn("Fillet001", text)

    def test_imported_body_is_named_as_such(self):
        chamfer = _obj("Chamfer004", True, _obj("Schenkel", True))
        self.assertIn("Schenkel, which has no earlier step (an imported or fixed body)",
                      handlers.crossing_step(chamfer, full=True))
        self.assertIn("has no earlier step", handlers.crossing_step(_obj("Import", True), full=True))

    def test_a_sketch_input_is_not_a_step(self):
        sketch = SimpleNamespace(Name="Sketch", Label="Sketch", Shape=_Shape(True, solid=False), OutList=[])
        self.assertIn("its own last step, Pad", handlers.crossing_step(_obj("Pad", True, sketch), full=True))

    def test_other_check_failures_are_not_called_crossing(self):
        shape = SimpleNamespace(check=lambda bop=False: (_ for _ in ()).throw(ValueError("BRepCheck_NotClosed")))
        self.assertFalse(handlers._self_intersecting(shape))


class _Probe:
    def __init__(self, works):
        self.works, self.Faces = works, [object(), object()]

    def copy(self):
        return self

    def _made(self):
        if not self.works:
            raise RuntimeError("Geom_BSplineSurface: Weights values too small")
        return SimpleNamespace(isValid=lambda: True, isNull=lambda: False, Solids=[object()], Shells=[])

    def makeThickness(self, *args):
        return self._made()

    def makeOffsetShape(self, *args, **kw):
        return self._made()


class TestThinnerHint(unittest.TestCase):
    """BUG-3664: "try a smaller thickness" was given at 0.3 mm on the drone airframe, where 0.03 fails too."""

    def test_no_smaller_thickness_hint_when_thinner_fails(self):
        text = features.thinner_hint(_Probe(False), [2], 0.3)
        self.assertNotIn("try a smaller thickness", text)
        self.assertIn("0.03 mm wall fails too", text)
        self.assertNotIn("Weights", text)

    def test_hint_when_thinner_builds(self):
        self.assertIn("try a smaller thickness", features.thinner_hint(_Probe(True), [2], 2.0))
        self.assertIn("0.2 mm wall builds", features.thinner_hint(_Probe(True), (), 2.0))

    def test_failure_messages_no_longer_hint_unconditionally(self):
        source = open(features.__file__, encoding="utf-8").read()
        start = source.index("def shell(ctx")
        body = source[start:source.index("def _feature_kind", start)]
        self.assertNotIn("try a smaller thickness", body)
        self.assertIn("thinner_hint(", body)


class _Surface:
    pass


class Cylinder(_Surface):
    Radius = 0.5


class Toroid(_Surface):
    MinorRadius = 0.7
    MajorRadius = 6.0


class BSplineSurface(_Surface):
    pass


class TestTightFace(unittest.TestCase):
    """BUG-3906: M7's Shell names the 0.5 mm round that a 1.3 mm wall cannot follow, and the wall that fits."""

    def test_round_tighter_than_wall(self):
        text = stack._tight_face(SimpleNamespace(Surface=Cylinder()), 13, 1.3)
        self.assertEqual(text, "Face13 (a cylinder of radius 0.5 mm) is tighter than the 1.3 mm wall; "
                               "use a wall under 0.5 mm, or open that face too")
        self.assertTrue(handlers._TIGHT_FACE.search("DIRECT.SHELL: " + text))

    def test_torus_uses_its_minor_radius(self):
        self.assertIn("radius 0.7 mm", stack._tight_face(SimpleNamespace(Surface=Toroid()), 2, 0.7))

    def test_freeform_face(self):
        text = stack._tight_face(SimpleNamespace(Surface=BSplineSurface()), 5, 0.8, "thinner")  # BUG-3664: probed
        self.assertIn("Face5 (a freeform surface) cannot be offset inward by 0.8 mm", text)
        self.assertTrue(handlers._TIGHT_FACE.search(text))

    def test_offset_method_text_is_not_a_tight_face(self):
        self.assertFalse(handlers._TIGHT_FACE.search(
            "DIRECT.SHELL: the body cannot be offset inward by 1.8 mm (Null shape)"))


class TestShellFlow(unittest.TestCase):
    """BUG-3906: the split and tight-face reasons reach the user; the column wall is tried for every body."""

    def test_split_and_face_errors_are_direct_edit_errors(self):
        self.assertTrue(issubclass(stack.ShellSplitError, stack.DirectEditError))
        self.assertTrue(issubclass(stack.ShellFaceError, stack.DirectEditError))

    def test_compute_shell_falls_back_to_the_column_wall(self):
        source = open(stack.__file__, encoding="utf-8").read()
        body = source[source.index("def compute_shell("):source.index("def _offset_shell(")]
        self.assertEqual(body.count("column_shell(material, opened"), 2)
        self.assertIn("except (ShellSplitError, ShellFaceError, ShellSlowError):", body)

    def test_openings_matched_by_geometry(self):
        """The stack resolved the picked face on the compound; isSame on the solid missed it, so the
        ArmFL wall came out closed (no opening) and was committed."""
        source = open(stack.__file__, encoding="utf-8").read()
        body = source[source.index("def column_shell("):source.index("def compute_shell(")]
        self.assertIn("the faces to open were not found on the body", body)
        self.assertNotIn("isSame", body)


class TestScaleKeepsPlanes(unittest.TestCase):
    """BUG-3729: a per-axis scale turned every planar face into a B-spline."""

    def test_non_uniform_scale_restores_planes(self):
        from foamcad.cad import scale_feature  # noqa: PLC0415
        source = open(scale_feature.__file__, encoding="utf-8").read()
        body = source[source.index("def _scaled("):source.index("def scale(")]
        self.assertIn("_keep_planes(copy.transformGeometry(matrix), 1e-5)", body)  # tilted faces miss 1e-7
        self.assertIn("flat faces stay planes", source)


class _Vec:
    def __init__(self, x, y, z):
        self.v = (x, y, z)
        self.Length = sum(c * c for c in self.v) ** 0.5

    def getAngle(self, other):
        import math  # noqa: PLC0415
        dot = sum(a * b for a, b in zip(self.v, other.v)) / (self.Length * other.Length)
        return math.acos(max(-1.0, min(1.0, dot)))


class TestFillRoundTorus(unittest.TestCase):
    """BUG-3733: the torus round at the foot of a boss was refused as 'not a round'."""

    def _shape(self, other_normal):
        import sys  # noqa: PLC0415
        part = sys.modules.get("Part")
        edge = SimpleNamespace(FirstParameter=0.0, LastParameter=1.0, valueAt=lambda u: (0, 0, 0),
                               isSeam=lambda face: False)
        surface = SimpleNamespace(parameter=lambda p: (0.0, 0.0))
        torus = SimpleNamespace(Edges=[edge], Surface=surface, normalAt=lambda u, v: _Vec(0, 0, 1))
        torus.isSame = lambda o: o is torus
        plate = SimpleNamespace(Surface=surface, normalAt=lambda u, v: other_normal, isSame=lambda o: False)
        shape = SimpleNamespace(Faces=[torus], ancestorsOfType=lambda e, kind: [torus, plate])
        return shape, part

    def test_smooth_junction_found_on_the_brep(self):
        import sys  # noqa: PLC0415
        fake = SimpleNamespace(Face=object)
        saved = sys.modules.get("Part")
        sys.modules["Part"] = fake
        try:
            shape, _ = self._shape(_Vec(0, 0, 1))
            self.assertTrue(handlers._meets_smoothly(shape, 1))
            shape, _ = self._shape(_Vec(1, 0, 0))
            self.assertFalse(handlers._meets_smoothly(shape, 1))
        finally:
            if saved is None:
                sys.modules.pop("Part", None)
            else:
                sys.modules["Part"] = saved


class TestBlendGuardCost(unittest.TestCase):
    """BUG-3983: the self-intersection pass costs about 40 s on the drone airframe; it runs for freeform edges
    only and once per shape."""

    def test_verdict_is_kept_per_shape(self):
        calls = []

        class Counted(_Shape):
            def hashCode(self):
                return 4711

            def check(self, bop=False):
                calls.append(bop)
                super().check(bop)
        from foamcad.cad import handlers as cad  # noqa: PLC0415
        cad._CROSSING_SEEN.clear()
        shape = Counted(crossing=True)
        self.assertTrue(cad._self_intersecting(shape))
        self.assertTrue(cad._self_intersecting(shape))
        self.assertEqual(len(calls), 1)

    def test_only_freeform_edges_are_checked(self):
        from foamcad.cad import handlers as cad  # noqa: PLC0415

        def edge(kind):
            return SimpleNamespace(Curve=type(kind, (), {})())
        shape = SimpleNamespace(Edges=[edge("Line"), edge("Circle"), edge("BSplineCurve")])
        self.assertFalse(cad._freeform_edges(shape, [1, 2]))
        self.assertTrue(cad._freeform_edges(shape, [2, 3]))


class TestBlendCrossingWording(unittest.TestCase):
    """BUG-3833: on the crossing M10 import some edges take a fillet and others do not, so the refusal must not
    claim that every size fails."""

    def test_no_any_size_claim(self):
        from foamcad.cad import handlers as cad  # noqa: PLC0415
        source = open(cad.__file__, encoding="utf-8").read()
        body = source[source.index("def _blend("):]
        body = body[:body.index("def _blend_works(")]
        self.assertNotIn("fails at any size", body)
        self.assertIn("some edges take one, others fail at every size", body)


if __name__ == "__main__":
    unittest.main()
