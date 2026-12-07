# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-930/931/932/933/951/952/962: the pure parts of the surface leftovers (no FoamCAD needed).

The kernel sides are exercised by Test/surface_leftovers_native_check.py and Test/step_instance_colour_check.py.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import types

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins exist while this module runs, not for every module discover runs after it
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp")})
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove



class UntrimRange(unittest.TestCase):
    """BUG-932: Untrim 'all' on an unbounded analytic surface gets a finite range from the face and a margin."""

    def test_a_plane_is_bounded_by_the_face_range_plus_the_margin(self):
        from foamcad.cad import surface_rework as r
        inf = 1.0e100
        out = r.natural_range((-inf, inf, -inf, inf), (0.0, 40.0, 5.0, 25.0), 10.0)
        self.assertEqual(out, (-10.0, 50.0, -5.0, 35.0))

    def test_a_cylinder_keeps_its_period_and_bounds_only_the_axis(self):
        from foamcad.cad import surface_rework as r
        inf = 1.0e100
        out = r.natural_range((0.0, 2 * math.pi, -inf, inf), (0.0, 1.5, 3.0, 9.0), 4.0)
        self.assertEqual(out, (0.0, 2 * math.pi, -1.0, 13.0))

    def test_a_finite_surface_is_untouched(self):
        from foamcad.cad import surface_rework as r
        self.assertEqual(r.natural_range((0.0, 1.0, 0.0, 2.0), (0.2, 0.4, 0.2, 0.4), 99.0), (0.0, 1.0, 0.0, 2.0))

    def test_the_default_margin_is_a_tenth_of_the_face_diagonal(self):
        from foamcad.cad import surface_rework as r
        self.assertAlmostEqual(r.default_margin(30.0, 40.0), 0.1 * 50.0)
        self.assertGreater(r.default_margin(0.0, 0.0), 0.0)


    def test_the_panel_sends_a_margin_only_for_all(self):
        from Gui import surface_b3_params as p3
        picks = [("Obj", "Face1", None)]
        self.assertNotIn("margin", p3.untrim(picks, {"mode": p3.UNTRIM_MODES[0], "margin": 0.0}))
        sent = p3.untrim(picks, {"mode": p3.UNTRIM_MODES[0], "margin": 12.5})
        self.assertEqual((sent["mode"], sent["margin"].value), ("all", 12.5))
        self.assertNotIn("margin", p3.untrim(picks, {"mode": p3.UNTRIM_MODES[1], "margin": 12.5}))


class BoundaryLadder(unittest.TestCase):
    """BUG-930: the pole count rises until the fit meets its tolerances; loops of 3 or 5+ edges are filled."""

    def test_the_ladder_starts_at_the_request_and_ends_at_the_cap(self):
        from foamcad.cad import surface_create as sc
        self.assertEqual(sc.pole_ladder(12), [12, 16, 24, 32, 40, 52, 60])
        self.assertEqual(sc.pole_ladder(30), [30, 32, 40, 52, 60])
        self.assertEqual(sc.pole_ladder(60), [60])
        self.assertEqual(sc.pole_ladder(4)[0], 4)

    def test_only_a_fit_shortfall_climbs_the_ladder(self):
        from foamcad.cad import surface_create as sc
        calls = []

        def build(count):
            calls.append(count)
            if count < 24:
                raise sc.FitShortfall("misses by 0.05 mm")
            return "face", {"poles": [count, count]}

        out, report = sc.climb_ladder(build, 12)
        self.assertEqual(calls, [12, 16, 24])
        self.assertEqual((out, report["poles"], report["poles_tried"]), ("face", [24, 24], [12, 16, 24]))

        def bad(count):
            raise sc.SurfaceUtilityError("the four edges do not form a closed loop")

        with self.assertRaises(sc.SurfaceUtilityError) as caught:
            sc.climb_ladder(bad, 12)
        self.assertNotIsInstance(caught.exception, sc.FitShortfall)

    def test_a_ladder_that_runs_out_reports_every_count_tried(self):
        from foamcad.cad import surface_create as sc

        def never(count):
            raise sc.FitShortfall(f"misses with {count}")

        with self.assertRaisesRegex(sc.SurfaceUtilityError, r"12, 16, 24, 32, 40, 52, 60"):
            sc.climb_ladder(never, 12)

    def test_an_n_sided_loop_becomes_fill_boundaries(self):
        from foamcad.cad import surface_create as sc
        entries = [("A.Edge1", 0, None), ("A.Edge2", 1, "A.Face1"), ("A.Edge3", 0, None)]
        params = sc.fill_params(entries, "Tri", 0.02, 0.7)
        self.assertEqual(params["method"], "filling")
        self.assertEqual(params["name"], "Tri")
        self.assertEqual(params["boundaries"][0], "A.Edge1")
        self.assertEqual(params["boundaries"][1], {"edge": "A.Edge2", "continuity": "G1", "support": "A.Face1"})
        self.assertEqual((params["tolerance_3d"].value, params["tolerance_g1"].value), (0.02, 0.7))
        self.assertEqual(params["tolerance_g1"].unit, "deg")

    def test_an_n_sided_g2_edge_is_a_g2_constraint(self):
        from foamcad.cad import surface_create as sc
        params = sc.fill_params([("A.Edge1", 2, "A.Face2"), ("A.Edge2", 0, None), ("A.Edge3", 0, None)], "T", 0.01, 0.5)
        self.assertEqual(params["boundaries"][0]["continuity"], "G2")


