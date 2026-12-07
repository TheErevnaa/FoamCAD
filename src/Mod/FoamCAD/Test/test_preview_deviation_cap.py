# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2403: a preview's deviation reading samples only changed faces and never more than a capped grid.

Plain CPython for the selection and the cap plan; the kernel case runs only where Part imports (FoamCADCmd).
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins exist while this module runs, not for every module discover runs after it
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp")})
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


try:
    import Part  # noqa: F401
except ImportError:
    Part = None
if not hasattr(Part, "makeBox"):  # absent, or another test's stand-in module
    Part = None


class _Box:
    def __init__(self, *v):
        self.XMin, self.YMin, self.ZMin, self.XMax, self.YMax, self.ZMax = v


class _Face:
    def __init__(self, tshape, bounds, kind="Part::GeomBSplineSurface", corners=((0, 0, 0),), edges=None):
        self.tshape, self.BoundBox = tshape, _Box(*bounds)
        self.Surface, self.Orientation = types.SimpleNamespace(TypeId=kind), "Forward"
        self.Edges = [_Edge("Part::GeomLineSegment", (0, 0, 0))] * 4 if edges is None else edges
        self.Vertexes = [types.SimpleNamespace(Point=types.SimpleNamespace(x=x, y=y, z=z)) for x, y, z in corners]

    def isPartner(self, other):
        return self.tshape is other.tshape


class _Edge:
    def __init__(self, curve, mid):
        self.Curve, self.FirstParameter, self.LastParameter = types.SimpleNamespace(TypeId=curve), 0.0, 2.0
        self._mid = types.SimpleNamespace(x=mid[0], y=mid[1], z=mid[2])

    def valueAt(self, parameter):
        assert parameter == 1.0
        return self._mid


class _Shape:
    def __init__(self, faces):
        self.Faces = faces


class ChangedFaces(unittest.TestCase):
    def setUp(self):
        from foamcad.facade import preview
        self.preview = preview

    def test_only_faces_without_a_twin_in_place_are_changed(self):
        kept, moved, new, gone = object(), object(), object(), object()
        before = _Shape([_Face(kept, (0, 0, 0, 1, 1, 0)), _Face(moved, (0, 0, 0, 1, 0, 1)),
                         _Face(gone, (0, 0, 0, 0, 1, 1))])
        after = _Shape([_Face(kept, (0, 0, 0, 1, 1, 0)), _Face(moved, (5, 0, 0, 6, 0, 1)),
                        _Face(new, (0, 0, 0, 0, 1, 1), corners=((0, 1, 1),))])
        # The kept face is a twin; the moved one shares its TShape but not its place; the new one
        # sits where the old one was but is another TShape with other vertices.
        self.assertEqual(self.preview._changed_faces(after, before), [1, 2])
        self.assertEqual(self.preview._changed_faces(before, after), [1, 2])

    def test_rounding_below_a_micron_still_finds_the_twin(self):
        t = object()
        a = _Shape([_Face(t, (0, 0, 0, 1, 1, 1e-9))])
        b = _Shape([_Face(t, (0, 0, 0, 1, 1, 0))])
        self.assertEqual(self.preview._changed_faces(a, b), [])

    def test_a_rebuilt_face_with_the_same_geometry_is_a_twin(self):
        # BUG-2423: a Pull keeps no TShapes; same type, bounds and vertices is unchanged, another type is not
        a = _Shape([_Face(object(), (0, 0, 0, 1, 1, 1)), _Face(object(), (0, 0, 0, 2, 2, 2))])
        b = _Shape([_Face(object(), (0, 0, 0, 1, 1, 1), corners=((0, 0, 1e-7),)),
                    _Face(object(), (0, 0, 0, 2, 2, 2), kind="Part::GeomCylinder")])
        self.assertEqual(self.preview._face_changes(a, b), ([1], [1]))

    def test_a_straight_edge_and_an_arc_between_the_same_vertices_are_not_twins(self):
        # round E: equal bounds, vertices and edge count; one edge straight, the other an arc
        line = [_Edge("Part::GeomLineSegment", (0.5, 0, 0))] + [_Edge("Part::GeomLineSegment", (1, 0.5, 0))] * 3
        arc = [_Edge("Part::GeomCircle", (0.5, 0.2, 0))] + [_Edge("Part::GeomLineSegment", (1, 0.5, 0))] * 3
        a = _Shape([_Face(object(), (0, 0, 0, 1, 1, 0), edges=line)])
        self.assertEqual(self.preview._face_changes(a, _Shape([_Face(object(), (0, 0, 0, 1, 1, 0), edges=arc)])),
                         ([0], [0]))
        self.assertEqual(self.preview._face_changes(a, _Shape([_Face(object(), (0, 0, 0, 1, 1, 0), edges=line)])),
                         ([], []))

    def test_unchanged_body_needs_no_sampling(self):
        t = object()
        shape = _Shape([_Face(t, (0, 0, 0, 1, 1, 0))])
        solid = types.SimpleNamespace(Shape=shape, Name="Body")
        shape.isNull = lambda: False
        out = self.preview._deviation(solid, solid, shape)
        self.assertEqual((out["max_mm"], out["evidence"], out["samples"], out["capped"], out["lower_bound"]),
                         (0.0, "unchanged", 0, False, False))


