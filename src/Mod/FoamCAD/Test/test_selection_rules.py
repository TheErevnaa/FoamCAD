# SPDX-License-Identifier: LGPL-2.1-or-later
"""The §12.8 selection-rule engine.

§12.8 lists eighteen predicate families and adds two requirements that are
easy to state and easy to lose: a rule must be previewable, and it must report
how many entities it matches. §6.1 adds a third -- a saved selection must be
reinvokable after geometry changes -- and §3.6 a fourth: a rule is engineering
data, so it must survive a round trip through a project file unchanged.

The tests to read first are `TestSerialization.test_every_registered_predicate_round_trips`
and `TestLegacyContract`. The first is what stops a new predicate shipping
without persistence: it asserts against the live registry, so adding a
predicate and forgetting to serialize it fails here rather than at a customer
who reopens a project and finds a boundary renamed. The second pins the
published `DIRECT.SELECT.RULE` parameters to the behaviour they had before the
engine was replaced underneath them.

Runs without FoamCAD: predicates are pure functions of an `EntityInfo` record,
which is why they are shaped that way (see the module docstring in rules.py).
Geometry is exercised by direct_structure_corpus_check.py on a runtime.
"""

from __future__ import annotations

import dataclasses
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.direct.selection import FaceInfo  # noqa: E402
from foamcad.direct.selection import SelectionRule as LegacySelectionRule  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Quantity, Source  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    RegionTable,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
    new_revision_id,
    new_surface_region_id,
    new_volume_region_id,
)
from foamcad.semantic.names import NameTriple  # noqa: E402
from foamcad.semantic.rules import (  # noqa: E402
    FACE_EXTRACTION_FIELDS,
    EMPTY_CONTEXT,
    AdjacentToVolume,
    Always,
    And,
    AreaBetween,
    AreaEquals,
    AxisParallelTo,
    BoxSide,
    CentroidNear,
    CentroidWithin,
    ColorIs,
    ConnectedToRegion,
    CoplanarWith,
    CreatedByFeature,
    CreatedByOperation,
    DirectionMode,
    DistanceFromAxis,
    DistanceFromBody,
    DistanceFromPlane,
    DistanceFromPoint,
    EntityInfo,
    EntityKind,
    EntityTypeIs,
    HasFreeEdges,
    HasTag,
    IsInternal,
    IsOpening,
    LabelMatches,
    LayerIs,
    LengthBetween,
    LoopCountBetween,
    MemberOfRegion,
    NamedSelection,
    NormalDirectionIs,
    NormalParallelToAxis,
    Not,
    Or,
    ParentBodyIs,
    ParentComponentIs,
    RadiusBetween,
    RadiusEquals,
    ReferenceIn,
    RuleContext,
    RuleError,
    RuleLibrary,
    RuleMatch,
    SelectionMode,
    SelectionRuleDefinition,
    SurfaceTypeIs,
    TangentTo,
    entity_from_face_info,
    natural_key,
    parse_surface_type,
    predicate_from_dict,
    registered_predicates,
    unmatchable_predicates,
)


# ------------------------------------------------------------------ fixtures


def plane(
    index,
    normal=(0.0, 0.0, 1.0),
    centroid=(0.0, 0.0, 0.0),
    area=100.0,
    **kw,
):
    """A planar face. Defaults are a 100 mm2 patch facing +Z at the origin."""
    return EntityInfo(
        reference=f"Face{index}",
        kind=EntityKind.FACE,
        surface_type=SurfaceType.PLANE,
        area=area,
        centroid=centroid,
        normal=normal,
        **kw,
    )


def cylinder(index, radius=5.0, axis=(0.0, 0.0, 1.0), area=50.0, **kw):
    return EntityInfo(
        reference=f"Face{index}",
        kind=EntityKind.FACE,
        surface_type=SurfaceType.CYLINDER,
        area=area,
        radius=radius,
        axis=axis,
        **kw,
    )


def edge(index, length=10.0, **kw):
    return EntityInfo(
        reference=f"Edge{index}",
        kind=EntityKind.EDGE,
        surface_type=SurfaceType.OTHER,
        length=length,
        **kw,
    )


def box_faces():
    """The six faces of a 20 x 20 x 20 box centred on the origin.

    Every positional predicate in §12.8 needs a model with a known extent, and
    a symmetric box makes the expected answer arithmetic rather than a
    judgement call.
    """
    return [
        plane(1, normal=(-1, 0, 0), centroid=(-10, 0, 0), area=400.0),
        plane(2, normal=(1, 0, 0), centroid=(10, 0, 0), area=400.0),
        plane(3, normal=(0, -1, 0), centroid=(0, -10, 0), area=400.0),
        plane(4, normal=(0, 1, 0), centroid=(0, 10, 0), area=400.0),
        plane(5, normal=(0, 0, -1), centroid=(0, 0, -10), area=400.0),
        plane(6, normal=(0, 0, 1), centroid=(0, 0, 10), area=400.0),
    ]


class _Predicates(unittest.TestCase):
    """Shared assertion helpers: a predicate is a yes/no about one entity."""

    def assertMatches(self, predicate, entity, context=EMPTY_CONTEXT):
        self.assertTrue(
            predicate.matches(entity, context),
            f"{predicate.describe()} should match {entity.reference}",
        )

    def assertRejects(self, predicate, entity, context=EMPTY_CONTEXT):
        self.assertFalse(
            predicate.matches(entity, context),
            f"{predicate.describe()} should not match {entity.reference}",
        )


# ------------------------------------------------------------- vocabulary


class TestSurfaceVocabulary(unittest.TestCase):
    """§12.8's words, OCCT's class names, and the wire values are one enum."""

    def test_master_plan_spellings_resolve(self):
        for text, expected in [
            ("planar", SurfaceType.PLANE),
            ("cylindrical", SurfaceType.CYLINDER),
            ("conical", SurfaceType.CONE),
            ("spherical", SurfaceType.SPHERE),
            ("toroidal", SurfaceType.TORUS),
            ("NURBS", SurfaceType.BSPLINE),
        ]:
            with self.subTest(text=text):
                self.assertIs(parse_surface_type(text), expected)

    def test_occt_class_names_resolve(self):
        """`direct/handlers.face_info` reads `type(face.Surface).__name__`."""
        for text, expected in [
            ("Plane", SurfaceType.PLANE),
            ("Cylinder", SurfaceType.CYLINDER),
            ("Cone", SurfaceType.CONE),
            ("Sphere", SurfaceType.SPHERE),
            ("Toroid", SurfaceType.TORUS),
            ("BSplineSurface", SurfaceType.BSPLINE),
            ("SurfaceOfRevolution", SurfaceType.REVOLUTION),
        ]:
            with self.subTest(text=text):
                self.assertIs(parse_surface_type(text), expected)

    def test_a_misspelling_is_an_error_not_an_empty_selection(self):
        """A rule that matched nothing because of a typo would be diagnosed as
        a geometry problem, and the user would look in the wrong place."""
        with self.assertRaises(RuleError) as caught:
            parse_surface_type("cylinrical")
        self.assertIn("cylindrical", str(caught.exception))


# ------------------------------------------------------- identity and origin


class TestEntityType(_Predicates):
    """§12.8: entity type."""

    def test_matches_its_own_kind(self):
        self.assertMatches(EntityTypeIs(EntityKind.FACE), plane(1))
        self.assertRejects(EntityTypeIs(EntityKind.EDGE), plane(1))

    def test_any_matches_everything(self):
        self.assertMatches(EntityTypeIs(EntityKind.ANY), edge(1))

    def test_accepts_a_string(self):
        self.assertMatches(EntityTypeIs("edge"), edge(1))

    def test_unknown_kind_is_an_error(self):
        with self.assertRaises(RuleError):
            EntityTypeIs("frobnicator")


class TestParentage(_Predicates):
    """§12.8: parent body or component."""

    def test_parent_body(self):
        face = plane(1, object_name="Cut001")
        self.assertMatches(ParentBodyIs("Cut001"), face)
        self.assertRejects(ParentBodyIs("Cut002"), face)

    def test_an_entity_with_no_parent_matches_nothing(self):
        self.assertRejects(ParentBodyIs(""), plane(1))

    def test_parent_component(self):
        face = plane(1, component="Rotor")
        self.assertMatches(ParentComponentIs("Rotor"), face)
        self.assertRejects(ParentComponentIs("Stator"), face)


