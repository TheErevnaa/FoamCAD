# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4471: a 522k-triangle Plate900 (the 5 deg display angle cap of BUG-2268) costs 30-80 ms per drawn frame on an
integrated GPU. Lead ruling (look freeze): nothing changes at rest; while the view moves (orbit/pan/zoom drags, spins,
view animations: SoFCInteractiveElement) a coarser mesh of the same faces is drawn, built off the GUI thread.

The C++ needs a build and a GUI replay (async_display_gui_check G1d); this checks the source keeps the rules that make
the at-rest picture identical. Plain CPython; skipped where the C++ sources are not next to the module (build tree)."""
import pathlib
import re
import unittest

SRC = pathlib.Path(__file__).resolve().parents[3]
ELEMENT = SRC / "Gui" / "SoFCInteractiveElement.cpp"
FACESET = SRC / "Mod" / "Part" / "Gui" / "SoBrepFaceSet.cpp"
QUEUE = SRC / "Mod" / "Part" / "Gui" / "DisplayApplyQueue.cpp"
VP = SRC / "Mod" / "Part" / "Gui" / "ViewProviderExt.cpp"
STATS = SRC / "Mod" / "Part" / "Gui" / "AppPartGui.cpp"
GATE = SRC / "Mod" / "FoamCAD" / "Test" / "async_display_gui_check.py"


def text(path):
    if not path.is_file():
        raise unittest.SkipTest("C++ source not found at %s (build tree)" % path)
    return path.read_text(encoding="utf-8")


def body(source, signature):
    """The text of the function starting at `signature` up to the next function at column 0."""
    start = source.index(signature)
    end = re.compile(r"\n}\n").search(source, start)
    return source[start:end.end()]


class InteractiveElementMatchesItsMode(unittest.TestCase):
    def test_cache_match_compares_the_mode(self):
        src = text(ELEMENT)
        matches = body(src, "SbBool SoFCInteractiveElement::matches(")
        self.assertIn("inherited::matches(element)", matches)
        self.assertIn("->interactiveMode == this->interactiveMode", matches)
        copy = body(src, "SoElement* SoFCInteractiveElement::copyMatchInfo()")
        self.assertIn("copy->interactiveMode = this->interactiveMode", copy)


class FaceSetDrawsTheMovingMeshOnlyWhileMoving(unittest.TestCase):
    def setUp(self):
        self.src = text(FACESET)
        self.moving = body(self.src, "bool SoBrepFaceSet::renderMoving(")

    def test_full_draw_is_skipped_only_when_the_moving_mesh_drew(self):
        self.assertIn("if (this->shouldGLRender(action) && !renderMoving(action, &mb, ctx || ctx2)) {", self.src)

    def test_mode_is_read_before_any_other_test_and_rest_returns_false(self):
        m = self.moving
        expected = m.index("if (!movingExpected)")
        read = m.index("if (!Gui::SoFCInteractiveElement::get(state)) {\n        return false;")
        mesh = m.index("movingMesh.get()")
        self.assertLess(expected, read)
        self.assertLess(read, mesh, "the mode must be read (cache dependency) before the mesh is looked at")

    def test_frames_before_the_mesh_arrives_stay_out_of_the_caches(self):
        m = self.moving
        self.assertRegex(m, r"if \(!mesh\) \{[^}]*SoCacheElement::invalidate\(state\);\s*return false;")

    def test_only_the_plain_opaque_draw_is_replaced(self):
        m = self.moving
        for condition in ("selectionContext", "isRenderingDelayedPaths()", "isRenderingTranspPaths()",
                          "isTransparent()", "this->coordIndex.getNum() != movingForIndices",
                          "mesh->partIndex.size()", "mbind != OVERALL && mbind != PER_PART",
                          "SoGLVBOActivatedElement::get(state, vbo)", "tb.needCoordinates()"):
            self.assertIn(condition, m, condition)
        self.assertIn("++movingDrawCount;", m)


class MovingMeshPlumbing(unittest.TestCase):
    def test_moving_params_are_the_stock_angle_and_twice_the_deflection(self):
        params = body(text(QUEUE), "Part::DisplayMeshParams DisplayApplyQueue::movingParams(")
        self.assertIn("fine.deviation * 2.0", params)
        self.assertIn("fine.maxDeflection * 2.0", params)
        self.assertIn("std::max(fine.effectiveAngularDeg(), 28.5)", params)
        self.assertIn("moving.maxAngularDeg = 0.0", params)

    def test_moving_builds_are_not_pending_and_never_adopted(self):
        src = text(QUEUE)
        build = body(src, "void DisplayApplyQueue::build(")
        self.assertRegex(build, r"if \(job->moving\) \{\s*stats_\.movingBuilds\+\+;[^}]*\}\s*else \{\s*stats_\.building\+\+;")
        self.assertIn("job->preview || job->moving ? nullptr : &job->meshed", build)
        built = body(src, "void DisplayApplyQueue::onBuilt(")
        self.assertLess(built.index("if (job->moving) {"), built.index("stats_.building--;"))
        self.assertIn("build(job, -1);", body(src, "std::shared_ptr<DisplayJob> DisplayApplyQueue::requestMoving("))

    def test_view_provider_clears_requests_and_cancels(self):
        src = text(VP)
        # cleared at the end of fillNodes; only the BUG-2226 bbox preset (made with the new arrays) follows it
        fill = src[src.index("faceset->setMovingMesh(nullptr);  // FoamCAD (BUG-4471): made for the old arrays\n"):]
        fill = fill[:fill.index("\n}\n")]
        self.assertNotIn("coordIndex", fill)
        self.assertNotIn("setValue", fill)
        request = body(src, "void ViewProviderPartExt::requestMovingMesh(")
        self.assertIn('GetInt("MovingMeshTriangles", 100000)', request)
        self.assertLess(request.index("faceset->setMovingMesh(nullptr, true);"), request.index("requestMoving(fine)"))
        self.assertIn("DisplayApplyQueue::instance().cancel(movingJob);", body(src, "void ViewProviderPartExt::cancelDisplayJob("))
        apply = body(src, "bool ViewProviderPartExt::applyDisplayJob(")
        self.assertLess(apply.index("fillNodes(*job->built, coords, faceset, norm, lineset, nodeset);\n    lastRenderedShape"),
                        apply.index("requestMovingMesh(job);"))
        self.assertIn("if (job != movingJob) {", body(src, "bool ViewProviderPartExt::applyMovingMesh("))

    def test_statistics_and_gate(self):
        stats = text(STATS)
        for key in ("moving_builds", "moving_applied", "moving_draws"):
            self.assertIn('"%s"' % key, stats)
        gate = text(GATE)
        g1d = gate[gate.index("def gate_g1d("):gate.index("LAST_DRAIN = [0.0]")]
        self.assertIn("view.startAnimating(", g1d)
        self.assertIn("view.stopAnimating()", g1d)
        self.assertIn("differing_pixels(before, after)", g1d)
        self.assertIn("diff == 0", g1d)
        self.assertIn("rest_draws == 0", g1d)
        self.assertIn("gate_g1d(name, obj, moving_before)", gate)


if __name__ == "__main__":
    unittest.main()
