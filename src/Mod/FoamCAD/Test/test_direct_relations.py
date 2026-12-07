# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for relation inference and propagation (CR-05, Q05).

Plain CPython: `relations` works on `FaceGeom` records, so a flange is built
from closed-form numbers here and the kernel is exercised by
Test/direct_relations_q05_check.py.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.direct import relations as R  # noqa: E402

H = 20.0
PITCH_R = 40.0
BOLT_R = 4.0


def cylinder(index, centre, radius, lo, hi, internal=True, turn=2 * math.pi, edges=()):
    return R.FaceGeom(index, "cylinder", (centre[0], centre[1], 0.0), (0.0, 0.0, 1.0), radius,
                      internal, turn, (lo, hi), frozenset(edges))


def plane(index, z, normal=(0.0, 0.0, 1.0), edges=()):
    return R.FaceGeom(index, "plane", (0.0, 0.0, z), normal, edges=frozenset(edges))


def flange(angle_offset=0.0, bolts=6):
    """Disc with a central bore (r 10), a counterbore (r 15, 4 deep) and a bolt circle."""
    geoms = [
        plane(1, H), plane(2, 0.0, (0.0, 0.0, -1.0)),
        cylinder(3, (0.0, 0.0), 60.0, 0.0, H, internal=False),
        cylinder(4, (0.0, 0.0), 10.0, 0.0, H - 4.0),
        cylinder(5, (0.0, 0.0), 15.0, H - 4.0, H),
        plane(6, H - 4.0),
    ]
    for k in range(bolts):
        a = angle_offset + 2.0 * math.pi * k / bolts
        geoms.append(cylinder(7 + k, (PITCH_R * math.cos(a), PITCH_R * math.sin(a)), BOLT_R, 0.0, H))
    return geoms


