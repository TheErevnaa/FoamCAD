"""BUG-3746: Save As over the file of another open tab asks and names that tab (worker path here, stock path in
Document.cpp: source guard)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from Gui import save_driver  # noqa: E402


class SaveAsOverOpen(unittest.TestCase):
    def test_the_other_tab_is_found(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "Part.foamcad"
            path.write_bytes(b"")
            doc, other = NS(Name="A", FileName=""), NS(Name="B", FileName=str(path))
            docs = [doc, other]
            self.assertIs(save_driver.open_in_another_tab(doc, str(path), docs), other)
            self.assertIs(save_driver.open_in_another_tab(doc, str(path).upper(), docs),
                          other if sys.platform == "win32" else None)
            self.assertIsNone(save_driver.open_in_another_tab(other, str(path), docs))  # its own file
            self.assertIsNone(save_driver.open_in_another_tab(doc, str(Path(folder) / "New.foamcad"), docs))

    def test_both_save_as_paths_ask(self):
        source = (ROOT / "Gui" / "save_driver.py").read_text(encoding="utf-8")
        body = source[source.index("def choose_save_as_path"):source.index("def open_in_another_tab")]
        self.assertIn("confirm_replace_open", body)
        core = (ROOT.parents[1] / "Gui" / "Document.cpp").read_text(encoding="utf-8")
        body = core[core.index("bool Document::saveAs()"):]
        self.assertIn("!mayReplaceOpenFile(getDocument(), fn)", body[:body.index("saveAs(u")])
        body = core[core.index("static bool mayReplaceOpenFile("):core.index("bool Document::saveAs()")]
        self.assertIn("File open in another tab", body)
        self.assertIn("QMessageBox::No\n        );", body.replace("\r\n", "\n"))


if __name__ == "__main__":
    unittest.main()
