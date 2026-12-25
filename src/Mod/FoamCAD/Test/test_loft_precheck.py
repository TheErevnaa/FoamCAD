# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-022 R1: CAD.LOFT section pre-checks on section descriptors. Plain CPython (no kernel).

BUG-2724: station spacing along a path that turns. BUG-2725: verdicts kept per loft. BUG-2726: guided lofts.
BUG-2728: a built loft folded through itself.
"""

from __future__ import annotations

import math
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import loft_precheck  # noqa: E402
from foamcad.cad.loft_precheck import analyse, ring_normal, self_intersecting  # noqa: E402


def square(name, z, side, edges=4, start_deg=0.0, zero_edges=0):
    """A closed square-ish section at height z, as `describe` would report it."""
    half = side / 2.0
    ring = []
    for k in range(48):
        t = 2 * math.pi * k / 48 + math.radians(start_deg)
        c, s = math.cos(t), math.sin(t)
        scale = half / max(abs(c), abs(s)) if side > 0 else 0.0
        ring.append((c * scale, s * scale, z))
    lengths = [side * 4 / edges] * edges + [0.0] * zero_edges
    return {"name": name, "vertex": False, "closed": True, "edge_lengths": lengths, "size": side * math.sqrt(2),
            "centroid": (0.0, 0.0, z), "normal": ring_normal(ring) if side > 0 else None, "ring": ring,
            "start": ring[0]}


def point(name, z):
    return {"name": name, "vertex": True, "closed": True, "edge_lengths": [], "size": 0.0, "centroid": (0.0, 0.0, z),
            "normal": None, "ring": [], "start": (0.0, 0.0, z)}


class TestPrecheck(unittest.TestCase):
    def code(self, sections, closed=False):
        failure = analyse(sections, closed)[1]
        return failure and failure[0]

    def test_a_sound_loft_passes(self):
        report, failure = analyse([square("A", 0, 20), square("B", 30, 15), square("C", 60, 10)])
        self.assertIsNone(failure)
        self.assertTrue(report["compatible"])
        self.assertEqual([r["offset_mm"] for r in report["sections"]], [0.0, 30.0, 60.0])
        self.assertEqual([r["edges"] for r in report["sections"]], [4, 4, 4])

    def test_sections_listed_top_down_pass(self):
        self.assertIsNone(self.code([square("A", 60, 20), square("B", 30, 15), square("C", 0, 10)]))

    def test_zero_size_section(self):
        self.assertEqual(self.code([square("A", 0, 20), square("B", 30, 1e-6), square("C", 60, 20)]),
                         "LOFT_SECTION_DEGENERATE")

    def test_corner_radius_half_side_leaves_a_zero_edge(self):
        failure = analyse([square("A", 0, 20), square("B", 30, 20, edges=4, zero_edges=4), square("C", 60, 20)])[1]
        self.assertEqual(failure[0], "LOFT_SECTION_DEGENERATE")
        self.assertEqual(failure[3], 1)
        self.assertIn("half the side", failure[2])

    def test_zero_and_negative_spacing(self):
        self.assertEqual(self.code([square("A", 0, 20), square("B", 30, 15), square("C", 30, 10)]),
                         "LOFT_STATION_SPACING")
        failure = analyse([square("A", 0, 20), square("B", 30, 15), square("C", 20, 10), square("D", 50, 10)])[1]
        self.assertEqual((failure[0], failure[3]), ("LOFT_STATION_SPACING", 2))
        self.assertIn("behind", failure[1])

    def test_mismatched_edge_counts_are_reported_not_refused(self):
        report, failure = analyse([square("A", 0, 20, edges=8), square("B", 30, 20, edges=4)])
        self.assertIsNone(failure)
        self.assertFalse(report["compatible"])

    def test_turned_starts_are_not_compatible(self):
        report, failure = analyse([square("A", 0, 20), square("B", 30, 20, start_deg=90)])
        self.assertIsNone(failure)
        self.assertFalse(report["compatible"])

    def test_open_and_closed_mixed(self):
        opened = dict(square("B", 30, 20), closed=False, normal=None)
        self.assertEqual(self.code([square("A", 0, 20), opened]), "LOFT_SECTIONS_INCOMPATIBLE")

    def test_point_sections(self):
        self.assertIsNone(self.code([square("A", 0, 20), point("P", 30)]))
        self.assertEqual(self.code([square("A", 0, 20), point("P", 30), square("C", 60, 20)]),
                         "LOFT_SECTIONS_INCOMPATIBLE")

    def test_a_closed_loft_skips_spacing(self):
        self.assertNotEqual(self.code([square("A", 0, 20), square("B", 30, 20), square("C", 10, 20)], closed=True),
                            "LOFT_STATION_SPACING")

    def test_self_intersection(self):
        bow = [(0, 0, 0), (10, 10, 0), (10, 0, 0), (0, 10, 0)]
        self.assertTrue(self_intersecting(bow, (0.0, 0.0, 1.0)))
        box = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)]
        self.assertFalse(self_intersecting(box, (0.0, 0.0, 1.0)))
        crossing = dict(square("B", 30, 20), ring=[(x, y, 30) for x, y, _ in bow])
        self.assertEqual(self.code([square("A", 0, 20), crossing]), "LOFT_SECTION_SELF_INTERSECTING")


def feature(name, type_id, sections, profile=None, closed=False, uses=()):
    """A loft feature double; a section double is its own descriptor (`describe` is patched to return it)."""
    obj = types.SimpleNamespace(Name=name, TypeId=type_id, Sections=sections, Closed=closed,
                                OutListRecursive=list(uses), InListRecursive=[])
    if profile is not None:
        obj.Profile = profile
    return obj


class TestLoftFeatures(unittest.TestCase):
    """BUG-2722: the pre-check's verdict on a loft feature that is already in a document, whoever built it."""

    def setUp(self):
        patcher = mock.patch.object(loft_precheck, "describe", side_effect=lambda section: section)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_raw_part_loft_over_a_section_of_no_size_has_a_fault(self):
        loft = feature("Loft", "Part::Loft", [square("A", 0, 20), square("B", 30, 1e-6), square("C", 60, 20)])
        fault = loft_precheck.fault(loft)
        self.assertEqual((fault["code"], fault["station"]), ("LOFT_SECTION_DEGENERATE", 1))
        self.assertIn("no size", fault["message"])

    def test_a_raw_part_loft_with_a_section_behind_its_neighbour_has_a_fault(self):
        loft = feature("Loft", "Part::Loft", [square("A", 0, 20), square("B", 30, 15), square("C", 20, 10),
                                               square("D", 50, 10)])
        self.assertEqual(loft_precheck.fault(loft)["code"], "LOFT_STATION_SPACING")

    def test_a_sound_loft_and_other_features_have_none(self):
        sections = [square("A", 0, 20), square("B", 30, 15), square("C", 60, 10)]
        self.assertIsNone(loft_precheck.fault(feature("Loft", "Part::Loft", sections)))
        bad = [square("A", 0, 20), square("B", 30, 1e-6), square("C", 60, 20)]
        self.assertIsNone(loft_precheck.fault(feature("Sweep", "Part::Sweep", bad)))
        self.assertIsNone(loft_precheck.fault(feature("Loft", "Part::Loft", bad[:1])))

    def test_a_partdesign_loft_reads_its_profile_as_the_first_section(self):
        for type_id in ("PartDesign::AdditiveLoft", "PartDesign::SubtractiveLoft"):
            loft = feature("Loft", type_id, [(square("B", 30, 1e-6), [""]), (square("C", 60, 20), [])],
                           profile=(square("A", 0, 20), []))
            self.assertEqual(loft_precheck.feature_sections(loft)[0][0]["name"], "A")
            fault = loft_precheck.fault(loft)
            self.assertEqual((fault["code"], fault["station"]), ("LOFT_SECTION_DEGENERATE", 1), type_id)

    def test_a_closed_loft_is_read_as_closed(self):
        sections = [square("A", 0, 20), square("B", 30, 20), square("C", 10, 20)]
        self.assertEqual(loft_precheck.fault(feature("Loft", "Part::Loft", sections))["code"], "LOFT_STATION_SPACING")
        self.assertIsNone(loft_precheck.fault(feature("Loft", "Part::Loft", sections, closed=True)))

    def test_sections_the_reader_cannot_describe_are_left_to_the_kernel(self):
        loft = feature("Loft", "Part::Loft", [square("A", 0, 20), square("B", 30, 1e-6)])
        with mock.patch.object(loft_precheck, "describe", side_effect=RuntimeError("not a shape")):
            self.assertIsNone(loft_precheck.fault(loft))

    def test_faults_blame_the_loft_and_what_is_built_on_it(self):
        bad = feature("Bad", "Part::Loft", [square("A", 0, 20), square("B", 30, 1e-6), square("C", 60, 20)])
        good = feature("Good", "Part::Loft", [square("A", 0, 20), square("B", 30, 15)])
        cut = types.SimpleNamespace(Name="Cut", TypeId="Part::Cut", OutListRecursive=[bad], InListRecursive=[])
        box = types.SimpleNamespace(Name="Box", TypeId="Part::Box", OutListRecursive=[], InListRecursive=[cut, bad])
        found = loft_precheck.faults([bad, good, cut, box])
        self.assertEqual(list(found), ["Bad"])
        self.assertEqual(loft_precheck.blamed(bad, found)[0], "Bad")
        self.assertEqual(loft_precheck.blamed(cut, found)[0], "Bad")
        self.assertIsNone(loft_precheck.blamed(good, found))
        self.assertIsNone(loft_precheck.blamed(box, found))
        self.assertEqual([o.Name for o in loft_precheck.lofts_using(box)], ["Bad"])
        self.assertEqual([o.Name for o in loft_precheck.lofts_using(bad)], ["Bad"])

    def test_the_refusal_carries_the_domain_code_and_the_loft(self):
        bad = feature("Bad", "Part::Loft", [square("A", 0, 20), square("B", 30, 1e-6), square("C", 60, 20)])
        error = loft_precheck.feature_error(bad, loft_precheck.fault(bad), "CAD.SKETCH.GEOMETRY.REPLACE")
        self.assertEqual((error.domain_code, error.object, error.detail), ("LOFT_SECTION_DEGENERATE", "Bad",
                                                                           {"station": 1}))
        self.assertIn("CAD.SKETCH.GEOMETRY.REPLACE: loft Bad", str(error))

    def test_inspection_marks_the_loft_and_its_users_invalid(self):
        from foamcad.agent import inspection  # noqa: PLC0415

        bad = feature("Bad", "Part::Loft", [square("A", 0, 20), square("B", 30, 1e-6), square("C", 60, 20)])
        cut = types.SimpleNamespace(Name="Cut", TypeId="Part::Cut", OutListRecursive=[bad])
        doc = types.SimpleNamespace(Objects=[bad, cut])
        found = inspection._loft_faults(doc)  # noqa: SLF001
        for obj in (bad, cut):
            entry = {"valid": True, "failed_checks": [], "geometry": {"valid": True}}
            inspection.mark_loft_fault(entry, obj, found)
            self.assertIs(entry["valid"], False)
            self.assertIs(entry["geometry"]["valid"], False)
            self.assertEqual(entry["failed_checks"], ["degenerate_loft"])
            self.assertEqual((entry["loft_fault"]["loft"], entry["loft_fault"]["code"]),
                             ("Bad", "LOFT_SECTION_DEGENERATE"))
        sound = {"valid": True, "failed_checks": [], "geometry": {"valid": True}}
        inspection.mark_loft_fault(sound, types.SimpleNamespace(Name="Box", OutListRecursive=[]), found)
        self.assertEqual(sound, {"valid": True, "failed_checks": [], "geometry": {"valid": True}})
        self.assertIn("degenerate_loft", inspection.CHECKS)