def kinds(model):
    return sorted(r.kind for r in model.relations)


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.model = R.Model(flange(), planes=[((0, 0, H / 2), (1, 0, 0)), ((0, 0, H / 2), (0, 1, 0))])

    def test_flange_relations(self):
        self.assertEqual(kinds(self.model), ["bolt_circle", "coaxial", "concentric", "concentric",
                                             "concentric", "equal_radius"])

    def test_coaxial_bore_and_counterbore(self):
        rel = self.model.relation("coaxial:4,5")
        self.assertIsNotNone(rel)
        self.assertEqual(rel.faces, (4, 5))

    def test_bolt_circle_closed_form(self):
        (pattern,) = self.model.patterns.values()
        self.assertEqual(pattern.count, 6)
        self.assertAlmostEqual(pattern.pitch_radius, PITCH_R, places=9)
        self.assertAlmostEqual(pattern.pitch_diameter, 80.0, places=9)
        self.assertAlmostEqual(pattern.radius, BOLT_R, places=12)
        self.assertEqual(sorted(pattern.members), [7, 8, 9, 10, 11, 12])
        self.assertAlmostEqual(math.hypot(pattern.centre[0], pattern.centre[1]), 0.0, places=9)

    def test_concentric_links_pattern_and_bore(self):
        rel = self.model.relation("concentric:4,5|" + ",".join(map(str, next(iter(self.model.patterns.values())).members)))
        self.assertIsNotNone(rel)
        self.assertFalse(rel.data["mixed"])
        self.assertEqual(rel.data["a"], (False, (4, 5)))
        self.assertTrue(set(range(7, 13)) <= set(rel.members))

    def test_outline_alignment_is_mixed_and_off_by_default(self):
        mixed = [r for r in self.model.relations if r.data.get("mixed")]
        self.assertEqual(len(mixed), 2)  # bore-outline and bolt circle-outline
        self.assertTrue(all(3 in r.members for r in mixed))
        self.assertFalse(set(r.id for r in mixed) & set(R.default_enabled(self.model)))

    def test_pattern_members_are_not_symmetric_pairs(self):
        self.assertFalse([r for r in self.model.relations if r.kind == R.KIND_SYMMETRIC])

    def test_off_by_more_than_tolerance_is_not_a_pattern(self):
        geoms = flange()
        geoms[7] = cylinder(8, (PITCH_R * math.cos(math.pi / 3) + 1e-3, PITCH_R * math.sin(math.pi / 3)),
                            BOLT_R, 0.0, H)
        model = R.Model(geoms)
        self.assertFalse(model.patterns)
        self.assertNotIn("bolt_circle", kinds(model))

    def test_within_tolerance_is_still_a_pattern(self):
        geoms = flange()
        geoms[7] = cylinder(8, (PITCH_R * math.cos(math.pi / 3) + 1e-7, PITCH_R * math.sin(math.pi / 3)),
                            BOLT_R, 0.0, H)
        self.assertEqual(len(R.Model(geoms).patterns), 1)

    def test_unequal_spacing_is_not_a_pattern(self):
        geoms = flange(bolts=5)
        a = 2.0 * math.pi * 4 / 5 + 0.1  # fifth hole nudged along the circle
        geoms[-1] = cylinder(geoms[-1].index, (PITCH_R * math.cos(a), PITCH_R * math.sin(a)), BOLT_R, 0.0, H)
        self.assertFalse(R.Model(geoms).patterns)

    def test_split_bore_is_one_wall(self):
        geoms = flange()
        geoms[3] = cylinder(4, (0.0, 0.0), 10.0, 0.0, H - 4.0, turn=math.pi)
        geoms.append(cylinder(99, (0.0, 0.0), 10.0, 0.0, H - 4.0, turn=math.pi))
        model = R.Model(geoms)
        self.assertEqual(model.cyl(99).faces, (4, 99))
        self.assertTrue(model.cyl(4).full)

    def test_partial_cylinder_is_not_a_coaxial_wall(self):
        geoms = flange()
        geoms.append(cylinder(50, (0.0, 0.0), 30.0, 0.0, H, turn=math.pi / 2))
        self.assertIsNone(R.Model(geoms).relation("coaxial:4,5,50"))
        self.assertIn("coaxial:4,5", [r.id for r in R.Model(geoms).relations])

    def test_symmetric_pair_about_plane(self):
        geoms = [plane(1, H), cylinder(2, (-25.0, 5.0), 6.0, 0.0, H), cylinder(3, (25.0, 5.0), 6.0, 0.0, H),
                 cylinder(4, (0.0, -20.0), 6.0, 0.0, H)]
        model = R.Model(geoms, planes=[((0, 0, 0), (1, 0, 0))])
        rel = model.relation("symmetric:2,3")
        self.assertIsNotNone(rel)
        self.assertIsNone(model.relation("symmetric:2,4"))

    def test_tangent_plane_and_cylinder(self):
        geoms = [plane(1, 0.0, (0, 0, -1), edges=[7]),
                 R.FaceGeom(2, "cylinder", (0.0, 5.0, 5.0), (1.0, 0.0, 0.0), 5.0, False,
                            math.pi / 2, (0.0, 10.0), frozenset([7]))]
        model = R.Model(geoms)
        self.assertIsNotNone(model.relation("tangent:1,2"))

    def test_plane_cutting_cylinder_is_not_tangent(self):
        geoms = [plane(1, 1.0, (0, 0, -1), edges=[7]),
                 R.FaceGeom(2, "cylinder", (0.0, 5.0, 5.0), (1.0, 0.0, 0.0), 5.0, False,
                            math.pi / 2, (0.0, 10.0), frozenset([7]))]
        self.assertIsNone(R.Model(geoms).relation("tangent:1,2"))

    def test_large_shape_is_skipped_with_a_reason(self):
        geoms = [plane(i + 1, float(i)) for i in range(R.MAX_FACES + 1)]
        model = R.Model(geoms)
        self.assertEqual(model.relations, [])
        self.assertIn("faces", model.skipped)


