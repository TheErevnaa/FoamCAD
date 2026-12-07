# SPDX-License-Identifier: LGPL-2.1-or-later
"""D5: what the D5 curve / surface panels send to their facade ops, and the viewport read-out line builders
(pure, no FoamCAD)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import Quantity  # noqa: E402
from Gui import surface_d5_params as p5  # noqa: E402
from Gui import surface_readout as ro  # noqa: E402


def q(value):
    return Quantity(value, "mm")


def edge(name, n=1, point=None):
    return (name, "Edge%d" % n, point)


def fact(ref, closed, a, b):
    return {"ref": ref, "closed": closed, "ends": (a, b)}


class Offset(unittest.TestCase):
    def test_planar_reads_the_curve_and_distance(self):
        out = p5.offset_curve([edge("C")], {"mode": "Planar", "distance": q(5), "normal": "Auto"})
        self.assertEqual(out["source"], "C.Edge1")
        self.assertEqual(out["mode"], "planar")
        self.assertNotIn("normal", out)

    def test_planar_normal_axis(self):
        out = p5.offset_curve([edge("C")], {"mode": "Planar", "distance": q(5), "normal": "Z"})
        self.assertEqual(out["normal"], [0.0, 0.0, 1.0])

    def test_surface_needs_curve_and_face(self):
        with self.assertRaises(ValueError):
            p5.offset_curve([edge("C")], {"mode": "On surface", "distance": q(5)})
        out = p5.offset_curve([edge("C"), ("S", "Face1", None)], {"mode": "On surface", "distance": q(5)})
        self.assertEqual(out["face"], "S.Face1")


class OffsetDefault(unittest.TestCase):
    """BUG-3030: the opening distance fits the picked curve (5 mm collapsed a 20 x 5 rectangle)."""

    def test_width_is_the_middle_extent(self):
        self.assertEqual(p5.curve_width((20.0, 5.0, 0.0)), 5.0)
        self.assertEqual(p5.curve_width((30.0, 0.0, 0.0)), 0.0)
        self.assertEqual(p5.curve_width(()), 0.0)

    def test_small_rectangle_limit_is_below_its_half_width(self):
        # options_host.scaled_default keeps 5 only up to width * OFFSET_FIT, else rounds the limit down (1/2/5)
        self.assertLess(p5.curve_width((20.0, 5.0, 0.0)) * p5.OFFSET_FIT, 2.5)
        self.assertGreaterEqual(p5.curve_width((200.0, 100.0, 0.0)) * p5.OFFSET_FIT, p5.OFFSET_DISTANCE)


class Trim(unittest.TestCase):
    base = {"keep": "Start", "tolerance": q(0.01)}

    def test_two_curves(self):
        out = p5.trim_curve([edge("A"), edge("B")], self.base)
        self.assertEqual((out["source"], out["boundary"], out["keep"]), ("A.Edge1", "B.Edge1", "start"))

    def test_point_uses_the_click_on_the_trimmed_curve(self):
        picks = [("A", "Edge1", (1.0, 2.0, 3.0)), ("B", "Edge1", (9.0, 9.0, 9.0))]
        out = p5.trim_curve(picks, dict(self.base, keep="Nearest the picked point"))
        self.assertEqual([c.value for c in out["point"]], [1.0, 2.0, 3.0])

    def test_inside_needs_a_face(self):
        with self.assertRaises(ValueError):
            p5.trim_curve([edge("A")], dict(self.base, keep="Inside"))
        out = p5.trim_curve([edge("A"), ("F", "Face1", None)], dict(self.base, keep="Inside"))
        self.assertEqual(out["boundary"], "F.Face1")


class OnSurfaceAndSection(unittest.TestCase):
    def test_uv_text(self):
        out = p5.on_surface([("S", "Face1", None)], {"uv": "0.1, 0.2; 0.8, 0.9", "closed": False})
        self.assertEqual(out["uv"], [[0.1, 0.2], [0.8, 0.9]])

    def test_uv_out_of_range_refused(self):
        with self.assertRaises(ValueError):
            p5.on_surface([("S", "Face1", None)], {"uv": "0.1, 1.2; 0.8, 0.9", "closed": False})

    def test_clicks_become_points(self):
        picks = [("S", "Face1", (0.0, 0.0, 0.0)), ("S", "Face1", (1.0, 1.0, 0.0))]
        self.assertEqual(len(p5.on_surface(picks, {"uv": "", "closed": True})["points"]), 2)

    def test_too_few_clicks_refused(self):
        with self.assertRaises(ValueError):
            p5.on_surface([("S", "Face1", (0.0, 0.0, 0.0))], {"uv": "", "closed": False})

    def test_mesh_section(self):
        out = p5.mesh_section([("M", "", None)], {"axis": "Y", "stations": "5, 10", "smooth": True})
        self.assertEqual((out["source"], out["axis"], len(out["stations"]), out["smooth"]), ("M", "Y", 2, True))

    def test_mesh_section_needs_stations(self):
        with self.assertRaises(ValueError):
            p5.mesh_section([("M", "", None)], {"axis": "Y", "stations": " ", "smooth": False})


class Sweep2(unittest.TestCase):
    def test_three_curves_in_order(self):
        out = p5.sweep2([edge("P"), edge("R1"), edge("R2")], {"stations": 21, "tolerance": q(0.05)})
        self.assertEqual((out["profile"], out["rail1"], out["rail2"], out["stations"]),
                         ("P.Edge1", "R1.Edge1", "R2.Edge1", 21))

    def test_two_curves_refused(self):
        with self.assertRaises(ValueError):
            p5.sweep2([edge("P"), edge("R1")], {"stations": 21, "tolerance": q(0.05)})


class FromCurves(unittest.TestCase):
    def test_one_closed_curve_is_a_fill(self):
        self.assertEqual(p5.detect_mode([fact("C.Edge1", True, (0, 0, 0), (0, 0, 0))])[0], "Fill")

    def test_closed_curves_loft(self):
        f = [fact("A", True, (0, 0, 0), (0, 0, 0)), fact("B", True, (0, 0, 5), (0, 0, 5))]
        self.assertEqual(p5.detect_mode(f)[0], "Loft")

    def test_profile_between_two_rails(self):
        f = [fact("P", False, (0, 0, 0), (10, 0, 0)), fact("R1", False, (0, 0, 0), (0, 20, 0)),
             fact("R2", False, (10, 0, 0), (10, 20, 0))]
        mode, why = p5.detect_mode(f)
        self.assertEqual(mode, "Two-rail sweep")
        self.assertIn("P", why)

    def test_profile_and_path_sweep(self):
        f = [fact("P", False, (0, 0, 0), (10, 0, 0)), fact("L", False, (0, 0, 0), (0, 0, 30))]
        self.assertEqual(p5.detect_mode(f)[0], "Sweep")

    def test_four_edge_ring_is_a_network(self):
        f = [fact("A", False, (0, 0, 0), (1, 0, 0)), fact("B", False, (1, 0, 0), (1, 1, 0)),
             fact("C", False, (1, 1, 0), (0, 1, 0)), fact("D", False, (0, 1, 0), (0, 0, 0))]
        self.assertEqual(p5.detect_mode(f)[0], "Network")

    def test_separate_open_curves_loft(self):
        f = [fact("A", False, (0, 0, 0), (1, 0, 0)), fact("B", False, (0, 0, 5), (1, 0, 5)),
             fact("C", False, (0, 0, 9), (1, 0, 9))]
        self.assertEqual(p5.detect_mode(f)[0], "Loft")

    def test_one_open_curve_refused(self):
        with self.assertRaises(ValueError):
            p5.detect_mode([fact("A", False, (0, 0, 0), (1, 0, 0))])

    def test_auto_builds_the_detected_op(self):
        f = [fact("P.Edge1", False, (0, 0, 0), (10, 0, 0)), fact("R1.Edge1", False, (0, 0, 0), (0, 20, 0)),
             fact("R2.Edge1", False, (10, 0, 0), (10, 20, 0))]
        op, payload, mode = p5.from_curves([edge("P"), edge("R1"), edge("R2")], {"build": "Auto"}, f)
        self.assertEqual((op, mode), ("CAD.SURFACE.SWEEP2", "Two-rail sweep"))
        self.assertEqual(payload["rail2"], "R2.Edge1")

    def test_override_wins(self):
        op, payload, mode = p5.from_curves([edge("A"), edge("B")], {"build": "Loft"}, None)
        self.assertEqual((op, payload["sections"]), ("CAD.LOFT", ["A", "B"]))

    def test_sweep_path_edge(self):
        op, payload, _ = p5.from_curves([edge("P"), edge("L", 3)], {"build": "Sweep"}, None)
        self.assertEqual((op, payload["path"], payload["path_edges"]), ("CAD.SWEEP", "L", [3]))

    def test_network_refuses_five(self):
        with self.assertRaises(ValueError):
            p5.from_curves([edge("A", n) for n in range(1, 6)], {"build": "Network"}, None)


class Weights(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(p5.weights_text("1, 2, 1", 3), [1.0, 2.0, 1.0])

    def test_zero_and_count_refused(self):
        with self.assertRaises(ValueError):
            p5.weights_text("1, 0, 1")
        with self.assertRaises(ValueError):
            p5.weights_text("1, 1", 3)


class ProjectCurve(unittest.TestCase):
    def test_curve_mode(self):
        out = p5.project_curve([edge("A"), edge("B")], {"direction": "Z", "target_direction": "Y"})
        self.assertEqual((out["mode"], out["direction"], out["target_direction"]),
                         ("curve", [0.0, 0.0, 1.0], [0.0, 1.0, 0.0]))


class Readout(unittest.TestCase):
    def test_comb_lines_have_a_tooth_per_sample_and_the_tip_chain(self):
        samples = [{"point": (i, 0, 0), "tip": (i, 1, 0)} for i in range(5)]
        lines = ro.comb_lines(samples)
        self.assertEqual(len(lines), 6)
        self.assertEqual(len(lines[-1]), 5)

    def test_station_split(self):
        rows = [{"point": (0, 0, 0), "g0_mm": 0.001, "g1_deg": 0.1},
                {"point": (1, 0, 0), "g0_mm": 0.5, "g1_deg": 0.1},
                {"point": (2, 0, 0), "g0_mm": 0.001, "g1_deg": 3.0}]
        good, bad = ro.station_lines(rows, 0.01, 1.0)
        self.assertEqual((len(good), len(bad)), (1, 2))

    def test_free_edge_lines(self):
        report = {"free_edges": [{"polyline": [(0, 0, 0), (1, 0, 0)]}, {"polyline": [(0, 0, 0)]}],
                  "non_manifold": [{"polyline": [(0, 0, 0), (0, 1, 0), (0, 2, 0)]}]}
        self.assertEqual([len(x) for x in ro.free_edge_lines(report)], [2, 3])


if __name__ == "__main__":
    unittest.main()
