# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3590 (reopened 2026-11-27): sketch dimension labels laid out outside the profile, never overlapping.

The owner's L profile, a stepped shaft and a rectangle with a hole are dimensioned as the draw tools and the
dimension commands dimension them; :mod:`foamcad.cad.sketch_dimension_layout` must place every label so that

* no two label texts overlap, no text crosses a profile edge, another label's dimension or extension line,
  and no dimension line runs through another text;
* horizontal dimensions sit above / below the profile, vertical ones left / right, stacked outwards;
* the result does not depend on the order the dimensions were made in, and holds at any view scale;
* a label the user dragged is never moved; a concentric diameter turns clear of the other.

Plain CPython: the module imports nothing from FoamCAD's App or Gui.
"""
import itertools
import math
import random
import unittest

from foamcad.cad import sketch_dimension_layout as L

EM_PX = 17.0  # the label font's pixel size at the default EditSketcherFontSize


def closed(points):
    return list(zip(points, points[1:] + points[:1]))


def circle(c, r, n=48):
    pts = [(c[0] + r * math.cos(2 * math.pi * k / n), c[1] + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
    return closed(pts)


def dim(kind, p1, p2, value, mm_per_px):
    return L.Dimension(kind, L.text_size("%g mm" % value, EM_PX, mm_per_px), p1=p1, p2=p2)


# The owner's L (screenshot 2026-11-27): leg x 20..35, foot to x 60, 10 high, 40 overall; placed from the origin.
L_POINTS = [(20, 0), (60, 0), (60, 10), (35, 10), (35, 40), (20, 40)]


def l_profile(s):
    return closed(L_POINTS), [
        dim("DistanceX", (0, 0), (20, 0), 20, s),     # position of the first point
        dim("DistanceX", (20, 0), (60, 0), 40, s),    # foot
        dim("DistanceY", (60, 0), (60, 10), 10, s),
        dim("DistanceX", (60, 10), (35, 10), 25, s),  # drawn right to left: the normal points down
        dim("DistanceY", (35, 10), (35, 40), 30, s),
        dim("DistanceX", (35, 40), (20, 40), 15, s),
        dim("DistanceY", (20, 40), (20, 0), 40, s),   # drawn downwards
        dim("DistanceX", (0, 0), (35, 40), 35, s),    # baseline from the origin
        dim("DistanceY", (0, 0), (60, 10), 10, s),
    ]


# The owner's 150 mm stepped shaft (screenshot 2026-11-23), half profile on the axis.
SHAFT_X = [0, 30, 85, 135, 150]
SHAFT_R = [10, 15, 12.5, 10]


def shaft(s):
    pts = [(0, 0), (150, 0)]
    for i in range(len(SHAFT_R) - 1, -1, -1):
        pts += [(SHAFT_X[i + 1], SHAFT_R[i]), (SHAFT_X[i], SHAFT_R[i])]
    dims = [dim("DistanceX", (SHAFT_X[i], SHAFT_R[i]), (SHAFT_X[i + 1], SHAFT_R[i]), SHAFT_X[i + 1] - SHAFT_X[i], s)
            for i in range(len(SHAFT_R))]                                                    # chain
    dims += [dim("DistanceX", (0, 0), (x, SHAFT_R[i - 1]), x, s) for i, x in enumerate(SHAFT_X[2:], 2)]  # baseline
    dims += [dim("DistanceY", (x, 0), (x, r), r, s) for x, r in zip(SHAFT_X[1:], SHAFT_R)]              # radii
    dims += [dim("DistanceY", (SHAFT_X[1], SHAFT_R[0]), (SHAFT_X[1], SHAFT_R[1]), 5, s),
             dim("DistanceY", (SHAFT_X[2], SHAFT_R[2]), (SHAFT_X[2], SHAFT_R[1]), 2.5, s)]           # steps
    return closed(pts), dims


def plate_with_hole(s):
    edges = closed([(0, 0), (80, 0), (80, 50), (0, 50)]) + circle((55, 25), 8)
    dims = [dim("DistanceX", (0, 0), (80, 0), 80, s), dim("DistanceY", (80, 0), (80, 50), 50, s),
            dim("DistanceX", (0, 50), (55, 25), 55, s), dim("DistanceY", (80, 0), (55, 25), 25, s),
            L.Dimension("Diameter", L.text_size("⌀16 mm", EM_PX, s), centre=(55, 25), radius=8, angle=0.0)]
    return edges, dims


PROFILES = {"L profile": l_profile, "stepped shaft": shaft, "plate with hole": plate_with_hole}
SCALES = (0.05, 0.12, 0.25)  # sketch mm per screen pixel: zoomed in, the owner's view, zoomed out


def labels_of(dims, places):
    return [L.drawn_label(d, *p) for d, p in zip(dims, places)]


def clashes(edges, labels):
    """Every pair that must not touch, as text."""
    out = []
    for i, a in enumerate(labels):
        for e in edges:
            if L.box_hits_segment(a.text, *e):
                out.append("label %d text on a profile edge %s" % (i, e))
        if a.axis is not None:  # a linear label: its own extension lines stay off its text
            for line in a.lines[1:]:
                if L.box_hits_segment(a.text, *line):
                    out.append("label %d text crosses its own extension line" % i)
        for j, b in enumerate(labels):
            if i == j:
                continue
            if j > i and L.boxes_overlap(a.text, b.text):
                out.append("label %d and %d texts overlap" % (i, j))
            for line in b.lines:
                if L.box_hits_segment(a.text, *line):
                    out.append("label %d text crosses a line of label %d" % (i, j))
    return out


class LayoutIsClear(unittest.TestCase):
    def test_no_overlap_on_the_owner_profiles_at_any_scale(self):
        for name, make in PROFILES.items():
            for s in SCALES:
                with self.subTest(profile=name, mm_per_px=s):
                    edges, dims = make(s)
                    places = L.layout(edges, [], dims)
                    self.assertNotIn(None, places)
                    self.assertEqual(clashes(edges, labels_of(dims, places)), [])

    def test_no_two_dimension_lines_share_a_line(self):
        for name, make in PROFILES.items():
            edges, dims = make(0.12)
            labels = [x for x in labels_of(dims, L.layout(edges, [], dims)) if x.axis is not None]
            for a, b in itertools.combinations(labels, 2):
                with self.subTest(profile=name):
                    same = a.axis == b.axis and abs(a.level - b.level) < 1e-6
                    common = min(a.span[1], b.span[1]) - max(a.span[0], b.span[0])
                    self.assertFalse(same and common > 1e-9, "two dimension lines on one line")

    def test_the_overlap_test_sees_the_old_layout(self):
        # Before the fix every new label went to LabelDistance 2 x scale on its own normal: the owner's clutter.
        edges, dims = l_profile(0.12)
        old = labels_of(dims, [(2 * 0.12 * 10, 0.0)] * len(dims))
        self.assertNotEqual(clashes(edges, old), [])


class LayoutFollowsTheDraftingRules(unittest.TestCase):
    def test_horizontals_above_or_below_verticals_left_or_right(self):
        for name, make in PROFILES.items():
            edges, dims = make(0.12)
            xs = [p[0] for e in edges for p in e]
            ys = [p[1] for e in edges for p in e]
            for d, label in zip(dims, labels_of(dims, L.layout(edges, [], dims))):
                if d.kind == "DistanceX":
                    y = label.lines[0][0][1]
                    with self.subTest(profile=name, kind=d.kind, span=(d.p1, d.p2)):
                        self.assertTrue(y > max(ys) or y < min(ys), "horizontal dimension inside the profile")
                elif d.kind == "DistanceY":
                    x = label.lines[0][0][0]
                    with self.subTest(profile=name, kind=d.kind, span=(d.p1, d.p2)):
                        self.assertTrue(x > max(xs) or x < min(xs), "vertical dimension inside the profile")

    def test_baseline_dimensions_stack_outwards_shortest_inside(self):
        edges, dims = shaft(0.12)
        baseline = [(d, p) for d, p in zip(dims, L.layout(edges, [], dims))
                    if d.kind == "DistanceX" and d.p1 == (0, 0)]
        above = [L.drawn_label(d, *p).level for d, p in sorted(baseline, key=lambda dp: dp[0].p2[0])]
        for side in (1, -1):
            levels = [v * side for v in above if v * side > 0]  # each side: longer further out
            self.assertEqual(levels, sorted(levels))
            self.assertEqual(len(set(round(v, 6) for v in levels)), len(levels))

    def test_a_chain_that_fits_stays_on_one_line(self):
        edges = closed([(0, 0), (150, 0), (150, 10), (0, 10)])
        dims = [dim("DistanceX", (a, 10), (b, 10), b - a, 0.12) for a, b in ((0, 50), (50, 100), (100, 150))]
        levels = {round(L.drawn_label(d, *p).level, 6) for d, p in zip(dims, L.layout(edges, [], dims))}
        self.assertEqual(len(levels), 1)

    def test_any_drawing_order_gives_the_same_layout(self):
        rng = random.Random(3590)
        for name, make in PROFILES.items():
            edges, dims = make(0.12)
            base = L.layout(edges, [], dims)
            for _ in range(6):
                order = list(range(len(dims)))
                rng.shuffle(order)
                got = L.layout(edges, [], [dims[i] for i in order])
                with self.subTest(profile=name, order=order):
                    self.assertEqual([got[k] for k in sorted(range(len(order)), key=lambda k: order[k])], base)

    def test_a_placed_label_is_an_obstacle_and_stays(self):
        edges, dims = l_profile(0.12)
        dragged = L.drawn_label(dims[1], -6.0, 3.0)  # the user put the foot's 40 mm here
        places = L.layout(edges, [dragged], dims[:1] + dims[2:])
        self.assertEqual(clashes(edges, [dragged] + labels_of(dims[:1] + dims[2:], places)), [])

    def test_concentric_diameters_turn_apart(self):
        edges = circle((0, 0), 20) + circle((0, 0), 17)
        dims = [L.Dimension("Diameter", L.text_size("⌀%d mm" % d, EM_PX, 0.12), centre=(0, 0), radius=d / 2,
                            angle=0.26) for d in (40, 34)]
        places = L.layout(edges, [], dims)
        self.assertNotAlmostEqual(places[0][1], places[1][1])
        self.assertEqual(clashes(edges, labels_of(dims, places)), [])


class FakeSketch:
    """The Sketcher Python API the adapter reads."""

    class Vec:
        def __init__(self, x, y):
            self.x, self.y = x, y

    class Line:
        TypeId = "Part::GeomLineSegment"

        def __init__(self, a, b):
            self.StartPoint, self.EndPoint = FakeSketch.Vec(*a), FakeSketch.Vec(*b)

    class Constraint:
        def __init__(self, kind, first, first_pos, second=-2000, second_pos=0, value=0.0, dist=0.0, pos=0.0):
            self.Type, self.First, self.FirstPos, self.Second, self.SecondPos = kind, first, first_pos, second, second_pos
            self.Value, self.LabelDistance, self.LabelPosition = value, dist, pos
            self.Driving, self.IsActive = True, True

    def __init__(self, points, constraints):
        self.Geometry = [self.Line(a, b) for a, b in closed(points)]
        self.Constraints = constraints

    def getConstruction(self, index):
        return False

    def getPoint(self, geo, pos):
        line = self.Geometry[geo]
        return line.StartPoint if pos == 1 else line.EndPoint


class SketcherAdapter(unittest.TestCase):
    def sketch(self, dragged_pos=0.0):
        C = FakeSketch.Constraint
        return FakeSketch(L_POINTS, [
            C("DistanceX", -1, 1, 0, 1, value=20.0),                      # origin -> first point
            C("Distance", 0, 0, value=40.0, dist=-7.0, pos=dragged_pos),  # foot length (segment)
            C("Distance", 1, 0, value=10.0),
            C("Distance", 2, 0, value=25.0),
            C("Distance", 3, 0, value=30.0),
            C("Distance", 4, 0, value=15.0),
            C("Distance", 5, 0, value=40.0),
        ])

    def test_new_and_self_placed_labels_are_laid_out_and_a_dragged_one_kept(self):
        sketch = self.sketch(dragged_pos=2.5)
        got = L.place_new_labels(sketch, 4, 6, 0.12, EM_PX)
        indices = [i for i, _d, _p in got]
        self.assertNotIn(1, indices)              # dragged by the user (LabelPosition 2.5): never moved
        self.assertEqual(indices, [0, 2, 3, 4, 5, 6])

    def test_a_label_left_where_the_layout_put_it_may_move_again(self):
        sketch = self.sketch(dragged_pos=2.5)
        first = L.place_new_labels(sketch, 0, 6, 0.12, EM_PX)
        for i, d, p in first:
            sketch.Constraints[i].LabelDistance, sketch.Constraints[i].LabelPosition = d, p
        sketch.Constraints[2].LabelDistance, sketch.Constraints[2].LabelPosition = 30.0, 1.25  # the user drags one
        again = [i for i, _d, _p in L.place_new_labels(sketch, 6, 6, 0.12, EM_PX)]
        self.assertNotIn(2, again)
        self.assertEqual(again, [0, 1, 3, 4, 5, 6])

    def test_layout_of_the_sketch_is_clear(self):
        sketch = self.sketch()
        got = L.place_new_labels(sketch, 0, 6, 0.12, EM_PX)
        self.assertEqual(len(got), 7)
        dims = [L._dimension(sketch, sketch.Constraints[i], L.text_size(L.label_text(sketch.Constraints[i]), EM_PX,
                                                                         0.12)) for i, _d, _p in got]
        labels = [L.drawn_label(d, dist, pos) for d, (_i, dist, pos) in zip(dims, got)]
        self.assertEqual(clashes(closed(L_POINTS), labels), [])

    def test_texts_keep_off_constraint_icons_and_clear_when_zoomed_out(self):
        sketch = self.sketch()
        C = FakeSketch.Constraint
        sketch.Constraints += [C("Horizontal", 0, 0), C("Vertical", 1, 0), C("Horizontal", 2, 0),
                               C("Vertical", 3, 0), C("Horizontal", 4, 0), C("Vertical", 5, 0)]
        got = L.place_new_labels(sketch, 0, len(sketch.Constraints) - 1, 0.12, EM_PX)
        icon = 1.5 * EM_PX * 0.12  # icon half size at the zoom of the moment
        for scale in (0.12, 0.12 * L.ZOOM_OUT):  # at the drawing zoom and zoomed out that far
            dims = [L._dimension(sketch, sketch.Constraints[i], L.text_size(L.label_text(sketch.Constraints[i]),
                                                                            EM_PX, scale)) for i, _d, _p in got]
            labels = [L.drawn_label(d, dist, pos) for d, (_i, dist, pos) in zip(dims, got)]
            self.assertEqual(clashes(closed(L_POINTS), labels), [], scale)
            for a, b in closed(L_POINTS):
                mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
                box = L.Box(mid, (1.0, 0.0), icon * scale / 0.12, icon * scale / 0.12)
                self.assertFalse([lab for lab in labels if L.boxes_overlap(lab.text, box)], (scale, mid))

    def test_nothing_to_do_without_a_view_scale(self):
        self.assertEqual(L.place_new_labels(self.sketch(), 0, 6, 0.0, EM_PX), [])


if __name__ == "__main__":
    unittest.main()