class PropagationTests(unittest.TestCase):
    def setUp(self):
        self.model = R.Model(flange())
        self.default = R.default_enabled(self.model)

    def test_moving_the_bore_with_the_outline_ticked_is_a_conflict(self):
        plan = R.propagate(self.model, moves={4: (2.0, 0.0, 0.0)})
        self.assertTrue(any("outer wall and cannot follow" in c for c in plan.conflicts), plan.conflicts)

    def test_moving_the_bore_takes_its_counterbore_and_the_bolt_circle(self):
        plan = R.propagate(self.model, moves={4: (2.0, 0.0, 0.0)}, enabled=self.default)
        self.assertEqual(plan.conflicts, [])
        self.assertEqual(plan.cylinders, [4, 5, 7, 8, 9, 10, 11, 12])
        self.assertEqual(plan.followed[5], "coaxial:4,5")
        self.assertTrue(plan.followed[7].startswith("concentric:"))
        for cid in plan.cylinders:
            self.assertEqual(plan.moves[cid], (2.0, 0.0, 0.0))

    def test_axial_slide_keeps_the_axis_and_moves_nothing_else(self):
        plan = R.propagate(self.model, moves={4: (0.0, 0.0, 3.0)}, enabled=self.default)
        self.assertEqual(plan.cylinders, [4])

    def test_unticking_concentric_leaves_the_bolt_circle(self):
        keep = [r.id for r in self.model.relations if r.kind != R.KIND_CONCENTRIC]
        plan = R.propagate(self.model, moves={4: (2.0, 0.0, 0.0)}, enabled=keep)
        self.assertEqual(plan.cylinders, [4, 5])
        predicted = self.model.moved(plan.moves)
        report = R.verify(self.model, predicted, enabled=keep)
        self.assertEqual({o.relation.kind for o in report.overridden}, {R.KIND_CONCENTRIC})
        self.assertEqual(len(report.overridden), 2)  # bore-bolt circle, bore-outline
        self.assertEqual(report.conflicts, [])
        self.assertIn(R.KIND_COAXIAL, [o.relation.kind for o in report.kept])

    def test_moving_one_bolt_hole_slides_the_circle_and_the_bore(self):
        plan = R.propagate(self.model, moves={9: (1.5, -0.5, 0.0)}, enabled=self.default)
        self.assertEqual(plan.cylinders, [4, 5, 7, 8, 9, 10, 11, 12])
        report = R.verify(self.model, self.model.moved(plan.moves), enabled=self.default)
        self.assertEqual(report.conflicts, [])
        self.assertEqual(len(report.kept), len(self.default))

    def test_moving_one_bolt_hole_alone_breaks_spacing_and_is_a_conflict(self):
        keep = [r.id for r in self.model.relations if r.kind == R.KIND_EQUAL_RADIUS]
        plan = R.propagate(self.model, moves={9: (1.5, 0.0, 0.0)}, enabled=keep)
        self.assertEqual(plan.cylinders, [9])
        report = R.verify(self.model, self.model.moved(plan.moves), enabled=[r.id for r in self.model.relations])
        self.assertTrue({o.relation.kind for o in report.conflicts} >= {R.KIND_BOLT_CIRCLE})
        self.assertIn("protected relation", report.refusal("DIRECT.MOVE.FACE"))

    def test_pitch_resize_closed_form(self):
        (pattern,) = self.model.patterns.values()
        moves = R.pitch_moves(self.model, pattern, 45.0)
        plan = R.propagate(self.model, moves=moves, enabled=self.default)
        self.assertEqual(plan.cylinders, [7, 8, 9, 10, 11, 12])
        predicted = self.model.moved(plan.moves)
        for k in range(6):
            c = predicted.cylinders[7 + k]
            a = 2.0 * math.pi * k / 6
            self.assertAlmostEqual(c.point[0], 45.0 * math.cos(a), places=9)
            self.assertAlmostEqual(c.point[1], 45.0 * math.sin(a), places=9)
        report = R.verify(self.model, predicted, enabled=self.default)
        self.assertEqual(report.conflicts, [])
        (new_pattern,) = R.Model(list(predicted.geoms.values())).patterns.values()
        self.assertAlmostEqual(new_pattern.pitch_diameter, 90.0, places=9)

    def test_pitch_resize_takes_counterbored_bolt_holes_along(self):
        geoms = flange()
        for k in range(6):
            a = 2.0 * math.pi * k / 6
            geoms.append(cylinder(20 + k, (PITCH_R * math.cos(a), PITCH_R * math.sin(a)), 7.0, H - 3.0, H))
        model = R.Model(geoms)
        (pattern,) = [p for p in model.patterns.values() if p.radius == BOLT_R]
        plan = R.propagate(model, moves=R.pitch_moves(model, pattern, 35.0), enabled=R.default_enabled(model))
        self.assertEqual(len(plan.cylinders), 12)
        self.assertEqual(R.verify(model, model.moved(plan.moves), enabled=R.default_enabled(model)).conflicts, [])

    def test_equal_radius_grows_together(self):
        plan = R.propagate(self.model, radius_delta={8: 0.5})
        self.assertEqual(plan.cylinders, [7, 8, 9, 10, 11, 12])
        self.assertTrue(all(abs(plan.radius_delta[c] - 0.5) < 1e-12 for c in plan.cylinders))
        report = R.verify(self.model, self.model.moved(radius_delta=plan.radius_delta), enabled=self.default)
        self.assertEqual(report.conflicts, [])

    def test_equal_radius_unticked_breaks_it(self):
        keep = [r.id for r in self.model.relations if r.kind != R.KIND_EQUAL_RADIUS]
        plan = R.propagate(self.model, radius_delta={8: 0.5}, enabled=keep)
        self.assertEqual(plan.cylinders, [8])
        report = R.verify(self.model, self.model.moved(radius_delta=plan.radius_delta), enabled=keep)
        self.assertEqual({o.relation.kind for o in report.overridden}, {R.KIND_EQUAL_RADIUS})

    def test_mirror_partner_moves_by_the_mirrored_vector(self):
        geoms = [plane(1, H), cylinder(2, (-25.0, 5.0), 6.0, 0.0, H), cylinder(3, (25.0, 5.0), 6.0, 0.0, H)]
        model = R.Model(geoms, planes=[((0, 0, 0), (1, 0, 0))])
        plan = R.propagate(model, moves={2: (3.0, 2.0, 0.0)})
        self.assertEqual(plan.moves[3], (-3.0, 2.0, 0.0))
        self.assertEqual(R.verify(model, model.moved(plan.moves)).conflicts, [])

    def test_contradictory_picks_are_a_conflict(self):
        geoms = [plane(1, H), cylinder(2, (-25.0, 5.0), 6.0, 0.0, H), cylinder(3, (25.0, 5.0), 6.0, 0.0, H)]
        model = R.Model(geoms, planes=[((0, 0, 0), (1, 0, 0))])
        plan = R.propagate(model, moves={2: (3.0, 0.0, 0.0), 3: (3.0, 0.0, 0.0)})
        self.assertEqual(len(plan.conflicts), 1)

    def test_moving_a_tangent_cylinder_off_its_plane_is_a_conflict(self):
        geoms = [plane(1, 0.0, (0, 0, -1), edges=[7]),
                 R.FaceGeom(2, "cylinder", (0.0, 5.0, 5.0), (1.0, 0.0, 0.0), 5.0, False,
                            math.pi / 2, (0.0, 10.0), frozenset([7]))]
        model = R.Model(geoms)
        away = model.moved({2: (0.0, 0.0, 1.0)})
        report = R.verify(model, away)
        self.assertEqual([o.relation.kind for o in report.conflicts], [R.KIND_TANGENT])
        along = model.moved({2: (3.0, 0.0, 0.0)})
        self.assertEqual(R.verify(model, along).conflicts, [])


