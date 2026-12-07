# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3022: the Mate card's preview refusal does not outlive the references it was about.

The card set "The mate does not solve: ..." for the prefilled (wrong) references and never cleared it, so the
status still said so after the right references were typed. The live proof is
Test/p24_w4b_mate_status_gui_check.py; this pins the shape of the fix in the card's preview closure.
"""

import unittest
from pathlib import Path

SOURCE = (Path(__file__).resolve().parents[1] / "Gui" / "commands_assembly_mates.py").read_text(encoding="utf-8")


def _preview_body():
    start = SOURCE.index("A5-02: the solved mate on a private copy of the assembly")
    return SOURCE[start:SOURCE.index("preview_timer = QtCore.QTimer(dialog)", start)]


class MateStatusTests(unittest.TestCase):
    def test_each_refusal_is_marked_as_the_preview_s_own(self):
        body = _preview_body()
        self.assertEqual(body.count('state["preview_refused"] = True'), 2)  # no preview; does not solve

    def test_the_next_preview_clears_its_own_refusal_first(self):
        body = _preview_body()
        clear = body.index('if state.pop("preview_refused", False):')
        self.assertLess(clear, body.index("if problem:"))
        self.assertIn('error.setText("")', body[clear:body.index("if problem:")])


if __name__ == "__main__":
    unittest.main()
