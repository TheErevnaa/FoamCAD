# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2481: the door-jamb Pull on the pavilion STEP body is geometrically exact.

Pavilion_Shell_vents50.step Face1647 is a planar jamb whose two side edges lie on the B-spline skins Face3 and
Face1999. Its slab's side faces leave the skins at a small angle; with fuzzy 0 the Boolean walked the skin
past the shared edge and welded an edge end 28.27 mm from the slab corner (vertex tolerance 29.68 mm) and lost
2.4e6 mm3 of the slab. The slab Boolean now runs with the body's own tolerance as fuzzy value.
Run under FoamCADCmd (run_checks' native lane); skipped when the pavilion STEP is not on this machine.
"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402
FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# beside the programme tree above this checkout (N:\FoamCAD, or C:\N\FoamCAD on a test machine)
STEP = next((str(folder / "Pavilion_Handoff" / "Pavilion_Shell_vents50.step") for folder in Path(__file__).resolve().parents
             if (folder / "Pavilion_Handoff" / "Pavilion_Shell_vents50.step").is_file()), "")


@unittest.skipIf(FoamApp is None, native_reason())
@unittest.skipUnless(os.path.exists(STEP), "the pavilion STEP is not on this machine")
class DoorJambPullTests(unittest.TestCase):
    def test_the_door_jamb_pull_is_exact(self):
        import Part
        from foamcad.cad.tolerance_health import max_tolerance
        from foamcad.direct import stack
        body = Part.read(STEP).Solids[0]
        jamb = body.Faces[1646]
        slab = jamb.extrude(stack.outward_normal(jamb) * 437.2)
        result = stack.compute_pull_planar(body, ["Face1647"], 437.2)
        self.assertTrue(result.isValid())
        self.assertLess(max_tolerance(result), 0.05)                   # was 29.68 mm
        # the slab meets no material (common volume 0), so the pull adds exactly the slab; measured locally,
        # where the volume integration of the 8.9e11 mm3 body does not swamp it
        box = slab.BoundBox
        box.enlarge(10.0)
        window = Part.makeBox(box.XLength, box.YLength, box.ZLength, FoamApp.Vector(box.XMin, box.YMin, box.ZMin))
        added = abs(result.common(window).Volume) - abs(body.common(window).Volume)
        self.assertAlmostEqual(added, abs(slab.Volume), delta=abs(slab.Volume) * 1e-6)


if __name__ == "__main__":
    unittest.main()