class ResultVerificationTests(unittest.TestCase):
    def setUp(self):
        self.model = R.Model(flange())
        self.default = R.default_enabled(self.model)
        plan = R.propagate(self.model, moves={4: (2.0, 0.0, 0.0)}, enabled=self.default)
        self.predicted = self.model.moved(plan.moves)

    def renumbered(self, geoms, drop=(), nudge=None):
        out = []
        for n, g in enumerate(g for g in geoms if g.index not in drop):
            g = R.FaceGeom(100 + n, g.kind, g.point, g.direction, g.radius, g.internal, g.turn, g.span, g.edges)
            if nudge and g.kind == "cylinder" and abs(g.radius - BOLT_R) < 1e-9 and nudge[0] == n:
                g = g.translated(nudge[1])
            out.append(g)
        return R.Model(out)

    def test_actual_result_keeps_everything(self):
        actual = self.renumbered(list(self.predicted.geoms.values()))
        report = R.verify(self.model, self.predicted, actual, enabled=self.default)
        self.assertEqual(report.conflicts, [])
        self.assertEqual(len(report.kept), len(self.default))

    def test_missing_hole_is_lost(self):
        actual = self.renumbered(list(self.predicted.geoms.values()), drop={8})
        report = R.verify(self.model, self.predicted, actual, enabled=self.default)
        self.assertIn(R.KIND_BOLT_CIRCLE, {o.relation.kind for o in report.conflicts if o.status == R.LOST})

    def test_hole_built_off_position_is_broken(self):
        geoms = list(self.predicted.geoms.values())
        i = next(k for k, g in enumerate(geoms) if g.index == 9)
        geoms[i] = geoms[i].translated((5e-4, 0.0, 0.0))
        report = R.verify(self.model, self.predicted, self.renumbered(geoms), enabled=self.default)
        self.assertIn(R.KIND_BOLT_CIRCLE, {o.relation.kind for o in report.conflicts if o.status == R.BROKEN})


