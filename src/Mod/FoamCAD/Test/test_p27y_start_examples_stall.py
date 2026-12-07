# SPDX-License-Identifier: LGPL-2.1-or-later
"""hang-64904 (PLAN-027 lane Y, 2026-11-27): the Start page stalled the GUI thread past the 5 s hang dump at launch.

Its Examples cards were built on the GUI thread (StartView -> ExamplesModel::loadExamples -> addFile) and each
example's statistics parsed the whole Document.xml with Xerces (ArchDetail 6.3 MB, BIMExample 5.8 MB) for author,
company, licence and comment, which no card shows. The statistics now read the file system only, and a thumbnail
is read from the archive without parsing Document.xml first. Read from the core source.
"""
import unittest
from pathlib import Path

FILES = Path(__file__).resolve().parents[3] / "Mod" / "Start" / "App" / "DisplayedFilesModel.cpp"


def body(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i + len(start))]


@unittest.skipUnless(FILES.is_file(), "the core sources are not beside this tree (build copy)")
class StartExamplesStall(unittest.TestCase):
    def setUp(self):
        self.text = FILES.read_text(encoding="utf-8")

    def test_file_stats_parse_no_document_xml(self):
        stats = body(self.text, "FileStats getFileInfo(", "\n}\n")
        self.assertNotIn("ProjectFile", stats)
        self.assertNotIn("loadDocument", stats)
        self.assertIn("getLastModifiedAsString(file)", stats)
        self.assertNotIn("fileInfoFromFoamCADFile", self.text)

    def test_thumbnail_reads_the_archive_only(self):
        thumb = body(self.text, "QByteArray loadDocumentThumbnail(", "\n}\n")
        self.assertNotIn("loadDocument()", thumb)
        self.assertIn("proj.containsFile(", thumb)


if __name__ == "__main__":
    unittest.main()