class TestSurfaceTypePredicate(_Predicates):
    """§12.8: planar, cylindrical, conical, spherical, toroidal, NURBS."""

    def test_each_analytic_type(self):
        self.assertMatches(SurfaceTypeIs("planar"), plane(1))
        self.assertMatches(SurfaceTypeIs("cylindrical"), cylinder(2))
        self.assertRejects(SurfaceTypeIs("cylindrical"), plane(1))

    def test_nurbs_covers_both_fitted_families(self):
        bspline = EntityInfo("Face1", surface_type=SurfaceType.BSPLINE)
        bezier = EntityInfo("Face2", surface_type=SurfaceType.BEZIER)
        predicate = SurfaceTypeIs.nurbs()
        self.assertMatches(predicate, bspline)
        self.assertMatches(predicate, bezier)
        self.assertRejects(predicate, plane(3))


class TestProvenance(_Predicates):
    """§12.8: imported colour, layer, label; created by feature or operation."""

    def test_imported_colour_tolerates_the_step_round_trip(self):
        face = plane(1, color=(0.8039215686274510, 0.0, 0.0))
        self.assertMatches(ColorIs((0.8, 0.0, 0.0)), face)
        self.assertRejects(ColorIs((0.2, 0.0, 0.0)), face)

    def test_an_uncoloured_face_never_matches(self):
        self.assertRejects(ColorIs((0.8, 0.0, 0.0)), plane(1))

    def test_layer_ignores_case_by_default(self):
        face = plane(1, layer="Housing")
        self.assertMatches(LayerIs("housing"), face)
        self.assertRejects(LayerIs("housing", ignore_case=False), face)

    def test_label_glob(self):
        face = plane(1, imported_label="INLET_MAIN_01")
        self.assertMatches(LabelMatches("inlet_*"), face)
        self.assertRejects(LabelMatches("outlet_*"), face)

    def test_label_regex(self):
        face = plane(1, imported_label="inlet_03")
        self.assertMatches(LabelMatches(r"inlet_\d+", regex=True), face)
        self.assertRejects(LabelMatches(r"inlet_[a-z]+", regex=True), face)

    def test_a_bad_regex_fails_at_construction(self):
        """"Matched nothing" and "your pattern is broken" must not look the
        same to a user staring at an empty preview."""
        with self.assertRaises(RuleError):
            LabelMatches("inlet_[", regex=True)

    def test_created_by_feature_and_operation(self):
        face = plane(1, created_by="fan_blade", created_by_operation="DIRECT.PULL.PLANAR")
        self.assertMatches(CreatedByFeature("fan_blade"), face)
        self.assertRejects(CreatedByFeature("housing"), face)
        self.assertMatches(CreatedByOperation("DIRECT.PULL.PLANAR"), face)
        self.assertRejects(CreatedByOperation("DIRECT.MOVE.FACE"), face)

    def test_tags(self):
        face = plane(1, tags=frozenset({"steel"}))
        self.assertMatches(HasTag("steel"), face)
        self.assertRejects(HasTag("aluminium"), face)


# ---------------------------------------------------------------- direction


class TestNormalDirection(_Predicates):
    """§12.8: surface normal direction; normal parallel to an axis."""

    def test_same_direction(self):
        face = plane(1, normal=(0, 0, 1))
        self.assertMatches(NormalDirectionIs((0, 0, 1)), face)
        self.assertRejects(NormalDirectionIs((0, 0, -1)), face)

    def test_opposite_direction(self):
        face = plane(1, normal=(0, 0, 1))
        self.assertMatches(
            NormalDirectionIs((0, 0, -1), mode=DirectionMode.OPPOSITE), face
        )

    def test_either_facing(self):
        predicate = NormalParallelToAxis((0, 0, 1))
        self.assertMatches(predicate, plane(1, normal=(0, 0, 1)))
        self.assertMatches(predicate, plane(2, normal=(0, 0, -1)))
        self.assertRejects(predicate, plane(3, normal=(1, 0, 0)))

    def test_parallel_defaults_to_either_and_direction_to_same(self):
        """The two predicates exist because their right defaults differ:
        "normal is +Z" means one facing, "parallel to Z" means both."""
        down = plane(1, normal=(0, 0, -1))
        self.assertMatches(NormalParallelToAxis((0, 0, 1)), down)
        self.assertRejects(NormalDirectionIs((0, 0, 1)), down)

    def test_angular_tolerance_is_honoured(self):
        # 3 degrees off +Z.
        import math

        tilt = (0.0, math.sin(math.radians(3)), math.cos(math.radians(3)))
        face = plane(1, normal=tilt)
        self.assertRejects(NormalDirectionIs((0, 0, 1), angle_tol_deg=1.0), face)
        self.assertMatches(NormalDirectionIs((0, 0, 1), angle_tol_deg=5.0), face)

    def test_a_face_with_no_single_normal_matches_nothing(self):
        """A NURBS patch has no one normal; absence is not a match."""
        self.assertRejects(NormalDirectionIs((0, 0, 1)), cylinder(1))

    def test_a_zero_axis_is_refused(self):
        with self.assertRaises(RuleError):
            NormalParallelToAxis((0, 0, 0))

    def test_input_direction_need_not_be_normalized(self):
        self.assertMatches(NormalDirectionIs((0, 0, 7)), plane(1, normal=(0, 0, 1)))


class TestAxisDirection(_Predicates):
    """A bore drilled along Z is a question about the axis, not the normal."""

    def test_axis_parallel(self):
        self.assertMatches(AxisParallelTo((0, 0, 1)), cylinder(1, axis=(0, 0, 1)))
        self.assertMatches(AxisParallelTo((0, 0, 1)), cylinder(2, axis=(0, 0, -1)))
        self.assertRejects(AxisParallelTo((0, 0, 1)), cylinder(3, axis=(1, 0, 0)))

    def test_a_plane_has_no_axis(self):
        self.assertRejects(AxisParallelTo((0, 0, 1)), plane(1))


# --------------------------------------------------------------------- size


class TestArea(_Predicates):
    """§12.8: area or area range. §6.1: select faces by area range."""

    def test_range_is_inclusive(self):
        face = plane(1, area=100.0)
        self.assertMatches(AreaBetween(minimum=100.0, maximum=200.0), face)
        self.assertMatches(AreaBetween(minimum=50.0, maximum=100.0), face)
        self.assertRejects(AreaBetween(minimum=101.0), face)

    def test_one_sided_ranges(self):
        face = plane(1, area=100.0)
        self.assertMatches(AreaBetween(minimum=10.0), face)
        self.assertMatches(AreaBetween(maximum=1000.0), face)

    def test_binary_floating_point_does_not_exclude_a_boundary_value(self):
        face = plane(1, area=0.1 + 0.2)
        self.assertMatches(AreaBetween(minimum=0.0, maximum=0.3), face)

    def test_an_empty_range_is_refused(self):
        with self.assertRaises(RuleError):
            AreaBetween()

    def test_an_inverted_range_is_refused(self):
        """A range that can never match is a mistake, not a filter."""
        with self.assertRaises(RuleError) as caught:
            AreaBetween(minimum=200.0, maximum=100.0)
        self.assertIn("never match", str(caught.exception))

    def test_equality_uses_a_relative_tolerance(self):
        self.assertMatches(AreaEquals(100.0), plane(1, area=100.00000001))
        self.assertRejects(AreaEquals(100.0), plane(2, area=101.0))


class TestLength(_Predicates):
    """§6.1: select edges by length."""

    def test_length_range(self):
        self.assertMatches(LengthBetween(minimum=5.0, maximum=15.0), edge(1, length=10))
        self.assertRejects(LengthBetween(minimum=20.0), edge(2, length=10))


class TestRadius(_Predicates):
    """§12.8: radius or radius range."""

    def test_radius_range(self):
        self.assertMatches(RadiusBetween(minimum=4.0, maximum=6.0), cylinder(1, radius=5))
        self.assertRejects(RadiusBetween(minimum=6.0), cylinder(2, radius=5))

    def test_a_plane_is_not_a_cylinder_of_unknown_radius(self):
        """Absence is not a match, even against an unbounded range."""
        self.assertRejects(RadiusBetween(minimum=0.0), plane(1))
        self.assertRejects(RadiusEquals(5.0), plane(1))

    def test_radius_equality(self):
        self.assertMatches(RadiusEquals(5.0), cylinder(1, radius=5.0000001))
        self.assertRejects(RadiusEquals(5.0), cylinder(2, radius=6.0))


# ----------------------------------------------------------------- position