def ring(name, centre, normal, radius=5.0):
    """A round closed section with its centre and normal anywhere in space, as `describe` would report it."""
    n = loft_precheck._unit(normal)  # noqa: SLF001
    side = (0.0, 0.0, 1.0) if abs(n[2]) < 0.9 else (1.0, 0.0, 0.0)
    u = loft_precheck._unit(loft_precheck._cross(n, side))  # noqa: SLF001
    v = loft_precheck._cross(n, u)  # noqa: SLF001
    points = [tuple(centre[k] + radius * (math.cos(t) * u[k] + math.sin(t) * v[k]) for k in range(3))
              for t in (2 * math.pi * i / 48 for i in range(48))]
    return {"name": name, "vertex": False, "closed": True, "edge_lengths": [2 * math.pi * radius],
            "size": 2 * radius * math.sqrt(2), "centroid": tuple(centre), "normal": ring_normal(points),
            "ring": points, "start": points[0]}


def elbow(angles, bend=40.0, flip=()):
    """Round sections across a circular path of radius `bend` at `angles` (deg); `flip` reverses those normals."""
    sections = []
    for k, degrees in enumerate(angles):
        t = math.radians(degrees)
        sign = -1.0 if k in flip else 1.0
        sections.append(ring(f"E{k}", (bend * math.cos(t), bend * math.sin(t), 0.0),
                             (-sign * math.sin(t), sign * math.cos(t), 0.0)))
    return sections


