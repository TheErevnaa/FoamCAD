# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A4-07: the Deviation colour map's data side and the panel's payload (plain CPython)."""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import ast
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.cad import deviation_map as dm  # noqa: E402
from foamcad.cad import surface_analysis as sa  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402
from Gui import surface_params as sp  # noqa: E402


def report(distances, tolerance=None, capped=False, max_mm="auto"):
    """A CAD.SURFACE.DEVIATION report as `sa.deviation` shapes it, target face 1 sampled along x."""
    top = 2.0 * tolerance if tolerance else max(distances)
    out = {
        "max_mm": max(distances) if max_mm == "auto" else max_mm,
        "evidence": "bidirectional",
        "directions": {"target_to_reference": sa.summary(distances)},
        "coverage": {"capped": capped} if capped else {},
        "colour_map": {"scale_top_mm": top, "bands": {"target_to_reference": sa.bands(distances, top)},
                       "samples": [[1, float(i), 0.0, 0.0, d] for i, d in enumerate(distances)],
                       "sample_stride": 1},
    }
    if tolerance is not None:
        out.update(tolerance_mm=tolerance, status="pass" if max(distances) <= tolerance else "fail")
    return out


class LegendTest(unittest.TestCase):
    def test_min_max_tolerance_and_bands(self):
        info = dm.legend(report([0.0, 0.05, 0.1, 0.3], tolerance=0.1))
        self.assertEqual((info["evidence"], info["min_mm"], info["max_mm"], info["tolerance_mm"], info["status"]),
                         ("measured", 0.0, 0.3, 0.1, "fail"))
        self.assertEqual(len(info["bands"]), sa.COLOUR_BANDS)
        self.assertEqual(sum(b["count"] for b in info["bands"]), 4)
        within = [b["within_tolerance"] for b in info["bands"]]
        self.assertEqual(within, [True] * (sa.COLOUR_BANDS // 2) + [False] * (sa.COLOUR_BANDS // 2))
        text = dm.legend_text(info)
        self.assertIn("min 0 mm", text)
        self.assertIn("max 0.3 mm", text)
        self.assertIn("tolerance 0.1 mm (fail)", text)

    def test_capped_reading_is_sparse_lower_bound(self):
        info = dm.legend(report([0.2, 0.4], capped=True))
        self.assertEqual(info["evidence"], "sparse")
        self.assertIn("sparse", dm.legend_text(info))
        self.assertIn("max ≥ 0.4 mm", dm.legend_text(info))

    def test_nothing_sampled_is_not_measured_never_zero(self):
        empty = {"max_mm": None, "evidence": "not_measured", "directions": {}, "coverage": {"capped": True}}
        info = dm.legend(empty)
        self.assertEqual((info["evidence"], info["max_mm"], info["bands"]), ("not measured", None, []))
        self.assertIn("not measured", dm.legend_text(info))
        self.assertNotIn("0 mm", dm.legend_text(info))

    def test_point_reference_says_no_map(self):
        r = report([0.1, 0.2])
        r["colour_map"].pop("samples")
        self.assertIn("point-list reference", dm.legend_text(dm.legend(r)))


class ColourTest(unittest.TestCase):
    def test_tolerance_sits_in_green_and_over_runs_to_red(self):
        r = report([0.0, 0.1, 0.25], tolerance=0.1)
        colours = dm.band_colours(sa.COLOUR_BANDS)
        self.assertEqual(dm.band_of(0.0, r), 0)
        self.assertEqual(dm.band_of(0.25, r), sa.COLOUR_BANDS - 1)  # past the top: the open last band
        self.assertIsNone(dm.band_of(None, r))
        blue, red = colours[0], colours[-1]
        self.assertGreater(blue[2], blue[0])
        self.assertGreater(red[0], red[2])
        for band in (dm.band_of(0.099, r), dm.band_of(0.1, r)):  # either side of the tolerance: green
            rgb = colours[band]
            self.assertEqual(rgb[1], 1.0)
            self.assertLessEqual(max(rgb[0], rgb[2]), 0.25)

    def test_vertex_takes_nearest_sample_on_its_face(self):
        r = report([0.0, 0.3], tolerance=0.1)  # samples at x = 0 (0 mm) and x = 1 (0.3 mm), face 1
        colours = dm.band_colours(sa.COLOUR_BANDS)
        got = dm.vertex_colours(r, {1: [(0.1, 0, 0), (0.9, 0, 0)], 2: [(0, 0, 0)]})
        self.assertEqual(got[1], [colours[0], colours[-1]])
        self.assertEqual(got[2], [dm.NO_VALUE])  # no sample on face 2

    def test_single_picked_face_offset(self):
        r = report([0.0])
        self.assertEqual(dm.vertex_colours(r, {3: [(0, 0, 0)]}, face_offset=2)[3], [dm.band_colours(8)[0]])


class KernelSamplesTest(unittest.TestCase):
    """`sa.deviation` hands the map [face, x, y, z, distance] per target sample, strided past the limit."""

    def run_deviation(self, count):
        part = types.SimpleNamespace(Compound=lambda faces: "skin")
        target = types.SimpleNamespace(Faces=["f1", "f2"])
        points = [(float(i), 0.0, 0.0) for i in range(count)]
        half = count // 2
        with patch_modules({"Part": part}), \
                mock.patch.object(sa, "_sampling_plan", lambda *a: (None, 2, None)), \
                mock.patch.object(sa, "_surface_samples", lambda *a: (points, [(1, half), (2, count - half)], 8)), \
                mock.patch.object(sa, "_distances", lambda pts, skin: [(p[0] / 10, p, p) for p in pts]):
            return sa.deviation(target, ("shape", types.SimpleNamespace(Faces=[])), samples=2, worst=1,
                                tolerance=0.5)

    def test_rows_carry_face_point_distance(self):
        rows = self.run_deviation(4)["colour_map"]["samples"]
        self.assertEqual(rows, [[1, 0.0, 0.0, 0.0, 0.0], [1, 1.0, 0.0, 0.0, 0.1],
                                [2, 2.0, 0.0, 0.0, 0.2], [2, 3.0, 0.0, 0.0, 0.3]])

    def test_stride_past_the_limit(self):
        with mock.patch.object(sa, "MAP_SAMPLE_LIMIT", 3):
            out = self.run_deviation(10)["colour_map"]
        self.assertEqual((out["sample_stride"], len(out["samples"])), (4, 3))


class PanelPayloadTest(unittest.TestCase):
    def test_show_map_is_a_view_option_not_an_op_key(self):
        values = {"samples": 12, "worst": 5, "tolerance": Quantity(0.01, "cm"), "best_fit": False,
                  "show_map": False}
        payload = sp.deviation([("Skin", "", None), ("Scan", "", None)], values)
        self.assertNotIn("show_map", payload)
        self.assertAlmostEqual(float(payload["tolerance"]), 0.1)

    def test_panel_shows_tolerance_and_map_toggle(self):
        tree = ast.parse((ROOT / "Gui" / "commands_surface.py").read_text(encoding="utf-8"))
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "SurfaceDeviation")
        names = {c.args[0].value for c in ast.walk(cls) if isinstance(c, ast.Call)
                 and getattr(c.func, "id", "") == "OptionField" and c.args}
        self.assertTrue({"samples", "tolerance", "show_map"} <= names, names)
        self.assertTrue(read_only_and_mutation_free(cls))


def read_only_and_mutation_free(cls) -> bool:
    """The tool stays read-only (no undo step) and never calls a mutating facade path itself."""
    flags = [n for n in cls.body if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "read_only"
                                                                         for t in n.targets)]
    calls = {getattr(c.func, "attr", getattr(c.func, "id", "")) for c in ast.walk(cls) if isinstance(c, ast.Call)}
    return bool(flags) and flags[0].value.value is True and not calls & {"invoke", "openTransaction", "recompute"}