class EditPlan(unittest.TestCase):
    """`plan_edit`: what the options dock previews and highlights."""

    def setUp(self):
        self.model = R.Model(flange())
        self.default = R.default_enabled(self.model)

    def test_move_resize_radius_modes(self):
        move = R.plan_edit(self.model, "move", 4, enabled=self.default, vector=(2.0, 0.0, 0.0))
        self.assertEqual(move.moves[4], (2.0, 0.0, 0.0))
        self.assertIn(5, move.moves)  # the counterbore follows
        resize = R.plan_edit(self.model, "resize", 7, enabled=self.default, pitch_diameter=90.0)
        self.assertEqual(resize.cylinders, [7, 8, 9, 10, 11, 12])
        radius = R.plan_edit(self.model, "radius", 7, enabled=self.default, radius_delta=0.5)
        self.assertEqual(radius.cylinders, [7, 8, 9, 10, 11, 12])

    def test_unticked_bolt_circle_moves_only_the_picked_hole(self):
        keep = [i for i in self.default if i != self.model.pattern_of(7).id]
        resize = R.plan_edit(self.model, "resize", 7, enabled=keep, pitch_diameter=90.0)
        self.assertEqual(resize.cylinders, [7])

    def test_bad_requests_raise(self):
        with self.assertRaises(ValueError):
            R.plan_edit(self.model, "resize", 4, enabled=self.default, pitch_diameter=90.0)
        with self.assertRaises(ValueError):
            R.plan_edit(self.model, "fling", 4, enabled=self.default)



def cone(index, centre, half_angle, lo, hi, internal=True, edges=()):
    """A countersink: apex on the axis, `span` measured along +Z from the apex."""
    return R.FaceGeom(index, "cone", (centre[0], centre[1], 0.0), (0.0, 0.0, 1.0), half_angle,
                      internal, 2 * math.pi, (lo, hi), frozenset(edges))


def countersunk_plate():
    """Plate with one countersunk hole (r 4 bore, 90 degree cone) and a plain one."""
    return [plane(1, H), plane(2, 0.0, (0.0, 0.0, -1.0)),
            cylinder(3, (0.0, 0.0), 4.0, 0.0, H - 4.0, edges=[1]),
            cone(4, (0.0, 0.0), math.pi / 4, H - 8.0, H - 4.0, edges=[1, 2]),
            cylinder(5, (30.0, 0.0), 4.0, 0.0, H)]


