"""BUG-3659: Title Block Done wrote the fields but said nothing. It now reports how many fields were written."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import drawing_panels  # noqa: E402


class TitleBlockDone(unittest.TestCase):
    def test_success_names_sheet_and_count(self):
        ok = types.SimpleNamespace(succeeded=True)
        text = drawing_panels.title_block_done_text("Sheet", {"fields": {"title": "A", "creator": "B"}}, ok)
        self.assertIn("Sheet", text)
        self.assertIn("2 fields written", text)
        one = drawing_panels.title_block_done_text("Sheet", {"fields": {"title": "A"}}, ok)
        self.assertIn("1 field written", one)

    def test_failure_says_nothing_here(self):
        bad = types.SimpleNamespace(succeeded=False)
        self.assertEqual(drawing_panels.title_block_done_text("Sheet", {"fields": {"title": "A"}}, bad), "")

    def test_panel_wires_it(self):
        source = Path(drawing_panels.__file__).read_text(encoding="utf-8")
        self.assertIn("after=lambda result: _say_title_block_done(page.Label, sent, result)", source)


if __name__ == "__main__":
    unittest.main()