class TestGuiCheckCountsMapNodes(unittest.TestCase):
    """BUG-2618: c3_deviation_map_gui_check counted search paths, not map nodes."""

    def test_one_node_on_two_paths_counts_once(self):
        source = (ROOT / "Test" / "c3_deviation_map_gui_check.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "map_nodes")
        found = {"paths": []}

        class Node:
            def __init__(self, this):
                self.this = this

        class Path:
            def __init__(self, tail):
                self.tail = tail

            def getTail(self):
                return self.tail

        class Search:
            ALL = 1

            def setName(self, name):
                assert name == "FoamCADDeviationMap"

            def setInterest(self, _interest):
                pass

            def setSearchingAll(self, _flag):
                pass

            def apply(self, _root):
                pass

            def getPaths(self):
                return found["paths"]

        pivy = types.ModuleType("pivy")
        pivy.coin = types.SimpleNamespace(SoSearchAction=Search)
        ns = {}
        exec(compile(ast.Module(body=[func], type_ignores=[]), "map_nodes", "exec"), ns)
        obj = types.SimpleNamespace(ViewObject=types.SimpleNamespace(RootNode=None))
        shared, other = Node(101), Node(202)
        with patch_modules({"pivy": pivy, "pivy.coin": pivy.coin}):
            found["paths"] = [Path(shared), Path(shared)]  # Flat Lines and Shaded
            self.assertEqual(ns["map_nodes"](obj), [shared])
            found["paths"] = [Path(shared), Path(other), Path(shared)]
            self.assertEqual(ns["map_nodes"](obj), [shared, other])
            found["paths"] = []
            self.assertEqual(ns["map_nodes"](obj), [])


if __name__ == "__main__":
    unittest.main()