class TestCentroid(_Predicates):
    """§12.8: centroid position or coordinate range."""

    def test_coordinate_range_on_one_axis(self):
        face = plane(1, centroid=(0, 0, 10))
        self.assertMatches(CentroidWithin("z", minimum=5.0), face)
        self.assertRejects(CentroidWithin("z", maximum=5.0), face)

    def test_a_box_is_the_conjunction_of_three_ranges(self):
        face = plane(1, centroid=(1, 2, 3))
        box = And(
            (
                CentroidWithin("x", 0, 5),
                CentroidWithin("y", 0, 5),
                CentroidWithin("z", 0, 5),
            )
        )
        self.assertMatches(box, face)
        self.assertRejects(box, plane(2, centroid=(1, 2, 30)))

    def test_a_bad_axis_is_refused(self):
        with self.assertRaises(RuleError):
            CentroidWithin("w", minimum=0.0)

    def test_centroid_near_a_point(self):
        face = plane(1, centroid=(1, 0, 0))
        self.assertMatches(CentroidNear((0, 0, 0), tolerance=2.0), face)
        self.assertRejects(CentroidNear((0, 0, 0), tolerance=0.5), face)


class TestBoundingBoxSide(_Predicates):
    """§12.8: bounding-box side -- the canonical §11.1 enclosure rule."""

    def setUp(self):
        self.faces = box_faces()
        self.context = RuleContext.from_entities(self.faces)

    def test_each_side_selects_exactly_one_face_of_a_box(self):
        for side, reference in [
            (BoxSide.X_MIN, "Face1"),
            (BoxSide.X_MAX, "Face2"),
            (BoxSide.Y_MIN, "Face3"),
            (BoxSide.Y_MAX, "Face4"),
            (BoxSide.Z_MIN, "Face5"),
            (BoxSide.Z_MAX, "Face6"),
        ]:
            with self.subTest(side=side):
                predicate = OnBoundingBoxSideFor(side)
                matched = [
                    f.reference
                    for f in self.faces
                    if predicate.matches(f, self.context)
                ]
                self.assertEqual(matched, [reference])

    def test_friendly_aliases(self):
        predicate = OnBoundingBoxSideFor("top")
        self.assertMatches(predicate, self.faces[5], self.context)

    def test_without_model_bounds_it_matches_nothing_rather_than_guessing(self):
        """A rule that invented a bounding box would name the wrong faces
        `farfield`."""
        self.assertRejects(OnBoundingBoxSideFor("top"), self.faces[5], EMPTY_CONTEXT)

    def test_an_unknown_side_is_refused(self):
        with self.assertRaises(RuleError):
            OnBoundingBoxSideFor("sideways")


def OnBoundingBoxSideFor(side, tolerance=1e-6):
    """Local alias so the import list stays readable in the tests above."""
    from foamcad.semantic.rules import OnBoundingBoxSide

    return OnBoundingBoxSide(side, tolerance)


class TestDistances(_Predicates):
    """§12.8: distance from plane, point, axis, or body."""

    def test_distance_from_a_plane_unsigned(self):
        predicate = DistanceFromPlane(
            origin=(0, 0, 0), normal=(0, 0, 1), minimum=0.0, maximum=5.0
        )
        self.assertMatches(predicate, plane(1, centroid=(0, 0, 3)))
        self.assertMatches(predicate, plane(2, centroid=(0, 0, -3)))
        self.assertRejects(predicate, plane(3, centroid=(0, 0, 9)))

    def test_distance_from_a_plane_signed_selects_one_side(self):
        """"Everything on the +Y side of the symmetry plane" is not
        expressible with an unsigned distance."""
        predicate = DistanceFromPlane(
            origin=(0, 0, 0), normal=(0, 1, 0), minimum=0.0, signed=True
        )
        self.assertMatches(predicate, plane(1, centroid=(0, 5, 0)))
        self.assertRejects(predicate, plane(2, centroid=(0, -5, 0)))

    def test_distance_from_a_point(self):
        predicate = DistanceFromPoint(point=(0, 0, 0), maximum=10.0)
        self.assertMatches(predicate, plane(1, centroid=(3, 4, 0)))
        self.assertRejects(predicate, plane(2, centroid=(30, 40, 0)))

    def test_distance_from_an_axis_is_perpendicular(self):
        """The §11.4 rotating-region rule: a cylinder of interest around the
        shaft, not a sphere around a point on it."""
        predicate = DistanceFromAxis(
            origin=(0, 0, 0), direction=(0, 0, 1), maximum=6.0
        )
        self.assertMatches(predicate, plane(1, centroid=(3, 4, 900)))
        self.assertRejects(predicate, plane(2, centroid=(30, 40, 0)))

    def test_distance_from_a_body_uses_its_bounds(self):
        context = RuleContext(body_bounds={"Rotor": (-10, -10, -10, 10, 10, 10)})
        predicate = DistanceFromBody("Rotor", maximum=5.0)
        self.assertMatches(predicate, plane(1, centroid=(12, 0, 0)), context)
        self.assertRejects(predicate, plane(2, centroid=(40, 0, 0)), context)

    def test_a_point_inside_a_body_is_at_distance_zero(self):
        context = RuleContext(body_bounds={"Rotor": (-10, -10, -10, 10, 10, 10)})
        self.assertMatches(
            DistanceFromBody("Rotor", maximum=0.0), plane(1, centroid=(0, 0, 0)), context
        )

    def test_an_unknown_body_matches_nothing(self):
        self.assertRejects(DistanceFromBody("Ghost", maximum=5.0), plane(1))

    def test_body_bounds_are_derived_from_the_entities(self):
        faces = [
            plane(1, centroid=(-10, 0, 0), object_name="Body"),
            plane(2, centroid=(10, 0, 0), object_name="Body"),
        ]
        context = RuleContext.from_entities(faces)
        self.assertEqual(context.body_bounds["Body"], (-10, 0, 0, 10, 0, 0))


# ------------------------------------------------------------- relationships


class TestRelational(_Predicates):
    """§12.8: connected to another named region; adjacent to a volume."""

    def setUp(self):
        self.a = plane(1, edge_keys=frozenset({"e1", "e2"}))
        self.b = plane(2, edge_keys=frozenset({"e2", "e3"}))
        self.c = plane(3, edge_keys=frozenset({"e9"}))
        self.context = RuleContext.from_entities(
            [self.a, self.b, self.c], region_members={"inlet": frozenset({"Face1"})}
        )

    def test_connected_to_a_region_means_sharing_an_edge_with_a_member(self):
        predicate = ConnectedToRegion("inlet")
        self.assertMatches(predicate, self.b, self.context)
        self.assertRejects(predicate, self.c, self.context)

    def test_members_are_excluded_by_default(self):
        """The intent is "the ring around inlet", not "inlet and its ring"."""
        self.assertRejects(ConnectedToRegion("inlet"), self.a, self.context)
        self.assertMatches(
            ConnectedToRegion("inlet", include_members=True), self.a, self.context
        )

    def test_an_unknown_region_matches_nothing(self):
        self.assertRejects(ConnectedToRegion("nowhere"), self.b, self.context)

    def test_membership(self):
        self.assertMatches(MemberOfRegion("inlet"), self.a, self.context)
        self.assertRejects(MemberOfRegion("inlet"), self.b, self.context)

    def test_adjacency_to_a_volume_from_the_entity(self):
        face = plane(4, adjacent_volumes=frozenset({"fluid_main"}))
        self.assertMatches(AdjacentToVolume("fluid_main"), face)
        self.assertRejects(AdjacentToVolume("fluid_rotor"), face)

    def test_adjacency_to_a_volume_from_the_context(self):
        context = RuleContext(volume_members={"fluid_main": frozenset({"Face7"})})
        self.assertMatches(AdjacentToVolume("fluid_main"), plane(7), context)


