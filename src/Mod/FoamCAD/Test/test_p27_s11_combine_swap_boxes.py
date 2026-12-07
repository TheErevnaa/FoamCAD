# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4313 (R12-A2): ticking Combine's "Swap operands" left the Base body / Tool body boxes as picked (Base
Thicken, Tool FilletFinBoom with the box ticked); the swap happened only inside the request, so the panel named
the wrong base for Subtract. Ticking it now exchanges the boxes, and the request takes the boxes' order as is.
The real Combine fields in show_options on offscreen Qt, the panel hook _activate_combine installs, and the
request the panel's Done sends.
"""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # fixture lives beside this file
import options_offscreen_check as fixture
with fixture._STUBS:
    from Gui import commands_direct, options_host
    from Gui.options_host import show_options, _dispose_existing
setUpModule, tearDownModule = fixture.start, fixture.stop


class SwapFlipsTheBoxes(unittest.TestCase):
    def setUp(self):
        self.sent = []
        fields = commands_direct.combine_fields("Subtract", True, False, (), "Thicken", "FilletFinBoom")
        self.dock = show_options(
            "Combine", "Combine", fields,
            lambda values: self.sent.append(commands_direct.combine_request(values, "Thicken", "FilletFinBoom")))
        commands_direct.swap_flips_boxes(self.dock)
        fixture.app.processEvents()
        self.fields = self.dock._foamcad_fields

    def tearDown(self):
        _dispose_existing()
        fixture.app.processEvents()

    def boxes(self):
        return self.fields["base"][0].text(), self.fields["tool"][0].text()

    def test_ticking_swap_exchanges_the_boxes(self):
        self.fields["swap"][0].click()
        self.assertEqual(self.boxes(), ("FilletFinBoom", "Thicken"))  # was ("Thicken", "FilletFinBoom")
        self.fields["swap"][0].click()
        self.assertEqual(self.boxes(), ("Thicken", "FilletFinBoom"))

    def test_done_subtracts_in_the_order_the_boxes_show(self):
        self.fields["swap"][0].click()
        self.dock._foamcad_apply_button.click()
        fixture.app.processEvents()
        self.assertEqual(len(self.sent), 1)
        operation, params = self.sent[0]
        self.assertEqual((operation, params["base"], params["tool"]),
                         ("DIRECT.COMBINE.SUBTRACT", "FilletFinBoom", "Thicken"))

    def test_regions_follow_the_boxes_not_the_tick(self):
        values = {"operation": "Intersect", "base": "B", "tool": "A", "swap": True,
                  "keep_overlap": False, "keep_first": True}
        params = commands_direct.combine_request(values, "A", "B")[1]
        self.assertEqual((params["base"], params["tool"], params["regions"]), ("B", "A", ["first_only"]))

    def test_swap_is_not_carried_to_the_next_use(self):
        swap = next(f for f in commands_direct.combine_fields("Merge", True, False, (), "A", "B") if f.name == "swap")
        self.assertFalse(options_host.rememberable(swap, True))


if __name__ == "__main__":
    unittest.main()
