"""BUG-3848 / BUG-3658 / BUG-3849: the title block's first fill and its refresh.

BUG-3848: Refresh put the object label ("Body") back over a typed title.
BUG-3658: an unfilled sheet kept the template's stock "Stainless steel Mat.No. 1.4301" as if it were the part's.
"""

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.drawing import titleblock as TB  # noqa: E402

STOCK = {"drawing_number": "DN", "revision_index": "A", "title": "Title", "part_material":
         "Stainless steel Mat.No. 1.4301", "date_of_issue": "", "creator": "A. Nemesis"}


def _page(texts, filled=""):
    page = types.SimpleNamespace(Template=types.SimpleNamespace(EditableTexts=dict(texts)), PropertiesList=[])
    if filled:
        page.FcTitleBlock = filled
    page.addProperty = lambda *a: setattr(page, "FcTitleBlock", "")
    return page


def _fill(page, metadata, first_only):
    source = types.SimpleNamespace(Label="Body", Name="Body")
    with mock.patch("foamcad.cad.assembly_export.part_metadata", lambda part: metadata):
        return TB.fill_sheet(page, [source], first_only=first_only, today="2026-11-24")


class TitleBlockFill(unittest.TestCase):
    def test_first_fill_clears_stock_texts_no_property_gives(self):
        page = _page(STOCK)
        _fill(page, {"material": ""}, first_only=True)
        texts = page.Template.EditableTexts
        self.assertEqual(texts["part_material"], "")
        self.assertEqual(texts["drawing_number"], "")
        self.assertEqual(texts["title"], "Body")
        self.assertEqual(texts["creator"], "")  # BUG-4214: the stock sample name went too

    def test_refresh_keeps_a_typed_title(self):
        page = _page(dict(STOCK, title="Flange, 120 mm", part_material="S235"), filled="filled")
        _fill(page, {"revision": "C"}, first_only=False)
        texts = page.Template.EditableTexts
        self.assertEqual(texts["title"], "Flange, 120 mm")
        self.assertEqual(texts["part_material"], "S235")
        self.assertEqual(texts["revision_index"], "C")

    def test_refresh_still_takes_a_description(self):
        page = _page(dict(STOCK, title="old"), filled="filled")
        _fill(page, {"description": "Base plate"}, first_only=False)
        self.assertEqual(page.Template.EditableTexts["title"], "Base plate")


class FieldAliases(unittest.TestCase):
    """BUG-3849: approved_by, drawn_by, owner and revision were refused."""

    def test_everyday_names(self):
        current = {"creator": "", "approval_person": "", "legal_owner_1": "", "revision_index": ""}
        out, changed, unknown = TB.typed_fields(current, {"drawn_by": "KS", "approved_by": "QA", "owner": "Foam",
                                                          "revision": "B"})
        self.assertEqual(unknown, [])
        self.assertEqual(out, {"creator": "KS", "approval_person": "QA", "legal_owner_1": "Foam", "revision_index": "B"})

    def test_unknown_still_refused(self):
        self.assertEqual(TB.typed_fields({"creator": ""}, {"colour": "red"})[2], ["colour"])

    def test_other_common_spellings(self):
        current = {name: "" for name in ("creator", "approval_person", "legal_owner_1", "revision_index",
                                         "drawing_number", "date_of_issue", "sheet_number", "general_tolerances",
                                         "language_code")}
        out, _changed, unknown = TB.typed_fields(current, {
            "designer": "KS", "approver": "QA", "company": "Foam", "rev": "C", "dwg_no": "D-1",
            "issue_date": "2026-12-07", "sheet": "1 / 2", "tolerances": "ISO 2768-m", "language": "EN"})
        self.assertEqual(unknown, [])
        self.assertEqual(out, {"creator": "KS", "approval_person": "QA", "legal_owner_1": "Foam",
                               "revision_index": "C", "drawing_number": "D-1", "date_of_issue": "2026-12-07",
                               "sheet_number": "1 / 2", "general_tolerances": "ISO 2768-m", "language_code": "EN"})

    def test_every_alias_names_a_stock_template_field(self):
        svg = Path(__file__).resolve().parents[2] / "TechDraw" / "Templates" / "ISO" / "A3_Landscape_ISO5457_minimal.svg"
        if not svg.is_file():
            self.skipTest("TechDraw templates are not beside this module (a build tree)")
        import re
        fields = set(re.findall(r'freecad:editable="([^"]+)"', svg.read_text(encoding="utf-8")))
        self.assertEqual(sorted(set(TB.ALIASES.values()) - fields), [])


class DetailAtPlainNumbers(unittest.TestCase):
    """BUG-3849: DRAWING.VIEW.DETAIL at=[47.5, 0, 0] was refused (Quantities only); plain numbers are mm."""

    def test_the_schema_takes_plain_numbers_and_quantities(self):
        from foamcad.facade import Quantity
        from foamcad.facade import params as P
        for at in ([47.5, 0, 0], [47.5, 0, Quantity(1.0, "cm")], ["47.5 mm", 0, 0]):
            P.check("DRAWING.VIEW.DETAIL", {"base": "View", "at": list(at), "radius": Quantity(10.0, "mm")})

    def test_the_schema_still_refuses_a_bad_point(self):
        from foamcad.facade import Quantity
        from foamcad.facade import params as P
        for at in ([47.5, 0], [True, 0, 0], [47.5, 0, "ten"]):
            with self.assertRaises(ValueError):
                P.check("DRAWING.VIEW.DETAIL", {"base": "View", "at": list(at), "radius": Quantity(10.0, "mm")})

    def test_the_handler_reads_plain_numbers_as_mm(self):
        from foamcad.cad.units import to_mm
        from foamcad.drawing.assembly_handlers import detail_point
        from foamcad.facade import Quantity
        self.assertEqual(detail_point([47.5, 0, 2], to_mm), (47.5, 0.0, 2.0))
        self.assertEqual(detail_point([Quantity(1.0, "cm"), 0, 0], to_mm), (10.0, 0.0, 0.0))


if __name__ == "__main__":
    unittest.main()
