"""CAD.SURFACE.THICKEN T6: per-face offsets (`face_offsets`; Plan/artifacts/thicken-w2-20261013/t6-faces/DESIGN.md).

DRAFT, to move into Test/ at integration (and register in CMakeLists / NATIVE_EXTRA). Oracles, per case:
one valid closed solid; volume = sum_i area_i * (o1_i + o2_i) (+ the analytic wedge / overlap terms of the L
fixture) within 0.1 % (flat) / 1 % (curved); the far skin of every face at that face's own offsets, by probes
that are independent of the tool's own verification (a point o - 2*TOL off the skin is inside the solid, a
point o + 2*TOL off is outside); nothing lost; refusals clean; one undo step; save / reopen / recompute.
"""
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_surface_thicken_native as base  # noqa: E402
from test_surface_thicken_native import FoamApp, OP, TOL, ThickenBase, native_reason  # noqa: E402

if FoamApp is not None:
    import Part  # noqa: E402
    from foamcad.cad import surface_utils as su  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402

    V = FoamApp.Vector


def _unit_normal(face, point):
    return su._normal(face, point)


def fx_coplanar(n=2):
    """n 10x10 faces side by side in z=0 with normal +Z, sharing n-1 edges."""
    shell = Part.makePolygon([V(10 * i, 0, 0) for i in range(n + 1)]).extrude(V(0, 10, 0))
    faces = sorted(shell.Faces, key=lambda f: f.CenterOfMass.x)
    faces = [f if _unit_normal(f, f.CenterOfMass).z > 0 else f.reversed() for f in faces]
    return Part.Compound(faces), lambda offs: sum(100.0 * (o1 + o2) for o1, o2 in offs), True


def fx_L():
    """X strip (20 wide, normal -Z) and Z strip (15 wide, normal -X), length 10; the normal side is convex.

    Volume: L * (w1 (a1 + a2) + w2 (b1 + b2) + pi/8 (a1^2 + b1^2) - a2 b2): slabs, the two sector halves of
    the wedge (radius a1 on the X strip's half, b1 on the Z strip's half), minus the concave overlap square.
    """
    w1, w2, L = 20.0, 15.0, 10.0
    wire = Part.makePolygon([V(0, 0, w2), V(0, 0, 0), V(w1, 0, 0)])
    faces = []
    for f in wire.extrude(V(0, L, 0)).Faces:
        into = _unit_normal(f, f.CenterOfMass).dot(V(1, 0, 1)) > 0
        faces.append(f.reversed() if into else f)
    faces.sort(key=lambda f: -f.CenterOfMass.x)   # the X strip is Face1

    def expected(offs):
        (a1, a2), (b1, b2) = offs
        return L * (w1 * (a1 + a2) + w2 * (b1 + b2) + math.pi / 8 * (a1 ** 2 + b1 ** 2) - a2 * b2)
    return Part.Compound(faces), expected, True


def fx_curved():
    """Two 45 degree patches of a R=10, h=20 cylinder with outward normals."""
    R, h, th = 10.0, 20.0, math.pi / 4
    circ = Part.Circle(V(0, 0, 0), V(0, 0, 1), R)
    wire = Part.Wire([Part.ArcOfCircle(circ, 0, th).toShape(), Part.ArcOfCircle(circ, th, 2 * th).toShape()])
    faces = []
    for f in sorted(wire.extrude(V(0, 0, h)).Faces, key=lambda f: f.CenterOfMass.y):
        c = f.CenterOfMass
        faces.append(f if _unit_normal(f, c).dot(V(c.x, c.y, 0)) > 0 else f.reversed())
    return (Part.Compound(faces),
            lambda offs: sum(th * h / 2 * ((R + o1) ** 2 - (R - o2) ** 2) for o1, o2 in offs), False)


