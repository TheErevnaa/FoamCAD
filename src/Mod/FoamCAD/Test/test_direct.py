# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for selection and the Direct Edit Stack (FC4).

Runs without FoamCAD: the selection predicates are pure functions of FaceInfo
records, which is why they are shaped that way. Geometry is exercised by
fc4_direct_edit_check.py on a runtime.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import (  # noqa: E402
    FINGERPRINT_FIELDS,
    HANDLERS,
    KIND_FILL_FACE,
    KIND_MOVE_FACE,
    KIND_OFFSET_FACE,
    KIND_PULL_CONICAL,
    KIND_PULL_CYLINDRICAL,
    KIND_PULL_PLANAR,
    KIND_PULL_REVOLVE,
    KIND_PULL_SWEEP,
    KIND_SECTION_EDIT,
    KINDS,
    DirectEdit,
    FaceInfo,
    SelectionIntent,
    SelectionRule,
    connected,
    coplanar,
    expand,
    fingerprint_delta,
    free_edge_hashes,
    opposite_normal,
    parallel_normal,
    register_all,
    reorder_blocker,
    same_area,
    same_radius,
    tangent,
)
from foamcad.direct import stack  # noqa: E402
from foamcad.direct.anchor import FaceSignature  # noqa: E402
from foamcad.direct.handlers import _owner_names  # noqa: E402
from foamcad.direct.stack import DirectEditError, _face_index  # noqa: E402
from foamcad.facade import Facade  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


def plane(index, normal=(0, 0, 1), offset=0.0, area=100.0, edges=(), centroid=(0, 0, 0)):
    return FaceInfo(
        reference=f"Face{index}",
        surface_type="Plane",
        area=area,
        centroid=centroid,
        normal=normal,
        radius=None,
        axis=None,
        is_internal=False,
        edge_hashes=frozenset(edges),
        plane_offset=offset,
    )


def cylinder(index, radius=5.0, internal=False, edges=(), area=50.0):
    return FaceInfo(
        reference=f"Face{index}",
        surface_type="Cylinder",
        area=area,
        centroid=(0, 0, 0),
        normal=None,
        radius=radius,
        axis=(0, 0, 1),
        is_internal=internal,
        edge_hashes=frozenset(edges),
    )


class TestCoplanar(unittest.TestCase):
    """6.1: select coplanar faces."""

    def test_same_plane_matches(self):
        self.assertTrue(coplanar(plane(1, offset=10.0), plane(2, offset=10.0)))

    def test_parallel_but_offset_does_not_match(self):
        """Coplanar means same plane, not merely parallel.

        Matching on the normal alone would select every parallel face in the
        model -- a different and usually unwanted intent.
        """
        self.assertFalse(coplanar(plane(1, offset=0.0), plane(2, offset=10.0)))

    def test_different_normal_does_not_match(self):
        self.assertFalse(coplanar(plane(1, normal=(0, 0, 1)), plane(2, normal=(1, 0, 0))))

    def test_non_planar_never_matches(self):
        self.assertFalse(coplanar(plane(1), cylinder(2)))


class TestSameRadius(unittest.TestCase):
    """6.1: select cylindrical faces of the same radius."""

    def test_matching_radius(self):
        self.assertTrue(same_radius(cylinder(1, 5.0), cylinder(2, 5.0)))

    def test_different_radius(self):
        self.assertFalse(same_radius(cylinder(1, 5.0), cylinder(2, 6.0)))

    def test_plane_has_no_radius(self):
        self.assertFalse(same_radius(cylinder(1), plane(2)))


class TestNormals(unittest.TestCase):
    def test_parallel(self):
        self.assertTrue(parallel_normal(plane(1, (0, 0, 1)), plane(2, (0, 0, 1))))
        self.assertFalse(parallel_normal(plane(1, (0, 0, 1)), plane(2, (0, 0, -1))))

    def test_opposite(self):
        """6.1: select faces with parallel or opposite normals."""
        self.assertTrue(opposite_normal(plane(1, (0, 0, 1)), plane(2, (0, 0, -1))))
        self.assertFalse(opposite_normal(plane(1, (0, 0, 1)), plane(2, (0, 0, 1))))


class TestArea(unittest.TestCase):
    def test_same_area(self):
        self.assertTrue(same_area(plane(1, area=100.0), plane(2, area=100.0)))
        self.assertFalse(same_area(plane(1, area=100.0), plane(2, area=200.0)))


class TestAdjacency(unittest.TestCase):
    def test_connected_shares_an_edge(self):
        self.assertTrue(connected(plane(1, edges=(1, 2)), plane(2, edges=(2, 3))))
        self.assertFalse(connected(plane(1, edges=(1, 2)), plane(2, edges=(3, 4))))

    def test_tangent_requires_a_shared_edge(self):
        far = plane(2, edges=(9,))
        self.assertFalse(tangent(plane(1, edges=(1,)), far))


class TestExpand(unittest.TestCase):
    """6.1 / 7.1: grow a selection by intent."""

    def test_single_returns_only_the_seed(self):
        seed = plane(1)
        others = [plane(2), plane(3)]
        self.assertEqual(expand(seed, [seed] + others, SelectionIntent.SINGLE), ["Face1"])

    def test_coplanar_expands(self):
        seed = plane(1, offset=5.0)
        faces = [seed, plane(2, offset=5.0), plane(3, offset=9.0)]
        self.assertEqual(
            expand(seed, faces, SelectionIntent.COPLANAR), ["Face1", "Face2"]
        )

    def test_tangent_chain_is_transitive(self):
        """A fillet running around a part is a chain, not a star.

        Each face is tangent to the *next*; matching only against the seed
        would return its immediate neighbours and stop.
        """
        a = cylinder(1, 3.0, edges=(1, 2))
        b = cylinder(2, 3.0, edges=(2, 3))
        c = cylinder(3, 3.0, edges=(3, 4))
        result = expand(a, [a, b, c], SelectionIntent.TANGENT_CHAIN)
        self.assertEqual(result, ["Face1", "Face2", "Face3"])

    def test_chain_stops_at_a_break(self):
        a = cylinder(1, 3.0, edges=(1, 2))
        b = cylinder(2, 3.0, edges=(2, 3))
        unrelated = cylinder(9, 7.0, edges=(8, 9))
        result = expand(a, [a, b, unrelated], SelectionIntent.TANGENT_CHAIN)
        self.assertEqual(result, ["Face1", "Face2"])

    def test_all_holes(self):
        """6.1: select openings."""
        faces = [
            plane(1),
            cylinder(2, 3.0, internal=True),
            cylinder(3, 5.0, internal=False),
            cylinder(4, 3.0, internal=True),
        ]
        self.assertEqual(
            expand(faces[0], faces, SelectionIntent.ALL_HOLES), ["Face2", "Face4"]
        )

    def test_internal_and_external(self):
        faces = [cylinder(1, internal=True), cylinder(2, internal=False)]
        self.assertEqual(expand(faces[0], faces, SelectionIntent.INTERNAL), ["Face1"])
        self.assertEqual(expand(faces[0], faces, SelectionIntent.EXTERNAL), ["Face2"])

    def test_results_are_deterministic(self):
        """20.5: repeated processing must be identical."""
        faces = [plane(i, offset=0.0) for i in (3, 1, 2)]
        first = expand(faces[0], faces, SelectionIntent.COPLANAR)
        self.assertEqual(first, ["Face1", "Face2", "Face3"])
        self.assertEqual(first, expand(faces[0], faces, SelectionIntent.COPLANAR))


