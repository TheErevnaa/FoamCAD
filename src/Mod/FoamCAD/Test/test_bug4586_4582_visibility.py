"""BUG-4586 / BUG-4582: Show and Hide on bodies inside a domain and on PartDesign feature rows.

BUG-4586: Show on FreeStream (= Fluid - RotorCutter, Fluid = Domain - Airframe) put the Airframe the user had
shown back to hidden, because the consumed-operand walk is recursive; and Show on a body enclosed by a visible
domain built from it changed nothing on screen and said nothing.
BUG-4582: Hide/Show on a solid feature inside a PartDesign Body (Spinner in Body001, also fused into Propeller)
changed a flag nothing draws and said nothing.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_assembly_operations import FolderDoc, context  # noqa: E402

from foamcad.cad.assembly_operations import set_visibility  # noqa: E402


def _link(parent, *children):
    parent.OutList = list(children)
    for child in children:
        child.InList.append(parent)


def _show(doc, *names, visible=True):
    ctx = context(doc, "CAD.VISIBILITY.SET", objects=list(names), visible=visible)
    set_visibility(ctx)
    return ctx


class DomainShow(unittest.TestCase):
    def setUp(self):
        self.doc = FolderDoc()
        names = ("Domain", "Airframe", "Fluid", "RotorCutter", "FreeStream")
        for name in names:
            obj = self.doc.addObject("Part::Feature", name)
            obj.Shape, obj.OutList, obj.Visibility = object(), [], False
            setattr(self, name.lower(), obj)
        _link(self.fluid, self.domain, self.airframe)
        _link(self.freestream, self.fluid, self.rotorcutter)

    def test_show_domain_keeps_a_body_the_user_showed(self):
        self.airframe.Visibility = True  # shown on its own (BUG-045 permits it)
        _show(self.doc, "FreeStream")
        self.assertTrue(self.freestream.Visibility)
        self.assertTrue(self.airframe.Visibility)
        self.assertFalse(self.fluid.Visibility)

    def test_show_enclosed_body_says_what_covers_it(self):
        self.freestream.Visibility = True
        ctx = _show(self.doc, "Airframe")
        self.assertTrue(self.airframe.Visibility)
        self.assertTrue(any("FreeStream" in w and "Airframe" in w for w in ctx.warnings), ctx.warnings)

    def test_no_warning_once_the_domain_is_hidden(self):
        ctx = _show(self.doc, "Airframe")
        self.assertEqual(ctx.warnings, [])

    def test_folder_show_still_rehides_operands_it_turned_on(self):
        folder = self.doc.addObject("App::DocumentObjectGroup", "Case")
        folder.OutList, folder.Visibility = [], False
        for obj in (self.freestream, self.fluid, self.domain, self.airframe, self.rotorcutter):
            folder.addObject(obj)
        _show(self.doc, "Case")
        self.assertEqual([o.Visibility for o in (self.freestream, self.fluid, self.domain, self.airframe,
                                                 self.rotorcutter)], [True, False, False, False, False])


class FeatureRow(unittest.TestCase):
    def setUp(self):
        self.doc = FolderDoc()
        self.body = self.doc.addObject("PartDesign::Body", "Body001")
        self.spinner = self.doc.addObject("PartDesign::Revolution", "Spinner")
        self.sketch = self.doc.addObject("Sketcher::SketchObject", "Sketch")
        self.propeller = self.doc.addObject("Part::MultiFuse", "Propeller")
        for obj in (self.body, self.spinner, self.sketch, self.propeller):
            obj.Shape, obj.OutList, obj.Visibility = object(), [], True
        self.spinner.Visibility = False  # the Body draws its Tip
        self.spinner.isDerivedFrom = lambda kind: kind in ("PartDesign::Feature", "PartDesign::Revolution")
        for feature in (self.spinner, self.sketch):
            feature.getParentGeoFeatureGroup = lambda: self.body
        self.body.Group = [self.sketch, self.spinner]
        self.body.Tip = self.spinner
        _link(self.body, self.sketch, self.spinner)
        _link(self.spinner, self.sketch)
        _link(self.propeller, self.spinner)

    def test_hide_feature_hides_its_body_and_names_the_other_owner(self):
        ctx = _show(self.doc, "Spinner", visible=False)
        self.assertFalse(self.body.Visibility)
        self.assertTrue(any("Body001" in w for w in ctx.warnings), ctx.warnings)
        self.assertTrue(any("Propeller" in w for w in ctx.warnings), ctx.warnings)

    def test_show_feature_shows_its_body_and_tip(self):
        self.body.Visibility = False
        _show(self.doc, "Spinner")
        self.assertTrue(self.body.Visibility)
        self.assertTrue(self.spinner.Visibility)

    def test_a_sketch_in_a_body_is_still_its_own_row(self):
        _show(self.doc, "Sketch", visible=False)
        self.assertFalse(self.sketch.Visibility)
        self.assertTrue(self.body.Visibility)


if __name__ == "__main__":
    unittest.main()
