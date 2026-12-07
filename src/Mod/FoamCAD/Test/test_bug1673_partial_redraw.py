# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673 (exact select): a click repaints only the objects whose selection changed, from one shared pick.

On the 2000-body exact assembly (26.6 M triangles) a full frame costs about 40-60 ms and every click repainted all
of it. View3DInventorViewer's PartialRedraw keeps the colour, depth and stencil buffers after a full frame; a
selection or highlight touch queues the object's instance path (cut back to its innermost SoFCSelectionRoot), and
the next frame copies the buffers back, erases the objects' own depth (stencil pass + far-plane quad), redraws
them, then the frame's SoAnnotation paths. Sorted transparency, box highlights and delayed shapes outside an
SoAnnotation keep full frames; a vertex selection change keeps its object on full frames until a whole-object
clear. The press's getObjectInfo pick is reused by the release (SoFCUnifiedSelection), and the link snapshots no
longer rebuild on bare touches. Lane-K probe 20 (look: every step's frame against a forced full frame, 0 differing
pixels) and the w3 select rows are the live proof; the patch is core C++, so this test pins it in the source.
"""
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
GUI = SRC / "Gui"
GESTURES = Path(__file__).resolve().parents[1] / "Gui" / "gestures.py"


def _read(path):
    return path.read_text(encoding="utf-8")


class PartialRedrawSourceTests(unittest.TestCase):
    def setUp(self):
        viewer = GUI / "View3DInventorViewer.cpp"
        if not viewer.is_file():
            self.skipTest("core sources are not in this tree")
        source = _read(viewer)
        start = source.index("class PartialRedraw")
        self.cls = source[start:source.index("\n};\n", start)]

    def test_path_is_cut_back_to_the_innermost_selection_root(self):
        self.assertIn("for (int k = path->getLength() - 1; k > 0; --k) {", self.cls)
        self.assertIn("path->truncate(k + 1);", self.cls)

    def test_depth_erase_uses_stencil_and_far_plane(self):
        self.assertIn("SoDepthBufferElement::EQUAL", self.cls)
        self.assertIn("glStencilFunc(GL_EQUAL, bit, bit);", self.cls)
        self.assertIn("glDepthRange(1.0, 1.0);", self.cls)
        self.assertIn('note("no stencil buffer");', self.cls)

    def test_coin_lazy_state_is_sent_again_after_the_erase(self):
        # the erase's glPopAttrib restores material state Coin's SoGLLazyElement believes it changed (probe 20:
        # a whole box drawn selection-green, about one run in four)
        self.assertIn("SoGLLazyElement::getInstance(state)->reset(state, SoLazyElement::ALL_MASK);", self.cls)
        self.assertIn("glra->addPreRenderCallback(&PartialRedraw::resendLazyState, nullptr);", self.cls)

    def test_transparency_and_delayed_shapes_are_watched(self):
        self.assertIn("action->isRenderingTranspPaths()", self.cls)
        self.assertIn("action->isRenderingDelayedPaths()", self.cls)
        self.assertIn("return SoGLRenderAction::PRUNE;  // annotations take no part in the depth erase", self.cls)
        self.assertIn("self->collected.append(cur->copy());", self.cls)

    def test_vertex_rule(self):
        self.assertIn('touched->getTypeId() == SoType::fromName("SoBrepPointSet")', self.cls)
        self.assertIn("pointObjects.append(path);", self.cls)
        self.assertIn("pointObjects.remove(k);", self.cls)
        # vertex changes drawn by a full frame are recorded too (a later clear would leave their square)
        self.assertIn("notePointObject(node);", self.cls)
        self.assertIn("pointNodes.append(node);", self.cls)
        self.assertIn("if (holds(static_cast<SoFullPath*>(path)->getTail(), pointNodes[k])) {", self.cls)

    def test_clear_of_a_group_of_objects_takes_a_full_frame(self):
        self.assertIn("if (!why && clear && holdsObjects(static_cast<SoFullPath*>(path)->getTail())) {", self.cls)
        self.assertIn('why = "clear of a group of objects";', self.cls)
        self.assertIn("search.setType(Gui::SoFCSelectionRoot::getClassTypeId());", self.cls)

    def test_only_box_highlights_count_as_unrepeatable(self):
        action = GUI / "Selection" / "SoFCSelectionAction.cpp"
        source = _read(action)
        self.assertIn("int BoxRenderUnrepeatable = 0;", source)
        self.assertEqual(source.count("++BoxRenderUnrepeatable;"), 1)
        self.assertIn('qEnvironmentVariable("FOAMCAD_PARTIAL_REDRAW") != QLatin1String("0")', self.cls)


class SharedPickSourceTests(unittest.TestCase):
    def setUp(self):
        selection = GUI / "Selection" / "SoFCUnifiedSelection.cpp"
        if not selection.is_file():
            self.skipTest("core sources are not in this tree")
        self.selection = _read(selection)

    def test_release_reuses_the_press_pick(self):
        self.assertIn("void noteSharedPick(", self.selection)
        self.assertIn("const SoPickedPoint* front = sharedPick(action, shared);", self.selection)
        self.assertIn("radius != LastPick.radius", self.selection)
        self.assertIn("action->getPickRadius(),", self.selection)
        self.assertIn("Gui::noteSharedPick(", _read(GUI / "View3DPy.cpp"))

    def test_gesture_press_uses_the_viewer_pick_radius(self):
        source = _read(GESTURES)
        self.assertIn("hit = view.getObjectInfo((int(cx), int(cy)))\n", source)
        self.assertNotIn("hit = view.getObjectInfo((int(cx), int(cy)), 4.0)", source)

    def test_selection_actions_are_scoped_for_the_viewer(self):
        self.assertEqual(self.selection.count("SelectionActionGuard guard(this);  // BUG-1673"), 2)
        self.assertIn("SoAction* currentSelectionAction()", self.selection)

    def test_empty_shape_contexts_are_pruned(self):
        self.assertIn("auto shapeCtx = std::dynamic_pointer_cast<SoFCSelectionContext>(it->second);", self.selection)


class LinkSnapshotSourceTests(unittest.TestCase):
    def test_bare_touch_does_not_rebuild_the_snapshot(self):
        link = GUI / "ViewProviderLink.cpp"
        if not link.is_file():
            self.skipTest("core sources are not in this tree")
        source = _read(link)
        self.assertIn("if (!self->rootChanged && self->copiedNodes() == self->copied) {", source)
        self.assertIn("watchSensor.attach(root);", source)
        self.assertIn("if (pcSwitches[i]->whichChild.getValue() != which) {", source)


if __name__ == "__main__":
    unittest.main()