class TestStationSpacingAlongThePath(unittest.TestCase):
    """BUG-2724: spacing is measured along the loft's path, so a turn of the path is not a spacing fault."""

    def failure(self, sections):
        return analyse(sections)[1]

    def test_elbows_of_any_turn_pass(self):
        for step in (30, 45, 60, 90, 120):
            for count in (2, 3, 4):
                if step * (count - 1) < 360:
                    self.assertIsNone(self.failure(elbow([step * k for k in range(count)])), (step, count))

    def test_the_way_a_section_faces_does_not_matter(self):
        for flip in ((0,), (1,), (2,), (0, 2), (0, 1, 2)):
            self.assertIsNone(self.failure(elbow([0, 90, 180], flip=flip)), flip)

    def test_an_elbow_reports_growing_offsets(self):
        offsets = [row["offset_mm"] for row in analyse(elbow([0, 90, 180]))[0]["sections"]]
        self.assertEqual(offsets[0], 0.0)
        self.assertTrue(0.0 < offsets[1] < offsets[2], offsets)

    def test_elbow_sections_out_of_order_are_refused_where_the_path_turns_back(self):
        failure = self.failure(elbow([0, 90, 45, 135]))
        self.assertEqual((failure[0], failure[3]), ("LOFT_STATION_SPACING", 2))
        self.assertIn("behind", failure[1])
        failure = self.failure(elbow([0, 45, 90, 60, 135]))
        self.assertEqual((failure[0], failure[3]), ("LOFT_STATION_SPACING", 3))

    def test_two_sections_at_one_place_on_an_elbow_are_refused(self):
        failure = self.failure(elbow([0, 90, 90, 180]))
        self.assertEqual((failure[0], failure[3]), ("LOFT_STATION_SPACING", 2))
        self.assertIn("same station", failure[1])

    def test_sections_side_by_side_in_one_plane_are_refused(self):
        failure = self.failure([ring("A", (0, 0, 0), (0, 0, 1)), ring("B", (20, 0, 0), (0, 0, 1)),
                                ring("C", (20, 0, 30), (0, 0, 1))])
        self.assertEqual((failure[0], failure[3]), ("LOFT_STATION_SPACING", 1))
        # ... also when they face opposite ways (a U-turn made of two sections is flat)
        failure = self.failure([ring("A", (0, 0, 0), (0, 0, 1)), ring("B", (20, 0, 0), (0, 0, -1))])
        self.assertEqual(failure[0], "LOFT_STATION_SPACING")

    def test_a_first_step_listed_backwards_is_still_refused(self):
        failure = self.failure([square("A", 30, 20), square("B", 0, 20), square("C", 20, 20), square("D", 50, 20)])
        self.assertEqual((failure[0], failure[3]), ("LOFT_STATION_SPACING", 2))
        offsets = [row["offset_mm"] for row in analyse([square("A", 0, 20), square("B", 30, 15),
                                                        square("C", 20, 10), square("D", 50, 10)])[0]["sections"]]
        self.assertEqual(offsets, [0.0, 30.0, 20.0, 50.0])

    def test_a_shifted_section_keeps_its_spacing_off_the_planes(self):
        shifted = dict(square("B", 30, 20), centroid=(15.0, 0.0, 30.0))
        report, failure = analyse([square("A", 0, 20), shifted, square("C", 60, 20)])
        self.assertIsNone(failure)
        self.assertEqual([row["offset_mm"] for row in report["sections"]], [0.0, 30.0, 60.0])

    def test_a_point_end_is_measured_off_its_neighbour(self):
        self.assertIsNone(self.failure([*elbow([0, 90]), dict(point("P", 0), centroid=(-40.0, 0.0, 0.0))]))
        failure = self.failure([square("A", 0, 20), dict(point("P", 0), centroid=(40.0, 0.0, 0.0))])
        self.assertEqual(failure[0], "LOFT_STATION_SPACING")