def probes(shape, faces, offs):
    """[(label, ok)]: per face, the skin at its own offsets by inside / outside probes 2*TOL either way."""
    bad = []
    for k, (f, (o1, o2)) in enumerate(zip(faces, offs)):
        for p in base.samples(f, 3):
            n = _unit_normal(f, p)
            for s in (d for d in (o1, -o2) if d != 0):
                sign = 1.0 if s > 0 else -1.0
                inside_end = p + n * (s - sign * 2 * TOL)    # just short of the skin: material (if the skin is the outer one)
                outside_end = p + n * (s + sign * 2 * TOL)   # just beyond the skin: no material
                outer = abs(s) >= max(abs(o1), abs(o2))      # only the outer skin has air beyond it
                if shape.isInside(outside_end, 1e-7, True) and outer:
                    bad.append((k + 1, "beyond skin %g is solid" % s))
                if not shape.isInside(inside_end, 1e-7, True) and outer:
                    bad.append((k + 1, "short of skin %g is empty" % s))
    return bad


@unittest.skipIf(FoamApp is None, native_reason())
class ThickenFaceOffsets(ThickenBase):
    def thicken_faces(self, refs, o1, o2, face_offsets, reverse=None, **extra):
        mapping = {k: [Quantity(a, "mm"), Quantity(b, "mm")] for k, (a, b) in face_offsets.items()}
        return self.thicken_offsets(refs, o1, o2, reverse, face_offsets=mapping, **extra)

    def case(self, fx, default, per_face, flat_rel=1e-3, curved_rel=1e-2, undo=False):
        """Run THICKEN with default (o1, o2) and per_face {index: (o1, o2)}; judge the oracles."""
        shape, expected, flat = fx
        src = self.add_source(shape)
        faces = list(src.Shape.Faces)
        offs = [per_face.get(i, default) for i in range(len(faces))]
        refs = ["Src.Face%d" % (i + 1) for i in range(len(faces))]
        before = self.names()
        r = self.thicken_faces(refs, default[0], default[1], {"Src.Face%d" % (i + 1): o for i, o in per_face.items()})
        self.assertTrue(r.succeeded, "offsets %s: refused: %s" % (offs, r.message))
        obj = self.doc.getObject(r.created[0].identifier)
        solid = obj.Shape
        self.assertTrue(solid.isValid())
        self.assertEqual(len(solid.Solids), 1)
        self.assertTrue(all(s.isClosed() for s in solid.Solids[0].Shells))
        want = expected(offs)
        self.assertLessEqual(abs(solid.Volume - want) / want, flat_rel if flat else curved_rel,
                             "volume %.6g vs %.6g for %s" % (solid.Volume, want, offs))
        self.assertEqual(probes(solid.Solids[0], faces, offs), [])
        report = [a.payload for a in r.artifacts if a.kind == "thicken_report"][0]
        self.assertLessEqual(report["far_skin_error_mm"], TOL)
        if undo:
            self.assertTrue(self.run_op("DOC.HISTORY.UNDO").succeeded)
            self.assertEqual(self.names(), before)
        return obj, report

    # -- the plan's case and its variants
    def test_two_coplanar_faces_2_and_4(self):
        obj, rep = self.case(fx_coplanar(2), (1.0, 0.0), {0: (2.0, 0.0), 1: (4.0, 0.0)}, undo=True)
        self.assertAlmostEqual(obj.Shape.Volume, 600.0, delta=0.6)
        self.assertEqual(rep["transition_edges"], 1)

    def test_listed_face_only_unlisted_use_offset1_offset2(self):
        """Face 2 listed at 4 mm, face 1 follows offset1 = 2 mm."""
        obj, _ = self.case(fx_coplanar(2), (2.0, 0.0), {1: (4.0, 0.0)})
        self.assertAlmostEqual(obj.Shape.Volume, 600.0, delta=0.6)

    def test_equal_values_listed_make_the_uniform_solid(self):
        obj, rep = self.case(fx_coplanar(2), (2.0, 0.0), {0: (2.0, 0.0), 1: (2.0, 0.0)})
        self.assertNotEqual(rep.get("method"), "slabs_and_steps")   # the uniform route

    def test_both_sides_and_negative_offsets(self):
        for default, per in (((1.0, 1.0), {1: (2.0, 2.0)}), ((1.0, 1.0), {1: (3.0, 0.0)}),
                             ((1.0, -0.5), {1: (3.0, 0.0)}), ((-0.5, 1.0), {1: (0.0, 2.0)})):
            with self.subTest(default=default, per=per):
                self.setUp_fresh()
                self.case(fx_coplanar(2), default, per)

    def test_three_face_strip_three_values(self):
        for per in ({0: (1.0, 0.0), 1: (2.0, 0.0), 2: (3.0, 0.0)}, {0: (3.0, 0.0), 1: (1.0, 0.0), 2: (2.0, 0.0)},
                    {0: (1.0, 1.0), 1: (2.0, 1.0), 2: (0.0, 3.0)}):
            with self.subTest(per=per):
                self.setUp_fresh()
                self.case(fx_coplanar(3), (1.0, 0.0), per)

    def test_L_convex_edge_step_in_the_wedge(self):
        """1 mm / 3 mm over the convex edge: two sector halves, a step wall on the bisector."""
        for default, per in (((1.0, 0.0), {1: (3.0, 0.0)}), ((3.0, 0.0), {1: (1.0, 0.0)}),
                             ((1.0, 1.0), {1: (3.0, 0.0)}), ((2.0, 1.0), {1: (1.0, 2.0)})):
            with self.subTest(default=default, per=per):
                self.setUp_fresh()
                obj, rep = self.case(fx_L(), default, per)
                self.assertEqual(rep["wedges"], 1)

    def test_curved_pair(self):
        for default, per in (((2.0, 0.0), {1: (4.0, 0.0)}), ((2.0, 1.0), {1: (1.0, 3.0)})):
            with self.subTest(default=default, per=per):
                self.setUp_fresh()
                self.case(fx_curved(), default, per)

    def test_reverse_applies_to_every_face(self):
        """reverse flips the first face's normal, so every face's First Offset goes the other way."""
        src = self.add_source(fx_coplanar(2)[0])
        r = self.thicken_faces(["Src.Face1", "Src.Face2"], 2.0, 0.0, {"Src.Face2": (4.0, 0.0)}, reverse=True)
        self.assertTrue(r.succeeded, r.message)
        solid = self.doc.getObject(r.created[0].identifier).Shape
        self.assertAlmostEqual(solid.Volume, 600.0, delta=0.6)
        self.assertLess(solid.BoundBox.ZMax, 1e-6)
        self.assertAlmostEqual(solid.BoundBox.ZMin, -4.0, delta=TOL)
        self.assertIsNotNone(src)

    def test_whole_object_source_with_face_keys(self):
        self.add_source(fx_coplanar(2)[0])
        r = self.thicken_offsets(["Src"], 2.0, 0.0, None,
                                 face_offsets={"Src.Face2": [Quantity(4, "mm"), Quantity(0, "mm")]})
        self.assertTrue(r.succeeded, r.message)
        self.assertAlmostEqual(self.doc.getObject(r.created[0].identifier).Shape.Volume, 600.0, delta=0.6)

    # -- the feature stays parametric
    def test_feature_property_edit_recomputes(self):
        self.add_source(fx_coplanar(2)[0])
        r = self.thicken_faces(["Src.Face1", "Src.Face2"], 2.0, 0.0, {"Src.Face2": (4.0, 0.0)})
        self.assertTrue(r.succeeded, r.message)
        obj = self.doc.getObject(r.created[0].identifier)
        self.assertEqual(json.loads(obj.FaceOffsets), {"Src.Face2": [4.0, 0.0]})
        obj.FaceOffsets = json.dumps({"Src.Face2": [6.0, 0.0]})
        self.doc.recompute()
        self.assertAlmostEqual(obj.Shape.Volume, 100 * 2 + 100 * 6, delta=0.8)

    def test_save_reopen_recompute(self):
        self.add_source(fx_coplanar(2)[0])
        r = self.thicken_faces(["Src.Face1", "Src.Face2"], 2.0, 0.0, {"Src.Face2": (4.0, 0.0)})
        name = r.created[0].identifier
        path = str(Path(tempfile.mkdtemp()) / "t6.FCStd")
        self.doc.saveCopy(path)
        doc = FoamApp.openDocument(path)
        try:
            obj = doc.getObject(name)
            obj.touch()
            doc.recompute()
            self.assertTrue(obj.isValid())
            self.assertAlmostEqual(obj.Shape.Volume, 600.0, delta=0.6)
        finally:
            FoamApp.closeDocument(doc.Name)

    # -- refusals: typed INVALID_INPUT, document unchanged
    def refused(self, face_offsets, o1=2.0, o2=0.0, refs=("Src.Face1", "Src.Face2"), **extra):
        def call():
            params = {"name": "Thk", "source": list(refs), "offset1": Quantity(o1, "mm"),
                      "offset2": Quantity(o2, "mm"), "face_offsets": face_offsets}
            params.update(extra)
            return self.run_op(OP, **params)
        return self.assert_clean_refusal(call, code="INVALID_INPUT")

    def test_listed_face_not_in_the_source_is_refused(self):
        self.add_source(fx_coplanar(3)[0])
        r = self.refused({"Src.Face3": [Quantity(4, "mm"), Quantity(0, "mm")]})   # exists, but not picked
        self.assertIn("Src.Face3", r.message)
        r = self.refused({"Src.Face9": [Quantity(4, "mm"), Quantity(0, "mm")]})   # not a face of Src
        self.assertIn("Src.Face9", r.message)
        r = self.refused({"Other.Face1": [Quantity(4, "mm"), Quantity(0, "mm")]})
        self.assertIn("Other.Face1", r.message)

    def test_malformed_face_offsets_are_refused(self):
        self.add_source(fx_coplanar(2)[0])
        q = lambda v: Quantity(v, "mm")  # noqa: E731
        for bad in ([], "Src.Face1", {"Src.Face1": q(2)}, {"Src.Face1": [q(2)]}, {"Src.Face1": [q(2), q(0), q(1)]},
                    {"Src.Face1": "2 mm"}, {"Src.Face1": ["x", q(0)]}, {"Face1": [q(2), q(0)]},
                    {"Src.Edge1": [q(2), q(0)]}, {"Src": [q(2), q(0)]}):
            with self.subTest(bad=bad):
                self.refused(bad)

    def test_pair_rules_are_those_of_offset1_offset2(self):
        """offset1 + offset2 must exceed the tolerance for every listed face."""
        self.add_source(fx_coplanar(2)[0])
        q = lambda v: Quantity(v, "mm")  # noqa: E731
        self.refused({"Src.Face2": [q(0.005), q(0)]})
        self.refused({"Src.Face2": [q(1), q(-1)]})
        self.refused({"Src.Face2": [q(0.05), q(0.04)]}, tolerance=q(0.1))

    def test_face_offsets_with_legacy_thickness_is_accepted(self):
        """Fix round 2 (T6 c): the legacy thickness is the pair of the faces face_offsets does not list."""
        self.add_source(fx_coplanar(2)[0])
        q = lambda v: Quantity(v, "mm")  # noqa: E731
        r = self.run_op(OP, name="Thk", source=["Src.Face1", "Src.Face2"], thickness=q(2),
                        face_offsets={"Src.Face2": [q(4), q(0)]})
        self.assertTrue(r.succeeded, r.message)
        self.assertAlmostEqual(self.doc.getObject("Thk").Shape.Volume, 600.0, delta=0.6)

    def test_solids_touching_only_along_the_edge_are_refused(self):
        """Face 1 only above, face 2 only below: the solids would meet along a line."""
        self.add_source(fx_coplanar(2)[0])
        q = lambda v: Quantity(v, "mm")  # noqa: E731
        r = self.refused({"Src.Face2": [q(0), q(4)]})
        self.assertIn("touch", r.message)


if __name__ == "__main__":
    unittest.main()
