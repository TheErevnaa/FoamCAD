# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4586 (residual): the stock Show on a tree folder (FolderShowGuard) re-hid every visible consumed operand,
also one the user had shown on its own. Only an operand this show turned on is hidden again now; and a body the
stock tree eye shows under a visible object built from it is named on the status line.

ERE-3 (VERIFY-N1, folder case): Space / Show on the hidden folder left the Domain shown. The folder's stock view
provider shows its hidden members itself when the folder is shown (ViewProviderGroupExtension::extensionShow), so
CAD.VISIBILITY.SET found them already shown and did not count them as turned on by this Show."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs, patch_modules  # noqa: E402
from test_assembly_operations import FolderDoc  # noqa: E402

from test_assembly_operations import Folder, context  # noqa: E402

from foamcad.cad.assembly_operations import set_visibility  # noqa: E402
with ModuleStubs({name: types.ModuleType(name) for name in ("FoamApp", "FoamGui") if name not in sys.modules}):
    from Gui.commands_display import visibility_steps  # noqa: E402  (Space: Gui/commands_display.ToggleVisibility)
from Gui.history_observer import FolderShowGuard  # noqa: E402


class _StockFolder(Folder):
    """Shows its hidden members when it is shown, as ViewProviderGroupExtension::extensionShow does."""

    def __setattr__(self, name, value):
        shown = name == "Visibility" and value and not getattr(self, "Visibility", True)
        object.__setattr__(self, name, value)
        if shown:
            for member in self.Group:
                if not member.Visibility:
                    member.Visibility = True


def _link(parent, *children):
    parent.OutList = list(children)
    for child in children:
        child.InList.append(parent)


class FolderShow(unittest.TestCase):
    def setUp(self):
        self.doc = FolderDoc()
        self.doc.Restoring = self.doc.Transacting = False
        for name in ("Domain", "Airframe", "Fluid"):
            obj = self.doc.addObject("Part::Feature", name)
            obj.Shape, obj.OutList, obj.Visibility, obj.Document = object(), [], False, self.doc
            setattr(self, name.lower(), obj)
        _link(self.fluid, self.domain, self.airframe)
        self.case = _StockFolder("Case", "App::DocumentObjectGroup")
        self.doc.Objects.append(self.case)
        self.case.OutList, self.case.Visibility, self.case.Document = [], False, self.doc
        for obj in (self.fluid, self.domain, self.airframe):
            self.case.addObject(obj)
        self.queued = []
        self.guard = FolderShowGuard(lambda _doc: False, lambda _ms, fn: self.queued.append(fn))
        foamapp = types.ModuleType("FoamApp")
        foamapp.listDocuments = lambda: {self.doc.Name: self.doc}
        modules = patch_modules({"FoamApp": foamapp})
        modules.start()
        self.addCleanup(modules.stop)

        self.notes = []
        statusbar = types.ModuleType("Gui.statusbar")
        statusbar.user_warnings = self.notes.extend
        stub = patch_modules({"Gui.statusbar": statusbar})
        stub.start()
        self.addCleanup(stub.stop)

    def show(self, *objects):
        for obj in objects:
            obj.Visibility = True
            self.guard.slotChangedObject(obj, "Visibility")

    def flush(self):
        for fn in self.queued:
            fn()
        self.queued.clear()

    def test_an_operand_the_user_showed_stays_shown(self):
        self.show(self.airframe)  # Space on Airframe, shown on its own
        self.flush()
        self.show(self.case, self.fluid, self.domain)  # Space on the folder: Airframe is already shown
        self.flush()
        self.assertEqual([self.fluid.Visibility, self.domain.Visibility, self.airframe.Visibility],
                         [True, False, True])

    def test_operands_the_folder_show_turned_on_are_hidden_again(self):
        self.show(self.case, self.fluid, self.domain, self.airframe)
        self.assertEqual(len(self.queued), 1)  # one flush per turn
        self.flush()
        self.assertEqual([self.fluid.Visibility, self.domain.Visibility, self.airframe.Visibility],
                         [True, False, False])

    def test_the_stock_eye_names_what_covers_a_shown_body(self):
        self.fluid.Visibility = True
        self.show(self.airframe)
        self.flush()
        self.assertTrue(self.airframe.Visibility)
        self.assertEqual(len(self.notes), 1)
        self.assertIn("Fluid", self.notes[0])
        self.assertIn("Airframe", self.notes[0])

    def test_no_note_when_nothing_covers_it(self):
        self.show(self.airframe)
        self.flush()
        self.assertEqual(self.notes, [])

    def test_the_eye_on_a_body_under_a_hidden_result_says_nothing(self):
        # VERIFY-N1: with FluidB hidden, the eye on AirB gave the "drawn over" note
        self.fluid.Visibility = True
        self.show(self.airframe)
        self.flush()
        self.notes.clear()
        self.fluid.Visibility = False  # FluidB's eye
        self.guard.slotChangedObject(self.fluid, "Visibility")
        self.airframe.Visibility = False  # AirB's eye off, then on
        self.guard.slotChangedObject(self.airframe, "Visibility")
        self.show(self.airframe)
        self.flush()
        self.assertEqual(self.notes, [])

    # CAD.VISIBILITY.SET (Space, Show) on the folder: governed, so the guard leaves it alone

    def facade_show(self, *names):
        ctx = context(self.doc, "CAD.VISIBILITY.SET", objects=list(names), visible=True)
        set_visibility(ctx)
        return ctx

    def visible(self):
        return [self.fluid.Visibility, self.domain.Visibility, self.airframe.Visibility]

    def test_show_on_the_hidden_folder_hides_the_domain_again_and_keeps_the_airframe(self):
        # VERIFY-N1: hide all, the eye on AirB, then Show on the folder: DomB stayed shown
        self.show(self.airframe)
        self.flush()
        self.facade_show("Case")
        self.assertTrue(self.case.Visibility)
        self.assertEqual(self.visible(), [True, False, True])

    def test_space_on_the_hidden_folder_does_the_same(self):
        self.show(self.airframe)
        self.flush()
        steps = visibility_steps([self.case])
        self.assertEqual(steps, [("CAD.VISIBILITY.SET", {"objects": ["Case"], "visible": True})])
        self.facade_show(*steps[0][1]["objects"])
        self.assertEqual(self.visible(), [True, False, True])

    def test_show_on_the_folder_from_all_hidden_shows_only_the_result(self):
        self.facade_show("Case")
        self.assertEqual(self.visible(), [True, False, False])

    def test_space_flips_each_selected_object(self):
        # what ERE-3 saw (AirB vis=0) is Space with the folder and AirB both selected: AirB, shown, is turned off
        self.show(self.airframe)
        self.flush()
        self.assertEqual(visibility_steps([self.case, self.airframe]),
                         [("CAD.VISIBILITY.SET", {"objects": ["Airframe"], "visible": False}),
                          ("CAD.VISIBILITY.SET", {"objects": ["Case"], "visible": True})])


if __name__ == "__main__":
    unittest.main()
