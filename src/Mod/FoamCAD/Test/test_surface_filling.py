# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-20: CAD.SURFACE.FILL's constrained Surface::Filling path, without FoamCAD.

The method is explicit (legacy calls keep Part.makeFilledFace), the parameter
contract declares the new keys, `boundary` is no longer published as required,
and a support face must be on the edge's object and own the edge.
`surface_filling_native_check.py` builds the real features.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp')})

with _STUBS:
    from foamcad.agent.discovery import declared_parameters  # noqa: E402
    from foamcad.cad import features, filling  # noqa: E402
    from foamcad.cad.handlers import GeometryError  # noqa: E402
    from foamcad.facade import params  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def ctx(**p):
    return SimpleNamespace(command=SimpleNamespace(command_id="CAD.SURFACE.FILL", params=p))


class _Edge:
    def __init__(self, key):
        self.key = key

    def isSame(self, other):
        return other.key == self.key


def _body(name, faces):
    """faces: list of edge-key lists; edges are the union, in order."""
    keys = sorted({k for f in faces for k in f})
    edges = [_Edge(k) for k in keys]
    shape = SimpleNamespace(Edges=edges, Faces=[SimpleNamespace(Edges=[_Edge(k) for k in f]) for f in faces])
    return SimpleNamespace(Name=name, Shape=shape)


class MethodSelection(unittest.TestCase):
    def test_legacy_is_the_default_and_takes_no_new_keys(self):
        self.assertFalse(filling.wanted(ctx(boundary="W")))
        self.assertFalse(filling.wanted(ctx(boundary="W", method="legacy")))
        with self.assertRaisesRegex(GeometryError, "need method=\"filling\""):
            filling.wanted(ctx(boundary="W", degree=4))
        with self.assertRaisesRegex(GeometryError, "unknown method"):
            filling.wanted(ctx(boundary="W", method="coons"))
        self.assertTrue(filling.wanted(ctx(method="filling", boundaries=["A.Edge1"])))

    def test_legacy_call_never_reaches_the_filling_module(self):
        with mock.patch.object(filling, "build") as build, \
             patch_modules({"Part": types.ModuleType("Part")}), \
             mock.patch.object(features, "_object", side_effect=GeometryError("stop")):
            with self.assertRaisesRegex(GeometryError, "stop"):
                features.surface_fill(ctx(boundary="W"))
            build.assert_not_called()
            with self.assertRaisesRegex(GeometryError, "requires parameter 'boundary'"):
                features.surface_fill(ctx(wire=0))


class Contract(unittest.TestCase):
    def test_declared_and_dimensionless(self):
        for key in filling.KEYS + ("method",):
            self.assertIn(key, params.DECLARED["CAD.SURFACE.FILL"])
        params.check("CAD.SURFACE.FILL", {"method": "filling", "boundaries": ["A.Edge1"],
                                          "points": [[Quantity(1, "mm")] * 3], "tolerance_g2": 0.2})
        self.assertTrue(params.bare_number_allowed("CAD.SURFACE.FILL", "tolerance_2d"))
        self.assertTrue(params.bare_number_allowed("CAD.SURFACE.FILL", "tolerance_g2"))

    def test_boundary_is_optional_in_the_published_schema(self):
        published = declared_parameters("CAD.SURFACE.FILL", features.surface_fill)
        self.assertNotIn("boundary", published["required"])
        self.assertIn("boundaries", published["optional"])


