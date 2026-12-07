# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3621 (bodies_p27): Draft on K01_box showed no preview. The fixture holds plain groups (Symmetry, Pattern)
that report their members' shape but are no GeoFeature, so `preview_scope` raised "no attribute
'getGlobalPlacement'" on the first one: the background preview job failed and the synchronous one fell back to a
whole-document copy. A plain group now has no box of its own; its members bring theirs. Run under FoamCADCmd.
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
    import Part  # noqa: F401 - gives plain groups their member shape
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.preview_jobs import preview_scope


class PreviewScopeGroupTests(unittest.TestCase):
    def test_a_plain_group_does_not_fail_the_scope(self):
        doc = FoamApp.newDocument("p27s11scope")
        try:
            doc.addObject("Part::Box", "K01_box")
            near = doc.addObject("Part::Box", "Near")
            near.Placement.Base = FoamApp.Vector(12, 0, 0)
            far = doc.addObject("Part::Box", "Far")
            far.Placement.Base = FoamApp.Vector(500, 0, 0)
            group = doc.addObject("App::DocumentObjectGroup", "Symmetry")
            group.addObject(far)
            doc.recompute()
            self.assertFalse(group.Shape.isNull())  # the shape the old box read took
            self.assertFalse(hasattr(group, "getGlobalPlacement"))
            scope = preview_scope(doc, "CAD.DRAFT", {"base": "K01_box", "faces": [3], "angle": 20.0})
            self.assertIn("K01_box", scope)
            self.assertIn("Near", scope)
            self.assertNotIn("Far", scope)
        finally:
            FoamApp.closeDocument(doc.Name)


if __name__ == "__main__":
    unittest.main()