class TestTangencyAndCoplanarity(_Predicates):
    """§12.8: tangency or coplanarity."""

    def test_coplanar_needs_the_same_plane_not_just_a_parallel_one(self):
        seed = plane(1, normal=(0, 0, 1), centroid=(0, 0, 5))
        same = plane(2, normal=(0, 0, 1), centroid=(30, 30, 5))
        parallel = plane(3, normal=(0, 0, 1), centroid=(0, 0, 50))
        context = RuleContext.from_entities([seed, same, parallel])
        predicate = CoplanarWith("Face1")
        self.assertMatches(predicate, same, context)
        self.assertRejects(predicate, parallel, context)

    def test_coplanar_can_accept_the_opposite_facing(self):
        seed = plane(1, normal=(0, 0, 1), centroid=(0, 0, 5))
        facing_away = plane(2, normal=(0, 0, -1), centroid=(9, 9, 5))
        context = RuleContext.from_entities([seed, facing_away])
        self.assertRejects(CoplanarWith("Face1"), facing_away, context)
        self.assertMatches(
            CoplanarWith("Face1", either_facing=True), facing_away, context
        )

    def test_only_planes_are_coplanar(self):
        seed = plane(1)
        context = RuleContext.from_entities([seed, cylinder(2)])
        self.assertRejects(CoplanarWith("Face1"), cylinder(2), context)

    def test_tangency_needs_a_shared_edge(self):
        seed = cylinder(1, radius=5.0, axis=(0, 0, 1), edge_keys=frozenset({"e1"}))
        touching = cylinder(2, radius=5.0, axis=(0, 0, 1), edge_keys=frozenset({"e1"}))
        apart = cylinder(3, radius=5.0, axis=(0, 0, 1), edge_keys=frozenset({"e7"}))
        context = RuleContext.from_entities([seed, touching, apart])
        self.assertMatches(TangentTo("Face1"), touching, context)
        self.assertRejects(TangentTo("Face1"), apart, context)

    def test_a_step_in_radius_is_not_tangent(self):
        seed = cylinder(1, radius=5.0, edge_keys=frozenset({"e1"}))
        stepped = cylinder(2, radius=8.0, edge_keys=frozenset({"e1"}))
        context = RuleContext.from_entities([seed, stepped])
        self.assertRejects(TangentTo("Face1"), stepped, context)

    def test_a_plane_tangent_to_a_cylinder(self):
        cyl = cylinder(1, radius=5.0, axis=(0, 0, 1), edge_keys=frozenset({"e1"}))
        flank = plane(2, normal=(1, 0, 0), edge_keys=frozenset({"e1"}))
        cap = plane(3, normal=(0, 0, 1), edge_keys=frozenset({"e1"}))
        context = RuleContext.from_entities([cyl, flank, cap])
        self.assertMatches(TangentTo("Face1"), flank, context)
        self.assertRejects(TangentTo("Face1"), cap, context)

    def test_an_entity_is_not_tangent_to_itself(self):
        seed = cylinder(1, edge_keys=frozenset({"e1"}))
        context = RuleContext.from_entities([seed])
        self.assertRejects(TangentTo("Face1"), seed, context)


# ------------------------------------------------------------ topology status


class TestTopologyStatus(_Predicates):
    """§12.8: opening/free-edge status; internal or external status."""

    def test_opening(self):
        self.assertMatches(IsOpening(), plane(1, is_opening=True))
        self.assertRejects(IsOpening(), plane(2, is_opening=False))
        self.assertMatches(IsOpening(opening=False), plane(2, is_opening=False))

    def test_free_edges(self):
        self.assertMatches(HasFreeEdges(), plane(1, free_edge_count=3))
        self.assertRejects(HasFreeEdges(), plane(2, free_edge_count=0))
        self.assertRejects(HasFreeEdges(minimum=4), plane(3, free_edge_count=3))
        self.assertMatches(HasFreeEdges(minimum=0), plane(4, free_edge_count=0))

    def test_internal_and_external(self):
        self.assertMatches(IsInternal(), cylinder(1, is_internal=True))
        self.assertMatches(IsInternal(internal=False), cylinder(2, is_internal=False))

    def test_unknown_internal_status_matches_neither(self):
        """"Unknown" is not "external": a wetted-surface rule that swallowed
        unknowns would publish the outside of a part as a fluid boundary."""
        unknown = cylinder(1, is_internal=None)
        self.assertRejects(IsInternal(), unknown)
        self.assertRejects(IsInternal(internal=False), unknown)

    def test_loop_count(self):
        self.assertMatches(LoopCountBetween(minimum=2), plane(1, loop_count=2))
        self.assertRejects(LoopCountBetween(minimum=2), plane(2, loop_count=1))

    def test_unmeasured_topology_matches_nothing(self):
        """`EntityInfo`'s invariant, on the three fields that used to break it.

        Each of these defaulted to a plausible measurement -- one loop, no free
        edges, not an opening -- so a rule asking the commonest question of
        each ("faces with a single boundary loop", "faces that are not
        openings") admitted every face whose adapter never looked. That is a
        false positive, and it is the direction that puts a wrong face in a
        published boundary rather than merely leaving one out.
        """
        blank = plane(1)
        self.assertIsNone(blank.loop_count)
        self.assertIsNone(blank.free_edge_count)
        self.assertIsNone(blank.is_opening)
        self.assertIsNone(blank.length)

        # The commonest question of each, which the fabricated default made true.
        self.assertRejects(LoopCountBetween(minimum=1, maximum=1), blank)
        self.assertRejects(IsOpening(opening=False), blank)
        self.assertRejects(HasFreeEdges(minimum=0), blank)
        # And the other side of each, so absence is not merely inverted.
        self.assertRejects(LoopCountBetween(minimum=2), blank)
        self.assertRejects(IsOpening(opening=True), blank)
        self.assertRejects(HasFreeEdges(minimum=1), blank)

    def test_a_face_has_no_length(self):
        """§6.1's edge-length rule must not admit faces.

        `length` defaulted to 0.0, so "edges no longer than 5 mm" -- the sliver
        hunt of §9.1 -- returned every face of a model that contains no edge
        records at all, and the count looked like a finding.
        """
        self.assertRejects(LengthBetween(minimum=0.0), plane(1))
        self.assertRejects(LengthBetween(maximum=5.0), plane(2))
        self.assertMatches(
            LengthBetween(maximum=5.0),
            EntityInfo("Edge1", kind=EntityKind.EDGE, length=4.0),
        )


class TestReferenceList(_Predicates):
    """§6.1: convert a saved selection into a dynamic rule."""

    def test_explicit_references(self):
        predicate = ReferenceIn(("Face1", "Face3"))
        self.assertMatches(predicate, plane(1))
        self.assertRejects(predicate, plane(2))

    def test_description_summarizes_a_long_list(self):
        predicate = ReferenceIn(tuple(f"Face{i}" for i in range(20)))
        self.assertIn("20", predicate.describe())


# ------------------------------------------------------- boolean combination


class TestBooleanCombination(_Predicates):
    """§12.8: boolean combinations of rules."""

    def test_and_requires_every_term(self):
        face = plane(1, area=100.0)
        self.assertMatches(And((SurfaceTypeIs("planar"), AreaBetween(minimum=50))), face)
        self.assertRejects(And((SurfaceTypeIs("planar"), AreaBetween(minimum=500))), face)

    def test_or_requires_one_term(self):
        face = cylinder(1)
        self.assertMatches(Or((SurfaceTypeIs("planar"), SurfaceTypeIs("cylindrical"))), face)
        self.assertRejects(Or((SurfaceTypeIs("planar"), SurfaceTypeIs("conical"))), face)

    def test_not_inverts(self):
        self.assertMatches(Not(SurfaceTypeIs("cylindrical")), plane(1))

    def test_an_empty_and_is_true_and_an_empty_or_is_false(self):
        """An unconstrained rule previews as "everything", which is what a user
        who has not yet added a condition expects to see."""
        self.assertMatches(And(()), plane(1))
        self.assertRejects(Or(()), plane(1))

    def test_operators_compose(self):
        predicate = (SurfaceTypeIs("planar") & AreaBetween(minimum=50)) | SurfaceTypeIs(
            "cylindrical"
        )
        self.assertMatches(predicate, plane(1, area=100))
        self.assertMatches(predicate, cylinder(2))
        self.assertRejects(predicate, plane(3, area=1))

    def test_invert_operator(self):
        self.assertMatches(~SurfaceTypeIs("cylindrical"), plane(1))

    def test_nesting_three_deep(self):
        predicate = And(
            (
                SurfaceTypeIs("planar"),
                Or(
                    (
                        And((CentroidWithin("z", minimum=5), NormalDirectionIs((0, 0, 1)))),
                        Not(AreaBetween(minimum=10)),
                    )
                ),
            )
        )
        self.assertMatches(predicate, plane(1, centroid=(0, 0, 9), normal=(0, 0, 1)))
        self.assertMatches(predicate, plane(2, centroid=(0, 0, 0), area=1.0))
        self.assertRejects(predicate, plane(3, centroid=(0, 0, 0), area=900.0))

    def test_negation_reads_a_missing_property_as_a_non_match(self):
        """`Not(radius in ...)` selects planes, which is the correct reading of
        "not a cylinder of radius 5" -- and worth pinning, because the other
        reading is what a user sometimes means."""
        self.assertMatches(Not(RadiusBetween(minimum=4, maximum=6)), plane(1))
        self.assertRejects(
            And((RadiusBetween(minimum=0), Not(RadiusBetween(minimum=4, maximum=6)))),
            plane(1),
        )

    def test_a_non_predicate_term_is_refused(self):
        with self.assertRaises(RuleError):
            And(("surface_type == plane",))
        with self.assertRaises(RuleError):
            Not("everything")

    def test_walk_visits_the_whole_tree(self):
        predicate = And((SurfaceTypeIs("planar"), Not(AreaBetween(minimum=1))))
        kinds = sorted(term.kind for term in predicate.walk())
        self.assertEqual(kinds, ["and", "area_range", "not", "surface_type"])


