# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4502: one deterministic rule chooses among coincident pick hits, in the pick-all and in the confirming pick.

A click near a box corner picked Occ00402.Edge1 in one run and Occ00402.Vertex1 in the next (R40 m4pi run c). Two
causes, both core C++ (pinned here in the source; the live proof is m4pi and the occurrence check):

* Choice. getPickedList() (pick-all) and getPickedListFast() (confirming pick) each had their own copy of the
  promotion rule, and among hits of equal priority at the same point (touching occurrences share an edge or a
  vertex) the first one Coin listed won. Both now call pickPrefers(): within the promotion distance of the front
  point a higher priority wins (vertex > edge > face), then an annotation pick (P29-226), then, for hits that
  coincide, the element name that sorts first. The confirming pick compares from the first hit on, so a coincident
  hit Coin listed before the front one is seen too.
* Inclusion. Coin's shape cull (SoShape::rayPick) can reject a box whose corner lies inside the pick radius, and only
  while the box cache is valid, so the vertex hit came and went. The Part edge and point sets cull with the box
  grown by the pick radius instead, tested in object space. The enclosing separators and the selection root keep
  Coin's cull (lead decision, lane K run 19). Dropping the shape cull altogether was exact but made m4pi's
  1000-body exact clicks about 60 % slower (lane K run 19).
