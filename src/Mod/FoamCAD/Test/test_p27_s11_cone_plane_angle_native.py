# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4272 (PLAN-027 W4e-2): Measure of a plane against a 45 deg chamfer cone read angle 0.00: quick_reading took
the cone's axis against the plane normal. Lead ruling: the main reading is the angle between the plane and the cone
surface (45 deg), with the axis-to-normal angle shown as a labelled second value. Run under FoamCADCmd.
"""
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
    from foamcad.cad import measure_ext
    from foamcad.cad.handlers import _cone_plane_reading
    from Gui import measure_zone


def _faces():
    """A box's top face (z 10) and a 45 deg chamfer cone (r 10 -> 5 over 5 mm) standing below it."""
    top = [f for f in Part.makeBox(30, 30, 10, FoamApp.Vector(-15, -15, 0)).Faces if f.CenterOfMass.z > 9.99][0]
    cone = [f for f in Part.makeCone(10, 5, 5, FoamApp.Vector(0, 0, 5)).Faces
            if type(f.Surface).__name__ == "Cone"][0]
    return top, cone


class ConePlaneAngleTests(unittest.TestCase):
    def test_panel_reads_the_surface_angle_and_labels_the_axis_angle(self):
        top, cone = _faces()
        for pair in ((top, cone), (cone, top)):
            reading = measure_ext.quick_reading(list(pair))
            self.assertAlmostEqual(reading["angle_deg"], 45.0, places=6)
            self.assertAlmostEqual(reading["axis_angle_deg"], 0.0, places=6)
        rows = dict(measure_zone.reading_rows(reading))
        self.assertEqual(float(rows["Angle"].rstrip("°")), 45.0)
        self.assertEqual(float(rows["Axis to normal"].rstrip("°")), 0.0)

    def test_cad_measure_reads_the_same(self):
        top, cone = _faces()
        surface, axis = _cone_plane_reading(top, cone)
        self.assertAlmostEqual(surface, 45.0, places=6)
        self.assertAlmostEqual(axis, 0.0, places=6)

    def test_two_planes_and_a_cylinder_are_unchanged(self):
        top, _cone = _faces()
        side = [f for f in Part.makeBox(30, 30, 10).Faces if abs(f.normalAt(0, 0).x) > 0.5][0]
        reading = measure_ext.quick_reading([top, side])
        self.assertAlmostEqual(reading["angle_deg"], 90.0, places=6)
        self.assertNotIn("axis_angle_deg", reading)
        wall = [f for f in Part.makeCylinder(5, 5).Faces if type(f.Surface).__name__ == "Cylinder"][0]
        self.assertAlmostEqual(measure_ext.quick_reading([top, wall])["angle_deg"], 0.0, places=6)
        self.assertIsNone(_cone_plane_reading(top, wall))


if __name__ == "__main__":
    unittest.main()