class TestSelectionRule(unittest.TestCase):
    """12.8: rule-based selection, shared with named regions (6.1)."""

    def setUp(self):
        self.faces = [
            plane(1, area=100.0),
            cylinder(2, radius=3.0, internal=True, area=50.0),
            cylinder(3, radius=8.0, internal=False, area=200.0),
        ]

    def test_by_surface_type(self):
        rule = SelectionRule(surface_type="Cylinder")
        self.assertEqual(rule.apply(self.faces), ["Face2", "Face3"])

    def test_by_radius_range(self):
        rule = SelectionRule(surface_type="Cylinder", max_radius=5.0)
        self.assertEqual(rule.apply(self.faces), ["Face2"])

    def test_by_internal(self):
        self.assertEqual(SelectionRule(internal=True).apply(self.faces), ["Face2"])

    def test_by_area_range(self):
        rule = SelectionRule(min_area=60.0)
        self.assertEqual(rule.apply(self.faces), ["Face1", "Face3"])

    def test_combined_predicates(self):
        rule = SelectionRule(surface_type="Cylinder", internal=False, min_radius=5.0)
        self.assertEqual(rule.apply(self.faces), ["Face3"])

    def test_empty_rule_matches_everything(self):
        self.assertEqual(len(SelectionRule().apply(self.faces)), 3)

    def test_rule_is_serialisable(self):
        """6.1: convert a saved selection into a dynamic rule, reinvokable."""
        rule = SelectionRule(surface_type="Cylinder", max_radius=5.0)
        self.assertEqual(rule.to_dict()["surface_type"], "Cylinder")


class TestStackTargets(unittest.TestCase):
    """The Direct Edit Stack's target references."""

    def test_face_index_parsing(self):
        self.assertEqual(_face_index("Face17"), 17)

    def test_malformed_reference_raises(self):
        for bad in ("Edge3", "17", "Face", "FaceX"):
            with self.subTest(bad=bad):
                with self.assertRaises(DirectEditError):
                    _face_index(bad)

    def test_kinds_are_declared(self):
        self.assertIn("pull_planar", KINDS)
        self.assertIn("fill_face", KINDS)

    def test_post_v1_kinds_are_declared(self):
        """A new operation gets a new EditKind, not a new representation.

        3.9's guarantee -- lineage, undo, suppression, inspectability -- comes
        from every direct edit being the same kind of document node. A post-V1
        row that invented its own would opt out of all four.
        """
        for kind in (KIND_PULL_CONICAL, KIND_PULL_REVOLVE, KIND_PULL_SWEEP,
                     KIND_SECTION_EDIT, stack.KIND_REPLACE_FACE, stack.KIND_RESIZE_ROUND,
                     stack.KIND_MOVE_FEATURE, stack.KIND_SHELL):
            with self.subTest(kind=kind):
                self.assertIn(kind, KINDS)
                self.assertIn(kind, stack._COMPUTE)

    def test_new_direct_params_are_declared(self):
        """Resize-round, feature move and target replace reach their handlers."""
        from foamcad.facade.params import DECLARED

        self.assertIn("radius", DECLARED["DIRECT.PULL.EDGE_ROUND"])
        self.assertIn("seed", DECLARED["DIRECT.PULL.EDGE_ROUND"])
        for name in ("feature", "translation", "copy"):
            self.assertIn(name, DECLARED["DIRECT.MOVE.FACE"])
        for name in ("target", "target_face"):
            self.assertIn(name, DECLARED["DIRECT.REPLACE_FACE.ANALYTIC"])


class TestPostV1Options(unittest.TestCase):
    """Kind-specific dimensions (`_OPTIONS`) are declared in exactly one place.

    Three call sites read that table -- the property declaration, `create`, and
    `_option_values` on every recompute. An option declared in one and missing
    from another is a node that recomputes into different geometry than it was
    authored with, which is 3.11's stale state with extra steps.
    """

    def test_every_option_names_a_compute_keyword(self):
        import inspect

        for kind, options in stack._OPTIONS.items():
            compute = stack._COMPUTE[kind]
            accepted = set(inspect.signature(compute).parameters)
            for _name, _type, keyword, _tip in options:
                with self.subTest(kind=kind, keyword=keyword):
                    self.assertIn(keyword, accepted)

    def test_kinds_without_options_declare_none(self):
        """The V1 kinds must stay option-free.

        Adding a property to one of them would change the shape of every
        already-saved document that contains it.
        """
        for kind in (KIND_PULL_PLANAR, KIND_FILL_FACE, KIND_MOVE_FACE,
                     KIND_OFFSET_FACE, KIND_PULL_CYLINDRICAL):
            with self.subTest(kind=kind):
                self.assertNotIn(kind, stack._OPTIONS)


class TestFingerprint(unittest.TestCase):
    """The material comparison DIRECT.STACK.REORDER is verified with.

    Pure dict arithmetic, so it is testable without a kernel -- which is the
    point: the rule that decides whether a reorder is allowed to stand should
    not need a solid to state.
    """

    BASE = {
        "volume_mm3": 1000.0, "area_mm2": 600.0,
        "solids": 1, "faces": 6, "edges": 12,
        "bbox_mm": [0.0, 0.0, 0.0, 10.0, 10.0, 10.0],
    }

    def test_identical_fingerprints_have_no_delta(self):
        self.assertEqual(fingerprint_delta(self.BASE, dict(self.BASE)), [])

    def test_volume_change_is_reported(self):
        moved = dict(self.BASE, volume_mm3=1001.0)
        self.assertTrue(any("volume_mm3" in m for m in fingerprint_delta(self.BASE, moved)))

    def test_topology_change_is_reported_at_equal_volume(self):
        """Volume alone is not identity.

        Two different shapes can share a volume, which is why the fingerprint
        carries the topology counts and the bounding box as well. A test that
        only compared volumes would bless a reorder that rebuilt the body
        differently.
        """
        moved = dict(self.BASE, faces=7)
        self.assertEqual(fingerprint_delta(self.BASE, moved), ["faces 6 -> 7"])

    def test_bbox_change_is_reported_at_equal_volume_and_topology(self):
        moved = dict(self.BASE, bbox_mm=[0.0, 0.0, 5.0, 10.0, 10.0, 15.0])
        self.assertTrue(any("bbox_mm" in m for m in fingerprint_delta(self.BASE, moved)))

    def test_tolerance_absorbs_boolean_noise_but_not_a_real_change(self):
        near = dict(self.BASE, volume_mm3=1000.0 + 1e-9)
        self.assertEqual(fingerprint_delta(self.BASE, near), [])
        real = dict(self.BASE, volume_mm3=1000.0 + 1e-3)
        self.assertNotEqual(fingerprint_delta(self.BASE, real), [])

    def test_every_declared_field_is_actually_compared(self):
        """FINGERPRINT_FIELDS is what the operation record advertises.

        A field named in the record but not compared would be a claim the
        evidence does not support -- 3.10, in miniature.
        """
        for field in FINGERPRINT_FIELDS:
            with self.subTest(field=field):
                moved = dict(self.BASE)
                moved[field] = (
                    [v + 1.0 for v in self.BASE[field]]
                    if field == "bbox_mm" else self.BASE[field] + 1
                )
                self.assertNotEqual(fingerprint_delta(self.BASE, moved), [])


class Plane:  # noqa: N801 - FaceSignature reads the surface's *class name*
    """Stand-in for a planar OCCT surface. Only its name is read."""


class _FakePoint:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class _FakeFace:
    """The four attributes `FaceSignature.of` reads, and nothing else."""

    def __init__(self, area, centroid):
        self.Area = area
        self.CenterOfMass = _FakePoint(*centroid)
        self.Surface = Plane()


class _FakeBoundBox:
    def __init__(self, lo, hi):
        (self.XMin, self.YMin, self.ZMin) = lo
        (self.XMax, self.YMax, self.ZMax) = hi


class _FakeShape:
    def __init__(self, faces=(), bounds=None):
        self.Faces = list(faces)
        if bounds is not None:
            self.BoundBox = _FakeBoundBox(*bounds)

    def isNull(self):
        return False


