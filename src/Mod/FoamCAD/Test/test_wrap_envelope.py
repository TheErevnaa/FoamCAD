# SPDX-License-Identifier: LGPL-2.1-or-later
"""CF-5 / CR-13 / Q18: the envelope wrap kernel (plain CPython + numpy).

Declared tolerances (fixed before the runs, not tuned to them): sampled Hausdorff deviation of a
wrap is at most one resolution (`h`) away from the input surface on clean parts, and a gap
smaller than the effective gap close is bridged.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import _wrap_fixtures as fx  # noqa: E402
from foamcad.prep.wrap_kernel import (  # noqa: E402
    Passage, WrapRefused, check_mesh, wrap_envelope, write_binary_stl,
)

H = 0.5


class CleanPart(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = wrap_envelope(fx.box((0, 0, 0), (10, 10, 10)), resolution=H)
        cls.report = cls.result.report

    def test_watertight_manifold_oriented_single_component(self):
        r = self.report
        self.assertTrue(r["watertight"])
        self.assertTrue(r["manifold"])
        self.assertTrue(r["oriented"])
        self.assertEqual(r["components"], 1)
        self.assertEqual(r["mesh"]["component_list"][0]["genus"], 0)
        self.assertEqual(r["mesh"]["boundary_edges"], 0)
        self.assertEqual(r["mesh"]["nonmanifold_edges"], 0)

    def test_outward_normals_and_volume(self):
        r = self.report
        self.assertGreater(r["volume_mm3"], 0.0)
        self.assertLess(abs(r["volume_mm3"] - 1000.0) / 1000.0, 0.05)

    def test_deviation_within_resolution(self):
        self.assertLessEqual(self.report["deviation"]["hausdorff_mm"], H)

    def test_flagged_tessellated_not_brep(self):
        self.assertFalse(self.report["analytic_brep"])
        self.assertEqual(self.report["result_kind"], "tessellated_envelope")

    def test_report_states_resolution_memory_triangles(self):
        r = self.report
        self.assertEqual(r["resolution_mm"], H)
        self.assertGreater(r["triangles"], 100)
        self.assertGreater(r["memory_peak_mb"], 0.0)
        self.assertLessEqual(r["memory_peak_mb"], r["memory_budget_mb"])

    def test_deterministic(self):
        again = wrap_envelope(fx.box((0, 0, 0), (10, 10, 10)), resolution=H)
        self.assertTrue(np.array_equal(again.faces, self.result.faces))
        self.assertTrue(np.array_equal(again.vertices, self.result.vertices))


class MeshChecker(unittest.TestCase):
    def test_flipped_face_is_not_oriented(self):
        res = wrap_envelope(fx.box((0, 0, 0), (6, 6, 6)), resolution=1.0)
        faces = res.faces.copy()
        faces[0] = faces[0][::-1]
        out = check_mesh(res.vertices, faces)
        self.assertFalse(out["oriented"])

    def test_missing_face_is_not_watertight(self):
        res = wrap_envelope(fx.box((0, 0, 0), (6, 6, 6)), resolution=1.0)
        out = check_mesh(res.vertices, res.faces[1:])
        self.assertFalse(out["watertight"])
        self.assertGreater(out["boundary_edges"], 0)

    def test_inside_out_is_not_outward(self):
        res = wrap_envelope(fx.box((0, 0, 0), (6, 6, 6)), resolution=1.0)
        out = check_mesh(res.vertices, res.faces[:, ::-1])
        self.assertFalse(out["all_outward"])
        self.assertLess(out["signed_volume_mm3"], 0.0)


class DirtyAssembly(unittest.TestCase):
    def test_flipped_and_duplicated_facets_are_harmless(self):
        clean = wrap_envelope(fx.box((0, 0, 0), (10, 10, 10), div=2), resolution=H)
        dirty = wrap_envelope(np.concatenate([fx.flip(fx.box((0, 0, 0), (10, 10, 10), div=2)),
                                              fx.box((0, 0, 0), (10, 10, 10), div=2)]), resolution=H)
        self.assertAlmostEqual(clean.report["volume_mm3"], dirty.report["volume_mm3"], places=6)
        self.assertTrue(dirty.report["oriented"])

    def test_gap_bridged_overlap_merged_one_component(self):
        tris, union, plug = fx.dirty_assembly(gap=0.3)
        r = wrap_envelope(tris, resolution=H, gap_close=1.0).report
        self.assertEqual(r["components"], 1)
        self.assertTrue(r["watertight"] and r["manifold"] and r["oriented"])
        expected = union + plug
        self.assertLess(abs(r["volume_mm3"] - expected) / expected, 0.06)
        self.assertLessEqual(r["deviation"]["envelope_to_input_max_mm"], 1.0 + H)

    def test_gap_wider_than_gap_close_stays_two_components(self):
        tris, _u, _p = fx.dirty_assembly(gap=3.0)
        r = wrap_envelope(tris, resolution=H, gap_close=1.0).report
        self.assertEqual(r["components"], 2)
        self.assertTrue(r["watertight"] and r["manifold"] and r["oriented"])

    def test_crack_in_a_face_is_sealed(self):
        tris, _u, _p = fx.dirty_assembly(gap=3.0)
        r = wrap_envelope(tris, resolution=H, gap_close=1.0).report
        # the post's top face has a 0.5 mm crack; the post stays part of the first component
        self.assertEqual(sorted(round(c["volume_mm3"]) // 100 for c in r["mesh"]["component_list"]),
                         [10, 11])


class ThinChannel(unittest.TestCase):
    def test_wide_channel_stays_open_with_passage_named(self):
        tris, centre, (lo, hi) = fx.tunnel_block(width=8.0)
        passages = [Passage("flow-point", centre, centre), Passage("flow-run", lo, hi)]
        r = wrap_envelope(tris, resolution=1.0, passages=passages).report
        self.assertTrue(r["passages_all_open"])
        self.assertTrue(all(p["open"] for p in r["passages"]))
        self.assertEqual([p["name"] for p in r["passages"]], ["flow-point", "flow-run"])
        self.assertEqual(r["components"], 1)
        self.assertEqual(r["mesh"]["component_list"][0]["genus"], 1)  # the tunnel is a handle
        self.assertTrue(r["watertight"] and r["manifold"] and r["oriented"])

    def test_narrow_channel_fails_naming_the_passage(self):
        tris, centre, _box = fx.tunnel_block(width=1.0)
        with self.assertRaises(WrapRefused) as ctx:
            wrap_envelope(tris, resolution=1.0, passages=[Passage("cooling-1", centre, centre)])
        self.assertIn("cooling-1", str(ctx.exception))
        self.assertIn("close", str(ctx.exception))
        self.assertFalse(ctx.exception.report["passages"][0]["open"])
        self.assertFalse(ctx.exception.report["passages_all_open"])

    def test_narrow_channel_opens_at_finer_resolution(self):
        tris, centre, _box = fx.tunnel_block(width=1.0)
        r = wrap_envelope(tris, resolution=0.2, passages=[Passage("cooling-1", centre, centre)]).report
        self.assertTrue(r["passages_all_open"])
        self.assertEqual(r["mesh"]["component_list"][0]["genus"], 1)

    def test_only_the_closed_passage_is_named(self):
        tris, centre, _box = fx.tunnel_block(width=8.0)
        sealed = (15.0, 10.0, 10.0)
        solid = fx.hollow_box((40, 0, 0), (50, 10, 10))
        both = np.concatenate([tris, solid])
        with self.assertRaises(WrapRefused) as ctx:
            wrap_envelope(both, resolution=1.0, passages=[
                Passage("good", centre, centre), Passage("sealed-cavity", (45, 5, 5), (45, 5, 5))])
        msg = str(ctx.exception)
        self.assertIn("sealed-cavity", msg)
        self.assertNotIn("'good'", msg)
        del sealed

    def test_unprotected_narrow_channel_is_reported_as_closing_limit(self):
        tris, _c, _b = fx.tunnel_block(width=1.0)
        r = wrap_envelope(tris, resolution=1.0).report
        self.assertEqual(r["mesh"]["component_list"][0]["genus"], 0)  # closed, as the limit says
        self.assertGreater(r["min_open_channel_mm"], 1.0)


class Budget(unittest.TestCase):
    def test_over_budget_is_refused_with_a_workable_resolution(self):
        tris = fx.box((0, 0, 0), (100, 100, 100))
        with self.assertRaises(WrapRefused) as ctx:
            wrap_envelope(tris, resolution=0.5, memory_budget_mb=50)
        suggested = ctx.exception.report["suggested_resolution_mm"]
        self.assertGreater(suggested, 0.5)
        ok = wrap_envelope(tris, resolution=suggested, memory_budget_mb=50)
        self.assertLessEqual(ok.report["memory_estimate_mb"], 50)
        self.assertLessEqual(ok.report["memory_peak_mb"], 50)

    def test_bad_inputs_are_refused(self):
        box = fx.box((0, 0, 0), (4, 4, 4))
        for kwargs in ({"resolution": 0.0}, {"resolution": -1.0}, {"resolution": 1.0, "gap_close": -1.0}):
            with self.assertRaises(WrapRefused):
                wrap_envelope(box, **kwargs)
        with self.assertRaises(WrapRefused):
            wrap_envelope(np.zeros((0, 3, 3)), resolution=1.0)
        with self.assertRaises(WrapRefused):
            wrap_envelope(np.full((1, 3, 3), np.nan), resolution=1.0)


class StlHandoff(unittest.TestCase):
    def test_binary_stl_roundtrip_count(self):
        res = wrap_envelope(fx.box((0, 0, 0), (6, 6, 6)), resolution=1.0)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "env.stl"
            write_binary_stl(path, res.vertices, res.faces)
            data = path.read_bytes()
        self.assertEqual(len(data), 84 + 50 * len(res.faces))
        self.assertEqual(int(np.frombuffer(data[80:84], "<u4")[0]), len(res.faces))


if __name__ == "__main__":
    unittest.main()
