# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-133: volumes are integrated adaptively where a face is freeform.

Runs without FoamCAD, on stand-in shapes.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.volume import mass_properties, solid_mass_properties, volume  # noqa: E402


class Plane: pass
class BSplineSurface: pass
class OffsetSurface: pass


class _V:
    def __init__(self, x, y, z):
        self.v = (x, y, z)

    def dot(self, o):
        return sum(a * b for a, b in zip(self.v, o.v))

    def cross(self, o):
        (a, b, c), (d, e, f) = self.v, o.v
        return _V(b * f - c * e, c * d - a * f, a * e - b * d)


class _Face:
    def __init__(self, surface):
        self.Surface = surface


class _Shape:
    Volume = 46.98
    stale = False  # BUG-216: converts wrong unless deep-copied first

    def __init__(self, *surfaces, precise=True, calls=None, value=51.1):
        self.Faces = [_Face(s()) for s in surfaces]
        self.calls = [] if calls is None else calls
        if precise:
            self.preciseVolume = lambda eps: (self.calls.append(eps), (value, eps / 10))[1]

    def copy(self):
        self.calls.append("copy")
        self.stale = False
        return self

    def toNurbs(self):
        self.calls.append("toNurbs")
        return _Shape(*(BSplineSurface for _ in self.Faces), calls=self.calls,
                      value=14.07 if self.stale else 51.1)


class PreciseVolumeTest(unittest.TestCase):
    def test_freeform_face_uses_adaptive_integration(self):
        shape = _Shape(Plane, BSplineSurface)
        self.assertEqual(volume(shape), 51.1)
        self.assertEqual(shape.calls, [1e-6])

    def test_analytic_shape_keeps_the_fast_integral(self):
        shape = _Shape(Plane, Plane)
        self.assertEqual(volume(shape), 46.98)
        self.assertEqual(shape.calls, [])

    def test_offset_face_is_converted_to_nurbs_first(self):
        shape = _Shape(Plane, OffsetSurface)
        self.assertEqual(volume(shape), 51.1)
        self.assertEqual(shape.calls, ["copy", "toNurbs", 1e-6])

    def test_offset_shape_is_deep_copied_before_conversion(self):
        """BUG-216: toNurbs on the airliner tail's closed skin, as the document
        object holds it, read 703 mm^3 for 2502; on a deep copy it is right."""
        shape = _Shape(Plane, BSplineSurface, OffsetSurface)
        shape.stale = True
        self.assertEqual(volume(shape), 51.1)

    def test_failed_nurbs_conversion_uses_the_tessellation(self):
        """BUG-167: toNurbs raised an access violation on an offset-face shell."""
        shape = _Shape(Plane, OffsetSurface)

        def fail():
            raise RuntimeError("Access violation")
        shape.toNurbs = fail
        shape.BoundBox = type("Box", (), {"DiagonalLength": 1.0})()
        # a unit right tetrahedron, outward triangles
        o, x, y, z = (_V(0, 0, 0), _V(1, 0, 0), _V(0, 1, 0), _V(0, 0, 1))
        shape.tessellate = lambda deflection: ([o, x, y, z], [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)])
        self.assertAlmostEqual(volume(shape), 1 / 6)
        self.assertEqual(shape.calls, ["copy"])

    def test_part_without_precise_volume_falls_back(self):
        self.assertEqual(volume(_Shape(BSplineSurface, precise=False)), 46.98)


class _MassShape(_Shape):
    """A stand-in that also has default and adaptive mass properties."""
    CenterOfMass, MatrixOfInertia = "default centre", "default inertia"

    def __init__(self, *surfaces, calls=None):
        super().__init__(*surfaces, calls=calls)
        self.preciseMassProperties = lambda eps: (self.calls.append(eps),
                                                  (51.1, eps / 10, "precise centre", "precise inertia"))[1]

    def toNurbs(self):
        self.calls.append("toNurbs")
        return _MassShape(*(BSplineSurface for _ in self.Faces), calls=self.calls)


