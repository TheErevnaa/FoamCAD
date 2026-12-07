# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4502: a click's confirming pick tests only the shapes within reach of the front hit.

getPickedListFast confirmed a face hit with a pick-all over the head view provider's whole root; for an assembly
that is every occurrence, so the ray tested every body behind the hit (15.5 ms against 1.4 ms for the hit
occurrence on 2000 bodies). SoFCConfirmPickAction is the same pick-all, but skips a shape whose cached bounding
box lies farther than sqrt(0.2) (the promotion and annotation radius) plus twice the pick radius in world units
from the front hit; the acceptance checks are unchanged, so the edge and vertex promotions are too.
The patch is core C++; this test pins it in the source and checks the geometry rule in plain Python. The live
proof is bug4502_occurrence_pick_identity_gui_check.py (fast path off against on, edges and vertices included).
"""
import math
import random
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
UNIFIED = SRC / "Gui" / "Selection" / "SoFCUnifiedSelection.cpp"


class ConfirmPickSourceTests(unittest.TestCase):
    def setUp(self):
        if not UNIFIED.is_file():
            self.skipTest("core sources are not in this tree")
        self.source = UNIFIED.read_text(encoding="utf-8")

    def test_the_confirming_pick_uses_the_windowed_action(self):
        self.assertIn("FoamCAD core patch (BUG-4502)", self.source)
        self.assertIn("SoFCConfirmPickAction rp(action->getViewportRegion(), front->getPoint());", self.source)
        self.assertIsNone(re.search(r"SoRayPickAction rp\(action->getViewportRegion\(\)\);", self.source))
        self.assertIn("SO_ACTION_INIT_CLASS(SoFCConfirmPickAction, SoRayPickAction);", self.source)
        self.assertIn("SO_ACTION_ADD_METHOD(SoShape, shapeS);", self.source)
        self.assertIn("initConfirmPickAction();  // BUG-4502", self.source)

    def test_reach_covers_the_promotion_radius_and_the_pick_cone(self):
        self.assertIn("(std::sqrt(0.2F) + 2.0F * std::fabs(world)) * 1.01F + 1e-4F", self.source)
        self.assertIn("std::isfinite(r) ? r : std::numeric_limits<float>::infinity()", self.source)

    def test_a_shape_reaching_nearer_than_the_front_hit_is_never_skipped(self):
        # R38/R39 m4pi run 2: the nearest-hit pick returned a face behind an edge of the next occurrence
        self.assertIn("nearest = std::min(nearest, self->depthOf(corner));", self.source)
        self.assertIn("if (gap.length() > self->reach && nearest >= self->frontDepth) {", self.source)
        self.assertIn("perspective ? (p - eye).dot(direction) : p.dot(direction)", self.source)

    def test_only_a_valid_nonempty_cached_box_can_skip_a_shape(self):
        body = self.source[self.source.index("void SoFCConfirmPickAction::shapeS"):]
        body = body[:body.index("\n}\n") + 3]
        self.assertIn("if (cache && cache->isValid(state)) {", body)
        self.assertIn("if (!box.isEmpty()) {", body)
        self.assertIn("box.transform(SoModelMatrixElement::get(state));", body)
        self.assertTrue(body.rstrip().endswith("SoNode::rayPickS(action, node);\n}"))

    def test_the_acceptance_checks_are_unchanged(self):
        fast = self.source[self.source.index("bool SoFCUnifiedSelection::getPickedListFast"):]
        fast = fast[:fast.index("\nvoid SoFCUnifiedSelection::doAction")]
        for line in ("!hits[0]->getPoint().equals(front->getPoint(), 1e-4F)",
                     "if (pickPrefers(",  # promotion and annotation checks: test_bug4502_pick_tie_break
                     "if (getPriority(front) >= 2) {"):
            self.assertIn(line, fast)


def _gap(point, lo, hi):
    return math.sqrt(sum(max(lo[i] - point[i], 0.0, point[i] - hi[i]) ** 2 for i in range(3)))


class ReachRuleTests(unittest.TestCase):
    """A shape holding any point within sqrt(0.2) of the front hit is never skipped (the C++ box-gap rule)."""

    def test_a_shape_with_a_candidate_point_is_never_skipped(self):
        rng = random.Random(4502)
        reach = math.sqrt(0.2) * 1.01 + 1e-4  # the smallest reach: a zero pick radius
        for _ in range(4000):
            front = [rng.uniform(-50, 50) for _ in range(3)]
            offset = [rng.gauss(0, 1) for _ in range(3)]
            norm = math.sqrt(sum(c * c for c in offset)) or 1.0
            d = rng.uniform(0, math.sqrt(0.2))
            candidate = [front[i] + offset[i] / norm * d for i in range(3)]
            size = [rng.uniform(0, 20) for _ in range(3)]
            shift = [rng.uniform(0, 1) * size[i] for i in range(3)]
            lo = [candidate[i] - shift[i] for i in range(3)]  # a box holding the candidate point
            hi = [lo[i] + size[i] for i in range(3)]
            self.assertLessEqual(_gap(front, lo, hi), reach)

    def test_a_far_shape_is_skipped(self):
        self.assertGreater(_gap((0, 0, 0), (1, -1, -1), (2, 1, 1)), math.sqrt(0.2) * 1.01 + 1e-4)
        self.assertEqual(_gap((0, 0, 0), (-1, -1, -1), (1, 1, 1)), 0.0)


if __name__ == "__main__":
    unittest.main()
