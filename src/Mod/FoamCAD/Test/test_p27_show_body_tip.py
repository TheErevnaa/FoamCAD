"""BUG-3647: Show on a hidden PartDesign Body left the viewport empty.

CAD.VISIBILITY.SET hid every object the shown one "consumes"; a Body's OutList holds its own features and its
Tip, which counted as consumed operands, so the Tip (the shape the Body draws) was hidden again. A Body's own
features are not operands now, and a shown Body shows its Tip.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_assembly_operations import FolderDoc, context  # noqa: E402

from foamcad.cad.assembly_operations import set_visibility  # noqa: E402


class ShowBodyTip(unittest.TestCase):
    def setUp(self):
        self.doc = FolderDoc()
        self.body = self.doc.addObject("PartDesign::Body", "Body")
        self.sketch = self.doc.addObject("Sketcher::SketchObject", "Sketch")
        self.pad = self.doc.addObject("PartDesign::Pad", "Pad")
        self.pocket = self.doc.addObject("PartDesign::Pocket", "Pocket")
        for obj in (self.body, self.sketch, self.pad, self.pocket):
            obj.Shape, obj.OutList, obj.Visibility = object(), [], False
        self.pad.OutList = [self.sketch]
        self.pocket.OutList = [self.pad]
        self.body.Group = [self.sketch, self.pad, self.pocket]
        self.body.Tip = self.pocket
        self.body.OutList = [self.sketch, self.pad, self.pocket]

    def test_show_body_shows_its_tip(self):
        set_visibility(context(self.doc, "CAD.VISIBILITY.SET", objects=["Body"], visible=True))
        self.assertTrue(self.body.Visibility)
        self.assertTrue(self.pocket.Visibility)
        self.assertFalse(self.pad.Visibility)

    def test_a_base_body_outside_is_still_hidden(self):
        # BUG-4586: Show leaves an operand the user showed on its own; a folder show turns the base on with the
        # Body, and the base, an operand outside the Body, goes back to hidden.
        base = self.doc.addObject("Part::Box", "Base")
        base.Shape, base.OutList, base.Visibility = object(), [], False
        self.body.OutList.append(base)
        folder = self.doc.addObject("App::DocumentObjectGroup", "Folder")
        folder.OutList, folder.Visibility = [], False
        folder.addObject(self.body)
        folder.addObject(base)
        set_visibility(context(self.doc, "CAD.VISIBILITY.SET", objects=["Folder"], visible=True))
        self.assertFalse(base.Visibility)
        self.assertTrue(self.pocket.Visibility)


if __name__ == "__main__":
    unittest.main()