class TestSectionPlaneGuard(unittest.TestCase):
    """3.8: a section that keeps everything or nothing is not a section.

    Kernel-free on purpose. This guard is the difference between an edit and a
    silent no-op (or a silent annihilation), so it is stated as arithmetic on a
    bounding box and tested as arithmetic on a bounding box -- it must not need
    a solid to be checkable.
    """

    SHAPE = _FakeShape(bounds=((0.0, 0.0, 0.0), (40.0, 30.0, 20.0)))

    def _precheck(self, axis, offset):
        stack.precheck(KIND_SECTION_EDIT, self.SHAPE, [], offset, {"axis": axis})

    def test_a_plane_inside_the_body_is_accepted(self):
        for axis, offset in (("X", 15.0), ("Y", 9.0), ("Z", 12.0)):
            with self.subTest(axis=axis):
                self._precheck(axis, offset)  # must not raise

    def test_a_plane_beyond_the_body_is_refused(self):
        with self.assertRaises(DirectEditError) as caught:
            self._precheck("Z", 99.0)
        self.assertIn("does not cut the body", str(caught.exception))

    def test_a_plane_on_the_face_is_refused(self):
        """Flush with a face means keeping everything or nothing, exactly."""
        for offset in (0.0, 20.0):
            with self.subTest(offset=offset):
                with self.assertRaises(DirectEditError):
                    self._precheck("Z", offset)

    def test_an_unknown_axis_is_refused(self):
        with self.assertRaises(DirectEditError) as caught:
            self._precheck("W", 5.0)
        self.assertIn("unknown axis", str(caught.exception))


class TestFillMessages(unittest.TestCase):
    """G: Fill's refusals say what was wrong with the pick and what to pick."""

    class _Face(_FakeFace):
        def hashCode(self):
            return id(self)

    def _shape(self, count):
        return _FakeShape([self._Face(10.0, (float(i), 0.0, 0.0)) for i in range(count)])

    def test_removing_every_face(self):
        with self.assertRaises(DirectEditError) as caught:
            stack.compute_fill_face(self._shape(2), ["Face1", "Face2"])
        message = str(caught.exception)
        self.assertIn("cannot remove every face of the body", message)
        self.assertIn("Select only the faces of the feature", message)

    def test_a_gap_that_cannot_close(self):
        from unittest import mock

        with mock.patch.multiple(stack, _loop_heal=lambda *a: None, _sew_heal=lambda *a: None,
                                 _defeature_heal=lambda *a: None, _plug_heal=lambda *a: None):
            with self.assertRaises(DirectEditError) as caught:
                stack.compute_fill_face(self._shape(3), ["Face2", "Face3"])
        message = str(caught.exception)
        self.assertIn("Fill could not close the gap left by removing Face2, Face3", message)
        self.assertIn("Select the whole feature", message)
        for jargon in ("OCCT", "7.4", "defeaturing", "['"):
            self.assertNotIn(jargon, message)


class TestFillReach(unittest.TestCase):
    """BUG-2460: Fill refuses a healed body that sticks out of the body's box by more than the body's size."""

    class _Box(_FakeBoundBox):
        @property
        def DiagonalLength(self):
            return sum((getattr(self, a + "Max") - getattr(self, a + "Min")) ** 2 for a in "XYZ") ** 0.5

    BODY = ((0.0, 0.0, 0.0), (100.0, 80.0, 20.0))

    def test_a_fill_inside_the_box_or_a_corner_just_past_it_passes(self):
        stack.check_fill_reach(self._Box(*self.BODY), self._Box(*self.BODY), ["Face1"])
        stack.check_fill_reach(self._Box(*self.BODY), self._Box((0.0, 0.0, 0.0), (100.0, 80.0, 40.0)), ["Face1"])

    def test_the_pavilion_face4_result_is_refused(self):
        # PLAN-021 2A, scratch fill_pavilion.log: body box -> result box of the committed Fill on Face4
        body = self._Box((-53206.9, -28276.7, -500.0), (53100.0, 28276.7, 3900.0))
        result = self._Box((-151605.1, -126559.3, -111336.8), (151343.8, 126559.3, 113036.8))
        with self.assertRaises(stack.FillUnhealable) as caught:
            stack.check_fill_reach(body, result, ["Face4"])
        message = str(caught.exception)
        self.assertIn("removing Face4", message)
        self.assertIn("110,837 mm beyond its own extent along Z, where the body is 4,400 mm across", message)
        self.assertIn("The body is unchanged", message)

    def test_compute_fill_face_runs_the_check_on_the_healed_body(self):
        from unittest import mock

        face = type("F", (_FakeFace,), {"hashCode": lambda self: id(self)})
        body = _FakeShape([face(10.0, (float(i), 0.0, 0.0)) for i in range(3)])
        body.BoundBox = self._Box(*self.BODY)
        healed = _FakeShape()
        healed.BoundBox = self._Box((0.0, 0.0, -30.0), (100.0, 80.0, 20.0))
        with mock.patch.multiple(stack, _resolve_faces=lambda shape, t, s: [shape.Faces[1]],
                                 _loop_heal=lambda *a: None, _sew_heal=lambda *a: healed):
            with self.assertRaises(stack.FillUnhealable):
                stack.compute_fill_face(body, ["Face2"])
            healed.BoundBox = self._Box((0.0, 0.0, -10.0), (100.0, 80.0, 20.0))
            self.assertIs(stack.compute_fill_face(body, ["Face2"]), healed)


class TestRevolveAngleGuard(unittest.TestCase):
    """A revolve of 0 or more than a full turn is not a revolve.

    Beyond 360 degrees the tool sweeps through material it already swept, and
    the volume OCCT returns for that means nothing -- so the corpus's Pappus
    golden would be asserted against a number no theorem predicts.
    """

    def _precheck(self, angle):
        stack.precheck(KIND_PULL_REVOLVE, _FakeShape(), [], 0.0,
                       {"axis": "Z", "angle_deg": angle})

    def test_out_of_range_angles_are_refused(self):
        for angle in (0.0, 361.0, -361.0):
            with self.subTest(angle=angle):
                with self.assertRaises(DirectEditError) as caught:
                    self._precheck(angle)
                self.assertIn("out of range", str(caught.exception))

    def test_a_negative_angle_is_the_other_direction(self):
        """P2 #17: Reverse is a negative angle, not a refusal."""
        for angle in (-90.0, -360.0, 360.0, 0.5):
            with self.subTest(angle=angle):
                stack._check_revolve_angle(angle)  # must not raise


class TestFaceTypeGuard(unittest.TestCase):
    """P2 #19: a wrong face type is refused before a node exists, in plain words.

    Caught only inside execute(), FoamCAD printed it as a Python traceback.
    """

    def test_pull_radius_refuses_planes_and_spheres(self):
        for surface, noun in (("Plane", "a flat face"), ("Sphere", "a spherical face")):
            with self.subTest(surface=surface):
                with self.assertRaises(DirectEditError) as caught:
                    stack._check_face_type(KIND_PULL_CYLINDRICAL, "Face6", surface)
                message = str(caught.exception)
                self.assertIn("Pull Radius works on cylindrical faces only", message)
                self.assertIn(f"Face6 is {noun}", message)
        stack._check_face_type(KIND_PULL_CYLINDRICAL, "Face3", "Cylinder")

    def test_offset_takes_any_face_type(self):
        # BUG-2442: Offset (and Pull on a curved face) offsets curved and freeform faces by the kernel, so no
        # face type is refused up front; what the kernel cannot do is refused by compute_offset_face with the reason.
        self.assertNotIn(KIND_OFFSET_FACE, stack._FACE_TYPE_RULES)

    def test_precheck_applies_it(self):
        class Sphere:  # noqa: N801 - read by class name, like Plane above
            pass

        face = _FakeFace(10.0, (0.0, 0.0, 0.0))
        face.Surface = Sphere()
        with self.assertRaises(DirectEditError) as caught:
            stack.precheck(KIND_PULL_CYLINDRICAL, _FakeShape([face]), ["Face1"], 1.0, {})
        self.assertIn("spherical", str(caught.exception))