class SupportValidation(unittest.TestCase):
    def setUp(self):
        # Face1 is bounded by edges a,b; Face2 by c,d.
        self.body = _body("Shell", [["a", "b"], ["c", "d"]])
        self.other = _body("Other", [["a", "b"]])
        objects = {"Shell": self.body, "Other": self.other}
        patch = mock.patch.object(filling, "_object", side_effect=lambda _c, n: objects[n])
        patch.start()
        self.addCleanup(patch.stop)

    def spec(self, item):
        return filling._edge_spec(ctx(), item, "boundaries[0]")

    def test_owned_support_is_accepted(self):
        spec = self.spec({"edge": "Shell.Edge1", "continuity": "g1", "support": "Shell.Face1"})
        self.assertEqual((spec["continuity"], spec["support"]), ("G1", "Face1"))
        self.assertEqual(self.spec({"edge": "Shell.Edge3", "continuity": "G2", "support": "Face2"})
                         ["support"], "Face2")
        self.assertEqual(self.spec("Shell.Edge4")["continuity"], "G0")

    def test_support_that_does_not_own_the_edge_is_refused(self):
        with self.assertRaisesRegex(GeometryError, "does not own Shell.Edge1"):
            self.spec({"edge": "Shell.Edge1", "continuity": "G1", "support": "Shell.Face2"})

    def test_support_on_another_object_is_refused(self):
        with self.assertRaisesRegex(GeometryError, "edge's own object"):
            self.spec({"edge": "Shell.Edge1", "continuity": "G1", "support": "Other.Face1"})

    def test_g1_without_support_and_bad_inputs_are_refused(self):
        for item, needle in (({"edge": "Shell.Edge1", "continuity": "G1"}, "needs a support face"),
                             ({"edge": "Shell.Edge1", "continuity": "C3"}, "not one of"),
                             ({"edge": "Shell.Edge1", "tension": 1}, "accepts edge"),
                             ("Shell.Edge9", "Shell.Edge9 does not exist"),
                             ({"edge": "Shell.Edge1", "support": "Shell.Face7"}, "Face7 does not exist"),
                             ("Shell", "Object.Sub")):
            with self.subTest(item=item), self.assertRaisesRegex(GeometryError, needle):
                self.spec(item)


class Settings(unittest.TestCase):
    def _obj(self):
        return SimpleNamespace(Degree=3, PointsOnCurve=15, Iterations=2, MaximumDegree=8,
                               MaximumSegments=9, Anisotropy=False, Tolerance2d=1e-5,
                               Tolerance3d=1e-4, TolAngular=0.01, TolCurvature=0.1)

    def test_integers_are_validated(self):
        for key, bad in (("degree", 0), ("iterations", True), ("max_segments", 2.0),
                         ("points_on_curve", "15")):
            with self.subTest(key=key), self.assertRaisesRegex(GeometryError, key):
                filling._settings(ctx(**{key: bad}), self._obj())
        with self.assertRaisesRegex(GeometryError, "below degree"):
            filling._settings(ctx(degree=6, max_degree=4), self._obj())

    def test_defaults_are_reported_and_values_applied(self):
        obj = self._obj()
        report = filling._settings(ctx(degree=4, tolerance_g2=0.05), obj)
        self.assertEqual((obj.Degree, obj.TolCurvature), (4, 0.05))
        self.assertEqual(report["max_segments"], 9)
        with self.assertRaisesRegex(GeometryError, "positive"):
            filling._settings(ctx(tolerance_2d=0.0), self._obj())

    def test_the_default_degree_is_reported_as_default(self):
        report = filling._settings(ctx(), self._obj())
        self.assertEqual(report["degree_source"], "default")
        report = filling._settings(ctx(degree=3), self._obj())
        self.assertEqual(report["degree_source"], "request")


class RetryDegree2(unittest.TestCase):
    """BUG-183: a ballooned default fill is rebuilt at degree 2 only when that halves the overshoot."""

    def _run(self, over3, over2, diagonal=100.0):
        class Face:
            def __init__(self, over):
                self.over = over

            def isValid(self):
                return True

        class Shape:
            def __init__(self, over):
                self.Faces = [Face(over)]

            def isNull(self):
                return False

        class Obj:
            Degree = 3

            @property
            def Shape(self):
                return Shape({3: over3, 2: over2}[self.Degree])

        obj, settings, built = Obj(), {"degree": 3, "degree_source": "default"}, []
        with mock.patch.object(filling, "overshoot", lambda face, edges: [face.over, diagonal]),                 mock.patch.object(filling, "_recompute", lambda c, o: built.append(o.Degree)):
            filling._retry_degree_2(None, obj, [], settings, fit_budget=False)
        return obj.Degree, settings, built

    def test_a_fill_inside_its_box_is_not_rebuilt(self):
        self.assertEqual(self._run(over3=0.5, over2=0.0)[2], [])

    def test_a_ballooned_fill_keeps_degree_2(self):
        degree, settings, built = self._run(over3=147.6, over2=0.0)
        self.assertEqual((degree, settings["degree"], built), (2, 2, [2]))
        self.assertIn("BUG-183", settings["degree_source"])

    def test_degree_3_is_restored_when_degree_2_is_not_clearly_better(self):
        degree, settings, built = self._run(over3=1.033, over2=1.028, diagonal=14.28)
        self.assertEqual((degree, settings["degree"], built), (3, 3, [2, 3]))


