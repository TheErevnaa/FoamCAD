# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1064: CAD.SURFACE.FILL method="constrained" (GeomFill_ConstrainedFilling), without FoamCAD.

The method gate, the keys it refuses, the 3-4 edge / G0-G1 rules, the Fill panel's payload and the
C++ binding's registration. `constrained_fill_native_check.py` builds the real patches.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp')})

with _STUBS:
    from foamcad.cad import filling  # noqa: E402
    from foamcad.cad.handlers import GeometryError  # noqa: E402
    from foamcad.facade import Quantity, params, param_spec  # noqa: E402
    from Gui import surface_params as sp  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

PART_APP = ROOT.parents[1] / "Mod" / "Part" / "App"


def ctx(**p):
    return SimpleNamespace(command=SimpleNamespace(command_id="CAD.SURFACE.FILL", params=p))


class _Edge:
    def __init__(self, key):
        self.key = key

    def isSame(self, other):
        return other.key == self.key


def _body(name, faces):
    keys = sorted({k for f in faces for k in f})
    return SimpleNamespace(Name=name, Shape=SimpleNamespace(
        Edges=[_Edge(k) for k in keys],
        Faces=[SimpleNamespace(Edges=[_Edge(k) for k in f]) for f in faces]))


class Gate(unittest.TestCase):
    def test_constrained_is_a_method_and_selects_the_filling_module(self):
        self.assertIn("constrained", filling.METHODS)
        self.assertTrue(filling.wanted(ctx(method="constrained", boundaries=["A.Edge1"] * 3)))

    def test_plate_settings_are_refused(self):
        for key, value in (("guides", ["A.Edge1"]), ("points", [[1, 2, 3]]), ("degree", 3),
                           ("iterations", 2), ("anisotropy", True), ("tolerance_2d", 1e-5)):
            with self.subTest(key=key), self.assertRaisesRegex(GeometryError, "do not apply"):
                filling.wanted(ctx(method="constrained", boundaries=["A.Edge1"] * 3, **{key: value}))

    def test_own_settings_are_accepted(self):
        self.assertTrue(filling.wanted(ctx(method="constrained", boundaries=["A.Edge1"] * 3, max_degree=6,
                                           max_segments=4, tolerance_3d=Quantity(0.01, "mm"),
                                           tolerance_g1=Quantity(1, "deg"))))

    def test_declared_by_the_contract(self):
        self.assertIn("CAD.SURFACE.FILL", params.DECLARED)
        params.check("CAD.SURFACE.FILL", {"method": "constrained", "boundaries": ["A.Edge1"] * 3})
        self.assertIn("constrained", param_spec.SPEC["CAD.SURFACE.FILL"]["method"].description)


class Settings(unittest.TestCase):
    def test_defaults(self):
        out = filling.constrained_settings({})
        self.assertEqual((out["max_degree"], out["max_segments"]), (8, 9))
        self.assertAlmostEqual(out["tolerance_3d_mm"], filling.DEFAULT_TOLERANCE_3D_MM)  # M7 OD-10: 0.01 mm, as the panel
        self.assertAlmostEqual(out["tolerance_g1_rad"], 1e-2)

    def test_values_and_refusals(self):
        out = filling.constrained_settings({"max_degree": 5, "max_segments": 3,
                                            "tolerance_3d": Quantity(0.5, "mm")})
        self.assertEqual((out["max_degree"], out["max_segments"], out["tolerance_3d_mm"]), (5, 3, 0.5))
        for key, bad in (("max_degree", 1), ("max_segments", 0), ("max_degree", True), ("max_segments", 2.0)):
            with self.subTest(key=key, bad=bad), self.assertRaisesRegex(GeometryError, key):
                filling.constrained_settings({key: bad})


class Specs(unittest.TestCase):
    def setUp(self):
        self.shell = _body("S", [["a", "b", "c", "d"], ["a", "e"]])
        patch = mock.patch.object(filling, "_object", side_effect=lambda _c, n: self.shell)
        patch.start()
        self.addCleanup(patch.stop)

    def test_three_or_four_edges(self):
        for count in (0, 2, 5):
            with self.subTest(count=count), self.assertRaisesRegex(GeometryError, "3 or 4 boundary edges"):
                filling.constrained_specs(ctx(), ["S.Edge1"] * count)
        with self.assertRaisesRegex(GeometryError, "3 or 4 boundary edges"):
            filling.constrained_specs(ctx(), "S.Edge1")
        self.assertEqual(len(filling.constrained_specs(ctx(), ["S.Edge1", "S.Edge2", "S.Edge3"])), 3)

    def test_g1_with_its_face_is_kept_in_order(self):
        specs = filling.constrained_specs(ctx(), [
            {"edge": "S.Edge1", "continuity": "G1", "support": "S.Face1"}, "S.Edge2", "S.Edge3", "S.Edge4"])
        self.assertEqual([s["continuity"] for s in specs], ["G1", "G0", "G0", "G0"])
        self.assertEqual(specs[0]["support"], "Face1")

    def test_g2_is_refused(self):
        with self.assertRaisesRegex(GeometryError, "G0 or G1"):
            filling.constrained_specs(ctx(), [
                {"edge": "S.Edge1", "continuity": "G2", "support": "S.Face1"}, "S.Edge2", "S.Edge3"])

    def test_g1_needs_a_support_face(self):
        with self.assertRaisesRegex(GeometryError, "needs a support face"):
            filling.constrained_specs(ctx(), [{"edge": "S.Edge1", "continuity": "G1"}, "S.Edge2", "S.Edge3"])