class TestSourceSketchChain(unittest.TestCase):
    """TD-L2-001: a Pull stacked on a Pull still finds the imprint's sketch."""

    def test_the_sketch_is_found_below_a_chained_pull(self):
        sketch = SimpleNamespace(Name="Sketch")
        imprint = SimpleNamespace(Name="Box_Imprint", SourceSketch=sketch, Base=None)
        first = SimpleNamespace(Name="Pull", Base=imprint)
        second = SimpleNamespace(Name="Pull001", Base=first)
        self.assertIs(stack._source_sketch(second), sketch)
        self.assertIs(stack._source_sketch(first), sketch)

    def test_no_sketch_and_no_loop(self):
        a = SimpleNamespace(Name="A", Base=None)
        b = SimpleNamespace(Name="B", Base=a)
        a.Base = b  # a cycle must terminate, not hang
        self.assertIsNone(stack._source_sketch(SimpleNamespace(Name="C", Base=a)))


class TestOptionValuesOnOldDocuments(unittest.TestCase):
    """An option added later (Cut, Symmetric) is absent from older saved nodes."""

    def test_missing_properties_fall_back_to_the_compute_default(self):
        node = SimpleNamespace(
            Name="PullRevolve", EditKind=KIND_PULL_REVOLVE,
            PropertiesList=["Axis", "Angle"], Axis="Y",
            Angle=SimpleNamespace(Value=90.0),
        )
        self.assertEqual(stack._option_values(node), {"axis": "Y", "angle_deg": 90.0})


class _Vec:
    """Enough of FoamApp.Vector for a translated centroid."""

    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = x, y, z

    def __sub__(self, other):
        return _Vec(self.x - other.x, self.y - other.y, self.z - other.z)

    @property
    def Length(self):
        return (self.x ** 2 + self.y ** 2 + self.z ** 2) ** 0.5


class _Shift:
    """A translation-only FoamApp.Placement stand-in."""

    Rotation = SimpleNamespace(multVec=lambda v: v)  # identity: translation only

    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.t = (float(x), float(y), float(z))

    def multiply(self, other):
        return _Shift(*(a + b for a, b in zip(self.t, other.t)))

    def inverse(self):
        return _Shift(*(-a for a in self.t))

    def isIdentity(self):
        return self.t == (0.0, 0.0, 0.0)

    def multVec(self, v):
        return _Vec(v.x + self.t[0], v.y + self.t[1], v.z + self.t[2])


class TestPlacementFollow(unittest.TestCase):
    """Lead/agent E: moving or placing the base body is not a changed face.

    A Pull on B's top face went Invalid ("Face6 cannot be relinked") when B was
    moved, because its signatures are world-frame centroids.
    """

    def _relink(self, faces, moved_to, frame=(0.0, 0.0, 0.0)):
        from unittest import mock

        fake = SimpleNamespace(Placement=lambda *a: _Shift(*a[0].t) if a else _Shift(),
                               Vector=_Vec)
        body = SimpleNamespace(Name="B", PropertiesList=["Placement"], Placement=_Shift(*moved_to))
        node = SimpleNamespace(Name="Pull", Base=body, BaseFrame=_Shift(*frame))
        signature = FaceSignature.of(_FakeFace(400.0, (10.0, 10.0, 10.0))).encode()
        with patch_modules({"FoamApp": fake}):
            return stack._relink_placed(node, _FakeShape(faces), ["Face6"], [signature])

    def test_a_moved_body_relinks_by_the_move(self):
        faces = [_FakeFace(400.0, (50.0, 10.0, 0.0)), _FakeFace(400.0, (50.0, 10.0, 10.0))]
        self.assertEqual(self._relink(faces, (40.0, 0.0, 0.0)), [2])

    def test_the_recorded_frame_is_the_start_of_the_move(self):
        faces = [_FakeFace(400.0, (50.0, 10.0, 10.0))]
        self.assertIsNone(self._relink(faces, (40.0, 0.0, 0.0), frame=(15.0, 0.0, 0.0)))
        self.assertEqual(self._relink(faces, (55.0, 0.0, 0.0), frame=(15.0, 0.0, 0.0)), [1])

    def test_a_changed_face_still_refuses(self):
        resized = [_FakeFace(300.0, (50.0, 10.0, 10.0))]
        self.assertIsNone(self._relink(resized, (40.0, 0.0, 0.0)))
        unmoved = [_FakeFace(400.0, (50.0, 10.0, 10.0))]
        self.assertIsNone(self._relink(unmoved, (0.0, 0.0, 0.0)))
        twins = [_FakeFace(400.0, (50.0, 10.0, 10.0)), _FakeFace(400.0, (50.0, 10.0, 10.0))]
        self.assertIsNone(self._relink(twins, (40.0, 0.0, 0.0)))

    def test_twins_are_told_apart_by_the_stored_index(self):
        # ISSUE-26: a move never renumbers faces, so when the stored index is
        # one of several exact matches it is the face; when it is none of
        # them (above), the relink still refuses.
        others = [_FakeFace(1.0, (0.0, 0.0, float(i))) for i in range(4)]
        twins = others + [_FakeFace(400.0, (50.0, 10.0, 10.0)), _FakeFace(400.0, (50.0, 10.0, 10.0))]
        self.assertEqual(self._relink(twins, (40.0, 0.0, 0.0)), [6])

    def test_twins_off_the_stored_index_are_told_apart_by_the_normal(self):
        # ISSUE-26: coincident twins facing opposite ways (a joint), the
        # stored index on neither: the carried normal picks the right one.
        from unittest import mock

        def oriented(normal):
            face = _FakeFace(400.0, (50.0, 10.0, 10.0))
            face.ParameterRange = (0.0, 1.0, 0.0, 1.0)
            face.normalAt = lambda u, v: _FakePoint(*normal)
            return face

        authored = oriented((0.0, 0.0, -1.0))
        authored.CenterOfMass = _FakePoint(10.0, 10.0, 10.0)
        signature = FaceSignature.of(authored).encode()
        fake = SimpleNamespace(Placement=lambda *a: _Shift(*a[0].t) if a else _Shift(),
                               Vector=_Vec)
        body = SimpleNamespace(Name="B", PropertiesList=["Placement"],
                               Placement=_Shift(40.0, 0.0, 0.0))
        node = SimpleNamespace(Name="Pull", Base=body, BaseFrame=_Shift())
        for normals, expected in ((((0, 0, 1), (0, 0, -1)), [2]),
                                  (((0, 0, -1), (0, 0, 1)), [1]),
                                  (((0, 0, -1), (0, 0, -1)), None)):
            faces = [oriented(n) for n in normals]
            with self.subTest(normals=normals), \
                    patch_modules({"FoamApp": fake}):
                self.assertEqual(stack._relink_placed(node, _FakeShape(faces), ["Face6"],
                                                      [signature]), expected)


class TestRevolveAxisLine(unittest.TestCase):
    """ISSUE-26: a stored EdgeN axis line wins over whatever edge is now EdgeN."""

    def test_the_stored_line_is_the_axis(self):
        from unittest import mock

        other = SimpleNamespace(Curve=SimpleNamespace(), Vertexes=[])  # not a line
        shape = SimpleNamespace(Edges=[other] * 8)
        line = stack.encode_axis_line("Edge6", _Vec(10.0, 0.0, 10.0), _Vec(0.0, 1.0, 0.0))
        with patch_modules({"FoamApp": SimpleNamespace(Vector=_Vec)}):
            origin, direction, key = stack._revolve_axis(shape, "Edge6", line)
        self.assertEqual((origin.x, origin.y, origin.z), (10.0, 0.0, 10.0))
        self.assertEqual((direction.x, direction.y, direction.z), (0.0, 1.0, 0.0))
        self.assertEqual(key, "Edge6")

    def test_a_malformed_axis_line_is_ignored(self):
        self.assertIsNone(stack.decode_axis_line(""))
        self.assertIsNone(stack.decode_axis_line("Edge6|1,2|0,0,1"))
        self.assertEqual(stack.decode_axis_line("Edge6|1,2,3|0,0,1"),
                         ("Edge6", (1.0, 2.0, 3.0), (0.0, 0.0, 1.0)))


