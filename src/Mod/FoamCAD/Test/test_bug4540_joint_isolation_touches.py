# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4540: selecting an assembly joint no longer freezes a large assembly for seconds.

Selecting exactly one joint (a click on its marker, or in the tree) isolates the two parts it joins:
ViewProviderAssembly::isolateJointReferences colours every other component transparent and makes it unselectable,
and clearing the selection colours them back. That is the joint display, kept as it is. On the 2000-body exact
assembly a select took 0.7-2.2 s and the clear 1.8-3.3 s (lane-K probe 22, lead PC): nearly all of it was
SoBrepFaceSet::touch() after each secondary colour change (about 0.75 ms each, 2000 per batch), because a face
set shared by many links was touched once per link and every touch notifies all instances. The batch now collects
the touched nodes (SoSelectionElementAction::deferredTouches) and touches each once when it ends; the clear also
skips setting an unchanged Visibility. Probe 22: select about 140 ms, clear about 70 ms; the isolated frame matches
a forced full frame and the cleared frame matches the frame before (0 differing pixels).
Core C++ (Gui, Part, Assembly), so the source is pinned here.
"""
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]


def _read(*parts):
    return SRC.joinpath(*parts).read_text(encoding="utf-8")


class JointIsolationTouchTests(unittest.TestCase):
    def setUp(self):
        if not SRC.joinpath("Mod", "Assembly", "Gui", "ViewProviderAssembly.cpp").is_file():
            self.skipTest("core sources are not in this tree")

    def test_selection_action_offers_a_deferred_touch_set(self):
        self.assertIn("static std::unordered_set<SoNode*>*& deferredTouches();",
                      _read("Gui", "Selection", "SoFCUnifiedSelection.h"))

    def test_face_set_defers_its_colour_touches(self):
        source = _read("Mod", "Part", "Gui", "SoBrepFaceSet.cpp")
        start = source.index("case Gui::SoSelectionElementAction::Color:")
        color = source[start:source.index("case Gui::SoSelectionElementAction::Remove:", start)]
        self.assertIn("if (nodes->insert(this).second) {", color)
        self.assertEqual(color.count("touchOrDefer();"), 2)
        self.assertNotIn("    touch();\n                        }\n                        return;", color)

    def test_isolation_and_clear_batch_their_touches(self):
        source = _read("Mod", "Assembly", "Gui", "ViewProviderAssembly.cpp")
        isolate = source[source.index("void ViewProviderAssembly::isolateComponents("):]
        isolate = isolate[:isolate.index("\n}\n")]
        self.assertIn("DeferredColorTouches touches;", isolate)
        clear = source[source.index("void ViewProviderAssembly::clearIsolate()"):]
        clear = clear[:clear.index("\n}\n")]
        self.assertIn("DeferredColorTouches touches;", clear)
        self.assertIn("if (component->Visibility.getValue() != state.visibility) {", clear)
        self.assertIn("node->touch();", source)
        self.assertIn("node->unref();", source)


if __name__ == "__main__":
    unittest.main()
