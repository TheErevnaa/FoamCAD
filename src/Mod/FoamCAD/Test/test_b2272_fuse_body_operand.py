# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2272: CAD.BOOLEAN.FUSE/CUT/COMMON given a PartDesign feature inside a Body (native, FoamCADCmd)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
if FoamApp is not None:
    from a7_env import Env  # noqa: E402


@unittest.skipIf(FoamApp is None, native_reason())
class FuseBodyOperand(unittest.TestCase):
    def setUp(self):
        self.env = Env("B2272Fuse%d" % id(self))
        self.addCleanup(lambda: FoamApp.closeDocument(self.env.doc.Name))
        doc = self.env.doc
        self.body = doc.addObject("PartDesign::Body", "Body")
        self.first = self.body.newObject("PartDesign::AdditiveBox", "FirstBox")
        self.first.Length = self.first.Width = self.first.Height = 10
        self.tipf = self.body.newObject("PartDesign::AdditiveBox", "TipBox")
        self.tipf.Length = self.tipf.Width = self.tipf.Height = 10
        self.tipf.AttachmentOffset = FoamApp.Placement(FoamApp.Vector(10, 0, 0), FoamApp.Rotation())
        doc.recompute()
        self.other = self.env.box("Other", 10, 10, 10, at=(0, 20, 0))

    def test_tip_feature_operand_is_mapped_to_its_body(self):
        r = self.env.run("CAD.BOOLEAN.FUSE", base=self.other, tool=self.tipf.Name)
        self.assertTrue(r.succeeded, r.message)
        fused = self.env.last(r)
        self.assertEqual([o.Name for o in fused.Shapes], [self.other, "Body"])
        self.assertAlmostEqual(fused.Shape.Volume, self.body.Shape.Volume + 1000.0, delta=1.0)

    def test_inner_feature_operand_is_refused_with_the_remedy(self):
        r = self.env.run("CAD.BOOLEAN.FUSE", base=self.other, tool=self.first.Name, quiet=True)
        self.assertFalse(r.succeeded)
        self.assertIn("Body", r.message)
        self.assertIn("Tip", r.message)


if __name__ == "__main__":
    unittest.main()