class TestConicalTaperGuard(unittest.TestCase):
    """A draft angle at or past 90 degrees has no frustum."""

    def test_degenerate_taper_is_refused(self):
        for taper in (90.0, -90.0, 120.0):
            with self.subTest(taper=taper):
                with self.assertRaises(DirectEditError) as caught:
                    stack.precheck(KIND_PULL_CONICAL, _FakeShape(), [], 5.0,
                                   {"taper_deg": taper})
                self.assertIn("draft angle", str(caught.exception))


class TestSweepPathGuard(unittest.TestCase):
    """A sweep with no path is a command that cannot mean anything."""

    def test_a_missing_path_is_refused(self):
        with self.assertRaises(DirectEditError) as caught:
            stack.precheck(KIND_PULL_SWEEP, _FakeShape(), [], 0.0,
                           {"path_shape": None})
        self.assertIn("no edges", str(caught.exception))


def _signature(area, centroid):
    return FaceSignature(
        surface_type="Plane", area=area, centroid=centroid, radius=None
    ).encode()


class _FakeEdit:
    """A stack node with just enough surface for `reorder_blocker`.

    The blocker's structural rules are questions about stored references, not
    about geometry, so they are tested on stored references. `Proxy` is a real
    `DirectEdit`-shaped sentinel because `is_direct_edit` is an isinstance
    check, and a reorder must refuse anything that is not a direct edit.
    """

    def __init__(self, name, targets=(), signatures=(), base=None):
        self.Name = name
        self.Targets = list(targets)
        self.TargetSignatures = list(signatures)
        self.Base = base
        self.Proxy = DirectEdit.__new__(DirectEdit)
        self.InList = []


class TestReorderBlocker(unittest.TestCase):
    """7.7 / 3.8: the structural half of "safe only when independent"."""

    def test_non_adjacent_entries_are_refused(self):
        lower = _FakeEdit("Lower")
        other = _FakeEdit("Other")
        upper = _FakeEdit("Upper", base=other)
        self.assertIn("not stacked directly above", reorder_blocker(upper, lower))

    def test_a_non_direct_edit_is_refused(self):
        class Plain:
            Name = "Box"

        lower = Plain()
        upper = _FakeEdit("Upper", base=lower)
        self.assertIn("direct edits", reorder_blocker(upper, lower))

    def test_the_bottom_of_the_stack_is_refused(self):
        """`lower.Base` is the original feature, and it has no shape here."""
        lower = _FakeEdit("Lower", base=None)
        upper = _FakeEdit("Upper", base=lower)
        self.assertIn("no base", reorder_blocker(upper, lower))

    def test_a_target_the_lower_edit_created_is_refused(self):
        """3.11: a stored reference reinterpreted against earlier state.

        The upper edit names a face whose signature does not appear in the
        shape below the lower edit -- because the lower edit made it. One rung
        lower the reference means nothing, so the swap does not move an entry,
        it destroys the entry's meaning.
        """
        root = _FakeEdit("Root", base=None)
        root.Shape = _FakeShape([_FakeFace(1200.0, (20.0, 15.0, 20.0))])
        lower = _FakeEdit("Lower", ["Face1"], [_signature(1200.0, (20.0, 15.0, 20.0))],
                          base=root)
        upper = _FakeEdit("Upper", ["Face1"], [_signature(1200.0, (20.0, 15.0, 25.0))],
                          base=lower)
        blocker = reorder_blocker(upper, lower)
        self.assertIn("depends on", blocker)
        self.assertIn("Lower", blocker)

    def test_shared_targets_are_refused(self):
        """Two edits on the same face are order-dependent by construction.

        The upper edit's target resolves fine one rung lower -- rule 1 is
        satisfied -- so this isolates rule 2: whichever runs second acts on
        whatever the first one left, and swapping them changes which that is.
        """
        signature = _signature(1200.0, (20.0, 15.0, 20.0))
        root = _FakeEdit("Root", base=None)
        root.Shape = _FakeShape([_FakeFace(1200.0, (20.0, 15.0, 20.0))])
        lower = _FakeEdit("Lower", ["Face1"], [signature], base=root)
        upper = _FakeEdit("Upper", ["Face1"], [signature], base=lower)
        self.assertIn("same face", reorder_blocker(upper, lower))

    def test_swap_exchanges_the_pair_and_repairs_what_pointed_at_it(self):
        """The pointer surgery, without a kernel to hide it.

        Two properties matter and neither is about geometry. The pair must end
        up in the opposite order on the same root; and anything that stood on
        the pair must still stand on the pair, now pointing at whichever of the
        two ended up on top. A dependent left pointing at the node that sank
        would silently re-root a whole branch of the stack.
        """
        root = _FakeEdit("Root", base=None)
        lower = _FakeEdit("Lower", base=root)
        upper = _FakeEdit("Upper", base=lower)
        above = _FakeEdit("Above", base=upper)
        upper.InList = [above]

        stack.swap(upper, lower)

        self.assertIs(upper.Base, root)
        self.assertIs(lower.Base, upper)
        self.assertIs(above.Base, lower)

    def test_swap_is_its_own_inverse(self):
        """The refusal path undoes the swap by swapping back, so it must."""
        root = _FakeEdit("Root", base=None)
        lower = _FakeEdit("Lower", base=root)
        upper = _FakeEdit("Upper", base=lower)

        stack.swap(upper, lower)
        stack.swap(lower, upper)

        self.assertIs(lower.Base, root)
        self.assertIs(upper.Base, lower)

    def test_independent_targets_are_permitted(self):
        """Both rules satisfied: distinct faces, both present one rung lower."""
        root = _FakeEdit("Root", base=None)
        root.Shape = _FakeShape([
            _FakeFace(1200.0, (20.0, 15.0, 20.0)),
            _FakeFace(1200.0, (20.0, 15.0, 0.0)),
        ])
        lower = _FakeEdit("Lower", ["Face1"], [_signature(1200.0, (20.0, 15.0, 20.0))],
                          base=root)
        upper = _FakeEdit("Upper", ["Face2"], [_signature(1200.0, (20.0, 15.0, 0.0))],
                          base=lower)
        self.assertIsNone(reorder_blocker(upper, lower))


class TestDirectRegistration(unittest.TestCase):
    """3.5 / 6.8: handlers correspond to matrix rows."""

    def setUp(self):
        self.facade = Facade(
            graph=RevisionGraph(),
            regions=RegionTable(),
            capabilities=CapabilityRegistry.from_csv(),
            journal=OperationJournal(),
        )

    def test_all_register(self):
        self.assertEqual(len(register_all(self.facade)), len(HANDLERS))

    def test_every_handler_has_a_matrix_row(self):
        registry = CapabilityRegistry.from_csv()
        missing = sorted(op for op in HANDLERS if op not in registry)
        self.assertEqual(missing, [], f"handlers absent from the matrix: {missing}")

    def test_every_v1_direct_operation_has_a_handler(self):
        """FC4 completion, stated as an assertion."""
        registry = CapabilityRegistry.from_csv()
        v1 = {
            c.operation_id
            for c in registry.family("direct_edit")
            if c.release_class.value == "V1"
        }
        uncovered = sorted(v1 - set(HANDLERS))
        self.assertEqual(uncovered, [], f"V1 direct_edit with no handler: {uncovered}")

    def test_every_post_v1_scoped_operation_has_a_handler(self):
        """The five post-V1 direct rows this work commits.

        Named explicitly rather than derived from `release_class=post_v1`: the
        matrix carries post-V1 rows that are nobody's deliverable yet, and a
        test that swept them all in would fail for reasons unrelated to what it
        is guarding.
        """
        for operation in ("DIRECT.PULL.CONICAL", "DIRECT.PULL.REVOLVE",
                          "DIRECT.PULL.SWEEP", "DIRECT.STACK.REORDER",
                          "DIRECT.SECTION_EDIT"):
            with self.subTest(op=operation):
                self.assertIn(operation, HANDLERS)

    def test_registered_operations_declare_a_facade_command(self):
        """3.5 / 3.10: a registered handler IS a committed Facade command.

        `facade=not_committed` means the product has not committed to reaching
        this operation through the Facade -- so registering a handler for such
        a row makes the matrix say one thing and the code do another, and 3.10
        forbids exactly that direction of drift.

        DIRECT.SECTION_EDIT is the row this work moves. Its handler is now
        registered and certified against corpus/direct/section, so its `facade`
        column must move `not_committed -> required`. The matrix is the
        orchestrator's to edit, so this test is written as a *subset* check
        rather than an equality: it passes both before that edit and after it,
        and starts failing the moment any OTHER handler is registered against a
        row that does not declare a Facade command.
        """
        registry = CapabilityRegistry.from_csv()
        pending = sorted(
            operation for operation in HANDLERS
            if not registry.get(operation).has_facade_command
        )
        self.assertLessEqual(
            set(pending), {"DIRECT.SECTION_EDIT"},
            f"handlers registered against rows with no Facade command: {pending}",
        )

    def test_promoted_nurbs_replace_is_registered_and_no_research_remains(self):
        """ADR-RG7-001 promoted DIRECT.REPLACE_FACE.NURBS out of the research
        table; 3.10 still forbids any research handler on the default surface.
        """
        from foamcad.direct.handlers import RESEARCH_HANDLERS

        self.assertIn("DIRECT.REPLACE_FACE.NURBS", HANDLERS)
        self.assertFalse(set(RESEARCH_HANDLERS) & set(HANDLERS))