"""
import itertools
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
SELECTION = SRC / "Gui" / "Selection" / "SoFCUnifiedSelection.cpp"
EDGESET = SRC / "Mod" / "Part" / "Gui" / "SoBrepEdgeSet.cpp"
POINTSET = SRC / "Mod" / "Part" / "Gui" / "SoBrepPointSet.cpp"

FACE, EDGE, VERTEX = 1, 2, 3


def prefers(front, cand, best):
    """The rule of pickPrefers() in SoFCUnifiedSelection.cpp; hits are (point, priority, annotation, element)."""
    def sq(a, b):
        return sum((x - y) ** 2 for x, y in zip(a, b))
    if sq(front[0], cand[0]) > 0.2:
        return False
    if cand[1] != best[1]:
        return cand[1] > best[1]
    if cand[2] != best[2]:
        return cand[2]
    tol = 1e-5 * max(1.0, sq(cand[0], (0, 0, 0)) ** 0.5, sq(best[0], (0, 0, 0)) ** 0.5)
    if sq(cand[0], best[0]) > tol * tol:
        return False
    return cand[3] < best[3]


def pick_all(hits):
    """getPickedList(): the front hit, then each later hit replaces the choice when the rule prefers it."""
    best = hits[0]
    for hit in hits[1:]:
        if prefers(hits[0], hit, best):
            best = hit
    return best


class TieBreakRuleTests(unittest.TestCase):
    P = (140.0, 0.0, 302.0)

    def test_vertex_beats_edge_beats_face_at_the_same_point(self):
        hits = [(self.P, FACE, False, "Occ00402.Face1"), (self.P, EDGE, False, "Occ00402.Edge1"),
                (self.P, VERTEX, False, "Occ00402.Vertex1")]
        for order in itertools.permutations(hits):
            self.assertEqual(pick_all(list(order))[3], "Occ00402.Vertex1")

    def test_coincident_hits_of_equal_priority_resolve_by_name_in_any_order(self):
        p = (2.703, -0.3, 10.0)
        hits = [(p, EDGE, False, "T00.Edge10"), (p, EDGE, False, "G0.Edge12"), (p, FACE, False, "T10.Face6")]
        for order in itertools.permutations(hits):
            self.assertEqual(pick_all(list(order))[3], "G0.Edge12")

    def test_an_annotation_pick_wins_at_equal_priority(self):
        hits = [(self.P, FACE, False, "A.Face1"), (self.P, FACE, True, "Sketch.Face1")]
        for order in itertools.permutations(hits):
            self.assertEqual(pick_all(list(order))[3], "Sketch.Face1")

    def test_a_nearby_hit_that_does_not_coincide_keeps_coin_order(self):
        # 0.3 apart: inside the promotion distance, but no tie, so the nearer (first) edge stays chosen
        near = (self.P, EDGE, False, "T00.Edge3")
        other = ((140.0, 0.3, 302.0), EDGE, False, "G0.Edge1")
        self.assertEqual(pick_all([near, other])[3], "T00.Edge3")

    def test_a_promotion_candidate_must_lie_near_the_front_point(self):
        far = ((141.0, 0.0, 302.0), VERTEX, False, "Occ00402.Vertex2")
        self.assertEqual(pick_all([(self.P, EDGE, False, "Occ00402.Edge1"), far])[3], "Occ00402.Edge1")

    def test_the_confirming_pick_falls_back_exactly_when_pick_all_would_choose_another_hit(self):
        p = (2.703, -0.3, 10.0)
        pool = [(p, FACE, False, "T10.Face6"), (p, FACE, False, "G1.Face2"), (p, EDGE, False, "G1.Edge12"),
                ((2.9, -0.3, 10.0), FACE, False, "G1.Face3")]
        for front in pool:
            for rest in itertools.permutations([h for h in pool if h is not front]):
                for at in range(len(rest) + 1):
                    hits = list(rest)
                    hits.insert(at, front)  # Coin may list a coincident hit before the front one
                    if hits[0][0] != front[0]:
                        continue  # the confirming pick requires the first hit at the front point
                    fast_ok = not any(prefers(front, h, front) for h in hits)
                    if fast_ok:
                        self.assertEqual(pick_all(hits), front)


class TieBreakSourceTests(unittest.TestCase):
    def setUp(self):
        if not SELECTION.is_file() or not EDGESET.is_file():
            self.skipTest("core sources are not in this tree")
        self.source = SELECTION.read_text(encoding="utf-8")

    def rule(self):
        body = self.source[self.source.index("static bool pickPrefers("):]
        return body[:body.index("\n}\n")]

    def test_the_rule_checks_distance_priority_annotation_coincidence_then_name(self):
        rule = self.rule()
        steps = ["if (!frontPt.equals(pt, 0.2F)) {", "return candPrio > bestPrio;",
                 "return candAnnotation;", "if ((pt - bestPt).sqrLength() > tol * tol) {",
                 "return candElement < bestElement;"]
        at = [rule.index(step) for step in steps]
        self.assertEqual(at, sorted(at))
        self.assertIn("1e-5F * std::max({1.0F, pt.length(), bestPt.length()})", rule)

    def test_pick_all_and_the_confirming_pick_share_the_rule(self):
        full = self.source[self.source.index("SoFCUnifiedSelection::getPickedList("):]
        full = full[:full.index("\n}\n")]
        fast = self.source[self.source.index("bool SoFCUnifiedSelection::getPickedListFast("):]
        fast = fast[:fast.index("\nvoid SoFCUnifiedSelection::doAction")]
        for body in (full, fast):
            self.assertEqual(body.count("pickPrefers("), 1)
            self.assertNotIn("isAnnotationPick(", body)  # only inside the rule
        self.assertIn("itPicked->element,", full)
        self.assertIn("frontInfo.element,", fast)
        self.assertIn("for (int i = 0; i < hits.getLength(); ++i) {", fast)
        self.assertIn("if (i > 0 && picked_prio >= 2 && cur_prio >= 2) {", fast)

    def test_edge_and_point_sets_cull_with_the_radius_grown_box(self):
        points = POINTSET.read_text(encoding="utf-8")
        edges = EDGESET.read_text(encoding="utf-8")
        test = points[points.index("bool SoBrepPointSet::rayPickMayHitBox("):]
        test = test[:test.index("\n}\n")]
        self.assertIn("vv.getWorldToScreenScale(corner, fraction)", test)
        self.assertIn("toWorld.inverse()", test)  # the world radius in object units
        self.assertIn("return action->intersect(box, FALSE);", test)
        # setObjectSpace(matrix) multiplies an extra matrix onto the model matrix (run 19 v1 dropped hits)
        self.assertNotIn("action->setObjectSpace(", test)
        for source, name, gen in ((points, "SoBrepPointSet", "generatePrimitives(action);"),
                                  (edges, "SoBrepEdgeSet", "PrimitiveAccess::generate(this, action);")):
            body = source[source.index("void %s::rayPick(SoRayPickAction* action)" % name):]
            body = body[:body.index("\n}\n")]
            self.assertIn("if (!shouldRayPick(action)) {", body)  # pick style (unpickable, bounding box) kept
            at = [body.index(s) for s in ("computeObjectSpaceRay(action);",
                                          "rayPickMayHitBox(action, cache->getProjectedBox())", gen)]
            self.assertEqual(at, sorted(at))  # the box test runs in this shape's object space
            self.assertNotIn("inherited::rayPick", body)  # Coin's cull would apply again
            self.assertNotIn("invalidate", body)  # a pick must not change cache state (run 18 attempt)

    def test_the_selection_root_keeps_coins_cull(self):
        root = self.source[self.source.index("void SoFCSelectionRoot::rayPick("):]
        root = root[:root.index("\n}\n")]
        self.assertIn("inherited::rayPick(action)", root)


class SketchOnFaceTests(unittest.TestCase):
    def test_click_and_hover_prefer_a_sketch_line_lying_on_the_front_face(self):
        # BUG-4686; the live proof is Test/sketch_line_on_face_gui_check.py
        text = SELECTION.read_text(encoding="utf-8").replace("\r\n", "\n")
        handler = text[text.index("void SoFCUnifiedSelection::handleEvent("):]
        self.assertEqual(handler.count("this->preferSketchOnFace(action, infos);"), 2)


if __name__ == "__main__":
    unittest.main()