# ------------------------------------------------------------- serialization


#: One instance of every registered predicate. `test_every_registered_predicate
#: _round_trips` asserts this covers the live registry, so a predicate added
#: without a serialization test fails here rather than at a customer reopening
#: a project.
SAMPLES = {
    "entity_type": EntityTypeIs(EntityKind.FACE),
    "parent_body": ParentBodyIs("Cut001"),
    "parent_component": ParentComponentIs("Rotor"),
    "surface_type": SurfaceTypeIs("cylindrical"),
    "normal_direction": NormalDirectionIs((0, 0, 1), mode=DirectionMode.OPPOSITE),
    "normal_parallel_to_axis": NormalParallelToAxis((1, 0, 0)),
    "axis_parallel_to": AxisParallelTo((0, 1, 0), mode=DirectionMode.SAME),
    "area_range": AreaBetween(minimum=1.0, maximum=2.0),
    "area_equals": AreaEquals(42.0, rel_tol=1e-5),
    "length_range": LengthBetween(minimum=3.0),
    "radius_range": RadiusBetween(maximum=9.0),
    "radius_equals": RadiusEquals(5.0, tolerance=1e-5),
    "centroid_range": CentroidWithin("z", minimum=-1.0, maximum=1.0),
    "centroid_near": CentroidNear((1, 2, 3), tolerance=0.5),
    "bounding_box_side": OnBoundingBoxSideFor(BoxSide.Z_MAX),
    "distance_from_plane": DistanceFromPlane(
        origin=(0, 0, 0), normal=(0, 0, 1), maximum=5.0, signed=True
    ),
    "distance_from_point": DistanceFromPoint(point=(1, 1, 1), maximum=4.0),
    "distance_from_axis": DistanceFromAxis(
        origin=(0, 0, 0), direction=(0, 0, 1), minimum=1.0
    ),
    "distance_from_body": DistanceFromBody("Rotor", maximum=3.0),
    "connected_to_region": ConnectedToRegion("inlet", include_members=True),
    "member_of_region": MemberOfRegion("inlet"),
    "adjacent_to_volume": AdjacentToVolume("fluid_main"),
    "color": ColorIs((0.8, 0.1, 0.1), tolerance=0.01),
    "layer": LayerIs("Housing", ignore_case=False),
    "label": LabelMatches(r"inlet_\d+", regex=True, ignore_case=False),
    "created_by_feature": CreatedByFeature("fan_blade"),
    "created_by_operation": CreatedByOperation("DIRECT.PULL.PLANAR"),
    "has_tag": HasTag("steel"),
    "is_opening": IsOpening(opening=False),
    "free_edges": HasFreeEdges(minimum=2),
    "is_internal": IsInternal(internal=False),
    "loop_count": LoopCountBetween(minimum=1, maximum=3),
    "reference_in": ReferenceIn(("Face1", "Face2")),
    "tangent_to": TangentTo("Face3", angle_tol_deg=0.5),
    "coplanar_with": CoplanarWith("Face4", tolerance=1e-5, either_facing=True),
    "and": And((SurfaceTypeIs("planar"), AreaBetween(minimum=1.0))),
    "or": Or((SurfaceTypeIs("planar"), SurfaceTypeIs("cylindrical"))),
    "not": Not(SurfaceTypeIs("planar")),
    "always": Always(False),
}


class TestSerialization(unittest.TestCase):
    """§3.6: a rule is engineering data, so it must survive a project file."""

    def test_every_registered_predicate_round_trips(self):
        registered = set(registered_predicates())
        self.assertEqual(
            registered - set(SAMPLES),
            set(),
            "a predicate is registered with no serialization sample; add one to "
            "SAMPLES so its round trip is asserted",
        )
        for kind, predicate in sorted(SAMPLES.items()):
            with self.subTest(predicate=kind):
                data = predicate.to_dict()
                self.assertEqual(data["predicate"], kind)
                self.assertEqual(predicate_from_dict(data), predicate)

    def test_a_round_tripped_predicate_selects_the_same_entities(self):
        """Equality is necessary and not sufficient: what matters is that the
        reloaded rule points at the same geometry."""
        faces = box_faces() + [cylinder(7, radius=5, is_internal=True)]
        context = RuleContext.from_entities(faces)
        for kind, predicate in sorted(SAMPLES.items()):
            with self.subTest(predicate=kind):
                reloaded = predicate_from_dict(predicate.to_dict())
                before = [f.reference for f in faces if predicate.matches(f, context)]
                after = [f.reference for f in faces if reloaded.matches(f, context)]
                self.assertEqual(before, after)

    def test_nested_trees_round_trip(self):
        predicate = And(
            (
                SurfaceTypeIs("planar"),
                Or((Not(AreaBetween(minimum=1.0)), CentroidWithin("z", minimum=0.0))),
            )
        )
        self.assertEqual(predicate_from_dict(predicate.to_dict()), predicate)

    def test_an_unknown_predicate_names_itself(self):
        with self.assertRaises(RuleError) as caught:
            predicate_from_dict({"predicate": "vibes"})
        self.assertIn("vibes", str(caught.exception))

    def test_a_mapping_without_a_predicate_key_is_refused(self):
        with self.assertRaises(RuleError):
            predicate_from_dict({"surface_type": "planar"})

    def test_a_non_mapping_is_refused(self):
        with self.assertRaises(RuleError):
            predicate_from_dict(["surface_type"])

    def test_a_rule_round_trips_with_its_identity(self):
        rule = SelectionRuleDefinition.create(
            predicate=And((SurfaceTypeIs("planar"), AreaBetween(minimum=10.0))),
            name="outer planes",
            description="the six faces of the enclosure",
        )
        reloaded = SelectionRuleDefinition.from_dict(rule.to_dict())
        self.assertEqual(reloaded, rule)
        self.assertEqual(str(reloaded.rule_id), str(rule.rule_id))

    def test_a_bare_predicate_tree_is_a_rule(self):
        """D-B034-9: one level of predicate is enough."""
        bare = SelectionRuleDefinition.from_dict({"predicate": "surface_type", "surface_type": "cylinder"})
        nested = SelectionRuleDefinition.from_dict(
            {"predicate": {"predicate": "surface_type", "surface_type": "cylinder"}})
        self.assertEqual(bare.predicate, nested.predicate)

    def test_a_rule_id_is_a_selrule_id(self):
        rule = SelectionRuleDefinition.create(predicate=Always())
        self.assertEqual(rule.rule_id.kind.value, "selrule")


# ------------------------------------------------------------------ evaluation