def slot_plate():
    """Plate with an obround slot: two half cylinders (r 5, centres 30 apart) and two flats."""
    return [plane(1, H), plane(2, 0.0, (0.0, 0.0, -1.0)),
            cylinder(3, (-15.0, 0.0), 5.0, 0.0, H, turn=math.pi, edges=[1, 2]),
            cylinder(4, (15.0, 0.0), 5.0, 0.0, H, turn=math.pi, edges=[3, 4]),
            R.FaceGeom(5, "plane", (0.0, 5.0, 0.0), (0.0, -1.0, 0.0), edges=frozenset([1, 3, 10, 11])),
            R.FaceGeom(6, "plane", (0.0, -5.0, 0.0), (0.0, 1.0, 0.0), edges=frozenset([2, 4, 12, 13])),
            cylinder(7, (0.0, 40.0), 3.0, 0.0, H)]


def renumber(model):
    """The faces of `model` under new indices, as a kernel result would number them."""
    return R.Model([R.FaceGeom(100 + g.index, g.kind, g.point, g.direction, g.radius,
                               g.internal, g.turn, g.span, g.edges)
                    for g in model.geoms.values()])


class ConeTests(unittest.TestCase):
    """BUG-531: countersinks and cones are related to their bore."""

    def setUp(self):
        self.model = R.Model(countersunk_plate())

    def test_cone_is_a_wall_and_is_coaxial_with_its_bore(self):
        self.assertTrue(self.model.cylinders[4].cone)
        rel = self.model.relation("coaxial:3,4")
        self.assertIsNotNone(rel, [r.id for r in self.model.relations])
        self.assertIn("cone 45 deg", rel.label)

    def test_a_cone_is_never_a_bolt_hole_or_a_mirror_partner(self):
        self.assertEqual(self.model.patterns, {})
        model = R.Model(countersunk_plate(), planes=[((15, 0, 0), (1, 0, 0))])
        self.assertEqual([r for r in model.relations if r.kind == R.KIND_SYMMETRIC], [])

    def test_moving_the_bore_takes_the_countersink(self):
        plan = R.propagate(self.model, moves={3: (2.0, 0.0, 0.0)},
                           enabled=R.default_enabled(self.model))
        self.assertEqual(plan.conflicts, [])
        self.assertEqual(plan.moves.get(4), (2.0, 0.0, 0.0))

    def test_moving_only_the_cone_off_axis_is_a_conflict(self):
        predicted = self.model.moved({4: (2.0, 0.0, 0.0)})
        report = R.verify(self.model, predicted)
        self.assertEqual([o.relation.id for o in report.conflicts], ["coaxial:3,4"])

    def test_cone_is_located_in_the_result(self):
        plan = R.propagate(self.model, moves={3: (2.0, 0.0, 0.0)})
        predicted = self.model.moved(plan.moves)
        report = R.verify(self.model, predicted, renumber(predicted))
        self.assertEqual(report.conflicts, [])
        self.assertEqual(len(report.kept), len(self.model.relations))


