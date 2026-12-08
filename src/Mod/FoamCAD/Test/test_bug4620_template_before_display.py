# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4620 (plain CPython, source check): a new sheet exported before its first display had no frame or title block.

The page's scene got its template item only when the sheet was first shown (showMDIViewPage -> addChildrenToPage),
so an SVG/PDF export of a new, never-shown sheet wrote the views and no template (0 text elements; 57 after display).
Assigning the page's template now attaches the template item to the scene when it has none. The scene is C++ that
plain CPython cannot drive; this checks that the Template branch of ViewProviderPage::updateData attaches it."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2] / "TechDraw" / "Gui" / "ViewProviderPage.cpp"


def template_branch(text):
    """The body of the `prop == &(page->Template)` branch of ViewProviderPage::updateData."""
    update = text[text.index("void ViewProviderPage::updateData"):]
    start = update.index("prop == &(page->Template)")
    return update[start:update.index("else if", start)]


class TemplateBeforeDisplay(unittest.TestCase):
    def setUp(self):
        if not SOURCE.is_file():
            self.skipTest("TechDraw sources are not in this tree")
        self.branch = template_branch(SOURCE.read_text(encoding="utf-8"))

    def test_assigning_the_template_attaches_it_when_the_scene_has_none(self):
        attach = re.search(r"if \(\w+ && !m_graphicsScene->getTemplate\(\)\) \{\s*"
                           r"m_graphicsScene->attachTemplate\(\w+\);", self.branch)
        self.assertIsNotNone(attach, "the Template branch does not attach a missing template item")
        self.assertLess(attach.start(), self.branch.index("matchSceneRectToTemplate"))

    def test_a_scene_that_has_the_item_keeps_it(self):
        # attachTemplate replaces the item; only a scene without one gets it, so a shown sheet is not redrawn twice
        self.assertEqual(self.branch.count("attachTemplate("), 1)
        self.assertIn("!m_graphicsScene->getTemplate()", self.branch)


if __name__ == "__main__":
    unittest.main()