class TestRuleEvaluation(unittest.TestCase):
    """§12.8: rules must be previewable and report how many entities match."""

    def setUp(self):
        self.faces = box_faces() + [
            cylinder(7, radius=5.0, is_internal=True, area=60.0),
            cylinder(8, radius=9.0, is_internal=False, area=90.0),
        ]

    def test_a_match_reports_its_count(self):
        rule = SelectionRuleDefinition.create(predicate=SurfaceTypeIs("planar"))
        match = rule.evaluate(self.faces)
        self.assertEqual(match.count, 6)
        self.assertEqual(len(match.references), 6)
        self.assertEqual(match.evaluated, 8)

    def test_preview_and_evaluate_are_the_same_operation(self):
        """A preview implemented separately from the application is a preview
        that can disagree with it."""
        rule = SelectionRuleDefinition.create(predicate=RadiusBetween(minimum=1.0))
        self.assertEqual(
            rule.preview(self.faces).references, rule.evaluate(self.faces).references
        )

    def test_results_are_naturally_ordered(self):
        """Face2 before Face10: a preview that reorders itself between runs is
        a preview a reviewer cannot diff (§20.5)."""
        faces = [plane(10), plane(2), plane(1)]
        rule = SelectionRuleDefinition.create(predicate=Always())
        self.assertEqual(
            list(rule.evaluate(faces).references), ["Face1", "Face2", "Face10"]
        )

    def test_natural_key_sorts_numerically(self):
        self.assertEqual(
            sorted(["Face10", "Face2", "Face1"], key=natural_key),
            ["Face1", "Face2", "Face10"],
        )

    def test_statistics_describe_the_selection(self):
        """§6.1: display selection statistics and geometric properties."""
        rule = SelectionRuleDefinition.create(predicate=SurfaceTypeIs("planar"))
        stats = rule.evaluate(self.faces).statistics
        self.assertEqual(stats["count"], 6)
        self.assertAlmostEqual(stats["total_area"], 2400.0)
        self.assertEqual(stats["surface_types"], ["plane"])

    def test_the_declared_entity_kind_filters(self):
        mixed = [plane(1), edge(1, length=5.0)]
        faces_only = SelectionRuleDefinition.create(predicate=Always())
        edges_only = SelectionRuleDefinition.create(
            predicate=Always(), entity_kind=EntityKind.EDGE
        )
        anything = SelectionRuleDefinition.create(
            predicate=Always(), entity_kind=EntityKind.ANY
        )
        self.assertEqual(list(faces_only.evaluate(mixed).references), ["Face1"])
        self.assertEqual(list(edges_only.evaluate(mixed).references), ["Edge1"])
        self.assertEqual(anything.evaluate(mixed).count, 2)

    def test_an_empty_match_is_reported_not_raised(self):
        rule = SelectionRuleDefinition.create(predicate=SurfaceTypeIs("toroidal"))
        match = rule.evaluate(self.faces)
        self.assertEqual(match.count, 0)
        self.assertTrue(match.is_empty)

    def test_explain_says_which_term_excluded_everything(self):
        """An empty preview is otherwise undiagnosable."""
        rule = SelectionRuleDefinition.create(
            predicate=And((SurfaceTypeIs("planar"), AreaBetween(minimum=100000.0)))
        )
        report = rule.explain(self.faces)
        self.assertEqual(report["count"], 0)
        by_kind = {term["predicate"]: term["admits"] for term in report["terms"]}
        self.assertEqual(by_kind["surface_type"], 6)
        self.assertEqual(by_kind["area_range"], 0)

    def test_where_narrows_a_rule(self):
        rule = SelectionRuleDefinition.create(predicate=SurfaceTypeIs("cylindrical"))
        narrowed = rule.where(RadiusBetween(maximum=6.0))
        self.assertEqual(rule.evaluate(self.faces).count, 2)
        self.assertEqual(narrowed.evaluate(self.faces).count, 1)

    def test_a_rule_needs_a_predicate(self):
        with self.assertRaises(RuleError):
            SelectionRuleDefinition(predicate="planar")

    def test_to_dict_reports_the_count(self):
        rule = SelectionRuleDefinition.create(predicate=SurfaceTypeIs("planar"))
        payload = rule.evaluate(self.faces).to_dict()
        self.assertEqual(payload["count"], 6)
        self.assertEqual(len(payload["references"]), 6)


class TestReinvoke(unittest.TestCase):
    """§6.1: reinvoke a saved selection after geometry changes."""

    def setUp(self):
        self.rule = SelectionRuleDefinition.create(
            predicate=SurfaceTypeIs("planar"), name="planes"
        )
        self.before = self.rule.evaluate(box_faces())

    def test_an_unchanged_model_is_stable(self):
        match, diff = self.rule.reinvoke(box_faces(), self.before)
        self.assertTrue(diff.is_stable)
        self.assertEqual(diff.churn, 0)
        self.assertEqual(len(diff.retained), 6)
        self.assertEqual(match.count, 6)

    def test_a_split_face_is_reported_as_churn(self):
        """A rule that quietly picks up an extra face after an edit has changed
        a boundary condition."""
        after = box_faces() + [plane(7, centroid=(5, 5, 10))]
        match, diff = self.rule.reinvoke(after, self.before)
        self.assertEqual(list(diff.added), ["Face7"])
        self.assertEqual(diff.removed, ())
        self.assertFalse(diff.is_stable)
        self.assertEqual(match.count, 7)

    def test_a_removed_face_is_reported(self):
        after = box_faces()[:-1]
        _, diff = self.rule.reinvoke(after, self.before)
        self.assertEqual(list(diff.removed), ["Face6"])
        self.assertEqual(diff.churn, 1)

    def test_diff_accepts_a_plain_reference_list(self):
        """A saved selection read from a project file is a list of strings."""
        match = self.rule.evaluate(box_faces())
        diff = match.diff(["Face1", "Face2"])
        self.assertEqual(len(diff.added), 4)
        self.assertEqual(len(diff.retained), 2)

    def test_diff_serializes(self):
        _, diff = self.rule.reinvoke(box_faces()[:-1], self.before)
        payload = diff.to_dict()
        self.assertEqual(payload["removed"], ["Face6"])
        self.assertFalse(payload["stable"])


# ------------------------------------------------------------ §12.7 groups


class TestNamedSelections(unittest.TestCase):
    """§12.7: static, rule-based, history-based, and hybrid named selections."""

    def setUp(self):
        self.faces = box_faces()

    def test_static_membership(self):
        selection = NamedSelection.create(
            "top and bottom", mode=SelectionMode.STATIC, members=("Face5", "Face6")
        )
        self.assertEqual(selection.resolve(self.faces).count, 2)

    def test_rule_membership(self):
        selection = NamedSelection.create(
            "large planes",
            mode=SelectionMode.RULE,
            rule=SelectionRuleDefinition.create(predicate=AreaBetween(minimum=100.0)),
        )
        self.assertEqual(selection.resolve(self.faces).count, 6)

    def test_history_membership_is_an_explicit_list(self):
        selection = NamedSelection.create(
            "from the pad", mode=SelectionMode.HISTORY, members=("Face1",)
        )
        self.assertEqual(list(selection.resolve(self.faces).references), ["Face1"])

    def test_hybrid_validates_history_against_the_rule(self):
        """§12.7: history mapping followed by rule validation. The history
        proposes and the rule confirms."""
        selection = NamedSelection.create(
            "upward faces from the pad",
            mode=SelectionMode.HYBRID,
            members=("Face5", "Face6"),
            rule=SelectionRuleDefinition.create(
                predicate=NormalDirectionIs((0, 0, 1))
            ),
        )
        self.assertEqual(list(selection.resolve(self.faces).references), ["Face6"])

    def test_a_rule_based_selection_needs_a_rule(self):
        with self.assertRaises(RuleError):
            NamedSelection("planes", mode=SelectionMode.RULE)

    def test_a_hybrid_selection_needs_history_members(self):
        """A validation with nothing to validate is a rule-based selection
        wearing the wrong label, and would select the whole model."""
        with self.assertRaises(RuleError):
            NamedSelection(
                "empty hybrid",
                mode=SelectionMode.HYBRID,
                rule=SelectionRuleDefinition.create(predicate=Always()),
            )

    def test_an_empty_static_selection_is_legal(self):
        """A group the user has not filled yet."""
        self.assertEqual(NamedSelection("todo").resolve(self.faces).count, 0)

    def test_the_mode_accepts_a_member_or_its_value(self):
        """§3.11-era trap: since Python 3.11 `str(SelectionMode.STATIC)` is
        'SelectionMode.STATIC', so a caller passing the enum must not fail
        where a caller passing the string works."""
        self.assertIs(
            NamedSelection("a", mode="static").mode,
            NamedSelection("b", mode=SelectionMode.STATIC).mode,
        )

    def test_an_unknown_mode_is_refused(self):
        with self.assertRaises(RuleError):
            NamedSelection("a", mode="telepathic")

    def test_missing_members_are_reported(self):
        """§12.4: detect names pointing at invalid or missing entities."""
        selection = NamedSelection.create(
            "stale", mode=SelectionMode.STATIC, members=("Face1", "Face99")
        )
        self.assertEqual(selection.missing_members(self.faces), ("Face99",))

    def test_a_rule_selection_has_no_missing_members(self):
        selection = NamedSelection.create(
            "planes",
            mode=SelectionMode.RULE,
            rule=SelectionRuleDefinition.create(predicate=Always()),
        )
        self.assertEqual(selection.missing_members(self.faces), ())

    def test_a_static_selection_converts_to_a_rule(self):
        """§6.1: convert a saved selection into a dynamic rule."""
        selection = NamedSelection.create(
            "picked", mode=SelectionMode.STATIC, members=("Face1", "Face3")
        )
        rule = selection.as_rule()
        self.assertEqual(list(rule.evaluate(self.faces).references), ["Face1", "Face3"])

    def test_named_selections_round_trip(self):
        selection = NamedSelection.create(
            "outer",
            mode=SelectionMode.HYBRID,
            members=("Face1",),
            rule=SelectionRuleDefinition.create(predicate=SurfaceTypeIs("planar")),
            description="the outside of the enclosure",
        )
        self.assertEqual(NamedSelection.from_dict(selection.to_dict()), selection)


