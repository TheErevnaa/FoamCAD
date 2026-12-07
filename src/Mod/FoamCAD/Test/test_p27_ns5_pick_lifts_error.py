# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3772: a view pick into a pick box lifts the error shown under that box.

Revolve with Axis "Picked edge" and an empty Axis edge box marks the box ("Axis: pick a straight edge ...").
The note lifts on the field's next edit, but only `textEdited` (typing) was wired: a view pick fills the box with
setText, so the note stayed and Done kept refusing ("Not applied") with the edge in the box.
Real Qt widgets offscreen (the shared fixture)."""
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import options_offscreen_check as fixture  # noqa: E402

with fixture._STUBS:
    from Gui import options_host
    from Gui.options_host import OptionField
setUpModule, tearDownModule = fixture.start, fixture.stop

AXIS_EDGE = OptionField("axis_ref", "Axis edge", "pick", "", kinds=("Edge", "Line"), limit=1)


class PickLiftsFieldError(unittest.TestCase):
    def setUp(self):
        fixture.window.resize(900, 600)
        fixture.window.show()
        fixture.app.processEvents()
        self.applied, self.observers = [], []
        selection = types.SimpleNamespace(getSelectionEx=lambda *a: [], getSelection=lambda *a: [],
                                          addObserver=self.observers.append,
                                          removeObserver=lambda o: o in self.observers and self.observers.remove(o),
                                          clearSelection=lambda *a: None, addSelection=lambda *a: None,
                                          getPreselection=lambda *a: None)
        self.patches = [patch.object(sys.modules["FoamGui"], "Selection", selection, create=True),
                        patch.object(fixture.document, "getObject", lambda _name: None, create=True)]
        for one in self.patches:
            one.start()
        fields = (OptionField("angle", "Angle", "angle", 360.0), AXIS_EDGE)
        self.dock = options_host.show_options("Revolve", "Revolve", fields,
                                              lambda values: self.applied.append(dict(values)))
        fixture.app.processEvents()
        self.box, self.tools = self.dock._foamcad_fields["axis_ref"]

    def tearDown(self):
        options_host._dispose_existing()
        fixture.app.processEvents()
        for one in reversed(self.patches):
            one.stop()

    def note(self):
        from PySide6 import QtWidgets
        return self.dock.findChild(QtWidgets.QLabel, "FoamCADFieldError_axis_ref")

    def test_view_pick_lifts_the_axis_edge_error_and_done_applies(self):
        self.dock._foamcad_mark_field_error("axis_ref", "Axis: pick a straight edge in the Axis edge box")
        self.assertIsNotNone(self.note())
        if not self.observers:  # the box is not armed yet: arm it as Pick would
            self.tools._foamcad_pick.click()
            fixture.app.processEvents()
        self.observers[-1].addSelection("Doc", "K01_box", "Edge5", (0.0, 0.0, 0.0))
        fixture.app.processEvents()
        fixture.app.processEvents()
        self.assertEqual(self.box.text(), "K01_box.Edge5")
        self.assertIsNone(self.note())
        self.dock._foamcad_apply_button.click()
        fixture.app.processEvents()
        self.assertTrue(self.applied)
        self.assertEqual(self.applied[-1]["axis_ref"], "K01_box.Edge5")


if __name__ == "__main__":
    unittest.main()
