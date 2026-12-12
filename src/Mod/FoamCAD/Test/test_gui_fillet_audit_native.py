"""Native validity and property-preservation check for the saved GUI fillet audit."""

import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _layout import plan_path  # noqa: E402
from _native import native_foamcad, native_reason

FoamApp = native_foamcad()


@unittest.skipIf(FoamApp is None, native_reason())
class NativeGuiFilletAuditTests(unittest.TestCase):
    def test_saved_fillet_audit_is_valid_and_keeps_upstream_properties(self):
        path = plan_path("Plan/artifacts/implementation-20260920/gui/fillet-audit.FCStd")
        self.assertIsNotNone(path, "fillet-audit.FCStd is not in the Plan tree")
        doc = FoamApp.openDocument(str(path))
        name = doc.Name
        try:
            chamfer = doc.getObject("Chamfer")
            fillet = doc.getObject("Fillet")
            box = doc.getObject("Box")
            self.assertIsNotNone(chamfer)
            self.assertIsNotNone(fillet)
            self.assertIsNotNone(box)
            self.assertTrue(chamfer.Shape.isValid())
            self.assertEqual(len(chamfer.Shape.Solids), 1)
            self.assertAlmostEqual(chamfer.Shape.Volume, 985.755160819, places=6)
            self.assertIs(fillet.Base, box)
            self.assertIs(chamfer.Base, fillet)
            self.assertEqual(len(fillet.Edges), 1)
            self.assertEqual(len(chamfer.Edges), 1)
            self.assertAlmostEqual(fillet.Edges[0][1], 1.5, places=6)
            self.assertAlmostEqual(chamfer.Edges[0][1], 1.0, places=6)
        finally:
            if FoamApp.getDocument(name) is not None:
                FoamApp.closeDocument(name)


if __name__ == "__main__":
    unittest.main()