class TestRuleLibrary(unittest.TestCase):
    """The saved selections of one document (§3.6, §12.7)."""

    def setUp(self):
        self.faces = box_faces()
        self.library = RuleLibrary()
        self.library.add(
            NamedSelection.create(
                "inlet", mode=SelectionMode.STATIC, members=("Face1",)
            )
        )

    def test_duplicate_names_are_refused(self):
        with self.assertRaises(RuleError):
            self.library.add(NamedSelection.create("inlet"))

    def test_an_unknown_name_lists_what_exists(self):
        with self.assertRaises(RuleError) as caught:
            self.library.get("outlet")
        self.assertIn("inlet", str(caught.exception))

    def test_resolve_all(self):
        resolved = self.library.resolve_all(self.faces)
        self.assertEqual(resolved["inlet"].count, 1)

    def test_replacing_a_selection_keeps_the_name(self):
        self.library.replace_selection(
            NamedSelection.create(
                "inlet", mode=SelectionMode.STATIC, members=("Face1", "Face2")
            )
        )
        self.assertEqual(self.library.resolve_all(self.faces)["inlet"].count, 2)

    def test_removing_a_selection(self):
        self.library.remove("inlet")
        self.assertEqual(self.library.selections, {})
        self.library.remove("inlet")  # removing twice is not an error

    def test_a_rule_can_refer_to_a_named_selection(self):
        """"The ring of faces around inlet" is only expressible if the library
        can feed its own selections back into a rule's context."""
        faces = [
            plane(1, edge_keys=frozenset({"e1"})),
            plane(2, edge_keys=frozenset({"e1"})),
            plane(3, edge_keys=frozenset({"e9"})),
        ]
        library = RuleLibrary()
        library.add(
            NamedSelection.create("inlet", mode=SelectionMode.STATIC, members=("Face1",))
        )
        context = library.context_from(faces)
        rule = SelectionRuleDefinition.create(predicate=ConnectedToRegion("inlet"))
        self.assertEqual(list(rule.evaluate(faces, context).references), ["Face2"])

    def test_the_library_round_trips(self):
        self.library.add(
            NamedSelection.create(
                "planes",
                mode=SelectionMode.RULE,
                rule=SelectionRuleDefinition.create(predicate=SurfaceTypeIs("planar")),
            )
        )
        reloaded = RuleLibrary.from_dict(self.library.to_dict())
        self.assertEqual(sorted(reloaded.selections), ["inlet", "planes"])
        self.assertEqual(reloaded.resolve_all(self.faces)["planes"].count, 6)


# ------------------------------------------------------- the adapter bridge


class TestFaceInfoBridge(unittest.TestCase):
    """§6.1: one selection model for CAD and CFD, not two."""

    def test_a_face_info_becomes_an_entity(self):
        face = FaceInfo(
            reference="Face3",
            surface_type="Cylinder",
            area=50.0,
            centroid=(1.0, 2.0, 3.0),
            normal=None,
            radius=5.0,
            axis=(0.0, 0.0, 1.0),
            is_internal=True,
            edge_hashes=frozenset({11, 22}),
            plane_offset=None,
        )
        entity = entity_from_face_info(face, object_name="Cut001")
        self.assertEqual(entity.reference, "Face3")
        self.assertIs(entity.surface_type, SurfaceType.CYLINDER)
        self.assertEqual(entity.radius, 5.0)
        self.assertTrue(entity.is_internal)
        self.assertEqual(entity.edge_keys, frozenset({"11", "22"}))
        self.assertEqual(entity.object_name, "Cut001")

    def test_an_entity_summarizes_itself_for_an_artifact(self):
        payload = plane(1, area=25.0, object_name="Body").to_dict()
        self.assertEqual(payload["reference"], "Face1")
        self.assertEqual(payload["surface_type"], "plane")
        self.assertEqual(payload["object_name"], "Body")

    def test_measure_is_area_for_faces_and_length_for_edges(self):
        self.assertEqual(plane(1, area=25.0).measure, 25.0)
        self.assertEqual(edge(1, length=7.0).measure, 7.0)

    def test_effective_bounds_fall_back_to_the_centroid(self):
        self.assertEqual(
            plane(1, centroid=(1, 2, 3)).effective_bounds, (1, 2, 3, 1, 2, 3)
        )

    def test_the_bridge_is_duck_typed(self):
        """The semantic layer must not import an adapter package, so the
        bridge reads attributes rather than a type."""
        stub = SimpleNamespace(
            reference="Face1",
            surface_type="Plane",
            area=12.0,
            centroid=(0, 0, 0),
            normal=(0, 0, 1),
            radius=None,
            axis=None,
            is_internal=False,
            edge_hashes=frozenset(),
            plane_offset=0.0,
        )
        self.assertIs(entity_from_face_info(stub).surface_type, SurfaceType.PLANE)

    def test_the_bridge_carries_the_topology_the_adapter_measured(self):
        """§6.1: the rule reads what the interactive selection extracted.

        These five fields were dropped on the floor by the bridge until this
        revision, so `loop_count`, `free_edges`, `is_opening`,
        `parent_component` and every bounds-derived context fact were answered
        from defaults no matter what the adapter had measured.
        """
        face = FaceInfo(
            reference="Face2",
            surface_type="Plane",
            area=1200.0,
            centroid=(20.0, 15.0, 0.0),
            normal=(0.0, 0.0, -1.0),
            radius=None,
            axis=None,
            is_internal=False,
            loop_count=4,
            free_edge_count=1,
            is_opening=True,
            bounds=(0.0, 0.0, 0.0, 40.0, 30.0, 0.0),
            object_name="Sewn",
            component="Housing",
        )
        entity = entity_from_face_info(face)
        self.assertEqual(entity.loop_count, 4)
        self.assertEqual(entity.free_edge_count, 1)
        self.assertIs(entity.is_opening, True)
        self.assertEqual(entity.bounds, (0.0, 0.0, 0.0, 40.0, 30.0, 0.0))
        self.assertEqual(entity.object_name, "Sewn")
        self.assertEqual(entity.component, "Housing")

    def test_a_record_that_measured_nothing_carries_nothing(self):
        """Absence must survive the bridge as absence.

        A record with no topology fields at all -- which is every `FaceInfo`
        built before this revision, and every stub a test writes in three
        lines -- must arrive as None rather than as one loop and no free edges.
        """
        stub = SimpleNamespace(reference="Face1", surface_type="Plane", area=1.0)
        entity = entity_from_face_info(stub)
        self.assertIsNone(entity.loop_count)
        self.assertIsNone(entity.free_edge_count)
        self.assertIsNone(entity.is_opening)
        self.assertIsNone(entity.bounds)
        self.assertIsNone(entity.length)
        self.assertEqual(entity.object_name, "")
        self.assertEqual(entity.component, "")

    def test_malformed_bounds_are_absence_not_an_exception(self):
        """§12.13 rung 7: a rung that can throw cannot be climbed automatically."""
        stub = SimpleNamespace(reference="Face1", bounds=(0.0, 1.0))
        self.assertIsNone(entity_from_face_info(stub).bounds)


class TestExtractionReach(unittest.TestCase):
    """Which predicates a source of entity records can and cannot feed (§3.10).

    The engine has to be able to answer this, because it is what lets a
    builder disclose a dead control instead of offering it. Every predicate
    declares the entity fields it reads; the answer falls out of that.
    """

    def test_every_registered_predicate_declares_what_it_reads(self):
        from foamcad.semantic.rules import _REGISTRY

        for kind, cls in _REGISTRY.items():
            self.assertIsInstance(cls.reads, tuple, kind)
            for name in cls.reads:
                self.assertIn(
                    name,
                    {f.name for f in dataclasses.fields(EntityInfo)},
                    f"{kind} declares reading {name!r}, which is not an "
                    f"EntityInfo field",
                )

    def test_a_source_with_nothing_feeds_almost_nothing(self):
        dead = set(unmatchable_predicates(()))
        # Everything that reads an entity field is dead against a source that
        # populates none; the combinators and the reference list are not,
        # because they read no field that could be missing.
        self.assertNotIn("and", dead)
        self.assertNotIn("reference_in", dead)
        self.assertIn("surface_type", dead)

    def test_one_overlapping_field_keeps_a_predicate_alive(self):
        """A warning on a rule that works teaches users to ignore warnings.

        `coplanar_with` reads four fields; a source supplying only the normal
        is a source it can work against, so it must not be declared dead.
        """
        self.assertNotIn("coplanar_with", unmatchable_predicates({"normal"}))

    def test_the_face_route_cannot_feed_seven_predicates(self):
        """Named rather than counted, so a change shows which one changed.

        Colour, layer and imported label reach an entity through §8.3 import
        metadata; the creating feature and operation through the revision
        journal; a tag is applied after extraction; and a face has no length.
        None of those four sources is a shape, so `entity_from_face_info`
        cannot supply them however much the adapter learns to read.
        """
        self.assertEqual(
            unmatchable_predicates(FACE_EXTRACTION_FIELDS),
            (
                "color",
                "created_by_feature",
                "created_by_operation",
                "has_tag",
                "label",
                "layer",
                "length_range",
            ),
        )

    def test_the_topology_predicates_are_no_longer_dead(self):
        """The point of the extraction work, stated as an assertion."""
        dead = set(unmatchable_predicates(FACE_EXTRACTION_FIELDS))
        for kind in ("loop_count", "free_edges", "is_opening",
                     "parent_body", "parent_component"):
            self.assertNotIn(kind, dead)


