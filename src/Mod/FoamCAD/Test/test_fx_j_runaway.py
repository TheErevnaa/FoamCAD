# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5173, 5211, 5212, 5219: a pull or offset that would change the body far beyond the moved face."""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from _native import native_foamcad, native_reason  # noqa: E402

NATIVE = native_foamcad() is not None
if NATIVE:
    import Part
    from FoamApp import Vector
from foamcad.direct import handlers, stack  # noqa: E402


class RunsAwayTest(unittest.TestCase):
    """The numbers of the four bodies, and valid edits near them (area, rim, extent, growth, distance)."""

    def test_the_reported_bodies_run_away(self):
        self.assertTrue(stack.runs_away(60070, 741100, 396, 94, 38, 3318, 9.5))
        self.assertTrue(stack.runs_away(51827, 660080, 350, 75, 27, 76, 17))
        self.assertTrue(stack.runs_away(24560, 370927, 507, 90, 33, 56, 10.5))

    def test_valid_large_edits_do_not(self):
        self.assertFalse(stack.runs_away(1, 1001, 1, 4, 1.5, 1000, 1000))                         # a long bar
        self.assertFalse(stack.runs_away(1571, 2640509, 628, 63, 25, 200, 200))                   # a thin rod made thick
        self.assertFalse(stack.runs_away(174097, 17363844, 9503, 346, 156, 200, 200))             # a cone going on, 45 degrees
        self.assertFalse(stack.runs_away(7861, 66603, 3004, 260, 105, 191, 10))                   # a 3 degree wedge