class Panel(unittest.TestCase):
    VALUES = {"wire": 0, "constrained": True, "swap_uv": False, "max_degree": 8, "max_segments": 9,
              "tolerance_3d": Quantity(0.01, "mm"), "tolerance_g1": 0.573}

    @staticmethod
    def rows(**lists):
        return {k: [dict(ref=r, **o) for r, o in v] for k, v in lists.items()}

    EDGES = [("S.Edge1", {"continuity": "G1", "support": "S.Face2"}), ("S.Edge2", {}), ("S.Edge3", {}),
             ("S.Edge4", {})]

    def test_payload(self):
        payload = sp.fill(self.rows(boundaries=self.EDGES), self.VALUES)
        self.assertEqual(payload["method"], "constrained")
        self.assertEqual(payload["boundaries"], [
            {"edge": "S.Edge1", "continuity": "G1", "support": "S.Face2"}, "S.Edge2", "S.Edge3", "S.Edge4"])
        self.assertEqual(payload["tolerance_g1"], Quantity(0.573, "deg"))
        self.assertNotIn("degree", payload)

    def test_swap_uv_starts_at_the_second_edge(self):
        payload = sp.fill(self.rows(boundaries=self.EDGES), dict(self.VALUES, swap_uv=True))
        self.assertEqual(payload["boundaries"][0], "S.Edge2")
        self.assertEqual(payload["boundaries"][-1]["edge"], "S.Edge1")

    def test_refusals(self):
        with self.assertRaisesRegex(ValueError, "3 or 4 edges"):
            sp.fill(self.rows(boundaries=self.EDGES[:2]), self.VALUES)
        with self.assertRaisesRegex(ValueError, "no guides or points"):
            sp.fill(self.rows(boundaries=self.EDGES, guides=[("G.Edge1", {})]), self.VALUES)
        with self.assertRaisesRegex(ValueError, "G0 or G1"):
            sp.fill(self.rows(boundaries=[("S.Edge1", {"continuity": "G2", "support": "S.Face1"})]
                              + self.EDGES[1:]), self.VALUES)

    def test_shown_fields(self):
        lists = self.rows(boundaries=self.EDGES)
        self.assertEqual(sp.fill_shown(lists, self.VALUES),
                         {"constrained", "swap_uv", "max_degree", "max_segments", "tolerance_3d", "tolerance_g1"})
        plate = sp.fill_shown(lists, dict(self.VALUES, constrained=False))
        self.assertIn("constrained", plate)
        self.assertIn("degree", plate)


class NetworkFillType(unittest.TestCase):
    """CAD.SURFACE.NETWORK fill_type=constrained hands per-edge continuity to the constrained fill."""

    def test_declared_and_delegated(self):
        from foamcad.cad import network  # noqa: PLC0415

        self.assertIn("constrained", network.FILL_KINDS)
        self.assertNotIn("constrained", network.FILL_TYPES)
        self.assertIn("boundaries", param_spec.SPEC["CAD.SURFACE.NETWORK"])
        ctx_ = SimpleNamespace(command=SimpleNamespace(command_id=network.OP, params={
            "boundaries": [{"edge": "S.Edge1", "continuity": "G1", "support": "S.Face1"}, "S.Edge2", "S.Edge3"],
            "fill_type": "Constrained"}), artifacts=[], warnings=[])
        with mock.patch.object(filling, "build_constrained") as build:
            network.surface_network(ctx_)
        build.assert_called_once_with(ctx_)


class Binding(unittest.TestCase):
    """The C++ side cannot run here; its registration is checked as source."""

    def test_source_is_registered_and_bound(self):
        cmake = (PART_APP / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("ConstrainedFilling.cpp", cmake)
        self.assertIn("ConstrainedFilling.h", cmake)
        module = (PART_APP / "AppPartPy.cpp").read_text(encoding="utf-8")
        self.assertIn('"constrainedFilling"', module)
        self.assertIn("makeConstrainedFilling", module)
        source = (PART_APP / "ConstrainedFilling.cpp").read_text(encoding="utf-8")
        for needle in ("GeomFill_ConstrainedFilling", "GeomFill_BoundWithSurf", "GeomFill_SimpleBound"):
            self.assertIn(needle, source)


if __name__ == "__main__":
    unittest.main()
