# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 CHK3: Offset of a round alone, tangent to its walls, is refused, not built by the slab route (BUG-4002).

pull_curved_face_check [2b]: the band route refuses a round whose tangent walls would be left behind ("pick the whole
chain"); the BUG-3818 slab route caught that refusal and committed a stepped body. Doubles; runs without FoamCAD.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from foamcad.direct import stack


class _Solid(SimpleNamespace):
    pass


class OffsetChain4002(unittest.TestCase):
    def _run(self, band_error):
        face = SimpleNamespace(Surface=SimpleNamespace(), isSame=lambda other: other is face)
        solid = _Solid(Faces=[face], Solids=[], BoundBox=SimpleNamespace(DiagonalLength=35.0))
        solid.Solids = [solid]
        slab = mock.Mock(side_effect=lambda *_a: "slab-result")
        with mock.patch.object(stack, "_resolve_faces", return_value=[face]), \
                mock.patch.object(stack, "_offset_route", return_value="band"), \
                mock.patch.object(stack, "_band_offset", side_effect=band_error), \
                mock.patch.object(stack, "_slab_offset", slab), \
                mock.patch.object(stack, "_checked_offset"), mock.patch.object(stack, "mark_valid"):
            try:
                return stack.compute_offset_face(solid, ["Face1"], 1.0), slab
            except stack.DirectEditError as exc:
                return exc, slab

    def test_tangent_chain_refusal_stands(self):
        result, slab = self._run(stack.PickRefusal("would leave a tangent neighbouring face behind"))
        self.assertIsInstance(result, stack.PickRefusal)
        self.assertIn("tangent neighbouring face", str(result))
        slab.assert_not_called()

    def test_kernel_failure_still_goes_to_the_slab(self):
        result, slab = self._run(stack.DirectEditError("does not leave one solid"))
        self.assertEqual(result, "slab-result")
        slab.assert_called_once()

    def test_band_raises_the_pick_refusal(self):
        source = Path(stack.__file__).read_text(encoding="utf-8")
        band = source[source.index("def _band_offset("):source.index("size = solid.BoundBox.DiagonalLength",
                                                                       source.index("def _band_offset("))]
        self.assertEqual(band.count("raise PickRefusal("), 2)
        self.assertNotIn("raise DirectEditError(", band)


if __name__ == "__main__":
    unittest.main()