# ------------------------------------------------- free edges and provenance
#
# `free_edge_hashes` reads Faces[].Wires[].OrderedEdges and Edges[], and
# `_owner_names` reads Name and getParentGeoFeatureGroup(); nothing else. That
# is small enough to build by hand, which is what lets the two corrections in
# `free_edge_hashes` be tested here rather than only on a kernel.


class _E:
    """An edge. Only its hash code and degeneracy are read."""

    def __init__(self, code, degenerated=False):
        self._code = code
        self.Degenerated = degenerated

    def hashCode(self):
        return self._code


class _W:
    def __init__(self, ordered):
        self.OrderedEdges = list(ordered)


class _F:
    def __init__(self, wires):
        self.Wires = [_W(w) for w in wires]
        self.Edges = [e for w in self.Wires for e in dict.fromkeys(w.OrderedEdges)]


class _S:
    def __init__(self, faces):
        self.Faces = faces
        seen, self.Edges = set(), []
        for face in faces:
            for edge in face.Edges:
                if edge.hashCode() not in seen:
                    seen.add(edge.hashCode())
                    self.Edges.append(edge)


class TestFreeEdgeDetection(unittest.TestCase):
    """9.1 free edges / 12.8 opening status, measured rather than assumed."""

    def test_a_shared_edge_is_not_free(self):
        a, b = _E(1), _E(2)
        shape = _S([_F([[a, b]]), _F([[a, b]])])
        self.assertEqual(free_edge_hashes(shape), frozenset())

    def test_an_edge_used_once_is_free(self):
        a, b = _E(1), _E(2)
        shape = _S([_F([[a, b]]), _F([[a]])])
        self.assertEqual(free_edge_hashes(shape), frozenset({2}))

    def test_a_seam_is_not_free(self):
        """The correction that a naive tally over `face.Edges` gets wrong.

        A cylinder's seam belongs to one face and appears twice in that face's
        wire, once in each direction -- which is what a seam topologically is.
        Counted once per face, every through-bore in a closed plate reported an
        opening; counted per wire use, it correctly reports none.
        """
        top, bottom, seam = _E(1), _E(2), _E(3)
        lateral = _F([[top, seam, bottom, seam]])
        caps = [_F([[top]]), _F([[bottom]])]
        self.assertEqual(free_edge_hashes(_S([lateral] + caps)), frozenset())

    def test_a_degenerate_edge_is_not_free(self):
        """A sphere's poles are zero-length edges used once; they bound nothing."""
        pole, seam = _E(1, degenerated=True), _E(2)
        shape = _S([_F([[pole, seam, seam]])])
        self.assertEqual(free_edge_hashes(shape), frozenset())


class TestOwnerNames(unittest.TestCase):
    """12.8's "parent body or component", read off the document object."""

    def test_no_owner_is_absence_not_a_guess(self):
        self.assertEqual(_owner_names(None), ("", ""))

    def test_a_body_outside_a_container_has_no_component(self):
        owner = SimpleNamespace(Name="Cut001", getParentGeoFeatureGroup=lambda: None)
        self.assertEqual(_owner_names(owner), ("Cut001", ""))

    def test_a_body_inside_a_container_reports_it(self):
        part = SimpleNamespace(Name="Housing")
        owner = SimpleNamespace(Name="Inner", getParentGeoFeatureGroup=lambda: part)
        self.assertEqual(_owner_names(owner), ("Inner", "Housing"))

    def test_an_object_with_no_tree_is_not_an_error(self):
        """A stub object -- which is what half the suite passes -- must not raise."""
        self.assertEqual(_owner_names(SimpleNamespace(Name="Bare")), ("Bare", ""))


class TestMoveTI_A_24(unittest.TestCase):
    """TI-A-24: face rotate is a stack kind; Move Body validates copy/count first."""

    def test_rotate_face_kind_is_declared(self):
        self.assertIn(stack.KIND_ROTATE_FACE, KINDS)
        self.assertIn(stack.KIND_ROTATE_FACE, stack._COMPUTE)
        self.assertEqual([o[2] for o in stack._OPTIONS[stack.KIND_ROTATE_FACE]],
                         ["angle_deg", "axis"])

    def test_move_body_refuses_bad_copy_options(self):
        from foamcad.direct.handlers import move_body
        from foamcad.cad.handlers import GeometryError
        for params in ({"base": "Box", "copy": "yes"}, {"base": "Box", "copy": True, "count": 0},
                       {"base": "Box", "copy": True, "count": 1001},
                       {"base": "Box", "copy": True, "count": 2.5}):
            with self.subTest(params=params):
                ctx = SimpleNamespace(command=SimpleNamespace(
                    command_id="DIRECT.MOVE.BODY", params=params))
                with self.assertRaises(GeometryError):
                    move_body(ctx)


class TestDirectShellFallback(unittest.TestCase):
    """W7-X35 (shell_benchmark_gui_check): an inward open shell the stack's offset-and-cut refuses (the Porsche
    body, ISSUE-35) goes on to CAD.SHELL's open-shell fallback instead of failing the Shell tool."""

    def _run(self, push, shell):
        from unittest import mock
        from foamcad.cad import features
        from foamcad.direct import handlers
        from foamcad.facade.envelope import Quantity
        base = SimpleNamespace(Name="Body", Shape=SimpleNamespace(Faces=[object()] * 6))
        ctx = SimpleNamespace(command=SimpleNamespace(
            command_id="DIRECT.SHELL", params={"base": "Body", "faces": [2], "thickness": Quantity(2.0, "mm"), "inward": True}))
        with mock.patch.object(handlers, "_object", return_value=base), \
                mock.patch.object(handlers, "_require", side_effect=lambda c, k: c.command.params[k]), \
                mock.patch.object(handlers, "_thickness_ok", return_value=False), \
                mock.patch.object(handlers, "_push", side_effect=push) as pushed, \
                mock.patch.object(features, "shell", side_effect=shell) as shelled:
            handlers.direct_shell(ctx)
        return pushed.call_count, shelled.call_count

    def test_a_refused_stack_shell_falls_back_to_cad_shell(self):
        from foamcad.cad.handlers import GeometryError

        def refuse(*_args, **_kwargs):
            raise GeometryError("DIRECT.SHELL: the body cannot be offset inward by 2 mm")
        self.assertEqual(self._run(refuse, None), (1, 1))

    def test_a_stack_shell_that_works_is_kept(self):
        self.assertEqual(self._run(None, None), (1, 0))

    def test_both_failing_names_both(self):
        from foamcad.cad.handlers import GeometryError

        def refuse(*_args, **_kwargs):
            raise GeometryError("offset-and-cut refused")

        def fail(_ctx):
            raise GeometryError("CAD.SHELL: thickness failed")
        with self.assertRaises(GeometryError) as caught:
            self._run(refuse, fail)
        self.assertIn("thickness failed", str(caught.exception))
        self.assertIn("offset-and-cut refused", str(caught.exception))

    def test_a_wall_put_off_is_built_only_when_cad_shell_fails(self):
        """BUG-5044: on the Porsche body one cut of the face-by-face wall takes minutes, CAD.SHELL hollows it."""
        from unittest import mock
        from foamcad.cad.handlers import GeometryError
        from foamcad.direct import handlers, stack
        put_off = []

        def push(*_args, **_kwargs):
            put_off.append(stack._PUT_OFF[0])
            if stack._PUT_OFF[0]:
                raise GeometryError("put off") from stack.ShellPutOffError("put off")
        doc = SimpleNamespace(Objects=[SimpleNamespace(Name="Body")])
        doc.removeObject = lambda name: doc.Objects.remove(next(o for o in doc.Objects if o.Name == name))
        with mock.patch.object(handlers, "_doc", return_value=doc):
            self.assertEqual(self._run(push, None), (1, 1))
        self.assertEqual(put_off, [True])
        self.assertFalse(stack._PUT_OFF[0])

        def fail(_ctx):
            doc.Objects += [SimpleNamespace(Name="Shell_Closed"), SimpleNamespace(Name="Shell_Opening")]
            raise GeometryError("CAD.SHELL: thickness failed")
        put_off.clear()
        with mock.patch.object(handlers, "_doc", return_value=doc):
            self.assertEqual(self._run(push, fail), (2, 1))
        self.assertEqual(put_off, [True, False])
        self.assertEqual([o.Name for o in doc.Objects], ["Body"])



