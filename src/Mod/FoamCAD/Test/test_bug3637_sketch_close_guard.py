# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3637: a sketch edit made in the Sketcher's own task panel that breaks a dependent is taken back on close.

PLAN-026 R833 on M5: Constraint5 60 -> 65 typed in the Constraints list, then Close, left "Revolution: Wire is not
closed" and the edit kept. `Gui/sketch_close_guard` decides from what it reads here; the GUI path is
bug3637_sketch_close_guard_gui_check.py.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import sketch_close_guard as guard  # noqa: E402


def _obj(name, *state):
    return SimpleNamespace(Name=name, Label=name, State=list(state))


class TestSketchCloseGuard(unittest.TestCase):
    def test_a_dependent_broken_by_the_edit_is_reported(self):
        before = guard.broken_names([_obj("Revolution"), _obj("Body")])
        after = [_obj("Revolution", "Invalid"), _obj("Body")]
        self.assertEqual([o.Name for o in guard.newly_broken(after, before)], ["Revolution"])

    def test_a_dependent_already_broken_before_the_edit_is_not_the_edit_s_fault(self):
        before = guard.broken_names([_obj("Pocket", "Invalid"), _obj("Revolution")])
        after = [_obj("Pocket", "Invalid"), _obj("Revolution")]
        self.assertEqual(guard.newly_broken(after, before), [])

    def test_an_error_state_counts_as_broken(self):
        self.assertEqual(guard.broken_names([_obj("Pad", "Error"), _obj("Body", "Touched")]), {"Pad"})

    def test_a_pending_recompute_is_waited_for(self):
        self.assertTrue(guard.still_rebuilding(True, []), "the broker still holds the freeze")
        self.assertTrue(guard.still_rebuilding(False, ["DOC.RECOMPUTE receipt"]))
        self.assertFalse(guard.still_rebuilding(False, []), "a failed feature stays Touched: that is not waiting")

    def test_the_undo_steps_are_the_session_s_own(self):
        self.assertEqual(guard.undo_steps(4, 5), 1)
        self.assertEqual(guard.undo_steps(4, 4), 0)
        self.assertEqual(guard.undo_steps(4, 2), 0, "the user undid below the start: nothing of the edit is left")

    def test_the_notice_has_the_facade_s_refusal_words(self):
        text = guard.refusal_text("Sketch", ["Revolution: Wire is not closed"], True)
        self.assertIn("Sketch broke 1 dependent object(s): Revolution: Wire is not closed.", text)
        self.assertIn("undone", text)
        self.assertNotIn("..", guard.refusal_text("Sketch", ["Revolution: Wire is not closed."], True))
        self.assertTrue(text.startswith("Not applied"))
        self.assertIn("could not be undone", guard.refusal_text("Sketch", ["Pad: x"], False))


if __name__ == "__main__":
    unittest.main()
