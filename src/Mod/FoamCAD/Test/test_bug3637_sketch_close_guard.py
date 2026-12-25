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

    def _steps(self, events, pending=False):
        """SessionSteps after *events*: c commit, u undo, r redo, a abort, x a commit in another document."""
        steps, doc = guard.SessionSteps("D", pending), SimpleNamespace(Name="D")
        for event in events:
            if event == "x":
                steps.slotCommitTransaction(SimpleNamespace(Name="Other"))
            else:
                {"c": steps.slotCommitTransaction, "u": steps.slotUndoDocument, "r": steps.slotRedoDocument,
                 "a": steps.slotAbortTransaction}[event](doc)
        return steps

    def test_the_undo_steps_are_the_session_s_own(self):
        """BUG-4837: counted as they happen; the depth of a full undo list stands still."""
        for events, own in (("", 0), ("c", 1), ("ccc", 3), ("cu", 0), ("ccur", 2), ("uu", 0), ("uuc", 1),
                            ("uurr", 0), ("uurrc", 1), ("cuurr", 1), ("cxx", 1), ("ac", 1)):
            self.assertEqual(self._steps(events).own, own, events)
        self.assertEqual(self._steps("cc", pending=True).own, 1, "New Sketch's own step is not the edit's")
        self.assertEqual(self._steps("ac", pending=True).own, 1)

    def test_a_later_step_shows(self):
        self.assertNotEqual(self._steps("c").changes, self._steps("cc").changes)
        self.assertNotEqual(self._steps("c").changes, self._steps("cur").changes)

    def test_an_edit_longer_than_the_undo_list_is_left(self):
        self.assertEqual(guard.undo_steps(3, 5), 3)
        self.assertEqual(guard.undo_steps(5, 5), 5)
        self.assertEqual(guard.undo_steps(6, 5), 0, "undoing 5 of 6 steps would leave half an edit")
        text = guard.refusal_text("Sketch", ["Pad: x"], False, 6)
        self.assertIn("could not be undone", text)
        self.assertIn("6 steps", text)

    def test_the_notice_has_the_facade_s_refusal_words(self):
        text = guard.refusal_text("Sketch", ["Revolution: Wire is not closed"], True)
        self.assertIn("Sketch broke 1 dependent object(s): Revolution: Wire is not closed.", text)
        self.assertIn("undone", text)
        self.assertNotIn("..", guard.refusal_text("Sketch", ["Revolution: Wire is not closed."], True))
        self.assertTrue(text.startswith("Not applied"))
        self.assertIn("could not be undone", guard.refusal_text("Sketch", ["Pad: x"], False))


if __name__ == "__main__":
    unittest.main()
