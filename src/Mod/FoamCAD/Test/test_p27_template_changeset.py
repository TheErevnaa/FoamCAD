# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4078 (source guard): after Title Block Done and Refresh the sheet frame and title block were no longer drawn.

Both come back from a worker as a change set; the template restores while it is applied and drawing it then draws
it blank. The page view skips that draw and redraws in finishRestoring(), which afterApplyChangeSet signals for a
template. Runtime proofs: Test/bug4078_template_changeset_check.py (FoamCADCmd) and
Test/bug4078_titleblock_frame_gui_check.py (live GUI).
"""
import re
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parents[3]


def _read(rel):
    return (_SRC / rel).read_text(encoding="utf-8")


class TemplateRedrawAfterChangeSet(unittest.TestCase):
    def test_change_set_signals_a_template_finished(self):
        source = _read("App/ChangeSet.cpp")
        self.assertIn('Base::Type::fromName("TechDraw::DrawTemplate")', source)
        self.assertRegex(source, r"obj->isDerivedFrom\(templateType\)\)\)\s*\{\s*signalFinishRestoreObject\(\*obj\);")

    def test_view_provider_skips_the_blank_draw_and_redraws_after(self):
        source = _read("Mod/TechDraw/Gui/ViewProviderTemplate.cpp")
        self.assertIn("prop == &(getTemplate()->EditableTexts) && !getTemplate()->isRestoring()", source)
        body = re.search(r"void ViewProviderTemplate::finishRestoring\(\)\s*\{(.*?)\n\}", source, re.S)
        self.assertIsNotNone(body)
        self.assertIn("updateView(true)", body.group(1))
        self.assertIn("void finishRestoring() override;", _read("Mod/TechDraw/Gui/ViewProviderTemplate.h"))


if __name__ == "__main__":
    unittest.main()