@unittest.skipUnless(NATIVE, native_reason() if not NATIVE else "")
class RunawayBodiesTest(unittest.TestCase):
    def prism(self, points, height):
        return Part.Face(Part.makePolygon([Vector(*p, 0) for p in points + points[:1]])).extrude(Vector(0, 0, height))

    def face(self, body, test):
        return "Face%d" % next(i for i, f in enumerate(body.Faces, 1) if test(f))

    def one(self, result, volume, places=1):
        self.assertTrue(result.isValid())
        self.assertEqual(len(result.Solids), 1)
        self.assertAlmostEqual(result.Volume, volume, places)

    def test_5211_a_nearly_parallel_neighbour_is_not_extended(self):
        lean = 0.15
        end = 40 + 40 * math.tan(math.radians(lean))
        body = self.prism([(0, 0), (60, 0), (60, end), (30, 40), (0, 40)], 36)  # the top wall in two halves, 0.15 degrees apart
        name = self.face(body, lambda f: f.CenterOfMass.x < 30 and abs(f.CenterOfMass.y - 40) < 1e-6)
        for distance in (9.5, 40):
            result = stack.compute_pull_planar(body, [name], distance)
            self.one(result, body.Volume + 30 * 36 * distance)
            self.assertLessEqual(result.BoundBox.XMax, 60 + 1e-3)
            self.assertGreaterEqual(result.BoundBox.XMin, -1e-3)
            self.assertEqual(len(handlers._shaped_neighbours(body, [name], distance)), 1)  # the step is told

    def concave(self):
        """The body of BUG-5212: a block 20.5 mm high whose corner is an arc of R 29 round a point outside it."""
        block = Part.makeBox(58.8, 44.4, 20.5, Vector(33.7, -26.1, -20.5))
        return block.cut(Part.makeCylinder(29, 60, Vector(16.8, 28.5, -40)))

    def test_5212_the_arc_wall_moves_between_top_and_bottom(self):
        body = self.concave()
        name = self.face(body, lambda f: type(f.Surface).__name__ == "Cylinder")
        arc = body.getElement(name).Area / 29 / 20.5
        for distance in (17, 25):
            result = stack.compute_offset_face(body, [name], distance)
            self.assertTrue(result.isValid())
            self.assertAlmostEqual(result.BoundBox.ZMin, -20.5, 3)
            self.assertAlmostEqual(result.BoundBox.ZMax, 0.0, 3)
            wedge = 0.5 * arc * (29 ** 2 - (29 - distance) ** 2) * 20.5
            self.assertGreater(result.Volume - body.Volume, 0.5 * wedge)
            self.assertLessEqual(result.Volume - body.Volume, wedge + 1e-3)
            self.assertEqual({type(f.Surface).__name__ for f in result.Faces}, {"Plane", "Cylinder"})

    def test_5212_near_offsets_still_extend_the_neighbours(self):
        body = self.concave()
        name = self.face(body, lambda f: type(f.Surface).__name__ == "Cylinder")
        for distance in (5, -5, -17):
            self.assertEqual(len(stack.compute_offset_face(body, [name], distance).Faces), 7)

    def test_5173_pushing_in_the_side_of_a_tab_leaves_the_plate(self):
        disc = Part.makeCylinder(18.7, 12.5)
        tab = Part.makeCylinder(18.7, 19).common(Part.makeBox(40, 80, 6.5, Vector(5, -40, 12.5)))
        body = disc.fuse(tab).removeSplitter()
        name = self.face(body, lambda f: f.CenterOfMass.z > 12.5 and abs(f.CenterOfMass.x - 5) < 1e-6)
        area = body.getElement(name).Area
        for distance in (-1, -5.5):
            result = stack.compute_pull_planar(body, [name], distance)
            self.assertTrue(result.isValid())
            self.assertLess(result.Volume, body.Volume)
            self.assertGreater(result.Volume, body.Volume - 1.1 * area * abs(distance))
            self.assertAlmostEqual(result.common(disc).Volume, disc.Volume, 2)
            self.assertEqual(len(result.Faces), len(body.Faces))  # the tab is shorter over its whole width, no groove

    def test_5173_the_round_at_the_foot_of_the_tab_goes_with_it(self):
        plate = Part.makeBox(60, 40, 10)
        wedge = self.prism([(10, 10), (35, 15), (45, 30), (10, 30)], 12)
        wedge.translate(Vector(0, 0, 10))
        body = plate.fuse(wedge).removeSplitter()
        slant = Vector(15, -10, 0).normalize()
        foot = [e for e in body.Edges if abs(e.BoundBox.ZMax - 10) < 1e-6 and abs(e.BoundBox.ZMin - 10) < 1e-6
                and abs(e.CenterOfMass.x - 40) < 1e-6 and abs(e.CenterOfMass.y - 22.5) < 1e-6]
        body = body.makeFillet(2, foot)
        name = self.face(body, lambda f: type(f.Surface).__name__ == "Plane" and (f.normalAt(0, 0) - slant).Length < 1e-6)
        area = body.getElement(name).Area
        result = stack.compute_pull_planar(body, [name], -5)
        self.assertTrue(result.isValid())
        self.assertGreater(result.Volume, body.Volume - 1.5 * area * 5)
        self.assertAlmostEqual(result.common(plate).Volume, plate.Volume, 2)

    def test_5219_a_cone_is_not_pushed_past_its_tip(self):
        rod = Part.makeCylinder(11.4, 34)
        body = rod.makeChamfer(7, [e for e in rod.Edges if e.BoundBox.ZMax < 1e-6])
        name = self.face(body, lambda f: type(f.Surface).__name__ == "Cone")
        self.assertLess(stack.compute_offset_face(body, [name], -3.0).Volume, body.Volume)
        for distance in (-3.12, -6.0):
            with self.assertRaisesRegex(stack.DirectEditError, r"past its own tip .* under 3\.11 mm"):
                stack.compute_offset_face(body, [name], distance)
        self.assertGreater(stack.compute_offset_face(body, [name], 3.0).Volume, body.Volume)

    def test_large_pulls_and_offsets_stay_as_they_are(self):
        cone = Part.makeCone(5, 55, 50)
        top = self.face(cone, lambda f: abs(f.CenterOfMass.z - 50) < 1e-6)
        self.one(stack.compute_pull_planar(cone, [top], 200), math.pi * 250 / 3 * (25 + 5 * 255 + 255 ** 2), 0)
        wedge = Part.Face(Part.makePolygon([Vector(*p) for p in (
            (0, 0, 0), (100, 0, 0), (0, 0, 100 * math.tan(math.radians(3))), (0, 0, 0))])).extrude(Vector(0, 30, 0))
        slope = self.face(wedge, lambda f: f.normalAt(0, 0).z > 0.9)
        self.assertGreater(stack.compute_pull_planar(wedge, [slope], 10).BoundBox.XMax, 290)  # still meets its base
        rod = Part.makeCylinder(5, 20)
        self.one(stack.compute_offset_face(rod, ["Face1"], 200), math.pi * 205 ** 2 * 20, 0)


if __name__ == "__main__":
    unittest.main()
