# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4326 (R12-A3): Pull Cylindrical +1 on M8's tube bore with Keep relations on grew the bore's floor patches with
the wall but skipped Face40 in silence, leaving it at R15: its skin (makeOffsetShape, fill) read 339.84 mm3 on the
plain Shape.Volume against 346.62 wanted, 2 % out, while the adaptive reading is 346.64. `_wall_skin` now takes the
skin when either reading matches; one wrong on both still gives None. The end result is pinned under FoamCADCmd by
test_p27_s11_bore_floor_relations_native.
"""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.direct import stack  # noqa: E402

R, AREA = 15.0, 335.438
WANT = AREA * (1.0 + 1.0 / (2.0 * R))  # 346.62


def _floor(plain):
    skin = types.SimpleNamespace(Solids=[object()], Volume=-plain, isValid=lambda: True)
    surface = types.SimpleNamespace(Radius=R)
    return types.SimpleNamespace(Surface=surface, Area=AREA, ParameterRange=(3.983, 5.442, -60.0, -39.961),
                                 makeOffsetShape=lambda *_a, **_k: skin), skin


class FloorSkinReading(unittest.TestCase):
    def skin(self, plain, adaptive):
        face, skin = _floor(plain)
        with patch.object(stack, "_axial_extent", lambda _f: (-50.0, -50.0)), \
                patch.object(stack, "_is_internal", lambda _f: True), \
                patch.object(stack, "adaptive_volume", lambda _s: adaptive):
            return stack._wall_skin([face], 1.0), skin

    def test_m8_face40_plain_reading_off_adaptive_true_is_taken(self):
        got, skin = self.skin(339.84, 346.64)
        self.assertIs(got, skin)  # was None: the floor was skipped and stayed at R15

    def test_plain_reading_true_is_taken(self):
        got, skin = self.skin(WANT, None)
        self.assertIs(got, skin)

    def test_wrong_on_both_readings_is_refused(self):
        got, _skin = self.skin(324.28, 324.28)
        self.assertIsNone(got)


if __name__ == "__main__":
    unittest.main()