class FitBudget(unittest.TestCase):
    """BUG-209: a degree-2 retry that misses its boundary gets a larger approximation budget."""

    def _run(self, gaps, over=0.0, over3=100.0):
        # gaps: boundary gap in mm per (MaximumSegments, MaximumDegree), stock (9, 8) included.
        class Face:
            def isValid(self):
                return True

        class Shape:
            Faces = [Face()]

            def isNull(self):
                return False

        obj = SimpleNamespace(MaximumSegments=9, MaximumDegree=8, Shape=Shape())
        settings, built = {"max_segments": 9, "max_degree": 8, "degree_source": "rebuilt at 2"}, []
        with mock.patch.object(filling, "_boundary_gap",
                               lambda o, b: gaps[(o.MaximumSegments, o.MaximumDegree)]), \
             mock.patch.object(filling, "overshoot", lambda face, edges: [over, 1.0]), \
             mock.patch.object(filling, "_recompute",
                               lambda c, o: built.append((o.MaximumSegments, o.MaximumDegree))):
            filling._fit_budget(None, obj, [{"edge": None}], settings, over3)
        return (obj.MaximumSegments, obj.MaximumDegree), settings, built

    def test_a_retry_that_meets_its_boundary_keeps_the_stock_budget(self):
        budget, settings, built = self._run({(9, 8): 0.004})
        self.assertEqual((budget, built, settings["degree_source"]), ((9, 8), [], "rebuilt at 2"))

    def test_the_first_budget_that_meets_the_boundary_is_kept_and_reported(self):
        budget, settings, built = self._run({(9, 8): 0.056, (20, 14): 0.0113, (50, 14): 0.0096})
        self.assertEqual((budget, built), ((50, 14), [(20, 14), (50, 14)]))
        self.assertEqual((settings["max_segments"], settings["max_degree"]), (50, 14))
        self.assertIn("BUG-209", settings["degree_source"])

    def test_a_budget_that_loses_the_overshoot_gain_is_not_kept(self):
        budget, settings, built = self._run({(9, 8): 0.056, (20, 14): 0.001, (50, 14): 0.001,
                                             (100, 14): 0.001}, over=60.0)
        self.assertEqual((budget, built[-1], settings["max_segments"]), ((9, 8), (9, 8), 9))

    def test_the_stock_budget_is_restored_and_reported_when_none_meets(self):
        budget, settings, built = self._run({(9, 8): 0.2, (20, 14): 0.1, (50, 14): 0.05,
                                             (100, 14): 0.034})
        self.assertEqual((budget, built), ((9, 8), [(20, 14), (50, 14), (100, 14), (9, 8)]))
        self.assertEqual((settings["max_segments"], settings["max_degree"]), (9, 8))
        self.assertIn("no budget", settings["degree_source"])


class Unshare(unittest.TestCase):
    """BUG-182: copies only when the loop mixes shared-vertex and geometric joints."""

    @staticmethod
    def _bounds(groups):
        # groups: per edge, the ids of its two vertices; equal ids are the same vertex.
        class V:
            def __init__(self, key):
                self.key = key

            def isSame(self, other):
                return self.key == other.key

        out = []
        for i, (a, b) in enumerate(groups):
            edge = SimpleNamespace(Vertexes=[V(a), V(b)])
            out.append({"obj": SimpleNamespace(Name=f"O{i}"), "sub": "Edge1", "edge": edge,
                        "support": "", "face": None})
        return out

    def test_uniform_loops_are_linked_as_given(self):
        for groups in ((("a", "b"), ("b", "c"), ("c", "a")),          # one closed polyline
                       (("a", "b"), ("b2", "c"), ("c2", "a2"))):      # separate objects
            bounds = self._bounds(groups)
            links = filling._unshare(None, None, "F", bounds)
            self.assertEqual([o for o, _, _ in links], [s["obj"] for s in bounds])


if __name__ == "__main__":
    unittest.main()
