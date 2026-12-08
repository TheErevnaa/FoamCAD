# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4633: on a Windows in dark app mode, the Light theme left the Options panel black under dark text.

Qt took its palette from Windows; what the theme's sheet does not paint (panel and scroll-area backgrounds) kept
it. Applying a stylesheet now sets Qt's colour scheme from the theme's GeneralBackgroundColor. Plain CPython.
"""

import unittest
from pathlib import Path

APPLICATION = Path(__file__).resolve().parents[3] / "Gui" / "Application.cpp"


class PaletteFollowsTheme(unittest.TestCase):
    def test_the_colour_scheme_is_set_before_the_sheet(self):
        text = APPLICATION.read_text(encoding="utf-8")
        body = text[text.index("void Application::setStyleSheet"):text.index("void Application::reloadStyleSheet")]
        scheme = body.index("setColorScheme(")
        self.assertLess(body.index('resolve("GeneralBackgroundColor")'), scheme)
        self.assertLess(scheme, body.index("qApp->setStyleSheet(defaultStyleSheet + "))
        self.assertIn("Qt::ColorScheme::Light", body)
        self.assertIn("Qt::ColorScheme::Dark", body)
        self.assertIn("#include <QStyleHints>", text)


if __name__ == "__main__":
    unittest.main()
