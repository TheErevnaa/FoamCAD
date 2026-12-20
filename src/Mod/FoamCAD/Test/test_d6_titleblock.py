# SPDX-License-Identifier: LGPL-2.1-or-later
"""D6 / R1-m109: the title block read from part properties (pure mapping; no FoamCAD)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.drawing import titleblock as TB  # noqa: E402


class TestTitleFields(unittest.TestCase):
    def test_part_properties_map_to_the_iso_fields(self):
        fields = TB.title_fields({"part_number": "QC-100", "revision": "B", "description": "Arm",
                                  "material": "Steel"}, label="Arm body", today="2026-10-21")
        self.assertEqual(fields, {"drawing_number": "QC-100", "revision_index": "B", "title": "Arm",
                                  "part_material": "Steel", "date_of_issue": "2026-10-21"})

    def test_title_falls_back_to_the_label_and_empty_values_are_left_out(self):
        fields = TB.title_fields({"part_number": "", "revision": "", "description": "", "material": ""},
                                 label="Arm body", today="2026-10-21")
        self.assertEqual(fields, {"title": "Arm body", "date_of_issue": "2026-10-21"})

    def test_shared_values_only_across_several_parts(self):
        rows = [{"part_number": "A", "revision": "B", "material": "Steel", "description": "x"},
                {"part_number": "A", "revision": "C", "material": "Steel", "description": "y"}]
        shared = TB.shared(rows)
        self.assertEqual(shared, {"part_number": "A", "material": "Steel"})

    def test_apply_only_known_fields_and_only_empty_when_asked(self):
        current = {"drawing_number": "", "title": "kept", "part_material": ""}
        out, changed = TB.merge(current, {"drawing_number": "Q1", "title": "new", "revision_index": "B"}, only_empty=True)
        self.assertEqual(out, {"drawing_number": "Q1", "title": "kept", "part_material": ""})
        self.assertEqual(changed, ["drawing_number"])
        out, changed = TB.merge(current, {"title": "new"}, only_empty=False)
        self.assertEqual(out["title"], "new")
        self.assertEqual(changed, ["title"])


class _Obj:
    def __init__(self, name, source=None, kind="App::PropertyLinkList"):
        self.Name, self.Source, self._kind = name, source, kind
        self.PropertiesList = [] if source is None else ["Source"]

    def getTypeIdOfProperty(self, _prop):
        return self._kind


class TestSheetSources(unittest.TestCase):
    def test_bom_view_with_a_single_spreadsheet_source_is_skipped(self):
        """BUG-1043: a DrawViewSpreadsheet's Source is one Sheet (PropertyLink); iterating it raised."""
        base, pin, sheet = _Obj("Base"), _Obj("Pin"), _Obj("BOMData")
        page = _Obj("Page")
        page.Views = [_Obj("View", [base, pin]), _Obj("BOMView", sheet, "App::PropertyLink"),
                      _Obj("Balloon"), _Obj("View001", [pin])]
        self.assertEqual([o.Name for o in TB.sheet_sources(page)], ["Base", "Pin"])

    def test_the_scale_field_is_the_base_view_scale(self):
        """M7 D-B047-2: the title block's Scale read 1 : 1 on every sheet; it is the base view's scale."""
        top, base, iso = _Obj("Top", [_Obj("Plate")]), _Obj("Front", [_Obj("Plate")]), _Obj("Iso", [_Obj("Plate")])
        top.Scale, base.Scale, iso.Scale, base.FcRole = 2.0, 2.0, 0.2, "base"
        page = _Obj("Page")
        page.Views = [_Obj("Balloon"), top, base, iso]
        self.assertEqual(TB.sheet_scale(page), 2.0)
        self.assertEqual((TB.scale_field(2.0), TB.scale_field(0.5), TB.scale_field(1.0)), ("2 : 1", "1 : 2", "1 : 1"))
        page.Views = [_Obj("Balloon")]
        self.assertIsNone(TB.sheet_scale(page))


if __name__ == "__main__":
    unittest.main()