class SlotTests(unittest.TestCase):
    """BUG-531: a slot (two half-turn ends joined by two tangent flats) is one feature."""

    def setUp(self):
        self.model = R.Model(slot_plate())

    def test_slot_is_inferred_with_its_flats(self):
        rel = self.model.relation("slot:3,4")
        self.assertIsNotNone(rel, [r.id for r in self.model.relations])
        self.assertEqual(sorted(rel.data["flats"]), [5, 6])
        self.assertEqual(rel.faces, (3, 4, 5, 6))
        self.assertAlmostEqual(rel.data["length"], 30.0)

    def test_a_lone_half_cylinder_is_not_a_slot(self):
        geoms = [g for g in slot_plate() if g.index != 4]
        self.assertEqual([r for r in R.Model(geoms).relations if r.kind == R.KIND_SLOT], [])

    def test_moving_one_end_carries_the_other_end_and_the_flats(self):
        plan = R.propagate(self.model, moves={3: (0.0, 2.0, 0.0)},
                           enabled=R.default_enabled(self.model))
        self.assertEqual(plan.conflicts, [])
        self.assertEqual(plan.moves.get(4), (0.0, 2.0, 0.0))
        moved = self.model.moved(plan.moves)
        self.assertAlmostEqual(moved.geoms[5].point[1], 7.0)
        self.assertAlmostEqual(moved.geoms[6].point[1], -3.0)
        report = R.verify(self.model, moved, enabled=R.default_enabled(self.model))
        self.assertEqual(report.conflicts, [])

    def test_two_ends_asked_to_move_differently_conflict(self):
        plan = R.propagate(self.model, moves={3: (0.0, 2.0, 0.0), 4: (0.0, -2.0, 0.0)})
        self.assertTrue(plan.conflicts)

    def test_moving_an_end_alone_breaks_the_slot(self):
        report = R.verify(self.model, self.model.moved({3: (0.0, 2.0, 0.0)}))
        self.assertIn(R.KIND_SLOT, {o.relation.kind for o in report.conflicts})

    def test_slot_is_located_in_the_result(self):
        plan = R.propagate(self.model, moves={3: (0.0, 2.0, 0.0)})
        predicted = self.model.moved(plan.moves)
        report = R.verify(self.model, predicted, renumber(predicted))
        self.assertEqual(report.conflicts, [])
        self.assertIn(R.KIND_SLOT, {o.relation.kind for o in report.kept})


class PlanarSymmetryTests(unittest.TestCase):
    """BUG-531: a pair of mirrored planar walls is a symmetric relation, opt-in."""

    def geoms(self):
        # a pocket 20 wide about x = 0: walls at x = -10 and x = 10 facing into the pocket
        return [plane(1, H), plane(2, 0.0, (0.0, 0.0, -1.0)),
                R.FaceGeom(3, "plane", (-10.0, 0.0, 0.0), (1.0, 0.0, 0.0)),
                R.FaceGeom(4, "plane", (10.0, 0.0, 0.0), (-1.0, 0.0, 0.0)),
                R.FaceGeom(5, "plane", (13.0, 0.0, 0.0), (-1.0, 0.0, 0.0))]

    def setUp(self):
        self.planes = [((0, 0, H / 2), (1, 0, 0))]
        self.model = R.Model(self.geoms(), planes=self.planes)

    def shifted(self):
        return R.Model([g if g.index != 4 else g.translated((2.0, 0.0, 0.0))
                        for g in self.geoms()], infer=False)

    def test_walls_are_a_symmetric_pair(self):
        rel = self.model.relation("symmetric:3,4")
        self.assertIsNotNone(rel, [r.id for r in self.model.relations])
        self.assertTrue(rel.data["planar"])
        self.assertIsNone(self.model.relation("symmetric:3,5"))

    def test_it_is_off_by_default_and_listed(self):
        self.assertNotIn("symmetric:3,4", R.default_enabled(self.model))
        self.assertIn("symmetric:3,4", [r.id for r in self.model.relations])

    def test_an_unticked_pair_is_not_reported_when_broken(self):
        report = R.verify(self.model, self.shifted(), enabled=R.default_enabled(self.model))
        self.assertNotIn("symmetric:3,4", [o.relation.id for o in report.outcomes])

    def test_a_ticked_pair_that_moves_is_a_conflict(self):
        enabled = R.default_enabled(self.model) + ["symmetric:3,4"]
        report = R.verify(self.model, self.shifted(), enabled=enabled)
        self.assertEqual([o.relation.id for o in report.conflicts], ["symmetric:3,4"])

    def test_a_ticked_pair_is_kept_when_untouched(self):
        enabled = R.default_enabled(self.model) + ["symmetric:3,4"]
        report = R.verify(self.model, self.model, renumber(self.model), enabled=enabled)
        self.assertIn("symmetric:3,4", [o.relation.id for o in report.kept])