class MassPropertiesTest(unittest.TestCase):
    """BUG-222: the centroid and inertia come from the integration the volume uses."""

    def test_freeform_solid_uses_adaptive_integration(self):
        shape = _MassShape(Plane, BSplineSurface)
        self.assertEqual(mass_properties(shape), (51.1, "precise centre", "precise inertia"))
        self.assertEqual(shape.calls, [1e-6])

    def test_analytic_solid_keeps_the_fast_integral(self):
        shape = _MassShape(Plane, Plane)
        self.assertEqual(mass_properties(shape), (46.98, "default centre", "default inertia"))
        self.assertEqual(shape.calls, [])

    def test_offset_face_is_converted_on_a_copy_first(self):
        shape = _MassShape(Plane, OffsetSurface)
        self.assertEqual(mass_properties(shape)[1], "precise centre")
        self.assertEqual(shape.calls, ["copy", "toNurbs", 1e-6])

    def test_failed_conversion_uses_the_tessellation(self):
        """A unit right tetrahedron: volume 1/6, centroid (1/4, 1/4, 1/4),
        Ixx = 1/80 and Ixy = 1/480 about the centroid."""
        fake = types.ModuleType("FoamApp")
        fake.Vector = lambda *v: v
        fake.Matrix = lambda *m: m
        shape = _MassShape(Plane, OffsetSurface)

        def fail():
            raise RuntimeError("Access violation")
        shape.toNurbs = fail
        P = types.SimpleNamespace
        shape.BoundBox = P(DiagonalLength=1.0, Center=P(x=0.5, y=0.5, z=0.5))
        o, x, y, z = P(x=0, y=0, z=0), P(x=1, y=0, z=0), P(x=0, y=1, z=0), P(x=0, y=0, z=1)
        shape.tessellate = lambda deflection: ([o, x, y, z], [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)])
        with patch_modules({"FoamApp": fake}):
            v, c, m = mass_properties(shape)
        self.assertAlmostEqual(v, 1 / 6)
        for got in c:
            self.assertAlmostEqual(got, 0.25)
        self.assertAlmostEqual(m[0], 1 / 80)
        self.assertAlmostEqual(m[1], 1 / 480)
        self.assertAlmostEqual(m[5], 1 / 80)

    def test_part_without_precise_mass_properties_keeps_the_adaptive_volume(self):
        shape = _Shape(Plane, BSplineSurface)
        shape.CenterOfMass, shape.MatrixOfInertia = "c", "m"
        self.assertEqual(mass_properties(shape), (51.1, "c", "m"))


class SolidMassPropertiesTest(unittest.TestCase):
    def _compound(self, *solids):
        shape = _MassShape(*(type(f.Surface) for s in solids for f in s.Faces))
        shape.Solids = list(solids)
        return shape

    def test_solids_holding_every_face_are_integrated_once(self):
        """The one integration volume(shape) does (BUG-222: per solid, Side_R's
        all-spline solid skipped the NURBS conversion its sibling forced)."""
        shape = self._compound(_MassShape(Plane, BSplineSurface), _MassShape(Plane, OffsetSurface))
        self.assertEqual(solid_mass_properties(shape), [(51.1, "precise centre", "precise inertia")])
        self.assertEqual(shape.calls, ["copy", "toNurbs", 1e-6])

    def test_loose_faces_beside_the_solids_are_left_out(self):
        a, b = _MassShape(Plane, BSplineSurface), _MassShape(Plane, Plane)
        shape = self._compound(a, b)
        shape.Faces.append(_Face(BSplineSurface()))
        self.assertEqual(solid_mass_properties(shape), [(51.1, "precise centre", "precise inertia"),
                                                        (46.98, "default centre", "default inertia")])
        self.assertEqual(shape.calls, [])

    def test_analytic_solids_keep_the_fast_per_solid_integral(self):
        shape = self._compound(_MassShape(Plane, Plane))
        self.assertEqual(solid_mass_properties(shape), [(46.98, "default centre", "default inertia")])


class MaterialVolumeTests(unittest.TestCase):
    """BUG-1860: one solid plus a loose face is the solid's volume, not the compound's own Volume."""

    def _solid(self, volume):
        return types.SimpleNamespace(ShapeType="Solid", Volume=volume, Faces=[_Face(Plane())])

    def test_a_compound_reads_its_solids_even_when_there_is_one(self):
        from foamcad.cad.volume import material_volume  # noqa: PLC0415

        solid = self._solid(30994.69)
        compound = types.SimpleNamespace(ShapeType="Compound", Volume=35512.34, Solids=[solid],
                                         Faces=solid.Faces + [_Face(Plane())])
        self.assertEqual(material_volume(compound), 30994.69)
        self.assertEqual(material_volume(solid), 30994.69)
        two = types.SimpleNamespace(ShapeType="Compound", Volume=1.0, Solids=[solid, self._solid(5.0)])
        self.assertAlmostEqual(material_volume(two), 30999.69)
        shell = types.SimpleNamespace(ShapeType="Shell", Volume=8.0, Solids=[])
        self.assertEqual(material_volume(shell), 0)


if __name__ == "__main__":

    unittest.main()
