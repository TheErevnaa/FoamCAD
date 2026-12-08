# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4603: the whole-body chip reads a freeform solid's volume as document_inspect does (Gui/measure_zone.py).

Selecting the airliner's Wing_Left read 35.39 m³ in the status bar, `Shape.Volume`'s fixed-point integration, while
document_inspect reported 41.07 m³ (`cad.volume.reported_volume`, adaptive on freeform faces, BUG-2270): 13.84 % low.
The chip now uses the same policy, with the adaptive integral read on a thread so a pick stays responsive.
"""

from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(_MODULE / "Gui"))

import measure_zone  # noqa: E402


class _Surface:
    pass


class BSplineSurface(_Surface):
    pass


class Plane(_Surface):
    pass


class _Face:
    def __init__(self, surface):
        self.Surface = surface


class _Solid:
    """A three-face solid: `Volume` is the fixed-point integral, `preciseVolume` the adaptive one."""

    def __init__(self, surface=BSplineSurface, volume=35_385_004_282.46, precise=41_069_552_825.89, gate=None):
        self.Volume = volume
        self.Area = 1.0
        self.Solids = [self]
        self._faces = [_Face(surface()) for _ in range(3)]
        self._precise, self._gate = precise, gate
        self.precise_threads = []

    def isNull(self):  # noqa: N802 - Part API
        return False

    def countSubElements(self, kind):  # noqa: N802 - Part API
        return 3 if kind == "Face" else 0

    def countElement(self, kind):  # noqa: N802 - Part API
        return 3 if kind == "Face" else 1

    def getElement(self, name):  # noqa: N802 - Part API
        return self._faces[int(name[4:]) - 1]

    @property
    def Faces(self):  # noqa: N802 - Part API
        return self._faces

    def preciseVolume(self, eps):  # noqa: N802 - FoamCAD Part addition
        self.precise_threads.append(threading.current_thread().name)
        if self._gate is not None:
            self._gate.wait(5.0)
        return self._precise, eps

    def isSame(self, other):  # noqa: N802 - Part API
        return other is self


class FreeformBodyVolume(unittest.TestCase):
    def setUp(self):
        late = getattr(measure_zone, "_LATE_VOLUME", [None])
        saved = late[0]
        self.addCleanup(lambda: late.__setitem__(0, saved))
        late[0] = None
        self.late = late

    def test_a_freeform_solid_reads_the_adaptive_volume(self):
        self.assertEqual(measure_zone.describe_shape(_Solid()), "Δ volume 41069552825.89 mm³")

    def test_an_analytic_solid_keeps_the_plain_read(self):
        solid = _Solid(surface=Plane, volume=1000.0, precise=999.0)
        self.assertEqual(measure_zone.describe_shape(solid), "Δ volume 1000.00 mm³")
        self.assertEqual(solid.precise_threads, [], "no adaptive integral for analytic faces")

    def test_the_adaptive_volume_is_read_off_the_picking_thread(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        solid = _Solid(gate=gate)
        self.assertTrue(measure_zone.volume_pending(solid, wait=0.01))
        thread = self.late[0][1]
        self.assertTrue(measure_zone.volume_pending(solid, wait=0.01), "still reading the same body")
        self.assertIs(self.late[0][1], thread, "one thread for the same body")
        self.assertEqual(measure_zone.describe_volume_pending(), "Δ volume: reading…")
        gate.set()
        thread.join(5.0)
        self.assertFalse(measure_zone.volume_pending(solid))
        self.assertEqual(measure_zone.describe_shape(solid), "Δ volume 41069552825.89 mm³")
        self.assertEqual(solid.precise_threads, ["FoamCAD-chip-volume"], "integrated once, on the thread")

    def test_an_analytic_solid_starts_no_thread(self):
        self.assertFalse(measure_zone.volume_pending(_Solid(surface=Plane)))
        self.assertIsNone(self.late[0])


if __name__ == "__main__":
    unittest.main()
