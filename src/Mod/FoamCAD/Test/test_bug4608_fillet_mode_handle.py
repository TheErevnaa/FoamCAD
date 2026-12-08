# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4608: the Fillet handle after a Constant -> Variable -> Constant switch (offscreen Qt and Coin).

The radius-mode switch shows and hides the mode fields one by one (FilletTables.update_mode walks
fillet_stations.ALL_FIELDS). Each newly shown dimension took the handle (BUG-4353), so the last one shown won:
End radius in Variable, Vertex setback back in Constant. One change that shows several dimensions now gives the
handle to the first of them in the form: Start radius in Variable, Radius in Constant. A dimension shown by a later,
separate change still takes it (BUG-4353)."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # fixture lives beside this file
import options_offscreen_check as fixture
import test_p24_w2b_labels as labels
with fixture._STUBS:
    from Gui.options_host import OptionField, _dispose_existing
    from Gui import fillet_stations as fs
setUpModule, tearDownModule = fixture.start, fixture.stop


class FilletModeHandle(unittest.TestCase):
    setUp = labels.HandleTests.setUp
    form = labels.HandleTests.form

    def tearDown(self):
        _dispose_existing()
        fixture.window.hide()
        fixture.app.processEvents()

    def fillet(self):
        handle = self.form("Fillet", (
            OptionField("radius_mode", "Radius mode", "choice", "Constant", fs.MODES),
            OptionField("radius", "Radius", default=2.0, minimum=0.01),
            OptionField("radius_start", "Start radius", default=2.0, minimum=0.01),
            OptionField("radius_end", "End radius", default=2.0, minimum=0.01),
            OptionField("setback", "Vertex setback", default=0.0, minimum=0.0)))
        self.switch("Constant")
        return handle

    def switch(self, mode):
        """As FilletTables.update_mode: every mode field shown or hidden in turn, in one event-loop turn."""
        shown = fs.shown_fields(mode)
        for name in ("radius", "radius_start", "radius_end", "setback"):
            self.dock._foamcad_show_field(name, name in shown)
        fixture.app.processEvents()

    def test_variable_then_constant_puts_the_handle_on_the_primary_radius(self):
        handle = self.fillet()
        self.assertEqual(handle.chooser.currentData(), "radius")
        self.switch("Variable")
        self.assertEqual((handle.name, handle.chooser.currentData()), ("radius_start", "radius_start"))  # was End
        self.switch("Constant")
        self.assertEqual((handle.name, handle.chooser.currentData()), ("radius", "radius"))  # was Setback
        self.switch("Variable")
        self.assertEqual(handle.name, "radius_start")

    def test_a_later_separate_reveal_still_takes_the_handle(self):
        handle = self.fillet()
        self.dock._foamcad_show_field("setback", False)
        fixture.app.processEvents()
        self.dock._foamcad_show_field("setback", True)  # a change of its own, on a later turn (BUG-4353)
        fixture.app.processEvents()
        self.assertEqual(handle.name, "setback")


if __name__ == "__main__":
    unittest.main()