class TestLegacyContract(unittest.TestCase):
    """The published `DIRECT.SELECT.RULE` parameters, pinned.

    The seven original fields are a Facade contract. This engine replaced the
    matcher underneath them, and these tests are what makes that replacement
    invisible to every existing caller -- including the corpus cases, whose
    goldens are closed-form and were computed against the old behaviour.
    """

    def setUp(self):
        self.faces = [
            FaceInfo("Face1", "Plane", 400.0, (0, 0, 10), (0, 0, 1), None, None, False,
                     frozenset(), 10.0),
            FaceInfo("Face2", "Plane", 100.0, (0, 0, -10), (0, 0, -1), None, None, False,
                     frozenset(), -10.0),
            FaceInfo("Face3", "Cylinder", 60.0, (0, 0, 0), None, 5.0, (0, 0, 1), True,
                     frozenset()),
            FaceInfo("Face4", "Cylinder", 90.0, (0, 0, 0), None, 9.0, (0, 0, 1), False,
                     frozenset()),
        ]
        self.entities = [entity_from_face_info(f) for f in self.faces]

    def _assert_same(self, **kw):
        legacy = LegacySelectionRule(**kw)
        new = SelectionRuleDefinition.from_legacy(**kw)
        self.assertEqual(
            legacy.apply(self.faces),
            list(new.evaluate(self.entities).references),
            f"legacy and new rule disagree for {kw}",
        )

    def test_surface_type(self):
        self._assert_same(surface_type="Plane")
        self._assert_same(surface_type="Cylinder")

    def test_area_bounds(self):
        self._assert_same(min_area=100.0)
        self._assert_same(max_area=100.0)
        self._assert_same(min_area=90.0, max_area=400.0)

    def test_radius_bounds(self):
        self._assert_same(min_radius=1.0)
        self._assert_same(max_radius=6.0)

    def test_internal_flag(self):
        self._assert_same(internal=True)
        self._assert_same(internal=False)

    def test_normal_parallel_to(self):
        self._assert_same(normal_parallel_to=(0.0, 0.0, 1.0))

    def test_combined(self):
        self._assert_same(surface_type="Cylinder", min_radius=1.0, internal=True)

    def test_an_empty_legacy_rule_selects_everything(self):
        self._assert_same()

    def test_the_legacy_rule_keeps_its_own_behaviour_for_a_missing_radius(self):
        """The old matcher rejected a face with no radius against a radius
        bound. So does the new one -- worth pinning, because the opposite
        choice looks equally defensible until a plane joins a bore selection."""
        self._assert_same(min_radius=0.0)


class TestFacadeRuleBuilding(unittest.TestCase):
    """`DIRECT.SELECT.RULE`'s parameter handling, without a document.

    `_selection_rule` reads only `ctx.command`, so it can be exercised on a
    bare interpreter -- which is where the unit conventions of the published
    contract (dimensionless Quantity areas, length Quantity radii) get pinned.
    """

    def _ctx(self, **params):
        command = Command(
            command_id="DIRECT.SELECT.RULE",
            actor=Actor.USER,
            source=Source.API,
            expected_revision=new_revision_id(),
            idempotency_key="sr-1",
            params=params,
        )
        return SimpleNamespace(command=command)

    def _rule(self, **params):
        from foamcad.direct.handlers import _selection_rule

        return _selection_rule(self._ctx(**params))

    def test_area_bounds_are_dimensionless_quantities(self):
        """The published convention: an mm2 magnitude in a unit-less Quantity."""
        rule = self._rule(surface_type="Plane", min_area=Quantity(100.0, ""))
        faces = [plane(1, area=400.0), plane(2, area=10.0)]
        self.assertEqual(list(rule.evaluate(faces).references), ["Face1"])

    def test_radius_bounds_are_lengths(self):
        rule = self._rule(min_radius=Quantity(0.6, "cm"))
        faces = [cylinder(1, radius=5.0), cylinder(2, radius=9.0)]
        self.assertEqual(list(rule.evaluate(faces).references), ["Face2"])

    def test_a_serialized_predicate_tree_is_accepted(self):
        rule = self._rule(rule=Or((SurfaceTypeIs("planar"), IsOpening())).to_dict())
        faces = [plane(1), cylinder(2), cylinder(3, is_opening=True)]
        self.assertEqual(list(rule.evaluate(faces).references), ["Face1", "Face3"])

    def test_a_whole_serialized_rule_is_accepted(self):
        saved = SelectionRuleDefinition.create(
            predicate=SurfaceTypeIs("cylindrical"), name="bores"
        )
        rule = self._rule(rule=saved.to_dict())
        self.assertEqual(rule.name, "bores")
        self.assertEqual(rule.evaluate([plane(1), cylinder(2)]).count, 1)

    def test_legacy_parameters_narrow_a_given_tree(self):
        """Dropping a parameter the caller passed is how a rule selects the
        wrong faces, so the two sources conjoin."""
        rule = self._rule(
            rule=SurfaceTypeIs("cylindrical").to_dict(),
            min_radius=Quantity(6.0, "mm"),
        )
        faces = [cylinder(1, radius=5.0), cylinder(2, radius=9.0), plane(3)]
        self.assertEqual(list(rule.evaluate(faces).references), ["Face2"])

    def test_a_malformed_rule_is_a_command_error(self):
        from foamcad.cad.handlers import GeometryError

        with self.assertRaises(GeometryError):
            self._rule(rule={"predicate": "vibes"})


class TestRuleContextFromRegions(unittest.TestCase):
    """Named regions reach a rule under any of their §12.2 names."""

    def test_regions_and_volumes_are_indexed(self):
        from foamcad.direct.handlers import _rule_context

        revision = new_revision_id()
        table = RegionTable()

        surface = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple.from_display("Main Inlet"),
            role=SemanticRole.INLET,
        )
        volume = SemanticRegion(
            sem_id=new_volume_region_id(),
            names=NameTriple.from_display("Fluid Main"),
            role=SemanticRole.FLUID_VOLUME,
        )
        table.add_region(surface)
        table.add_region(volume)
        table.membership(surface.sem_id, revision).add(
            TopologicalEntityRef("Cut", "Face1", "")
        )
        table.membership(volume.sem_id, revision).add(
            TopologicalEntityRef("Cut", "Face2", "")
        )

        ctx = SimpleNamespace(
            regions=table, revision=SimpleNamespace(rev_id=revision)
        )
        context = _rule_context(ctx, [plane(1), plane(2)])

        self.assertEqual(context.region("Main Inlet"), frozenset({"Face1"}))
        self.assertEqual(context.region("main_inlet"), frozenset({"Face1"}))
        self.assertEqual(context.region(str(surface.sem_id)), frozenset({"Face1"}))
        self.assertEqual(context.volume("Fluid Main"), frozenset({"Face2"}))
        self.assertEqual(context.region("Fluid Main"), frozenset())


class TestMatchEnvelope(unittest.TestCase):
    """`RuleMatch` is what the Facade artifact carries."""

    def test_an_empty_match_is_well_formed(self):
        match = RuleMatch()
        self.assertEqual(match.count, 0)
        self.assertTrue(match.is_empty)
        self.assertEqual(match.to_dict()["count"], 0)

    def test_a_match_carries_the_rule_identity(self):
        rule = SelectionRuleDefinition.create(predicate=Always(), name="everything")
        payload = rule.evaluate(box_faces()).to_dict()
        self.assertEqual(payload["rule_name"], "everything")
        self.assertTrue(payload["rule_id"].startswith("selrule_"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
