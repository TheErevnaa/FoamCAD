# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 AC: building the Start page must not decode the first-start theme thumbnails on the GUI thread.

hang-111016-20261127-023045 (beat 5.1 s old, 10 s after launch): StartView -> FirstStartWidget ->
ThemeSelectorWidget::setupButtons -> QIcon::actualSize -> QPixmapIconEngine::bestMatch -> QImageReader::read ->
png_read_image. Each theme button sized itself with `QIcon::actualSize`, which decodes the whole PNG, although the
first-start panel is hidden after the first start. The size now comes from the PNG header (`QImageReader::size`);
the icon decodes only when a button is painted. Same thumbnails, same button sizes.
"""
import sys
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
WIDGET = SRC / "Mod" / "Start" / "Gui" / "ThemeSelectorWidget.cpp"
THUMBNAILS = SRC / "Mod" / "Start" / "Gui" / "Resources" / "thumbnails"
NAMES = ("Theme_thumbnail_classic.png", "Theme_thumbnail_light.png", "Theme_thumbnail_dark.png")


class ThemeThumbnailsAreNotDecodedToSizeTheButtons(unittest.TestCase):
    def setUp(self):
        if not WIDGET.is_file():
            self.skipTest("Start sources are not in this tree")
        self.source = WIDGET.read_text(encoding="utf-8")

    def test_no_icon_is_decoded_for_its_size(self):
        self.assertNotIn(".actualSize(", self.source)
        self.assertIn("QImageReader(path).size()", self.source)
        for name in NAMES:  # the same stock thumbnails
            self.assertIn(":/thumbnails/" + name, self.source)

    def test_the_header_size_equals_what_actual_size_gave(self):
        try:
            from PySide6 import QtCore, QtGui
        except ImportError:
            self.skipTest("no PySide6 in this interpreter")
        app = QtGui.QGuiApplication.instance() or QtGui.QGuiApplication(sys.argv[:1] + ["-platform", "offscreen"])
        self.assertIsNotNone(app)
        for name in NAMES:
            path = str(THUMBNAILS / name)
            size = QtGui.QImageReader(path).size()
            if size.width() > 256 or size.height() > 256:
                size.scale(256, 256, QtCore.Qt.KeepAspectRatio)
            self.assertEqual(size, QtGui.QIcon(path).actualSize(QtCore.QSize(256, 256)), name)


if __name__ == "__main__":
    unittest.main()
