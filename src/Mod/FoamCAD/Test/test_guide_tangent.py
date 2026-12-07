# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1050: a guided loft / Gordon network leaves an outer guide tangent to a face.

Pure checks (no FoamCAD): the request mapping onto the outer guides, the declared parameter,
the handler refusals and the Loft panel payload. `guide_tangent_native_check.py` builds the
real surface and measures the seam.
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
    from foamcad.cad import features, network  # noqa: E402
    from foamcad.cad.handlers import GeometryError  # noqa: E402
    from foamcad.facade import param_spec  # noqa: E402
    from Gui import surface_params as sp  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

NAMES = ["G.Edge1", "G.Edge2", "G.Edge3"]


def spec(guide, weight=1.0, face="F"):
    return {"guide": guide, "face": face, "weight": weight}


class TangentEnds(unittest.TestCase):
    def test_outer_guides_map_to_start_and_end(self):
        out = network.tangent_ends([spec("G.Edge1"), spec("G.Edge3", 2.0)], NAMES)
        self.assertEqual(sorted(out), ["end", "start"])
        self.assertEqual(out["start"]["guide"], "G.Edge1")
        self.assertEqual(out["end"]["weight"], 2.0)

    def test_none_is_no_tangency(self):
        self.assertEqual(network.tangent_ends(None, NAMES), {})
        self.assertEqual(network.tangent_ends([], NAMES), {})

    def test_interior_guide_is_refused(self):
        with self.assertRaisesRegex(network.NetworkError, "interior guide"):
            network.tangent_ends([spec("G.Edge2")], NAMES)

    def test_unknown_guide_duplicate_and_bad_weight(self):
        with self.assertRaisesRegex(network.NetworkError, "not one of the guides"):
            network.tangent_ends([spec("X.Edge1")], NAMES)
        with self.assertRaisesRegex(network.NetworkError, "given twice"):
            network.tangent_ends([spec("G.Edge1"), spec("G.Edge1")], NAMES)
        for bad in (0, -1, 11, True, "1"):
            with self.assertRaisesRegex(network.NetworkError, "weight"):
                network.tangent_ends([spec("G.Edge1", bad)], NAMES)
        with self.assertRaisesRegex(network.NetworkError, "needs a face"):
            network.tangent_ends([{"guide": "G.Edge1"}], NAMES)

    def test_two_guides_give_both_ends(self):
        out = network.tangent_ends([spec("A.Edge1"), spec("B.Edge1")], ["A.Edge1", "B.Edge1"])
        self.assertEqual(sorted(out), ["end", "start"])


class Declared(unittest.TestCase):
    def test_loft_and_network_declare_guide_tangents(self):
        for op in ("CAD.LOFT", "CAD.SURFACE.NETWORK"):
            self.assertIn("guide_tangents", param_spec.SPEC[op], op)

    def test_loft_refuses_guide_tangents_without_guides(self):
        ctx = SimpleNamespace(command=SimpleNamespace(
            command_id="CAD.LOFT", params={"sections": ["A", "B"], "guide_tangents": [spec("G.Edge1")]}),
            artifacts=[], warnings=[])
        with mock.patch.object(features, "_doc", return_value=object()),                 self.assertRaisesRegex(GeometryError, "guided loft"):
            features.loft(ctx)


class PanelPayload(unittest.TestCase):
    VALUES = {"solid": True, "ruled": False, "closed": False, "max_degree": 5, "normalize": False,
              "tolerance": 0.05, "start": "G0", "end": "G0", "start_weight": 1.0, "end_weight": 1.0,
              "samples": 8, "fit_tolerance": 0.01, "interior_weight": 1.0, "guide_weight": 2.0}

    @staticmethod
    def rows(**lists):
        return {k: [{"ref": r} for r in v] for k, v in lists.items()}

    def test_faces_for_first_and_last_guide(self):
        lists = self.rows(sections=["A", "B"], guides=["G.Edge1", "G.Edge2", "G.Edge3"],
                          guide_first_face=["W.Face1"], guide_last_face=["W.Face2"])
        payload = sp.loft(lists, self.VALUES)
        self.assertEqual(payload["guide_tangents"], [
            {"guide": "G.Edge1", "face": "W.Face1", "weight": 2.0},
            {"guide": "G.Edge3", "face": "W.Face2", "weight": 2.0}])
        self.assertIn("guide_weight", sp.loft_shown(lists, self.VALUES))

    def test_no_face_no_key(self):
        payload = sp.loft(self.rows(sections=["A", "B"], guides=["G.Edge1", "G.Edge2"]), self.VALUES)
        self.assertNotIn("guide_tangents", payload)

    def test_face_without_guides_is_refused(self):
        with self.assertRaisesRegex(ValueError, "needs guides"):
            sp.loft(self.rows(sections=["A", "B"], guide_first_face=["W.Face1"]), self.VALUES)

    def test_one_guide_cannot_be_tangent(self):
        with self.assertRaisesRegex(ValueError, "at least two guides"):
            sp.loft(self.rows(sections=["A", "B"], guides=["G.Edge1"], guide_first_face=["W.Face1"]), self.VALUES)


if __name__ == "__main__":
    unittest.main()
