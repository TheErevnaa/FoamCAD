# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4621 (plain CPython, FoamCAD faked): the disabled Set Alias tooltip with two cells selected.

With AuditSheet open as the active sheet view and A1:B1 selected, the disabled Set Alias said "open a spreadsheet
first" although one was open; the native command needs exactly one selected cell. With a sheet view active the
spreadsheet commands now name the cell selection they wait for; with none they still ask for a spreadsheet."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_ribbon_disabled_reason as base  # noqa: E402

ribbon = base.ribbon
setUpModule, tearDownModule = base.setUpModule, base.tearDownModule


class _SheetView:
    def getSheet(self):  # noqa: N802 - FoamCAD API
        return types.SimpleNamespace(Name="AuditSheet")


class SetAliasReason(unittest.TestCase):
    def reason(self, name, view):
        with patch.object(ribbon, "FoamGui", types.SimpleNamespace(activeView=lambda: view)), \
                patch.object(ribbon, "_has_active_document", return_value=True):
            return ribbon._table_reason(name)

    def test_set_alias_with_a_sheet_open_names_the_one_cell_requirement(self):
        reason = self.reason("Spreadsheet_SetAlias", _SheetView())
        self.assertNotIn("open a spreadsheet", reason)  # was the instruction before the fix
        self.assertIn("exactly one cell", reason)

    def test_merge_and_split_name_their_selection(self):
        self.assertIn("two or more cells", self.reason("Spreadsheet_MergeCells", _SheetView()))
        self.assertIn("merged cell", self.reason("Spreadsheet_SplitCell", _SheetView()))

    def test_without_a_sheet_view_it_still_asks_for_a_spreadsheet(self):
        self.assertIn("open a spreadsheet", self.reason("Spreadsheet_SetAlias", object()))
        self.assertIn("open a spreadsheet", self.reason("Spreadsheet_SetAlias", None))


if __name__ == "__main__":
    unittest.main()