class TestPullConsumes(unittest.TestCase):
    """ISSUE-26: a Pull consumes its target body, and its source only when the
    source is that body or has no solid. Anything else it links (a solid source
    joined into another body, a direction reference) is only read."""

    def test_what_a_pull_consumes(self):
        from foamcad.facade.dispatch import _consumes

        def solid():
            return SimpleNamespace(Shape=SimpleNamespace(Solids=[object()]))

        a, b, ref = solid(), solid(), solid()
        sheet = SimpleNamespace(Shape=SimpleNamespace(Solids=[]))
        join = SimpleNamespace(ResultPolicy="join", Source=a, TargetBody=b, DirectionLink=(ref, []))
        self.assertTrue(_consumes(join, b))
        self.assertFalse(_consumes(join, a))
        self.assertFalse(_consumes(join, ref))
        self.assertTrue(_consumes(SimpleNamespace(ResultPolicy="cut", Source=a, TargetBody=a), a))
        self.assertTrue(_consumes(SimpleNamespace(ResultPolicy="join", Source=sheet, TargetBody=b),
                                  sheet))
        self.assertFalse(_consumes(SimpleNamespace(ResultPolicy="new_body", Source=a,
                                                   TargetBody=None), a))
        self.assertTrue(_consumes(SimpleNamespace(ResultPolicy="new_body", Source=sheet,
                                                  TargetBody=None), sheet))
        self.assertTrue(_consumes(SimpleNamespace(Base=a), a))  # not a Pull: any link

    def test_an_assembly_joint_consumes_nothing(self):
        # BUG-022: a joint only reads the occurrences it places. Read as
        # consumed, isolating a pipeline assembly hid all six of its parts.
        from foamcad.facade.dispatch import _consumes

        part = SimpleNamespace(Shape=SimpleNamespace(Solids=[object()]))
        self.assertFalse(_consumes(SimpleNamespace(JointType="Fixed", Reference1=(part, [])), part))
        self.assertFalse(_consumes(SimpleNamespace(ObjectToGround=part), part))

    def test_a_folder_consumes_nothing(self):
        # CAD.GROUP.ASSIGN: a body filed in a folder is still the model. Read as
        # consumed, its faces left the signatures and its regions went unmapped.
        from foamcad.facade.dispatch import _consumes

        body = SimpleNamespace(Shape=SimpleNamespace(Solids=[object()]))
        folder = SimpleNamespace(Group=[body],
                                 isDerivedFrom=lambda t: t == "App::DocumentObjectGroup")
        self.assertFalse(_consumes(folder, body))

    def test_a_mirror_consumes_nothing(self):
        # BUG-042: CAD.MIRROR copies its source; both halves are the model.
        # Read as consumed, showing the port wing hid the starboard one.
        from foamcad.facade.dispatch import _consumes

        wing = SimpleNamespace(Shape=SimpleNamespace(Solids=[object()]))
        self.assertFalse(_consumes(SimpleNamespace(TypeId="Part::Mirroring", Source=wing), wing))

    def test_a_copy_consumes_nothing(self):
        # BUG-2504: a feature run with copy=true (CAD.SCALE) leaves its source a body; without copy it replaces it.
        import json  # noqa: PLC0415

        from foamcad.facade.dispatch import _consumes

        body = SimpleNamespace(Shape=SimpleNamespace(Solids=[object()]))

        def scaled(copy):
            return SimpleNamespace(PropertiesList=["Params", "Inputs"], Inputs=[body],
                                   Params=json.dumps({"params": {"target": ["S"], "copy": copy}, "properties": {}}))

        self.assertFalse(_consumes(scaled(True), body))
        self.assertTrue(_consumes(scaled(False), body))

    def test_a_reference_is_not_consumed(self):
        # BUG-2508: the record lists what the result replaces; Other is only the vertex scaled about.
        import json  # noqa: PLC0415

        from foamcad.facade.dispatch import _consumes

        target, other = (SimpleNamespace(Name=n, Shape=SimpleNamespace(Solids=[object()])) for n in ("S", "Other"))
        scaled = SimpleNamespace(PropertiesList=["Params", "Inputs"], Inputs=[target, other],
                                 Params=json.dumps({"params": {"target": ["S"], "about": "Other.Vertex1"},
                                                    "properties": {}, "consumed": ["S"]}))
        self.assertTrue(_consumes(scaled, target))
        self.assertFalse(_consumes(scaled, other))


class TestAxisLineIdentity(unittest.TestCase):
    """ISSUE-26: the stored revolve axis line carries its edge's identity."""

    def test_identity_round_trips_and_old_lines_still_decode(self):
        V = SimpleNamespace
        text = stack.encode_axis_line("Edge22", V(x=15.0, y=10.0, z=10.0), V(x=0.0, y=-1.0, z=0.0),
                                      identity="24,10,7,8|Edge6;:M;CUT;:H22:7,E")
        self.assertEqual(stack.decode_axis_line(text),
                         ("Edge22", (15.0, 10.0, 10.0), (0.0, -1.0, 0.0)))
        self.assertEqual(stack._axis_identity(text), ((24, 10, 7, 8), "Edge6;:M;CUT;:H22:7,E"))
        self.assertEqual(stack._identity_text(text), "24,10,7,8|Edge6;:M;CUT;:H22:7,E")
        self.assertEqual(stack.decode_axis_line("Edge6|1,2,3|0,0,1"),
                         ("Edge6", (1.0, 2.0, 3.0), (0.0, 0.0, 1.0)))
        self.assertEqual(stack._axis_identity("Edge6|1,2,3|0,0,1"), (None, ""))


class _V3:
    """Enough of FoamApp.Vector for the axis-edge rematch."""

    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __add__(self, o):
        return _V3(self.x + o.x, self.y + o.y, self.z + o.z)

    def __sub__(self, o):
        return _V3(self.x - o.x, self.y - o.y, self.z - o.z)

    def __mul__(self, k):
        return _V3(self.x * k, self.y * k, self.z * k)

    def dot(self, o):
        return self.x * o.x + self.y * o.y + self.z * o.z

    def cross(self, o):
        return _V3(self.y * o.z - self.z * o.y, self.z * o.x - self.x * o.z,
                   self.x * o.y - self.y * o.x)

    def normalize(self):
        n = self.Length
        self.x, self.y, self.z = self.x / n, self.y / n, self.z / n
        return self

    @property
    def Length(self):
        return self.dot(self) ** 0.5