def curve(name, length=100.0, crossing=False):
    return {"name": name, "length": length, "crossing": crossing}


class TestGuidedLofts(unittest.TestCase):
    """BUG-2726: the pre-check of a guided loft (a Gordon surface through open sections and guides)."""

    def test_a_sound_network_passes(self):
        self.assertIsNone(loft_precheck.analyse_guided([curve("S0"), curve("S1"), curve("S2")],
                                                       [curve("G0"), curve("G1")], [("section", 0, 1, 40.0)]))

    def test_a_curve_of_no_size(self):
        failure = loft_precheck.analyse_guided([curve("S0", 200), curve("S1", 1e-4), curve("S2", 200)],
                                               [curve("G0"), curve("G1")], [])
        self.assertEqual((failure[0], failure[3]), ("LOFT_SECTION_DEGENERATE", 1))
        self.assertIn("section S1", failure[1])
        failure = loft_precheck.analyse_guided([curve("S0"), curve("S1")], [curve("G0", 0.0), curve("G1")], [])
        self.assertEqual((failure[0], failure[3]), ("LOFT_SECTION_DEGENERATE", 0))
        self.assertIn("guide G0", failure[1])
        # a short section next to long ones is not one of no size
        self.assertIsNone(loft_precheck.analyse_guided([curve("S0", 200), curve("S1", 0.5)],
                                                       [curve("G0"), curve("G1")], []))

    def test_a_curve_that_crosses_itself(self):
        failure = loft_precheck.analyse_guided([curve("S0"), curve("S1", crossing=True)], [curve("G0"), curve("G1")],
                                               [])
        self.assertEqual((failure[0], failure[3]), ("LOFT_SECTION_SELF_INTERSECTING", 1))

    def test_curves_of_one_family_that_touch_or_cross(self):
        sections, guides = [curve("S0", 200), curve("S1", 200), curve("S2", 200)], [curve("G0"), curve("G1")]
        failure = loft_precheck.analyse_guided(sections, guides, [("section", 0, 1, 0.0)])
        self.assertEqual((failure[0], failure[3]), ("LOFT_STATION_SPACING", 1))
        self.assertIn("sections S0 and S1", failure[1])
        failure = loft_precheck.analyse_guided(sections, guides, [("guide", 0, 1, 1e-5)])
        self.assertEqual(failure[0], "LOFT_STATION_SPACING")
        self.assertIn("guides G0 and G1", failure[1])
        self.assertIsNone(loft_precheck.analyse_guided(sections, guides, [("section", 0, 1, 1e-3)]))

    def test_segment_gap(self):
        gap = loft_precheck._segment_gap  # noqa: SLF001
        self.assertAlmostEqual(gap((0, 0, 0), (10, 0, 0), (5, -5, 3), (5, 5, 3)), 3.0)  # skew, crossing in plan
        self.assertAlmostEqual(gap((0, 0, 0), (10, 0, 0), (12, 0, 0), (20, 0, 0)), 2.0)  # in line, apart
        self.assertAlmostEqual(gap((0, 0, 0), (10, 0, 0), (0, 4, 0), (10, 4, 0)), 4.0)  # parallel
        self.assertAlmostEqual(gap((0, 0, 0), (10, 0, 0), (5, -5, 0), (5, 5, 0)), 0.0)  # crossing
        self.assertAlmostEqual(gap((1, 1, 1), (1, 1, 1), (4, 5, 1), (4, 5, 1)), 5.0)  # two points

    def test_near_contacts_finds_a_loop_and_not_a_bend(self):
        def sampled(fn, count=48):
            return [fn(k / count) for k in range(count + 1)]

        wave = sampled(lambda t: (200 * t, 0.0, 20 * math.sin(6 * t)))
        self.assertEqual(loft_precheck.near_contacts(wave), [])
        hairpin = sampled(lambda t: (50 * math.cos(math.pi * t), 50 * math.sin(math.pi * t), 0.0))
        self.assertEqual(loft_precheck.near_contacts(hairpin), [])
        loop = sampled(lambda t: (200 * t + 80 * math.sin(2 * math.pi * t), 0.0, 40 * math.cos(2 * math.pi * t)))
        contacts = loft_precheck.near_contacts(loop)
        self.assertTrue(contacts)
        self.assertTrue(all(j - i > 1 for i, j in contacts))


