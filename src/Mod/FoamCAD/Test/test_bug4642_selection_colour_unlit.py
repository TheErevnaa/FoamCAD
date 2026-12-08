# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4642: a selected face changed colour with the lights (owner: lighting must not come into it at all).

Upstream drew the selection and pre-selection colour as emissive over the body's lit diffuse colour, so a studio
rig or the sun brightened or tinted it. Both are now drawn unlit in their exact colour: Part's SoBrepFaceSet
(renderHighlight / renderSelection) and the textured-face overlay of Gui/scene_fx/texture_view.py. Source guard,
plain CPython.
"""

import re
import unittest
from pathlib import Path

MOD = Path(__file__).resolve().parents[1]
FACESET = MOD.parents[1] / "Mod" / "Part" / "Gui" / "SoBrepFaceSet.cpp"


class SelectionColourUnlit(unittest.TestCase):
    @unittest.skipUnless(FACESET.exists(), "Part sources not beside this module (installed tree)")
    def test_face_set_highlight_and_selection_are_unlit(self):
        text = FACESET.read_text(encoding="utf-8")
        for name, colour in (("renderHighlight", "highlightColor"), ("renderSelection", "selectionColor")):
            body = text[text.index("void SoBrepFaceSet::%s(" % name):]
            body = body[:body.index("SoMaterialBundle mb(action);")]
            self.assertIn("SoLazyElement::setLightModel(state, SoLazyElement::BASE_COLOR);", body, name)
            self.assertIn("packedColor = ctx->%s.getPackedValue(0.0);" % colour, body, name)
            self.assertIsNone(re.search(r"if \(SoLazyElement::getLightModel\(state\) == SoLazyElement::BASE_COLOR\)",
                                        body), name)

    def test_textured_overlay_is_unlit(self):
        text = (MOD / "Gui" / "scene_fx" / "texture_view.py").read_text(encoding="utf-8")
        self.assertIn("unlit.model = c.SoLightModel.BASE_COLOR", text)


if __name__ == "__main__":
    unittest.main()