class SamplingCap(unittest.TestCase):
    def setUp(self):
        from foamcad.cad import surface_analysis
        self.plan = surface_analysis._sampling_plan

    def test_under_the_cap_nothing_changes(self):
        shape = _Shape([None] * 7)
        self.assertEqual(self.plan(shape, 6, None, None), (None, 6, None))
        self.assertEqual(self.plan(shape, 6, None, 400), (None, 6, None))   # 7 x 36 = 252
        self.assertEqual(self.plan(shape, 6, [4, 1], 400), ([1, 4], 6, None))

    def test_a_large_body_is_bounded_and_says_so(self):
        for faces in (12, 120, 2327, 100000):
            chosen, side, note = self.plan(_Shape([None] * faces), 6, None, 400)
            self.assertLessEqual(len(chosen) * side * side, 400, faces)
            self.assertEqual(note["faces_selected"], faces)
            self.assertEqual(note["faces_sampled"], len(chosen))
            self.assertEqual(note["samples_per_side"], side)
            self.assertGreaterEqual(side, 2)

    def test_first_lowers_the_grid_then_strides_faces(self):
        chosen, side, note = self.plan(_Shape([None] * 20), 6, None, 400)
        self.assertEqual((len(chosen), side, note["face_stride"]), (20, 4, 1))   # 20 x 16 = 320
        chosen, side, note = self.plan(_Shape([None] * 2327), 6, None, 400)
        self.assertEqual((side, note["face_stride"], len(chosen)), (2, 24, 97))
        chosen, side, note = self.plan(_Shape([None] * 2327), 6, range(0, 2327, 2), 400)
        self.assertEqual(chosen[:2], [0, 24])   # stride 12 over the 1164 selected faces


@unittest.skipIf(Part is None, "needs the OCCT kernel (FoamCADCmd)")
class KernelCap(unittest.TestCase):
    def test_capped_reading_is_marked_and_default_is_unchanged(self):
        from foamcad.cad import surface_analysis as sa
        box, bigger = Part.makeBox(10, 10, 10), Part.makeBox(11, 10, 10)
        full = sa.deviation(bigger, ("shape", box), samples=6, worst=1, tolerance=None)
        self.assertNotIn("capped", full["coverage"])
        self.assertEqual(full["coverage"]["target_samples"], 6 * 36)
        capped = sa.deviation(bigger, ("shape", box), samples=6, worst=1, tolerance=None, max_points=30)
        self.assertTrue(capped["coverage"]["capped"])
        self.assertLessEqual(capped["coverage"]["target_samples"], 30)
        self.assertLessEqual(capped["coverage"]["reference_samples"], 30)
        picked = sa.deviation(bigger, ("shape", box), samples=6, worst=1, tolerance=None, max_points=400,
                              target_faces=[1], reference_faces=[1])
        self.assertFalse(picked["coverage"]["capped"])
        self.assertEqual(picked["coverage"]["target_samples"], 36)
        self.assertAlmostEqual(picked["max_mm"], full["max_mm"], places=9)
        nothing = sa.deviation(bigger, ("shape", box), samples=6, worst=1, tolerance=None, max_points=400,
                               target_faces=[], reference_faces=[])
        self.assertEqual((nothing["max_mm"], nothing["evidence"]), (None, "not_measured"))

    def test_near_faces_give_the_whole_skin_distance(self):
        from foamcad.cad import surface_analysis as sa
        body = Part.makeBox(10, 10, 10).fuse(Part.makeCylinder(3, 20, __import__("FoamApp").Vector(5, 5, 0))).removeSplitter()
        points = [(x * 1.7 - 3, y * 2.3 - 2, z * 3.1 - 4) for x in range(9) for y in range(7) for z in range(9)]
        whole = sa._distances(points, Part.Compound(body.Faces))
        near = sa._distances_near(points, body)
        self.assertEqual(len(whole), len(near))
        for (a, _p, _q), (b, _p2, _q2) in zip(whole, near):
            self.assertAlmostEqual(a, b, places=9)

    def _pull(self):
        from foamcad.direct import stack
        from foamcad.facade import preview
        box = Part.makeBox(20, 10, 5)
        pulled = stack.compute_pull_planar(box, ["Face6"], 5.0)
        obj = lambda shape, name: types.SimpleNamespace(Shape=shape, Name=name)  # noqa: E731
        return preview, box, pulled, obj

    def test_box_pull_counts_only_the_pulled_face_and_its_sides(self):
        # BUG-2423: the Pull rebuilds every face (no shared TShape); the bottom is a geometric twin
        preview, box, pulled, obj = self._pull()
        changed = preview._changed_faces(pulled, box)
        self.assertEqual(len(changed), 5)
        self.assertNotIn(min(range(len(pulled.Faces)), key=lambda i: pulled.Faces[i].BoundBox.ZMax), changed)
        self.assertEqual(len(preview._changed_faces(box, pulled)), 5)
        out = preview._deviation(obj(pulled, "Pull"), obj(box, "Body"), box)
        self.assertAlmostEqual(out["max_mm"], 5.0, places=9)
        self.assertEqual((out["evidence"], out["lower_bound"], out["capped"]), ("bidirectional", False, False))

    def test_a_capped_reading_is_a_sparse_lower_bound(self):
        preview, box, pulled, obj = self._pull()
        saved = preview.PREVIEW_DEVIATION_MAX_POINTS
        preview.PREVIEW_DEVIATION_MAX_POINTS = 20
        try:
            out = preview._deviation(obj(pulled, "Pull"), obj(box, "Body"), box)
        finally:
            preview.PREVIEW_DEVIATION_MAX_POINTS = saved
        self.assertEqual((out["evidence"], out["lower_bound"], out["capped"]), ("sparse", True, True))
        self.assertLessEqual(out["max_mm"], 5.0 + 1e-9)


if __name__ == "__main__":
    unittest.main()