class Line:  # named so type(curve).__name__ == "Line"
    pass


def _line_edge(a, b):
    return SimpleNamespace(Curve=Line(), Vertexes=[SimpleNamespace(Point=_V3(*a)),
                                                   SimpleNamespace(Point=_V3(*b))])


class TestAxisEdgeGeometricRematch(unittest.TestCase):
    """ISSUE-26: no element map and the topology changed, so the axis edge
    renumbered and moved off its line. The nearest parallel straight edge is
    taken (and the caller warns); two equidistant parallel lines are refused."""

    LINE = "Edge3|10,0,0|0,1,0"  # no identity: renumbered, no map

    def find(self, edges):
        from unittest import mock

        with mock.patch.object(stack, "_foamcad_vector", lambda: _V3):
            return stack._find_axis_edge(SimpleNamespace(Edges=edges), "Edge3", self.LINE)

    def test_the_nearest_parallel_edge_is_followed(self):
        edges = [_line_edge((0, 0, 0), (5, 0, 0)),     # not parallel
                 _line_edge((30, 0, 0), (30, 20, 0)),  # parallel, 20 mm away
                 _line_edge((12, 0, 0), (12, 20, 0))]  # parallel, 2 mm away
        self.assertEqual(self.find(edges), (3, "nearest"))

    def test_collinear_pieces_are_one_axis(self):
        edges = [_line_edge((12, 0, 0), (12, 5, 0)), _line_edge((12, 5, 0), (12, 0, 0)),
                 _line_edge((30, 0, 0), (30, 20, 0))]
        self.assertEqual(self.find(edges), (1, "nearest"))

    def test_equidistant_parallel_lines_are_refused(self):
        edges = [_line_edge((12, 0, 0), (12, 20, 0)), _line_edge((8, 0, 0), (8, 20, 0))]
        self.assertIsNone(self.find(edges))

    def test_no_parallel_edge_is_none(self):
        self.assertIsNone(self.find([_line_edge((0, 0, 0), (5, 0, 0))]))


class TestExactTwinOnADerivedBody(unittest.TestCase):
    """ISSUE-26, F-11-25: an exact twin face on another body, a Pull's result or
    one that has nothing to do with the old body, leaves the name where it is."""

    def reconcile(self, other="Other", **kw):
        from foamcad.semantic import (
            GeometricSignature, NameTriple, PublishIntent, RegionTable, SemanticRegion,
            SemanticRole, SurfaceType, TopologicalEntityRef, new_revision_id,
            new_surface_region_id)
        from foamcad.semantic.reconcile import Reconciler

        def sig(body):
            return GeometricSignature(surface_type=SurfaceType.PLANE, area=100.0,
                                      centroid=(0.0, 5.0, 5.0), normal=(-1.0, 0.0, 0.0),
                                      radius=None, parent_body=body, neighbor_hashes=())

        table, rev1, rev2 = RegionTable(), new_revision_id(), new_revision_id()
        region = SemanticRegion(sem_id=new_surface_region_id(),
                                names=NameTriple.from_display("Inlet"), role=SemanticRole.WALL,
                                intent=PublishIntent.PUBLISH_AS_SURFACE)
        table.add_region(region)
        table.membership(region.sem_id, rev1).add(
            TopologicalEntityRef("Duct", "Face2", "doc"), sig("Duct"))
        after = {"doc#Duct.Face2": sig("Duct"), f"doc#{other}.Face2": sig(other)}
        report = Reconciler(**kw).reconcile(table, from_revision=rev1, to_revision=rev2,
                                            after=after)
        members = sorted(str(m) for m in table.membership(region.sem_id, rev2).members)
        return report.outcomes[0].outcome.name, members

    def test_a_twin_on_a_derived_body_leaves_the_face_on_the_old_body(self):
        self.assertEqual(self.reconcile(), ("ACCEPTED", ["doc#Duct.Face2"]))

    def test_the_name_order_of_the_bodies_does_not_matter(self):
        # BUG-018: a CHT fluid named "Coolant" sorts before its wall "Duct";
        # the name broke the tie, and the wall's region took the fluid's face.
        self.assertEqual(self.reconcile(other="Coolant"), ("ACCEPTED", ["doc#Duct.Face2"]))



class TestUnchangedFaceIsNotASuccessor(unittest.TestCase):
    """BUG-018 residual: a removed r15 bore stub was matched (0.77) to an outer
    r20 stub that had not changed, and the wall's interface side kept it."""

    def reconcile(self, before=None):
        from foamcad.semantic import (
            GeometricSignature, NameTriple, PublishIntent, RegionTable, SemanticRegion,
            SemanticRole, SurfaceType, TopologicalEntityRef, new_revision_id,
            new_surface_region_id)
        from foamcad.semantic.reconcile import Reconciler

        def stub(radius, x):
            return GeometricSignature(surface_type=SurfaceType.CYLINDER,
                                      area=2 * 3.141592653589793 * radius * 10.0,
                                      centroid=(x, 0.0, 30.0), radius=radius, parent_body="Wall")

        table, rev1, rev2 = RegionTable(), new_revision_id(), new_revision_id()
        region = SemanticRegion(sem_id=new_surface_region_id(),
                                names=NameTriple.from_display("Side"), role=SemanticRole.WALL,
                                intent=PublishIntent.PUBLISH_AS_SURFACE)
        table.add_region(region)
        table.membership(region.sem_id, rev1).add(
            TopologicalEntityRef("Wall", "Face3", "doc"), stub(15.0, 150.0))
        # The bore stub (Face3) is gone; the outer stub is unchanged, renumbered.
        after = {"doc#Wall.Face2": stub(20.0, 150.0)}
        report = Reconciler(before=before).reconcile(
            table, from_revision=rev1, to_revision=rev2, after=after)
        members = sorted(str(m) for m in table.membership(region.sem_id, rev2).members)
        return report.outcomes[0].outcome.name, members, stub

    def test_without_the_old_faces_the_look_alike_is_proposed(self):
        # What rung 6 did before: resemblance alone, sent to review.
        outcome, members, _ = self.reconcile()
        self.assertEqual((outcome, members), ("REVIEW", ["doc#Wall.Face2"]))

    def test_an_unchanged_face_is_not_offered_for_a_member_that_went(self):
        _, _, stub = self.reconcile()
        before = {"doc#Wall.Face3": stub(15.0, 150.0), "doc#Wall.Face5": stub(20.0, 150.0)}
        outcome, members, _ = self.reconcile(before=before)
        self.assertEqual(members, [])
        self.assertNotEqual(outcome, "ACCEPTED")

    def test_an_edited_face_still_maps_past_an_unchanged_neighbour(self):
        # A real radius edit, r15 -> r16, beside the unchanged r20 stub.
        _, _, stub = self.reconcile()
        before = {"doc#Wall.Face3": stub(15.0, 150.0), "doc#Wall.Face5": stub(20.0, 150.0)}
        after = {"doc#Wall.Face2": stub(20.0, 150.0), "doc#Wall.Face4": stub(16.0, 150.0)}
        from foamcad.semantic import (NameTriple, PublishIntent, RegionTable, SemanticRegion,
                                      SemanticRole, TopologicalEntityRef, new_revision_id,
                                      new_surface_region_id)
        from foamcad.semantic.reconcile import Reconciler
        table, rev1, rev2 = RegionTable(), new_revision_id(), new_revision_id()
        region = SemanticRegion(sem_id=new_surface_region_id(),
                                names=NameTriple.from_display("Side"), role=SemanticRole.WALL,
                                intent=PublishIntent.PUBLISH_AS_SURFACE)
        table.add_region(region)
        table.membership(region.sem_id, rev1).add(
            TopologicalEntityRef("Wall", "Face3", "doc"), stub(15.0, 150.0))
        Reconciler(before=before).reconcile(table, from_revision=rev1, to_revision=rev2, after=after)
        self.assertEqual([str(m) for m in table.membership(region.sem_id, rev2).members],
                         ["doc#Wall.Face4"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
