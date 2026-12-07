# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane CELLS: D9 keys found open by the Structure-dock cells.

P24-W4CELLS-001: one Esc closes a stock task panel opened from the Structure tree.

Live finding (W4/CELLS/live/tree-r0): Material (Std_SetMaterial) from the tree context menu opens the stock task
panel while the keyboard focus stays in the tree; Esc there never reached the panel, so it stayed open (D9: Esc
closes in one press with no undo step). The key filter now hands such an Esc to the task panel, which cancels it
as its own Close / Cancel does.

P24-W4CELLS-002: Tab out of the last field of an options form lands on "Keep tool open"; Enter there did nothing
(live W4/CELLS/live/comp-dbg: Make Component, label and name typed, Tab, Enter: no command). Enter there now
commits the form, as it does in a field.
"""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from Gui import toolmode  # noqa: E402


def _source(name):
    return (HERE.parent / "Gui" / name).read_text(encoding="utf-8")


class TaskEscapeRuleTests(unittest.TestCase):
    base = dict(task_open=True, where="tree", popup=False, modal=False, options_open=False, modifiers=False)

    def rule(self, **changes):
        return toolmode.task_escape_forwards(**{**self.base, **changes})

    def test_esc_in_the_tree_goes_to_the_open_task_panel(self):
        self.assertTrue(self.rule())

    def test_nothing_to_close_or_another_owner(self):
        self.assertFalse(self.rule(task_open=False))
        self.assertFalse(self.rule(popup=True))          # an open menu takes its Esc
        self.assertFalse(self.rule(modal=True))          # a dialog takes its Esc
        self.assertFalse(self.rule(options_open=True))   # the Options form's Esc filter owns it
        self.assertFalse(self.rule(modifiers=True))      # Shift+Esc and the like are not Esc

    def test_only_from_the_tree(self):
        # the 3D view keeps the stock Esc (edit mode, navigation); a text field keeps its own
        self.assertFalse(self.rule(where="view"))
        self.assertFalse(self.rule(where=""))

    def test_the_key_filter_runs_the_rule_with_nothing_armed(self):
        start = _source("toolmode.py").index("    class ToolKeyFilter(QtCore.QObject):")
        body = _source("toolmode.py")[start:start + 2500]
        self.assertIn("_task_escape(watched, event", body)

    def test_the_task_view_is_found_as_a_plain_widget(self):
        # the stock TaskView is a QWidget, not a QScrollArea (live W4/CELLS/live/escdiag: none was found)
        src = _source("toolmode.py")
        body = src[src.index("def _task_escape("):src.index("def _tool_dock_key(")]
        self.assertIn("findChildren(QtWidgets.QWidget)", body)
        self.assertNotIn("QScrollArea", body)


class KeepOpenEnterTests(unittest.TestCase):
    def test_enter_on_keep_tool_open_commits(self):
        src = _source("options_host.py")
        start = src.index('    repeat = QtWidgets.QCheckBox(tr("Keep tool open"), container)')
        body = src[start:start + 1200]
        self.assertIn("repeat.installEventFilter(", body)
        self.assertIn("Key_Return", body)
        self.assertIn("singleShot(0, enter_values)", body)


if __name__ == "__main__":
    unittest.main()
