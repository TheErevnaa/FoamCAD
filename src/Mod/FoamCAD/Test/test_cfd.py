# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fluid-domain sizing (FC6, §11).

Why this file is adversarial rather than illustrative: an under-sized or
mis-oriented enclosure produces geometry that is *valid*. It meshes, it solves,
it returns a drag number. Nothing downstream complains, because nothing
downstream can tell that the outlet was placed inside the wake. The geometry
kernel cannot catch this class of mistake and neither can a reviewer looking at
a picture, so the arithmetic is where it has to be caught.

The orientation tests are the ones to read. `upstream` must land on the face the
fluid enters through, and with `flow_axis="-x"` that is the +X face. Getting it
backwards puts the short clearance behind the body and the long one in front of
it -- a case that runs, and lies.

Runs without FoamCAD: this module is pure arithmetic.
"""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cfd.domain import (  # noqa: E402
    Bounds,
    DomainError,
    Margins,
    box_enclosure,
    box_overlap,
    custom_enclosure,
    cylinder_enclosure,
    overset_bounds,
    padded_box,
    parse_axis,
    sphere_enclosure,
)

#: A 1000 x 400 x 200 mm body sitting at the origin corner -- an Ahmed-body
#: sort of shape, the §20.3 corpus's external-aero archetype.
BODY = Bounds(xmin=0.0, ymin=-200.0, zmin=0.0, xmax=1000.0, ymax=200.0, zmax=200.0)

#: The §3 corpus case's numbers.
WIND_TUNNEL = Margins(upstream=2000.0, downstream=6000.0, side=1500.0, top=1500.0)


class TestAxes(unittest.TestCase):
    def test_signed_axes(self):
        self.assertEqual(parse_axis("+x"), (0, 1.0))
        self.assertEqual(parse_axis("-z"), (2, -1.0))

    def test_a_bare_axis_is_positive(self):
        self.assertEqual(parse_axis("y"), (1, 1.0))

    def test_case_and_space_are_tolerated(self):
        self.assertEqual(parse_axis(" +X "), (0, 1.0))

    def test_an_unknown_axis_is_refused(self):
        with self.assertRaises(DomainError):
            parse_axis("+w")

    def test_an_empty_axis_is_refused(self):
        with self.assertRaises(DomainError):
            parse_axis("")


class TestBounds(unittest.TestCase):
    def test_lengths(self):
        self.assertEqual(BODY.lengths, (1000.0, 400.0, 200.0))

    def test_centre(self):
        self.assertEqual(BODY.centre, (500.0, 0.0, 100.0))

    def test_inverted_bounds_are_refused(self):
        with self.assertRaises(DomainError):
            Bounds(xmin=10.0, ymin=0.0, zmin=0.0, xmax=0.0, ymax=1.0, zmax=1.0)

    def test_a_flat_model_is_not_an_error(self):
        """A baffle is legitimately zero-thickness (§11)."""
        plate = Bounds(0.0, 0.0, 0.0, 100.0, 100.0, 0.0)
        self.assertTrue(plate.is_degenerate)

    def test_it_adapts_a_foamcad_boundbox_without_importing_one(self):
        class FakeBoundBox:
            XMin, YMin, ZMin, XMax, YMax, ZMax = 0, 0, 0, 2, 4, 6

        self.assertEqual(Bounds.of(FakeBoundBox()).lengths, (2.0, 4.0, 6.0))


class TestMargins(unittest.TestCase):
    def test_a_negative_margin_is_refused(self):
        """A negative clearance puts the boundary inside the model."""
        with self.assertRaises(DomainError):
            Margins(upstream=-1.0)

    def test_uniform(self):
        self.assertEqual(Margins.uniform(5.0).side, 5.0)
        self.assertEqual(Margins.uniform(5.0).downstream, 5.0)


class TestPaddedBox(unittest.TestCase):
    """IB-13: one clearance per box face, so the two sides can differ."""

    def test_each_face_gets_its_own_clearance(self):
        box = padded_box(BODY, {"-x": 100.0, "+x": 300.0, "-y": 0.0, "+y": 50.0, "+z": 20.0})
        self.assertEqual((box.xmin, box.xmax), (-100.0, 1300.0))
        self.assertEqual((box.ymin, box.ymax), (-200.0, 250.0))
        self.assertEqual((box.zmin, box.zmax), (0.0, 220.0))

    def test_unknown_face_is_refused(self):
        with self.assertRaises(DomainError):
            padded_box(BODY, {"+w": 1.0})

    def test_negative_padding_is_refused(self):
        with self.assertRaises(DomainError):
            padded_box(BODY, {"-y": -1.0})

    def test_a_flat_model_needs_padding_on_its_flat_axis(self):
        flat = Bounds(xmin=0.0, ymin=0.0, zmin=0.0, xmax=10.0, ymax=10.0, zmax=0.0)
        with self.assertRaises(DomainError):
            padded_box(flat, {"-x": 5.0})
        self.assertEqual(padded_box(flat, {"+z": 5.0}).zmax, 5.0)


class TestBoxEnclosureOrientation(unittest.TestCase):
    """The mistake that produces a confidently wrong drag number."""

    def test_upstream_is_where_the_fluid_enters(self):
        box = box_enclosure(BODY, WIND_TUNNEL, flow_axis="+x")
        # Fluid travels +x, so it enters at -X: upstream clearance goes there.
        self.assertEqual(box.xmin, 0.0 - 2000.0)
        self.assertEqual(box.xmax, 1000.0 + 6000.0)

    def test_reversing_the_flow_reverses_upstream(self):
        """With -x flow the fluid enters at +X. If this ever returns the same
        box as +x, the margins are being applied to axes rather than to the
        flow, and every reversed case is silently wrong."""
        box = box_enclosure(BODY, WIND_TUNNEL, flow_axis="-x")
        self.assertEqual(box.xmax, 1000.0 + 2000.0)
        self.assertEqual(box.xmin, 0.0 - 6000.0)

    def test_the_long_margin_is_behind_the_body(self):
        """The property that matters, stated directly: whichever way the flow
        points, the downstream side is the roomy one."""
        for axis, downstream_edge in (("+x", "xmax"), ("-x", "xmin")):
            box = box_enclosure(BODY, WIND_TUNNEL, flow_axis=axis)
            wake = abs(getattr(box, downstream_edge) - getattr(BODY, downstream_edge))
            self.assertEqual(wake, 6000.0, f"flow {axis}")

    def test_flow_along_y(self):
        box = box_enclosure(BODY, WIND_TUNNEL, flow_axis="+y", up_axis="+z")
        self.assertEqual(box.ymin, -200.0 - 2000.0)
        self.assertEqual(box.ymax, 200.0 + 6000.0)
        # x is now the side axis
        self.assertEqual(box.xmin, 0.0 - 1500.0)

    def test_top_follows_the_up_axis(self):
        box = box_enclosure(BODY, Margins(top=10.0, bottom=1.0), flow_axis="+x", up_axis="+z")
        self.assertEqual(box.zmax, 200.0 + 10.0)
        self.assertEqual(box.zmin, 0.0 - 1.0)

    def test_inverting_up_inverts_top_and_bottom(self):
        box = box_enclosure(BODY, Margins(top=10.0, bottom=1.0), flow_axis="+x", up_axis="-z")
        self.assertEqual(box.zmin, 0.0 - 10.0)
        self.assertEqual(box.zmax, 200.0 + 1.0)

    def test_flow_and_up_may_not_share_an_axis(self):
        """'top' and 'downstream' would name the same face."""
        with self.assertRaises(DomainError):
            box_enclosure(BODY, WIND_TUNNEL, flow_axis="+z", up_axis="-z")

    def test_side_clearance_is_symmetric(self):
        box = box_enclosure(BODY, WIND_TUNNEL, flow_axis="+x")
        self.assertEqual(box.ymin, -200.0 - 1500.0)
        self.assertEqual(box.ymax, 200.0 + 1500.0)


class TestBoxEnclosureDegenerate(unittest.TestCase):
    def test_a_flat_model_with_clearance_gives_a_solid_box(self):
        plate = Bounds(0.0, 0.0, 0.0, 100.0, 100.0, 0.0)
        box = box_enclosure(plate, Margins.uniform(50.0), flow_axis="+x", up_axis="+z")
        self.assertEqual(box.lengths[2], 100.0)

    def test_a_flat_model_with_no_clearance_on_the_flat_axis_is_refused(self):
        """The enclosure would be zero-thickness. That is not a domain, and a
        kernel will happily build it."""
        plate = Bounds(0.0, 0.0, 0.0, 100.0, 100.0, 0.0)
        with self.assertRaises(DomainError) as caught:
            box_enclosure(plate, Margins(upstream=10.0, downstream=10.0, side=10.0))
        self.assertIn("flat on z", str(caught.exception))

    def test_zero_margins_around_a_solid_model_are_allowed(self):
        """Degenerate is about the *result*. A tight box is legal, if odd."""
        box = box_enclosure(BODY, Margins())
        self.assertEqual(box.lengths, BODY.lengths)


class TestCylinderEnclosure(unittest.TestCase):
    def test_radius_covers_the_bounding_box_corner(self):
        """Sizing on half-width would leave the box's corners outside the tube
        and the obstacle poking through the far field."""
        cylinder = cylinder_enclosure(BODY, Margins(side=100.0), flow_axis="+x")
        corner = math.sqrt(200.0**2 + 100.0**2)  # half of 400 x 200
        self.assertAlmostEqual(cylinder.radius, corner + 100.0)

    def test_length_spans_upstream_and_downstream(self):
        cylinder = cylinder_enclosure(BODY, WIND_TUNNEL, flow_axis="+x")
        self.assertEqual(cylinder.length, 1000.0 + 2000.0 + 6000.0)

    def test_the_base_sits_at_the_upstream_face(self):
        cylinder = cylinder_enclosure(BODY, WIND_TUNNEL, flow_axis="+x")
        self.assertAlmostEqual(cylinder.base[0], 0.0 - 2000.0)
        self.assertEqual(cylinder.axis, (1.0, 0.0, 0.0))

    def test_reversed_flow_puts_the_base_downstream_in_x_and_flips_the_axis(self):
        cylinder = cylinder_enclosure(BODY, WIND_TUNNEL, flow_axis="-x")
        self.assertAlmostEqual(cylinder.base[0], 1000.0 + 2000.0)
        self.assertEqual(cylinder.axis, (-1.0, 0.0, 0.0))

    def test_a_line_along_the_flow_with_no_side_clearance_is_refused(self):
        line = Bounds(0.0, 0.0, 0.0, 100.0, 0.0, 0.0)
        with self.assertRaises(DomainError):
            cylinder_enclosure(line, Margins(upstream=1.0), flow_axis="+x")


class TestSphereEnclosure(unittest.TestCase):
    def test_radius_is_the_circumscribing_radius_plus_clearance(self):
        sphere = sphere_enclosure(BODY, clearance=100.0)
        self.assertAlmostEqual(sphere.radius, BODY.diagonal / 2.0 + 100.0)

    def test_it_is_centred_on_the_model(self):
        self.assertEqual(sphere_enclosure(BODY, clearance=1.0).centre, BODY.centre)

    def test_an_explicit_radius_is_honoured(self):
        sphere = sphere_enclosure(BODY, radius=9000.0)
        self.assertEqual(sphere.radius, 9000.0)

    def test_a_radius_that_does_not_contain_the_model_is_refused(self):
        """The obstacle would protrude through its own far field — geometry the
        kernel builds without complaint."""
        with self.assertRaises(DomainError) as caught:
            sphere_enclosure(BODY, radius=10.0)
        self.assertIn("does not contain the model", str(caught.exception))

    def test_a_negative_radius_is_refused(self):
        with self.assertRaises(DomainError):
            sphere_enclosure(BODY, radius=-1.0)

    def test_a_point_model_with_no_clearance_is_refused(self):
        point = Bounds(0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        with self.assertRaises(DomainError):
            sphere_enclosure(point, clearance=0.0)


class TestCustomEnclosure(unittest.TestCase):
    """CFD.ENCLOSURE.CUSTOM's containment arithmetic.

    The other three enclosures cannot fail to contain the model -- they are
    built outwards from it. This one is told where its walls are, so a body
    outside them is the failure mode, and it is a silent one: the kernel builds
    it, the mesher meshes it, and the obstacle simply protrudes through its own
    far field. Caught here, on six subtractions, or not at all.
    """

    def test_clearances_are_measured_to_each_wall(self):
        given = Bounds(-100.0, -300.0, -50.0, 1200.0, 300.0, 400.0)
        enclosure = custom_enclosure(BODY, given)
        self.assertEqual(
            enclosure.clearances,
            # BODY spans x 0..1000, y -200..200, z 0..200.
            {"xmin": 100.0, "xmax": 200.0, "ymin": 100.0,
             "ymax": 100.0, "zmin": 50.0, "zmax": 200.0},
        )

    def test_the_enclosure_keeps_the_bounds_it_was_given(self):
        given = Bounds(-100.0, -300.0, -50.0, 1200.0, 300.0, 400.0)
        self.assertEqual(custom_enclosure(BODY, given).bounds, given)

    def test_a_model_outside_the_walls_is_refused(self):
        """The mistake this operation exists to catch."""
        given = Bounds(50.0, -300.0, -50.0, 1200.0, 300.0, 400.0)
        with self.assertRaises(DomainError) as caught:
            custom_enclosure(BODY, given)
        self.assertIn("protrudes", str(caught.exception))

    def test_the_refusal_names_every_wall_the_model_crosses(self):
        """Naming one of three would send an analyst round the loop twice."""
        given = Bounds(50.0, -100.0, -50.0, 900.0, 300.0, 400.0)
        with self.assertRaises(DomainError) as caught:
            custom_enclosure(BODY, given)
        message = str(caught.exception)
        for wall in ("xmin", "xmax", "ymin"):
            self.assertIn(wall, message)

    def test_a_flush_wall_is_allowed_and_reported(self):
        """A car body on the ground plane is flush by design, not by mistake.

        Refusing it would forbid the two most ordinary external cases -- a
        ground plane and a symmetry plane. Not reporting it would let a
        far-field condition land on the model itself.
        """
        given = Bounds(-100.0, -300.0, 0.0, 1200.0, 300.0, 400.0)
        enclosure = custom_enclosure(BODY, given)
        self.assertEqual(enclosure.flush_walls, ("zmin",))

    def test_no_flush_wall_when_every_clearance_is_positive(self):
        given = Bounds(-100.0, -300.0, -50.0, 1200.0, 300.0, 400.0)
        self.assertEqual(custom_enclosure(BODY, given).flush_walls, ())

    def test_a_flat_enclosure_is_refused(self):
        """Its walls coincide: a zero-thickness 'domain' has no inside."""
        given = Bounds(-100.0, -300.0, 100.0, 1200.0, 300.0, 100.0)
        with self.assertRaises(DomainError):
            custom_enclosure(BODY, given)

    def test_volume_is_the_product_of_the_given_extents(self):
        given = Bounds(-18.0, -25.0, -9.0, 72.0, 45.0, 38.0)
        # 90 x 70 x 47, the corpus case custom_bounds_offset_walls.
        self.assertEqual(custom_enclosure(Bounds(0, 0, 0, 30, 20, 14), given)
                         .bounds.volume, 296100.0)


class TestBoxOverlap(unittest.TestCase):
    def test_overlapping_boxes_intersect_per_axis(self):
        a = Bounds(0.0, 0.0, 0.0, 10.0, 10.0, 10.0)
        b = Bounds(5.0, -5.0, 2.0, 20.0, 5.0, 8.0)
        self.assertEqual(box_overlap(a, b), Bounds(5.0, 0.0, 2.0, 10.0, 5.0, 8.0))

    def test_disjoint_boxes_do_not_overlap(self):
        a = Bounds(0.0, 0.0, 0.0, 10.0, 10.0, 10.0)
        b = Bounds(20.0, 0.0, 0.0, 30.0, 10.0, 10.0)
        self.assertIsNone(box_overlap(a, b))

    def test_boxes_meeting_on_a_face_do_not_overlap(self):
        """Zero volume is not an overlap.

        An overset region tangent to the background shares no cells with it, so
        a touching pair has nothing to interpolate through. Returning a flat
        `Bounds` here would make `overset_bounds` accept it.
        """
        a = Bounds(0.0, 0.0, 0.0, 10.0, 10.0, 10.0)
        b = Bounds(10.0, 0.0, 0.0, 20.0, 10.0, 10.0)
        self.assertIsNone(box_overlap(a, b))

    def test_overlap_is_symmetric(self):
        a = Bounds(0.0, 0.0, 0.0, 10.0, 10.0, 10.0)
        b = Bounds(5.0, -5.0, 2.0, 20.0, 5.0, 8.0)
        self.assertEqual(box_overlap(a, b), box_overlap(b, a))


#: The corpus's background domain, so these tests and corpus/cfd/overset are
#: arguing about the same geometry.
BACKGROUND = Bounds(0.0, 0.0, 0.0, 400.0, 300.0, 200.0)


class TestOversetRegion(unittest.TestCase):
    """CFD.OVERSET_REGION's overlap arithmetic (§17.5).

    The overlap is the operation's *purpose*, which is what separates this from
    a rotating zone: nothing is cut, and a region that shares volume with the
    background is correct rather than suspect. So what these tests pin down is
    the two things about the overlap that are findings -- none at all, and not
    enough of the region covered -- and that neither is confused with the other.
    """

    def test_the_region_is_the_body_grown_by_its_margins(self):
        body = Bounds(100.0, 100.0, 60.0, 140.0, 130.0, 80.0)
        margins = Margins(upstream=20.0, downstream=40.0, side=15.0,
                          top=10.0, bottom=12.0)
        overset = overset_bounds(body, margins, BACKGROUND)
        # corpus/cfd/overset/overset_contained_component: 100 x 60 x 42.
        self.assertEqual(overset.region, Bounds(80.0, 85.0, 48.0, 180.0, 145.0, 90.0))
        self.assertEqual(overset.region.volume, 252000.0)

    def test_a_contained_region_overlaps_entirely(self):
        body = Bounds(100.0, 100.0, 60.0, 140.0, 130.0, 80.0)
        overset = overset_bounds(
            body,
            Margins(upstream=20.0, downstream=40.0, side=15.0, top=10.0, bottom=12.0),
            BACKGROUND,
        )
        self.assertTrue(overset.is_contained)
        self.assertEqual(overset.outside_volume, 0.0)
        self.assertEqual(overset.overlap_fraction, 1.0)

    def test_a_protruding_region_reports_what_is_outside(self):
        """corpus/cfd/overset/overset_protruding_downstream, by hand.

        Region x runs 295..440 and the background stops at 400, so 105 of the
        145 mm is covered: 145*80*63 total, 105*80*63 overlapping.
        """
        body = Bounds(320.0, 120.0, 50.0, 380.0, 160.0, 80.0)
        overset = overset_bounds(
            body,
            Margins(upstream=25.0, downstream=60.0, side=20.0, top=15.0, bottom=18.0),
            BACKGROUND,
        )
        self.assertEqual(overset.region.volume, 730800.0)
        self.assertEqual(overset.overlap.volume, 529200.0)
        self.assertEqual(overset.outside_volume, 201600.0)
        self.assertFalse(overset.is_contained)

    def test_protruding_is_reported_not_refused(self):
        """A component grid may legitimately reach a domain boundary.

        §2.4 does not make FoamCAD the judge of that, so it is measured and
        handed over rather than decided -- the operation still returns.
        """
        body = Bounds(320.0, 120.0, 50.0, 380.0, 160.0, 80.0)
        overset = overset_bounds(
            body,
            Margins(upstream=25.0, downstream=60.0, side=20.0, top=15.0, bottom=18.0),
            BACKGROUND,
        )
        self.assertGreater(overset.overlap_fraction, 0.0)
        self.assertLess(overset.overlap_fraction, 1.0)

    def test_a_region_that_misses_the_background_is_refused(self):
        """No donor cells: there is nothing to interpolate from."""
        body = Bounds(500.0, 100.0, 60.0, 540.0, 130.0, 80.0)
        with self.assertRaises(DomainError) as caught:
            overset_bounds(
                body,
                Margins(upstream=20.0, downstream=30.0, side=15.0,
                        top=10.0, bottom=10.0),
                BACKGROUND,
            )
        self.assertIn("do not overlap", str(caught.exception))

    def test_a_region_merely_touching_the_background_is_refused(self):
        """Tangent is not overlapping -- zero shared volume, zero donors."""
        body = Bounds(410.0, 100.0, 60.0, 450.0, 130.0, 80.0)
        with self.assertRaises(DomainError):
            overset_bounds(body, Margins(upstream=10.0, side=5.0, top=5.0, bottom=5.0),
                           BACKGROUND)

    def test_the_flow_axis_decides_which_way_the_region_stretches(self):
        """The same margins on a reversed flow put the wake the other side.

        An overset grid sized with the wake in front of the body is the same
        class of mistake as an enclosure sized that way, and just as invisible.
        """
        body = Bounds(100.0, 100.0, 60.0, 140.0, 130.0, 80.0)
        margins = Margins(upstream=20.0, downstream=40.0, side=15.0,
                          top=10.0, bottom=12.0)
        forward = overset_bounds(body, margins, BACKGROUND, flow_axis="+x")
        reversed_ = overset_bounds(body, margins, BACKGROUND, flow_axis="-x")
        self.assertEqual(forward.region.xmin, 80.0)
        self.assertEqual(reversed_.region.xmin, 60.0)
        # Same total length, opposite ends: only the placement moved.
        self.assertEqual(forward.region.volume, reversed_.region.volume)

    def test_the_background_is_carried_through_unchanged(self):
        """Nothing is cut. The background this returns is the one given.

        §3.8's rule in its cheapest form: an operation that does not modify
        material must be able to hand back what it was given.
        """
        body = Bounds(100.0, 100.0, 60.0, 140.0, 130.0, 80.0)
        overset = overset_bounds(body, Margins.uniform(10.0), BACKGROUND)
        self.assertEqual(overset.background, BACKGROUND)
        self.assertEqual(overset.background.volume, BACKGROUND.volume)


class TestHandlerWiring(unittest.TestCase):
    """Names a handler calls must exist at module scope.

    CFD.EXTRACT_INTERNAL called `extract` and caught `ExtractionError`, and
    neither was imported: every governed extraction rolled back with a
    NameError, masked by a second NameError in the except clause. The engine
    worked (RG4 tested it directly); the *handler* was uninvocable, and no
    unit test noticed because none exercised the wiring. This one does.
    """

    def test_extract_internal_names_resolve(self):
        from foamcad.cfd import handlers, internal

        self.assertIs(handlers.extract, internal.extract)
        self.assertIs(handlers.ExtractionError, internal.ExtractionError)

    def test_every_registered_operation_has_a_callable_handler(self):
        """The same wiring bug, generalised.

        `CFD.EXTRACT_INTERNAL` was registered and uninvocable for as long as
        nobody called it through the Facade. Two more rows have since been
        registered; this asserts the mapping rather than trusting it.
        """
        from foamcad.cfd import handlers

        for operation_id, handler in handlers.HANDLERS.items():
            self.assertTrue(callable(handler), operation_id)

    def test_the_post_v1_rows_are_registered(self):
        """§3.10 in the direction it is usually read backwards.

        An unregistered operation reports as unavailable, which is honest. These
        two are registered, which is a claim -- and the claim is only allowed
        because corpus/cfd/external and corpus/cfd/overset certify them.
        """
        from foamcad.cfd import handlers

        self.assertIn("CFD.ENCLOSURE.CUSTOM", handlers.HANDLERS)
        self.assertIn("CFD.OVERSET_REGION", handlers.HANDLERS)



class TestLeakRefusal(unittest.TestCase):
    """BUG-021: a pairwise near-miss is not proof of a leak.

    Model 6 (spool/flange/gasket/flange/spool) was refused as "not closed"
    because the two flanges face each other 3 mm apart *outside* the D150
    gasket; the bore is sealed. The refusal must say the leak is a near-miss
    and name the test that can tell (seed=), and must not for a seed path.
    """

    def _refusal(self, *leaks):
        from types import SimpleNamespace

        from foamcad.cfd import handlers

        ctx = SimpleNamespace(command=SimpleNamespace(command_id="CFD.EXTRACT_INTERNAL"))
        result = SimpleNamespace(leaks=list(leaks), cavities=[], notes=[])
        with self.assertRaises(handlers.GeometryError) as caught:
            handlers._require_cavities(ctx, result)
        return str(caught.exception)

    def test_a_near_miss_names_the_seed_test(self):
        from foamcad.cfd.internal import Leak

        message = self._refusal(Leak(location=(-500.0, 0.0, 321.5), gap_mm=3.0, between=(2, 3)))
        self.assertIn("3.0000 mm", message)
        self.assertIn("near-miss", message)
        self.assertIn("seed=", message)

    def test_a_seed_path_is_a_leak_and_says_so(self):
        from foamcad.cfd.internal import Leak

        message = self._refusal(Leak(location=None, gap_mm=None, kind="seed_path", path=((0, 0, 0),)))
        self.assertIn("a passage", message)
        self.assertNotIn("seed=", message)



class TestWallShape(unittest.TestCase):
    """BUG-022: an assembly wall's geometry must not depend on what is shown.

    FoamCAD compounds an App::Part from its visible members only; isolating the
    fluid left model 6's `Pipeline` wall with no shape and its fluid "out of
    date". The wall is read from its members, visible or not, minus operands.
    """

    def test_an_assembly_wall_is_its_members_shown_or_not(self):
        from types import SimpleNamespace
        from unittest import mock

        from foamcad.cfd import handlers

        def kind(*types):
            return lambda name: name in types

        def body(label, visible=True):
            return SimpleNamespace(isDerivedFrom=kind(), InList=[], Visibility=visible,
                                   Shape=SimpleNamespace(isNull=lambda: False, Solids=[label]))

        spool, flange = body("spool", visible=False), body("flange")
        operand, cut = body("operand"), body("cut")
        cut_obj = SimpleNamespace(Base=operand)
        operand.InList = [cut_obj]
        joints = SimpleNamespace(isDerivedFrom=kind("App::DocumentObjectGroup"), Group=[
            SimpleNamespace(isDerivedFrom=kind(), InList=[], JointType="Fixed")])
        assembly = SimpleNamespace(isDerivedFrom=kind("App::Part"),
                                   Group=[joints, spool, flange, operand, cut],
                                   Shape=SimpleNamespace(isNull=lambda: True, Solids=[]))
        part = SimpleNamespace(makeCompound=lambda solids: ("compound", solids))
        with mock.patch.object(handlers, "_part", lambda: part), \
                mock.patch.object(handlers, "world_shape", lambda obj: obj.Shape):  # the stand-ins have no container
            self.assertEqual(handlers._wall_shape(assembly),
                             ("compound", ["spool", "flange", "cut"]))
            self.assertIs(handlers._wall_shape(flange), flange.Shape)


if __name__ == "__main__":
    unittest.main(verbosity=2)
