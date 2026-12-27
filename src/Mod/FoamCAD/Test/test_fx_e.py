"""Lane e of the 1.1.8 round: Dome, blend, Thicken and Shell defects and their messages."""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason

FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.facade import dispatch, messages  # noqa: E402


class TextTests(unittest.TestCase):
    def test_5199_the_class_word_goes_with_the_class_name(self):
        text = messages.user_text("class Standard_NoSuchObject NCollection_DataMap::Find")
        self.assertNotIn("Class", text)

    def test_5223_receipts_of_a_change_are_recognised(self):
        self.assertTrue(dispatch._CHANGE_RECEIPT.search("CAD.DRAFT moved 56.4207 mm3 of material on Pattern."))
        self.assertIsNone(dispatch._CHANGE_RECEIPT.search("The faces could not be moved."))


@unittest.skipIf(FoamApp is None, native_reason())
class ShapeTests(unittest.TestCase):
    def face(self, box, normal):
        return next(f for f in box.Faces if (f.normalAt(0, 0) - FoamApp.Vector(*normal)).Length < 1e-9)

    def test_5149_the_tree_origin_is_no_click(self):
        import Part
        from foamcad.cad.pick_anchor import pick_anchor
        box = Part.makeBox(60, 40, 20)
        front = self.face(box, (0, -1, 0))
        name = "Face%d" % next(i for i, f in enumerate(box.Faces, 1) if f.isSame(front))
        point, _ = pick_anchor(box, name, FoamApp.Vector())
        self.assertLess((point - FoamApp.Vector(30, 0, 10)).Length, 1.0)

    def test_5174_a_tip_edge_has_no_direction_and_no_error(self):
        import Part
        from foamcad.cad.pick_anchor import _corner
        sphere = Part.makeSphere(5)
        tip = next(e for e in sphere.Edges if e.Degenerated)
        self.assertIsNone(_corner(sphere, tip, tip.Vertexes[0].Point))

    def test_5204_5196_a_dome_on_a_rectangle_is_one_patch_inside_its_outline(self):
        import Part
        from foamcad.cad import dome
        face = self.face(Part.makeBox(40, 4, 20), (-1, 0, 0))
        normal = face.normalAt(0, 0)
        solid = dome._patch_solid(face, dome._quad_of(face), normal, 14.5)
        self.assertTrue(solid.isValid())
        self.assertEqual(len(solid.Faces), 2)
        self.assertAlmostEqual(solid.Volume, 4.0 / 9.0 * face.Area * 14.5, 3)
        box = solid.optimalBoundingBox(False, False)
        self.assertGreaterEqual(box.YMin, -1e-6)
        self.assertLessEqual(box.YMax, 4 + 1e-6)

    def test_5220_thickened_tube_ends_are_planes(self):
        import Part
        from foamcad.cad import surface_utils
        side = next(f for f in Part.makeCylinder(4, 10.5).Faces if f.Surface.TypeId == "Part::GeomCylinder")
        solid, _ = surface_utils.thicken([side], 1.0, 0.0, 0.01)
        kinds = sorted(f.Surface.TypeId[10:] for f in solid.Faces)
        self.assertEqual(kinds, ["Cylinder", "Cylinder", "Plane", "Plane"])
        rim = next(e for e in solid.Edges if "Circle" in str(e.Curve))
        self.assertTrue(solid.makeChamfer(0.5, 0.5, [rim]).isValid())

    def test_5154_sizes_are_named_as_typed(self):
        import Part
        from foamcad.cad.handlers import _blend_diagnosis
        box = Part.makeBox(60, 40, 10)
        edge = next(i for i, e in enumerate(box.Edges, 1)
                    if abs(e.CenterOfMass.z - 10) < 1e-6 and abs(e.CenterOfMass.y) < 1e-6)
        text = _blend_diagnosis(box, "Part::Chamfer", [edge], 12, 12, "offset", shown=0.5)
        self.assertIn("offset 6 mm", text)
        self.assertIn("blends at offset 3 mm", text)
        self.assertNotIn("offset 12", text)


if __name__ == "__main__":
    unittest.main()