class BoundaryNSidedRouting(unittest.TestCase):
    """BUG-930: CAD.SURFACE.BOUNDARY hands a 3 or 5+ edge loop to the n-sided fill and merges what it records."""

    def test_the_fill_runs_with_the_translated_parameters_and_its_records_come_back(self):
        import types
        from unittest import mock
        from foamcad.cad import filling, surface_create as sc

        seen = {}

        def fake_build(sub):
            seen.update(sub.command.params)
            sub.artifacts.append("fill_report")
            sub.created.append("Tri")

        command = types.SimpleNamespace(command_id="CAD.SURFACE.BOUNDARY", params={
            "boundary": ["A.Edge1", {"edge": "A.Edge2", "continuity": "G1", "support": "A.Face1"}, "A.Edge3"],
            "name": "Tri"})
        ctx = types.SimpleNamespace(command=command, created=[], modified=[], deleted=[], impacts=[],
                                    artifacts=[], warnings=[], timings={}, lineage={}, document=object())
        with mock.patch.object(filling, "build", fake_build):
            sc.surface_boundary(ctx)
        self.assertEqual(seen["method"], "filling")
        self.assertEqual(seen["boundaries"][1]["continuity"], "G1")
        self.assertEqual((ctx.artifacts, ctx.created), (["fill_report"], ["Tri"]))
        self.assertTrue(any("n-sided" in w for w in ctx.warnings))

    def test_two_edges_is_the_minimum(self):
        import types
        from foamcad.cad import surface_create as sc
        from foamcad.cad.handlers import GeometryError
        ctx = types.SimpleNamespace(command=types.SimpleNamespace(command_id="CAD.SURFACE.BOUNDARY",
                                                                   params={"boundary": ["A.Edge1"]}))
        with self.assertRaisesRegex(GeometryError, "at least 2"):
            sc.surface_boundary(ctx)


class WholeBoundaryModes(unittest.TestCase):
    """BUG-931: Whole boundary takes the tangent / curvature / auto continuity too."""

    def test_the_panel_sends_the_mode_with_whole_boundary(self):
        from Gui import surface_params as sp
        picks = [("Obj", "Face1", None)]
        for label, key in (("Natural", "natural"), ("Tangent", "tangent"), ("Curvature", "curvature"),
                           ("Auto", "auto")):
            out = sp.extend(picks, {"mode": label, "whole_boundary": True, "length": 5})
            self.assertEqual((out["whole_boundary"], out["mode"]), (True, key))

    def test_corners_pair_each_strip_with_the_next_around_the_ring(self):
        from foamcad.cad import surface_create as sc
        self.assertEqual(sc.ring_pairs(4), [(0, 1), (1, 2), (2, 3), (3, 0)])
        self.assertEqual(sc.ring_pairs(1), [])
        self.assertEqual(sc.ring_pairs(2), [(0, 1), (1, 0)])

    def test_the_method_is_natural_unless_a_strip_was_asked_for_or_natural_failed(self):
        from foamcad.cad import surface_utils as su
        self.assertEqual(su.whole_methods("natural"), ["natural"])
        self.assertEqual(su.whole_methods("tangent"), ["strips"])
        self.assertEqual(su.whole_methods("curvature"), ["strips"])
        self.assertEqual(su.whole_methods("auto"), ["natural", "strips"])


class OppositeSideOffsets(unittest.TestCase):
    """BUG-933: faces offset to opposite sides are joined by walls across their seams."""

    def test_side_groups_split_by_sign_and_keep_the_pick_order(self):
        from foamcad.cad import surface_utils as su
        self.assertEqual(su.side_groups([2.0, -1.0, 3.0, -4.0]), {1: [0, 2], -1: [1, 3]})
        self.assertEqual(su.side_groups([2.0, 2.0]), {1: [0, 1]})

    def test_a_zero_distance_is_refused(self):
        from foamcad.cad import surface_utils as su
        with self.assertRaisesRegex(su.SurfaceUtilityError, "zero"):
            su.side_groups([1.0, 0.0])

    def test_the_wall_edge_is_the_free_edge_at_the_offset_distance(self):
        from foamcad.cad import surface_utils as su
        # (distance of the candidate from the seam, its length) against the offset 5 mm and seam length 100 mm
        candidates = [(0.0, 100.0), (4.98, 100.0), (9.9, 100.0), (5.0, 20.0)]
        self.assertEqual(su.pick_wall_edge(candidates, 5.0, 100.0, 0.05), 1)
        self.assertIsNone(su.pick_wall_edge([(0.0, 100.0), (9.9, 100.0)], 5.0, 100.0, 0.05))