class Shape:
    """A kernel shape double: equal to itself only, as a rebuilt shape is a new one."""

    def __init__(self):
        self.Orientation, self.Matrix, self.Solids = "Forward", 1, []

    def isNull(self):
        return False

    def isEqual(self, other):
        return other is self

    def isPartner(self, other):
        return other is self


def owned(descriptor):
    """A section object double: `describe` (patched) returns its `.descriptor`."""
    return types.SimpleNamespace(Name=descriptor["name"], Shape=Shape(), descriptor=descriptor)


class TestVerdictsAreKept(unittest.TestCase):
    """BUG-2725: a loft's verdict is reached once and reused until a section it is read from changes."""

    def setUp(self):
        self.described = []

        def describe(section):
            self.described.append(section.Name)
            return section.descriptor

        patcher = mock.patch.object(loft_precheck, "describe", side_effect=describe)
        patcher.start()
        self.addCleanup(patcher.stop)
        loft_precheck._VERDICTS.clear()  # noqa: SLF001
        self.addCleanup(loft_precheck._VERDICTS.clear)  # noqa: SLF001
        self.doc = types.SimpleNamespace(Name="Doc")

    def loft(self, name, sections, closed=False):
        obj = feature(name, "Part::Loft", sections, closed=closed)
        obj.Document = self.doc
        return obj

    def test_a_second_ask_reads_nothing(self):
        bad = self.loft("Bad", [owned(square("A", 0, 20)), owned(square("B", 30, 1e-6)), owned(square("C", 60, 20))])
        good = self.loft("Good", [owned(square("D", 0, 20)), owned(square("E", 30, 15))])
        first = loft_precheck.faults([bad, good])
        self.assertEqual(sorted(self.described), ["A", "B", "C", "D", "E"])
        self.described.clear()
        self.assertEqual(loft_precheck.faults([bad, good]), first)
        self.assertEqual(loft_precheck.fault(bad)["code"], "LOFT_SECTION_DEGENERATE")
        self.assertIsNone(loft_precheck.fault(good))
        self.assertEqual(self.described, [])

    def test_a_kept_verdict_is_a_copy(self):
        bad = self.loft("Bad", [owned(square("A", 0, 20)), owned(square("B", 30, 1e-6))])
        loft_precheck.fault(bad)["code"] = "changed by the caller"
        self.assertEqual(loft_precheck.fault(bad)["code"], "LOFT_SECTION_DEGENERATE")

    def test_a_changed_section_is_read_again_and_only_its_loft(self):
        middle = owned(square("B", 30, 15))
        one = self.loft("One", [owned(square("A", 0, 20)), middle, owned(square("C", 60, 20))])
        two = self.loft("Two", [owned(square("D", 0, 20)), owned(square("E", 30, 15))])
        self.assertEqual(loft_precheck.faults([one, two]), {})
        self.described.clear()
        middle.Shape, middle.descriptor = Shape(), square("B", 30, 1e-6)  # the section was rebuilt with no size
        self.assertEqual(list(loft_precheck.faults([one, two])), ["One"])
        self.assertEqual(sorted(self.described), ["A", "B", "C"])
        self.described.clear()
        middle.Shape, middle.descriptor = Shape(), square("B", 30, 15)
        self.assertEqual(loft_precheck.faults([one, two]), {})
        self.assertEqual(sorted(self.described), ["A", "B", "C"])

    def test_other_sections_or_another_closed_flag_are_read_again(self):
        a, b, c = owned(square("A", 0, 20)), owned(square("B", 30, 20)), owned(square("C", 10, 20))
        loft = self.loft("Loft", [a, b, c])
        self.assertEqual(loft_precheck.fault(loft)["code"], "LOFT_STATION_SPACING")
        loft.Closed = True
        self.assertIsNone(loft_precheck.fault(loft))
        loft.Closed, loft.Sections = False, [a, c, b]
        self.assertIsNone(loft_precheck.fault(loft))
        self.assertEqual(len(self.described), 9)

    def test_lofts_of_the_same_name_in_two_documents_do_not_share_a_verdict(self):
        bad = self.loft("Loft", [owned(square("A", 0, 20)), owned(square("B", 30, 1e-6))])
        good = self.loft("Loft", [owned(square("A", 0, 20)), owned(square("B", 30, 15))])
        good.Document = types.SimpleNamespace(Name="Other")
        self.assertIsNotNone(loft_precheck.fault(bad))
        self.assertIsNone(loft_precheck.fault(good))
        self.assertIsNotNone(loft_precheck.fault(bad))

    def test_the_store_is_bounded(self):
        with mock.patch.object(loft_precheck, "_VERDICT_LIMIT", 4):
            for k in range(10):
                loft_precheck.fault(self.loft(f"L{k}", [owned(square("A", 0, 20)), owned(square("B", 30, 15))]))
        self.assertLessEqual(len(loft_precheck._VERDICTS), 4)  # noqa: SLF001

    def test_a_guided_loft_is_judged_and_kept_too(self):
        class NetworkSurfaceFeature:
            pass

        curves = [types.SimpleNamespace(Name=n, Shape=Shape(), InListRecursive=[]) for n in ("S0", "S1", "G0", "G1")]
        guided = types.SimpleNamespace(Name="Guided", TypeId="Part::FeaturePython", Proxy=NetworkSurfaceFeature(),
                                       Document=self.doc, Profiles=[(curves[0], ["Edge1"]), (curves[1], ["Edge1"])],
                                       Guides=[(curves[2], ["Edge1"]), (curves[3], ["Edge1"])],
                                       OutListRecursive=curves, InListRecursive=[])
        plain = types.SimpleNamespace(Name="Plain", TypeId="Part::FeaturePython", Proxy=object())
        verdicts = [("LOFT_STATION_SPACING", "sections S0 and S1 touch", "move one", 1)]
        with mock.patch.object(loft_precheck, "_guided_failure", side_effect=lambda obj: verdicts[0]) as judged:
            self.assertTrue(loft_precheck.is_loft(guided))
            self.assertFalse(loft_precheck.is_loft(plain))
            self.assertEqual(loft_precheck.faults([guided, plain])["Guided"]["code"], "LOFT_STATION_SPACING")
            self.assertEqual(loft_precheck.fault(guided)["station"], 1)
            self.assertEqual(judged.call_count, 1)
            self.assertEqual([o.Name for o in loft_precheck.lofts_using(curves[0])], [])
            curves[0].InListRecursive = [guided]
            self.assertEqual([o.Name for o in loft_precheck.lofts_using(curves[0])], ["Guided"])
            curves[1].Shape = Shape()  # a section was redrawn clear of its neighbour
            verdicts[0] = None
            self.assertIsNone(loft_precheck.fault(guided))
            self.assertEqual(judged.call_count, 2)
        doc = types.SimpleNamespace(Objects=[guided, plain, *curves])
        self.assertEqual([o.Name for o in loft_precheck.features(doc)], ["Guided"])


