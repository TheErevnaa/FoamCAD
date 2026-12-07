# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4278 (PLAN-027 step 11 lane A): pulling a chamfer face out.

A planar chamfer face moved cleanly only up to its corner distance (leg / sqrt2): past it the traced column crossed
itself and the straight fallback stood the whole face out as a fin. A cone chamfer at a cylinder end went to the
kernel offset: refused at 1 and 2 mm, lopsided at 1.414, a funnel at 5. Now the face moves up to the corner it
replaced and, at or past that distance, the corner is back (the sharp edge), never more. Run under FoamCADCmd.
"""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

if native_foamcad() is None:
    def setUpModule():
        raise unittest.SkipTest(native_reason())
else:
    import FoamApp
    import Part
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    _loaded = sys.modules.get('foamcad')
    if _loaded is not None and Path(_loaded.__file__).resolve().parent != Path(__file__).resolve().parents[1] / 'foamcad':
        for name in tuple(sys.modules):
            if name == 'foamcad' or name.startswith('foamcad.'):
                del sys.modules[name]  # test-hygiene-ok: BUG-132: only a foamcad from another tree
    from foamcad.direct import stack

LEG = 2.0
CORNER = LEG / math.sqrt(2.0)   # how far out the corner the chamfer replaced lies


def _box_one_edge():
    """40 x 30 x 20 box, a 2 mm chamfer on the top edge along X at y 0."""
    box = Part.makeBox(40, 30, 20)
    edge = next(e for e in box.Edges if abs(e.CenterOfMass.z - 20) < 1e-6 and abs(e.CenterOfMass.y) < 1e-6)
    return box.makeChamfer(LEG, [edge])


def _box_ends():
    """The same box with a 2 mm chamfer on the four edges of each X end (the owner's 'chamfers at its ends')."""
    box = Part.makeBox(40, 30, 20)
    return box.makeChamfer(LEG, [e for e in box.Edges
                                 if abs(e.CenterOfMass.x) < 1e-6 or abs(e.CenterOfMass.x - 40) < 1e-6])


def _cylinder_end():
    """Cylinder r 10 h 40 with a 2 mm chamfer at its top (a cone face)."""
    cylinder = Part.makeCylinder(10, 40)
    return cylinder.makeChamfer(LEG, [e for e in cylinder.Edges if abs(e.CenterOfMass.z - 40) < 1e-6
                                      and type(e.Curve).__name__ == "Circle"])


def _oblique(shape, where):
    """FaceN of the planar face with a 45 deg normal whose centre satisfies ``where``."""
    for number, face in enumerate(shape.Faces, 1):
        if type(face.Surface).__name__ != "Plane":
            continue
        normal = face.normalAt(0, 0)
        if sorted(round(abs(c), 4) for c in (normal.x, normal.y, normal.z)) == [0.0, 0.7071, 0.7071] \
                and where(face.CenterOfMass):
            return "Face%d" % number
    raise AssertionError("no chamfer face")


def _cone(shape):
    return "Face%d" % next(n for n, f in enumerate(shape.Faces, 1) if type(f.Surface).__name__ == "Cone")


def _left(distance):
    """Share of the corner triangle beyond the moved face (similar triangles)."""
    return max(0.0, (CORNER - distance) / CORNER)


class PlanarChamferPullTests(unittest.TestCase):
    def check(self, body, face, distance, added):
        result = stack.compute_pull_planar(body, [face], distance)
        self.assertTrue(result.isValid())
        self.assertEqual(len(result.Solids), 1)
        self.assertAlmostEqual(result.Volume - body.Volume, added, delta=1e-4)
        box = result.BoundBox
        for got, want in zip((box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax), (0, 0, 0, 40, 30, 20)):
            self.assertAlmostEqual(got, want, delta=1e-6)  # never a fin past the corner
        return result

    def test_one_edge_chamfer_out_1_2_3(self):
        body = _box_one_edge()
        face = _oblique(body, lambda c: c.y < 2 and c.z > 18)
        area = LEG * LEG / 2.0
        self.check(body, face, 1.0, 40.0 * area * (1.0 - _left(1.0) ** 2))   # 73.137...
        for distance in (2.0, 3.0):
            result = self.check(body, face, distance, 40.0 * area)          # the sharp edge: 80
            self.assertEqual(len(result.Faces), 6)

    def test_chamfer_at_an_end_out_past_its_corner(self):
        body = _box_ends()
        face = _oblique(body, lambda c: c.x > 38 and c.z > 18)
        # the triangle (area 2) along the 26 mm middle plus a pyramid (2 x 2 / 3) at each end of the face
        for distance in (2.0, 3.0):
            self.check(body, face, distance, 2.0 * 26.0 + 2.0 * (2.0 * 2.0 / 3.0))

    def test_pull_in_is_unchanged(self):
        body = _box_one_edge()
        face = _oblique(body, lambda c: c.y < 2 and c.z > 18)
        result = stack.compute_pull_planar(body, [face], -1.0)
        grown = (CORNER + 1.0) / CORNER
        self.assertAlmostEqual(body.Volume - result.Volume, 40.0 * 2.0 * (grown ** 2 - 1.0), delta=1e-4)


class ConeChamferOffsetTests(unittest.TestCase):
    def test_cone_chamfer_out_1_1414_2_5(self):
        body = _cylinder_end()
        face = _cone(body)
        corner = 2.0 * math.pi * (10.0 - 2.0 / 3.0) * 2.0          # the ring the chamfer took: 112 pi / 3

        def small(distance):  # the ring of the corner triangle beyond the offset face
            s = _left(distance)
            return 2.0 * math.pi * (10.0 - 2.0 * s / 3.0) * 2.0 * s * s

        for distance in (1.0, 1.414, 2.0, 5.0):
            with self.subTest(distance=distance):
                result = stack.compute_offset_face(body, [face], distance)
                self.assertTrue(result.isValid())
                self.assertEqual(len(result.Solids), 1)
                self.assertAlmostEqual(result.Volume - body.Volume, corner - small(distance), delta=1e-3)
                box = result.BoundBox
                self.assertAlmostEqual(box.ZMax, 40.0, delta=1e-6)
                self.assertAlmostEqual(box.XMax, 10.0, delta=1e-3)


if __name__ == '__main__':
    unittest.main()
