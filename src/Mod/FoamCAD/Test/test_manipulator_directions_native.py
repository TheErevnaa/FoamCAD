"""Compare selected-face handle frames with native FlatFace datum frames."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if __name__ == "__main__":
    for name in tuple(sys.modules):
        if name == "foamcad" or name.startswith("foamcad."):
            del sys.modules[name]

from Gui.manipulator import datum_axis_direction, face_attachment_axes  # noqa: E402


@unittest.skipIf(FoamApp is None, native_reason())
class NativeManipulatorDirectionTests(unittest.TestCase):
    def setUp(self):
        self.doc = FoamApp.newDocument("ManipulatorDirectionNative")
        self.box = self.doc.addObject("Part::Box", "Support")
        self.box.Length = 20
        self.box.Width = 30
        self.box.Height = 40
        self.box.Placement = FoamApp.Placement(
            FoamApp.Vector(3, 4, 5),
            FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 30),
        )
        self.doc.recompute()

    def tearDown(self):
        FoamApp.closeDocument(self.doc.Name)

    def test_face1_and_face6_axes_match_flatface_datum(self):
        for index in (1, 6):
            face = self.box.Shape.Faces[index - 1]
            basis = face_attachment_axes(face)
            datum = self.doc.addObject("Part::Plane", "Datum%d" % index)
            datum.AttachmentSupport = [(self.box, ("Face%d" % index,))]
            datum.MapMode = "FlatFace"
            self.doc.recompute()
            native_basis = tuple(
                datum.Placement.Rotation.multVec(FoamApp.Vector(*axis))
                for axis in ((1, 0, 0), (0, 1, 0), (0, 0, 1))
            )
            for expected, actual in zip(basis, native_basis):
                self.assertLess((expected - actual).Length, 1.0e-7, "Face%d basis mismatch" % index)
            for axis, expected in zip(("X", "Y", "Z"), native_basis):
                actual = datum_axis_direction(axis, basis=basis)
                self.assertLess((actual - expected).Length, 1.0e-7, "Face%d %s axis mismatch" % (index, axis))
            self.doc.removeObject(datum.Name)


if __name__ == "__main__":
    unittest.main()