def corners(section, order=(0, 1, 2, 3)):
    """Four points of a section's outline, a quarter apart, in `order`."""
    ring = section["ring"]
    return [ring[len(ring) * k // 4 + len(ring) // 8] for k in order]


def rails(sections, orders, cut=4):
    """The rails of a loft built through `sections`: rail i runs through corner ``orders[k][i]`` of section k.
    Each is ``(start, end, points)`` as `fold` reads them, with `cut` points per span."""
    met = [corners(s, order) for s, order in zip(sections, orders)]
    pieces = []
    for i in range(4):
        through = [m[i] for m in met]
        line = [through[0]]
        for a, b in zip(through, through[1:]):
            line.extend(tuple(a[k] + (b[k] - a[k]) * t / cut for k in range(3)) for t in range(1, cut + 1))
        pieces.append((line[0], line[-1], lambda line=line: list(line)))
    return pieces


class TestBuiltLoftFold(unittest.TestCase):
    """BUG-2728: a built loft whose surface joins one section's outline to the next in the opposite direction."""

    AS_DRAWN, REVERSED = (0, 1, 2, 3), (3, 2, 1, 0)

    def test_a_loft_joined_the_same_way_round_is_not_folded(self):
        straight = [square("A", 0, 20), square("B", 30, 15), square("C", 60, 10)]
        self.assertIsNone(loft_precheck.fold(straight, rails(straight, [self.AS_DRAWN] * 3)))
        for step in (60, 70, 90, 120):
            bend = elbow([0, step, 2 * step])
            self.assertIsNone(loft_precheck.fold(bend, rails(bend, [self.AS_DRAWN] * 3)), step)

    def test_a_turned_start_is_a_twist_not_a_fold(self):
        straight = [square("A", 0, 20), square("B", 30, 20), square("C", 60, 20)]
        self.assertIsNone(loft_precheck.fold(straight, rails(straight, [self.AS_DRAWN, (1, 2, 3, 0), (2, 3, 0, 1)])))

    def test_a_section_joined_the_other_way_round_is_the_fold(self):
        straight = [square("A", 0, 20), square("B", 30, 20), square("C", 60, 20)]
        self.assertEqual(loft_precheck.fold(straight, rails(straight, [self.AS_DRAWN, self.AS_DRAWN, self.REVERSED])),
                         2)
        self.assertEqual(loft_precheck.fold(straight, rails(straight, [self.AS_DRAWN, self.REVERSED, self.AS_DRAWN])),
                         1)
        for step in (70, 90):
            bend = elbow([0, step, 2 * step, 3 * step])
            orders = [self.AS_DRAWN, self.REVERSED, self.REVERSED, self.AS_DRAWN]  # what OpenCascade built at 4 x 90
            self.assertEqual(loft_precheck.fold(bend, rails(bend, orders)), 1, step)

    def test_a_section_drawn_the_other_way_but_joined_right_is_not_folded(self):
        straight = [square("A", 0, 20), square("B", 30, 20), square("C", 60, 20)]
        straight[1] = dict(straight[1], ring=straight[1]["ring"][::-1], normal=(0.0, 0.0, -1.0))
        # the middle outline runs the other way; the surface still joins the corners that face each other
        self.assertIsNone(loft_precheck.fold(straight, rails(straight, [self.AS_DRAWN, (2, 1, 0, 3), self.AS_DRAWN])))

    def test_rails_read_from_either_end_and_per_span(self):
        straight = [square("A", 0, 20), square("B", 30, 20), square("C", 60, 20)]
        pieces = rails(straight, [self.AS_DRAWN, self.AS_DRAWN, self.REVERSED])
        backwards = [(end, start, lambda points=points: points()[::-1]) for start, end, points in pieces]
        self.assertEqual(loft_precheck.fold(straight, backwards), 2)
        # a ruled loft has one set of rails per span: the fold is in the span whose ends disagree
        spans = rails(straight[:2], [self.AS_DRAWN] * 2) + rails(straight[1:], [self.AS_DRAWN, self.REVERSED])
        self.assertEqual(loft_precheck.fold(straight, spans), 2)
        self.assertIsNone(loft_precheck.fold(straight, rails(straight[:2], [self.AS_DRAWN] * 2)
                                             + rails(straight[1:], [self.AS_DRAWN] * 2)))

    def test_what_is_not_judged(self):
        straight = [square("A", 0, 20), square("B", 30, 20), square("C", 60, 20)]
        folded = rails(straight, [self.AS_DRAWN, self.AS_DRAWN, self.REVERSED])
        self.assertIsNone(loft_precheck.fold(straight, folded[:2]))  # fewer than three rails
        self.assertIsNone(loft_precheck.fold(straight, []))
        outline = corners(straight[0])  # the edges of a section itself are not rails
        self.assertIsNone(loft_precheck.fold(straight, [(a, b, lambda a=a, b=b: [a, b])
                                                        for a, b in zip(outline, outline[1:] + outline[:1])]))
        apex = [square("A", 0, 20), point("P", 40)]  # rails that meet in a point end
        self.assertIsNone(loft_precheck.fold(apex, [(c, (0.0, 0.0, 40.0), lambda c=c: [c, (0.0, 0.0, 40.0)])
                                                    for c in corners(apex[0])]))

    def test_station_of(self):
        sections = [square("A", 0, 20), square("B", 30, 20), point("P", 60)]
        find = loft_precheck._station_of  # noqa: SLF001
        self.assertEqual(find((10.0, 10.0, 0.0), sections), 0)
        self.assertEqual(find((10.0, -10.0, 30.0), sections), 1)
        self.assertEqual(find((0.0, 0.0, 60.0), sections), 2)
        self.assertIsNone(find((10.0, 10.0, 15.0), sections))
        self.assertIsNone(find((500.0, 0.0, 0.0), sections))  # in the plane, far outside the section


class TestBuiltLoftVerdict(unittest.TestCase):
    """BUG-2728: the fold is read off the loft's own shape, and the verdict follows that shape (BUG-2725)."""

    def setUp(self):
        patcher = mock.patch.object(loft_precheck, "describe", side_effect=lambda section: section.descriptor)
        patcher.start()
        self.addCleanup(patcher.stop)
        loft_precheck._VERDICTS.clear()  # noqa: SLF001
        self.addCleanup(loft_precheck._VERDICTS.clear)  # noqa: SLF001

    def test_a_folded_loft_is_wrong_until_it_is_built_again(self):
        loft = feature("Loft", "Part::Loft", [owned(square("A", 0, 20)), owned(square("B", 30, 20))])
        loft.Document, loft.Shape = types.SimpleNamespace(Name="Doc"), Shape()
        verdict = [("LOFT_FAILED", "the loft is folded through itself at section B (station 1)", "hint", 1)]
        with mock.patch.object(loft_precheck, "built_fold", side_effect=lambda obj, sections: verdict[0]) as read:
            self.assertEqual(loft_precheck.fault(loft)["code"], "LOFT_FAILED")
            self.assertEqual(loft_precheck.faults([loft])["Loft"]["station"], 1)
            self.assertEqual(read.call_count, 1)
            self.assertEqual([s["name"] for s in read.call_args[0][1]], ["A", "B"])
            loft.Shape, verdict[0] = Shape(), None  # rebuilt with the compatibility step off
            self.assertIsNone(loft_precheck.fault(loft))
            self.assertIsNone(loft_precheck.fault(loft))
            self.assertEqual(read.call_count, 2)

    def test_wrong_sections_are_reported_before_the_built_shape_is_read(self):
        loft = feature("Loft", "Part::Loft", [owned(square("A", 0, 20)), owned(square("B", 30, 1e-6))])
        with mock.patch.object(loft_precheck, "built_fold") as read:
            self.assertEqual(loft_precheck.fault(loft)["code"], "LOFT_SECTION_DEGENERATE")
            read.assert_not_called()

    def test_a_loft_with_no_shape_or_closed_on_itself_is_not_read(self):
        sections = [square("A", 0, 20), square("B", 30, 20)]
        self.assertIsNone(loft_precheck.built_fold(feature("Loft", "Part::Loft", []), sections))
        null = types.SimpleNamespace(isNull=lambda: True)
        self.assertIsNone(loft_precheck.built_fold(types.SimpleNamespace(Closed=False, Shape=null), sections))
        closed = types.SimpleNamespace(Closed=True, Shape=types.SimpleNamespace(isNull=lambda: False, Edges=[]))
        self.assertIsNone(loft_precheck.built_fold(closed, sections))

    def test_the_fold_is_read_off_the_edges_of_the_built_shape(self):
        sections = [square("A", 0, 20), square("B", 30, 20), square("C", 60, 20)]

        def edge(start, end, points):
            class Edge:
                Vertexes = [types.SimpleNamespace(Point=start), types.SimpleNamespace(Point=end)]

                @staticmethod
                def discretize(Number):  # noqa: N803 - the kernel's keyword
                    return points()[::-1]  # the kernel may hand the points back from the other end

            return Edge()

        for orders, station in (([(0, 1, 2, 3)] * 3, None), ([(0, 1, 2, 3), (0, 1, 2, 3), (3, 2, 1, 0)], 2)):
            edges = [edge(*piece) for piece in rails(sections, orders)]
            shape = types.SimpleNamespace(isNull=lambda: False, Edges=edges)
            failure = loft_precheck.built_fold(types.SimpleNamespace(Closed=False, Shape=shape), sections)
            if station is None:
                self.assertIsNone(failure)
            else:
                self.assertEqual((failure[0], failure[3]), ("LOFT_FAILED", station))
                self.assertIn("section C (station 2)", failure[1])


if __name__ == "__main__":
    unittest.main()