class BestPull(unittest.TestCase):
    """BUG-962: the pull direction can be searched over every direction, not only X, Y and Z."""

    @staticmethod
    def tilted_frustum(axis, draft_deg=5.0, sides=12):
        """Face-sample normals (and areas) of a drafted frustum about *axis*, with a top and a bottom cap."""
        from foamcad.cad import analysis_math as am
        a = am.unit(axis)
        helper = (1.0, 0.0, 0.0) if abs(a[0]) < 0.9 else (0.0, 1.0, 0.0)
        e1 = am.unit((a[1] * helper[2] - a[2] * helper[1], a[2] * helper[0] - a[0] * helper[2],
                      a[0] * helper[1] - a[1] * helper[0]))
        e2 = (a[1] * e1[2] - a[2] * e1[1], a[2] * e1[0] - a[0] * e1[2], a[0] * e1[1] - a[1] * e1[0])
        tilt, out = math.radians(draft_deg), []
        for k in range(sides):
            t = 2 * math.pi * k / sides
            radial = tuple(math.cos(t) * e1[i] + math.sin(t) * e2[i] for i in range(3))
            out.append((tuple(math.cos(tilt) * radial[i] + math.sin(tilt) * a[i] for i in range(3)), 1.0))
        out.append((a, 3.0))
        out.append((tuple(-c for c in a), 3.0))
        return out

    def test_the_search_finds_a_tilted_axis_that_x_y_z_cannot(self):
        from foamcad.cad import analysis_math as am
        axis = am.unit((0.5, 0.2, 0.84))
        samples = self.tilted_frustum(axis)
        found = am.best_pull(samples, 1.0, 3.0)
        angle = math.degrees(math.acos(min(1.0, abs(sum(a * b for a, b in zip(found["pull"], axis))))))
        self.assertLess(angle, 3.0)
        zed = am.pull_penalty(samples, (0.0, 0.0, 1.0), 1.0, 3.0)
        self.assertLess(found["penalty"], 0.1 * zed)

    def test_the_penalty_is_zero_when_every_face_has_enough_draft(self):
        from foamcad.cad import analysis_math as am
        samples = self.tilted_frustum((0.0, 0.0, 1.0), draft_deg=5.0)
        self.assertLess(am.pull_penalty(samples, (0.0, 0.0, 1.0), 1.0, 3.0), 0.01)  # only the split term remains
        self.assertGreater(am.pull_penalty(samples, (1.0, 0.0, 0.0), 1.0, 3.0), 0.01)

    def test_ranked_pulls_are_distinct_and_best_first(self):
        from foamcad.cad import analysis_math as am
        samples = self.tilted_frustum((0.0, 0.0, 1.0))
        ranked = am.ranked_pulls(samples, 1.0, 3.0, how_many=4)
        self.assertEqual(len(ranked), 4)
        self.assertLessEqual(ranked[0]["penalty"], min(r["penalty"] for r in ranked[1:]) + 1e-12)
        for i, a in enumerate(ranked):
            for b in ranked[i + 1:]:
                dot = abs(sum(x * y for x, y in zip(a["pull"], b["pull"])))
                self.assertLess(dot, math.cos(math.radians(14.0)))

    def test_candidates_cover_the_hemisphere_and_the_axes(self):
        from foamcad.cad import analysis_math as am
        cands = am.pull_candidates([((0.0, 0.0, 1.0), 1.0)], 60)
        self.assertGreaterEqual(len(cands), 60)
        for c in cands:
            self.assertAlmostEqual(sum(x * x for x in c), 1.0)
        self.assertTrue(any(abs(c[2] - 1.0) < 1e-9 for c in cands))


class DraftPanelBest(unittest.TestCase):
    def test_best_direction_is_offered_and_sent_as_best(self):
        import ast
        src = (Path(__file__).resolve().parents[1] / "Gui" / "commands_datum_analysis.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        choices = next(ast.literal_eval(n.value) for n in tree.body
                       if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "_PULL_CHOICES")
        self.assertIn("Best direction", choices)
        self.assertIn('pull = "best"', src)


if __name__ == "__main__":
    unittest.main()
