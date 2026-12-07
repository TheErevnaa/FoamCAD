# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2349 (open-r3): gui_block_by_tool_check's commit mode (FOAMCAD_BLOCK_COMMIT=1). The sweep's Enter on an untouched
card only asked for a value (D5), so heavy commits were never measured; in commit mode the row types a value into the
first enabled text field and presses Enter a second time when the first one left the card open with nothing committed.
Plain CPython: the check's GUI imports are inside its `main`."""
import importlib.util
import unittest
from pathlib import Path

# Loaded under another name: as `gui_block_by_tool_check` (FoamCADCmd's module name) it would run its GUI `main`.
_spec = importlib.util.spec_from_file_location("blockcheck_commit_under_test",
                                               Path(__file__).resolve().parent / "gui_block_by_tool_check.py")
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

SPIN = ["QuantitySpinBox", "QAbstractSpinBox", "QWidget", "QObject"]
LINE = ["QLineEdit", "QWidget", "QObject"]
COMBO = ["QComboBox", "QWidget", "QObject"]
CHECK = ["QCheckBox", "QAbstractButton", "QWidget", "QObject"]


class CommitFieldTests(unittest.TestCase):
    def test_text_fields(self):
        self.assertTrue(check.takes_text(SPIN))
        self.assertTrue(check.takes_text(LINE))
        self.assertFalse(check.takes_text(COMBO))
        self.assertFalse(check.takes_text(CHECK))

    def test_sweep_mode_keeps_first_enabled_field(self):
        fields = [("direction", COMBO, True), ("distance", SPIN, True)]
        self.assertEqual(check.commit_field(fields, False), "direction")

    def test_commit_mode_prefers_first_enabled_text_field(self):
        fields = [("direction", COMBO, True), ("off", SPIN, False), ("distance", SPIN, True), ("name", LINE, True)]
        self.assertEqual(check.commit_field(fields, True), "distance")

    def test_commit_mode_prefers_spin_box_over_reference_line_edit(self):
        fields = [("faces", LINE, True), ("angle", SPIN, True)]
        self.assertEqual(check.commit_field(fields, True), "angle")
        self.assertEqual(check.commit_field([("faces", LINE, True), ("kind", COMBO, True)], True), "faces")

    def test_commit_mode_falls_back_to_first_enabled(self):
        fields = [("off", SPIN, False), ("both", CHECK, True), ("kind", COMBO, True)]
        self.assertEqual(check.commit_field(fields, True), "both")

    def test_no_enabled_field(self):
        self.assertIsNone(check.commit_field([("off", SPIN, False)], True))
        self.assertIsNone(check.commit_field([], False))


class SecondEnterTests(unittest.TestCase):
    def test_pressed_again_when_card_open_and_nothing_committed(self):
        self.assertTrue(check.second_enter_wanted(True, False, True, False, 1))

    def test_not_in_sweep_mode(self):
        self.assertFalse(check.second_enter_wanted(False, False, True, False, 1))

    def test_not_after_a_commit_a_closed_card_or_a_routed_job(self):
        self.assertFalse(check.second_enter_wanted(True, True, True, False, 1))
        self.assertFalse(check.second_enter_wanted(True, False, False, False, 1))
        self.assertFalse(check.second_enter_wanted(True, False, True, True, 1))

    def test_only_once(self):
        self.assertFalse(check.second_enter_wanted(True, False, True, False, 2))

    def test_mode_defaults_off(self):
        import os
        self.assertEqual(check.COMMIT_MODE, os.environ.get("FOAMCAD_BLOCK_COMMIT") == "1")
        self.assertTrue(check.COMMIT_VALUE)


if __name__ == "__main__":
    unittest.main()