class PlanarPullTangentTests(unittest.TestCase):
    """BUG-532: a pulled plane's tangent round is predicted, not left unverified."""

    def geoms(self):
        # a block whose top (plane 1, z = 10) meets a side wall (plane 3, x = 0 facing -x) through
        # a round of radius 2: the round's axis runs along Y through (2, y, 8).
        return [plane(1, 10.0, edges=[7]),
                R.FaceGeom(2, "cylinder", (2.0, 0.0, 8.0), (0.0, 1.0, 0.0), 2.0, False,
                           math.pi / 2, (0.0, 10.0), frozenset([7, 8])),
                R.FaceGeom(3, "plane", (0.0, 0.0, 0.0), (-1.0, 0.0, 0.0), edges=frozenset([8]))]

    def setUp(self):
        self.model = R.Model(self.geoms())

    def test_tangent_pairs_are_inferred(self):
        self.assertIsNotNone(self.model.relation("tangent:1,2"))
        self.assertIsNotNone(self.model.relation("tangent:2,3"))

    def test_carried_faces_follow_the_pulled_plane(self):
        carried = R.planar_pull_shifts(self.model, [1], 3.0)
        self.assertEqual(sorted(carried), [1, 2])
        self.assertEqual(carried[2], (0.0, 0.0, 3.0))
        predicted = self.model.shifted(carried)
        self.assertEqual(R.verify(self.model, predicted).conflicts, [])

    def test_a_round_left_behind_is_a_conflict_when_found_but_not_tangent(self):
        predicted = self.model.shifted({1: (0.0, 0.0, 3.0)})
        report = R.verify(self.model, predicted)
        self.assertIn("tangent:1,2", [o.relation.id for o in report.conflicts])

    def test_located_result_keeps_the_round(self):
        carried = R.planar_pull_shifts(self.model, [1], 3.0)
        predicted = self.model.shifted(carried)
        report = R.verify(self.model, predicted, renumber(predicted), soft_faces=[1, 2])
        self.assertEqual(report.conflicts, [])
        self.assertEqual(len([o for o in report.outcomes if o.status == R.UNVERIFIED]), 0)

    def test_round_missing_from_the_result_is_unverified_not_refused(self):
        carried = R.planar_pull_shifts(self.model, [1], 3.0)
        predicted = self.model.shifted(carried)
        actual = R.Model([g for g in renumber(predicted).geoms.values() if g.index != 102])
        report = R.verify(self.model, predicted, actual, soft_faces=[1, 2])
        self.assertEqual(report.conflicts, [])
        self.assertIn("tangent:1,2", [o.relation.id for o in report.outcomes if o.status == R.UNVERIFIED])


class RotationTests(unittest.TestCase):
    def test_rotated_face_turns_about_the_axis(self):
        g = plane(1, 0.0, (0.0, 0.0, 1.0)).translated((10.0, 0.0, 0.0))
        r = g.rotated((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 90.0)
        self.assertAlmostEqual(r.point[1], 10.0)
        self.assertAlmostEqual(r.point[0], 0.0)
        tilted = g.rotated((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 90.0)
        self.assertAlmostEqual(abs(tilted.direction[1]), 1.0)

    def test_spun_slot_keeps_its_relations(self):
        model = R.Model(slot_plate())
        spun = model.transformed({3, 4, 5, 6}, lambda g: g.rotated((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 90.0))
        report = R.verify(model, spun, enabled=R.default_enabled(model))
        self.assertEqual(report.conflicts, [])

    def test_tilted_slot_breaks_the_other_relations(self):
        model = R.Model(slot_plate())
        tilted = model.transformed({3}, lambda g: g.rotated((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), 30.0))
        report = R.verify(model, tilted)
        self.assertIn(R.KIND_SLOT, {o.relation.kind for o in report.conflicts})


if __name__ == "__main__":
    unittest.main()
