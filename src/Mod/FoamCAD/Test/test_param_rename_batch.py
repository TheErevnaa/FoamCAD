# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2331 / BUG-2329 (PLAN-021 3E): Rename Parameter and Register Several in the Parameters panel.

PARAM.RENAME and PARAM.REGISTER.BATCH were reachable only from scripts and MCP. The panel now renames a
parameter in its own name cell and registers several from a box of ``name = value`` lines. These tests
hold the pure halves in `Gui/commands_param.py` under plain CPython (FoamApp/FoamGui stubbed): what a
typed name sends, how batch lines parse, and that both commands are wired to panel entry points.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_param_gui import _STUBS  # noqa: E402  BUG-2453: its FoamApp / FoamGui stand-ins, while this runs

with _STUBS:
    from foamcad.facade import Quantity  # noqa: E402
    from Gui import commands_param  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_ROW = {"param_id": "param_7", "display_name": "Width", "export_name": "width"}


class RenameInPlace(unittest.TestCase):
    def test_a_new_name_renames_by_id(self):
        self.assertEqual(commands_param.rename_payload(_ROW, " Span "), {"parameter": "param_7", "new_name": "Span"})

    def test_without_an_id_the_export_name_identifies_it(self):
        row = {"display_name": "Width", "export_name": "width"}
        self.assertEqual(commands_param.rename_payload(row, "Span")["parameter"], "width")

    def test_unchanged_or_empty_sends_nothing(self):
        self.assertIsNone(commands_param.rename_payload(_ROW, "Width"))
        self.assertIsNone(commands_param.rename_payload(_ROW, "   "))


class BatchLines(unittest.TestCase):
    def test_values_with_units_and_formulas(self):
        entries = commands_param.batch_entries(
            "width = 40 mm\n\n# a comment\nangle = 15 deg\ncount = 3\ndepth = 2*width + 10 mm [length]\n")
        self.assertEqual([entry["name"] for entry in entries], ["width", "angle", "count", "depth"])
        self.assertEqual(entries[0]["value"], Quantity(40.0, "mm"))
        self.assertEqual(entries[1]["value"], Quantity(15.0, "deg"))
        self.assertEqual(entries[2]["value"], 3.0)
        self.assertEqual(entries[3], {"name": "depth", "formula": "2*width + 10 mm", "dimension": "length"})

    def test_an_unknown_word_after_a_number_is_a_formula(self):
        self.assertEqual(commands_param.batch_entries("k = 2 width")[0], {"name": "k", "formula": "2 width"})

    def test_bad_lines_are_refused_with_their_number(self):
        with self.assertRaisesRegex(ValueError, "line 2"):
            commands_param.batch_entries("a = 1\nb 2")
        with self.assertRaisesRegex(ValueError, "line 2: A is named twice"):
            commands_param.batch_entries("a = 1\nA = 2")
        with self.assertRaisesRegex(ValueError, "line 1: dimension"):
            commands_param.batch_entries("a = 1 [weight]")
        with self.assertRaisesRegex(ValueError, "one parameter per line"):
            commands_param.batch_entries("\n# nothing\n")


class CommandsAreWired(unittest.TestCase):
    def test_both_operations_have_a_command_on_the_toolbar(self):
        by_operation = {cls.operation_id: name for name, cls in commands_param.COMMANDS.items()}
        for operation in ("PARAM.RENAME", "PARAM.REGISTER.BATCH"):
            self.assertIn(by_operation.get(operation), commands_param.PARAMETERS_TOOLBAR, operation)

    def test_entry_points_exist_in_the_panel(self):
        source = (Path(commands_param.__file__).parent / "panel_param.py").read_text(encoding="utf-8")
        for name in ("rename", "register_batch"):
            self.assertIn('"%s":' % name, source)
        self.assertEqual(commands_param.RenameParameter.entry_point, "rename")
        self.assertEqual(commands_param.RegisterBatch.entry_point, "register_batch")


if __name__ == "__main__":
    unittest.main()
