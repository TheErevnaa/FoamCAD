# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for the §17 publication contract's two published *numbers*.

A package's manifest is a set of claims about an artifact. Two of those claims
were, until this file existed, false in a way no test could see:

  * §17.2's ``deviation_mm`` did not reach the mesher. ``Shape.tessellate(t)``
    keeps an existing triangulation when it is already at least as fine as the
    request, so every deviation after the first produced the *first* mesh. The
    number in the manifest described a request, not the STL beside it.

  * §17.3's volume-region ``volume`` was the sum of the region's members'
    *face-signature areas*. A volume member is a whole solid and carries no
    face signature, so the sum was over an empty dict and every volume region
    in the product's history published ``"volume": 0`` -- a quantity of the
    wrong dimension, reported as a measurement.

Both are certified here mechanically rather than by inspection. The
tessellation tests drive a shape double that *models the caching behaviour*
(``_CachingShape``), so the test fails if the cache-clearing argument is
dropped, not merely if the call signature changes. The manifest tests give the
volume region signatures whose areas sum to a recognisable wrong answer, so a
regression to the area sum produces that number rather than a near miss.

Pure CPython: ``foamcad.publish.handlers`` imports FoamCAD lazily and
``foamcad.publication.manifest`` may not import it at all (Contract 7), so the
whole contract above is testable on a bare interpreter. The kernel's own
behaviour is certified in corpus/publish by Test/publish_corpus_check.py.
"""

from __future__ import annotations

import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability.modes import BuildProfile, OperatingMode, resolve  # noqa: E402
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Quantity, Source  # noqa: E402
from foamcad.publication.manifest import (  # noqa: E402
    SoftwareVersions,
    build_manifest,
)
from foamcad.publish import handlers  # noqa: E402
from foamcad.publish.handlers import (  # noqa: E402
    DEFAULT_DEVIATION_MM,
    PublishError,
    angular_deflection_rad,
)
from foamcad.revision.model import Revision  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    GeometricSignature,
    NameTriple,
    PublishIntent,
    RegionTable,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
    new_publication_id,
    new_revision_id,
    new_surface_region_id,
    new_volume_region_id,
)

SOFTWARE = SoftwareVersions(foamcad="0.0.1", core="1.1.1", occt="7.8.1")


# --------------------------------------------------------------- doubles


class _Vec:
    """A tessellation vertex: what the STL writer reads off a kernel point."""

    __slots__ = ("x", "y", "z")

    def __init__(self, x, y, z):
        self.x, self.y, self.z = float(x), float(y), float(z)


def _mesh(tolerance: float):
    """A triangulation whose size is a function of the tolerance it was built at.

    Deliberately monotone and deterministic: `triangles(t) = round(1/t)`. The
    tests never assert the count itself -- they assert that a *different*
    tolerance produces a *different* count, which is the property §17.2 needs
    and the one that was missing.
    """
    count = max(1, int(round(1.0 / tolerance)))
    points = []
    facets = []
    for i in range(count):
        base = len(points)
        points.extend([_Vec(i, 0, 0), _Vec(i + 1, 0, 0), _Vec(i, 1, 0)])
        facets.append((base, base + 1, base + 2))
    return points, facets


class _CachingShape:
    """Models `BRepMesh_IncrementalMesh` as `Shape.tessellate` reaches it.

    The kernel keeps an existing triangulation when it is already at least as
    fine as the request, and only rebuilds when asked for something finer.
    FoamCAD's second argument runs `BRepTools::Clean` first, which discards it.

    That is the whole defect, in six lines: a shape tessellated once at 0.001 mm
    answers every later request -- 0.01, 0.1, 5 -- with the 0.001 mm mesh.
    """

    def __init__(self):
        #: The tolerance the currently-held triangulation was built at.
        self.triangulation: float | None = None
        self.calls: list[tuple] = []
        self.Volume = 240000.0

    def tessellate(self, tolerance, clean=False):
        self.calls.append((tolerance, bool(clean)))
        if clean:
            self.triangulation = None
        if self.triangulation is None or self.triangulation > tolerance:
            self.triangulation = tolerance
        return _mesh(self.triangulation)


class _LegacyShape(_CachingShape):
    """A runtime whose `Shape.tessellate` predates the cache-clearing flag."""

    def tessellate(self, tolerance, clean=None):  # noqa: ARG002
        if clean is not None:
            raise TypeError("tessellate() takes exactly 1 argument")
        return super().tessellate(tolerance, False)


class _Obj:
    def __init__(self, name, shape):
        self.Name = name
        self.Shape = shape


class _Doc:
    Name = "TestDoc"

    def __init__(self, objects):
        self._objects = {o.Name: o for o in objects}

    def getObject(self, name):
        return self._objects.get(name)


# --------------------------------------------------------------- fixtures


class _ContextFixture(unittest.TestCase):
    """A HandlerContext with a real region table and a doubled document."""

    def setUp(self):
        self.rev = new_revision_id()
        self.table = RegionTable()
        self.tmp = tempfile.mkdtemp(prefix="foamcad_pubtest_")

    def surface(self, display, role=SemanticRole.WALL, faces=("Face1",),
                area=100.0, intent=PublishIntent.PUBLISH_AS_SURFACE,
                object_name="Solid"):
        region = SemanticRegion(
            sem_id=new_surface_region_id(),
            names=NameTriple.from_display(display),
            role=role,
            intent=intent,
        )
        self.table.add_region(region)
        membership = self.table.membership(region.sem_id, self.rev)
        for face in faces:
            membership.add(
                TopologicalEntityRef(object_name, face),
                GeometricSignature(
                    surface_type=SurfaceType.PLANE,
                    area=area,
                    centroid=(0.0, 0.0, 0.0),
                    normal=(0.0, 0.0, 1.0),
                ),
            )
        return region

    def volume(self, display, members=(("Solid", ""),),
               role=SemanticRole.FLUID_VOLUME, signature_area=None):
        """A published volume region.

        `signature_area` exists to pin the defect: a volume region *may* carry
        face signatures (a reconciler that seeded them, an import), and when it
        does, the old code published their sum as the volume. Giving it a
        recognisable value makes a regression produce that number rather than a
        plausible one.
        """
        region = SemanticRegion(
            sem_id=new_volume_region_id(),
            names=NameTriple.from_display(display),
            role=role,
            intent=PublishIntent.FLUID_VOLUME,
        )
        self.table.add_region(region)
        membership = self.table.membership(region.sem_id, self.rev)
        for object_name, subelement in members:
            signature = None
            if signature_area is not None:
                signature = GeometricSignature(
                    surface_type=SurfaceType.PLANE,
                    area=signature_area,
                    centroid=(0.0, 0.0, 0.0),
                )
            membership.add(
                TopologicalEntityRef(object_name, subelement), signature
            )
        return region

    def context(self, command_id, document=None, **params):
        params.setdefault("output_dir", self.tmp)
        return HandlerContext(
            command=Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.rev,
                idempotency_key="t-1",
                params=params,
            ),
            revision=Revision(rev_id=self.rev),
            regions=self.table,
            policy=resolve(BuildProfile.STANDARD, OperatingMode.STANDARD),
            document=document,
        )

    def run_tessellation(self, ctx):
        """Run the handler with §12.16's gate stubbed out.

        The gate is certified by Test/test_validate.py and by corpus/publish's
        `undernamed_is_blocked`; stubbing it here keeps these tests about the
        one thing they are about -- whether the published deviation describes
        the published mesh.
        """
        with mock.patch.object(
            handlers, "_validate", return_value=(_Report(), ["f"], _passed_categories())
        ), mock.patch.object(handlers, "_refuse_if_unpublishable"):
            handlers.generate_tessellation(ctx)
        return next(
            a for a in ctx.artifacts if a.kind == "tessellation"
        )


class _Report:
    is_publishable = True
    blocking: list = []

    def summary(self):
        return {}


def _passed_categories():
    """A checked-and-passed row per required category.

    `_validate` returns the §12.16 gate's per-category evidence alongside the
    report, and `_refuse_if_unpublishable` refuses when any row is unchecked.
    Stubbing the gate therefore has to supply rows that were checked, or the
    stub would assert something the real gate never says.
    """
    return [
        {
            "id": category_id,
            "label": label,
            "checked": True,
            "passed": True,
            "blocking": 0,
            "warnings": 0,
            "finding_ids": [],
            "checks": [],
            "unchecked_reasons": [],
        }
        for category_id, label in handlers.REQUIRED_VALIDATION_CATEGORIES
    ]


def _stl_triangle_count(path) -> int:
    return sum(
        1 for line in Path(path).read_text(encoding="ascii").splitlines()
        if line.strip().startswith("facet normal")
    )


# ------------------------------------------------ §17.2 the deviation number


class TestAngularDeflection(unittest.TestCase):
    """The second tessellation criterion, and where it takes over.

    `angular_deflection_rad` mirrors `defaultAngularDeflection` in
    src/Mod/Part/App/TopoShape.cpp: `min(0.1, linear*5 + 0.005)` radians. It is
    asserted against the formula rather than against measured triangle counts,
    because it is the *reason* the linear deviation stops mattering above a
    threshold, and a package that publishes `deviation_is_upper_bound: true`
    owes the reader the criterion that actually bound the mesh.
    """

    def test_matches_foamcads_derivation(self):
        for linear in (0.0001, 0.001, 0.005, 0.01, 0.019):
            with self.subTest(linear=linear):
                self.assertAlmostEqual(
                    angular_deflection_rad(linear), linear * 5.0 + 0.005, places=12
                )

    def test_clamps_at_a_tenth_of_a_radian(self):
        for linear in (0.02, 0.1, 1.0, 5.0, 1000.0):
            with self.subTest(linear=linear):
                self.assertEqual(angular_deflection_rad(linear), 0.1)

    def test_saturation_threshold_is_where_the_clamp_binds(self):
        """0.019 mm: the largest deviation whose angular term is still active.

        Above it, two different requests derive the same angular criterion, and
        on a curved face that criterion is the one that decides the facet count.
        This is the bound the package documents, so it is asserted rather than
        described.
        """
        threshold = (0.1 - 0.005) / 5.0
        self.assertAlmostEqual(threshold, 0.019, places=12)
        self.assertLess(angular_deflection_rad(threshold - 1e-9), 0.1)
        self.assertEqual(angular_deflection_rad(threshold + 1e-9), 0.1)

    def test_is_monotone_below_the_clamp(self):
        values = [angular_deflection_rad(d) for d in (0.001, 0.002, 0.005, 0.01)]
        self.assertEqual(values, sorted(values))
        self.assertEqual(len(set(values)), 4)


class TestDeviationParameter(_ContextFixture):
    """Contract A.3 for §17.2's deviation: a length, carrying its unit."""

    def _deviation(self, **params):
        return handlers._deviation_mm(
            self.context("PUB.GENERATE_TESSELLATION", **params)
        )

    def test_absent_uses_the_documented_default(self):
        self.assertEqual(self._deviation(), DEFAULT_DEVIATION_MM)

    def test_fractional_millimetres_are_accepted(self):
        """The value a caller most wants, and the one that used to crash.

        A `Quantity` reached the handler and was used as a number; a bare float
        never got past the Facade. Both spellings of "half a millimetre" were
        therefore unavailable, which made the deviation parameter unusable
        end-to-end even where it did work.
        """
        for value in (0.5, 0.1, 0.01, 0.001, 0.0001):
            with self.subTest(value=value):
                self.assertAlmostEqual(
                    self._deviation(deviation_mm=Quantity(value, "mm")), value
                )

    def test_units_are_converted(self):
        cases = [
            (Quantity(20.0, "um"), 0.02),
            (Quantity(0.001, "m"), 1.0),
            (Quantity(1.0, "cm"), 10.0),
            (Quantity(0.001, "in"), 0.0254),
        ]
        for quantity, expected in cases:
            with self.subTest(quantity=str(quantity)):
                self.assertAlmostEqual(self._deviation(deviation_mm=quantity), expected)

    def test_bare_numbers_are_millimetres_int_as_well_as_float(self):
        """A length is a length however it is spelled.

        PLAN-024 BUG-2741 (lead's ruling, lane 1-G): ``deviation_mm`` names its
        unit, so a plain number is millimetres on every tessellating op. This
        test used to assert that bare numbers were refused; the principle it
        guarded still holds -- `1` and `1.0` give the same physical value -- so
        both are accepted alike, and what is not a number is still refused.
        """
        for value, expected in ((1, 1.0), (0.5, 0.5), (2.0, 2.0)):
            with self.subTest(value=value):
                self.assertEqual(self._deviation(deviation_mm=value), expected)
        for value, why in ((0, "positive finite"), ("0.5", "Quantity"), (None, "Quantity"), (True, "Quantity")):
            with self.subTest(value=value):
                with self.assertRaises(PublishError) as raised:
                    self._deviation(deviation_mm=value)
                self.assertIn(why, str(raised.exception))

    def test_non_positive_and_non_finite_are_refused(self):
        for value in (0.0, -1.0, float("inf"), float("nan")):
            with self.subTest(value=value):
                with self.assertRaises(PublishError) as raised:
                    self._deviation(deviation_mm=Quantity(value, "mm"))
                self.assertIn("positive finite", str(raised.exception))

    def test_a_unit_of_the_wrong_dimension_is_refused(self):
        with self.assertRaises(PublishError) as raised:
            self._deviation(deviation_mm=Quantity(1.0, "deg"))
        self.assertIn("not a valid length", str(raised.exception))


class TestDeviationDrivesTheMesher(_ContextFixture):
    """§17.2: the published deviation must describe the published mesh.

    Driven against `_CachingShape`, which reproduces the kernel behaviour that
    caused the defect. A handler that drops the cache-clearing argument fails
    these tests; a handler that merely records a different number does not pass
    them.
    """

    def _fixture(self, shape_class=_CachingShape):
        shape = shape_class()
        self.surface("Skin")
        document = _Doc([_Obj("Solid", shape)])
        return shape, document

    def _tessellate_at(self, document, deviation, out):
        ctx = self.context(
            "PUB.GENERATE_TESSELLATION",
            document=document,
            output_dir=str(out),
            deviation_mm=Quantity(deviation, "mm"),
        )
        artifact = self.run_tessellation(ctx)
        return artifact, ctx

    def test_the_double_reproduces_the_defect(self):
        """First, prove the double is a real reproduction and not a strawman.

        Called without the flag, a shape meshed at 0.001 mm answers a 0.1 mm
        request with the 0.001 mm mesh -- 1000 triangles, not 10. This is the
        observed FoamCAD behaviour (a cylinder R=15 tessellated at 0.001 mm
        then at 0.1 mm returns 5024 triangles both times).
        """
        shape = _CachingShape()
        _, fine = shape.tessellate(0.001)
        _, coarse = shape.tessellate(0.1)
        self.assertEqual(len(fine), len(coarse))

        cleared = _CachingShape()
        _, fine = cleared.tessellate(0.001, True)
        _, coarse = cleared.tessellate(0.1, True)
        self.assertNotEqual(len(fine), len(coarse))

    def test_two_deviations_produce_two_meshes(self):
        _, document = self._fixture()
        counts = {}
        for deviation in (0.001, 0.01, 0.1):
            out = Path(self.tmp) / f"d{deviation}"
            artifact, _ = self._tessellate_at(document, deviation, out)
            counts[deviation] = artifact.payload["triangles"]
        self.assertEqual(len(set(counts.values())), 3, counts)
        self.assertGreater(counts[0.001], counts[0.01])
        self.assertGreater(counts[0.01], counts[0.1])

    def test_a_coarse_request_after_a_fine_one_is_coarse(self):
        """The defect, exactly: order must not decide the answer.

        A publish at 0.001 mm followed by a publish at 0.1 mm must produce the
        0.1 mm mesh. Before the fix the second publish silently republished the
        first mesh while its manifest said 0.1.
        """
        _, document = self._fixture()
        fine, _ = self._tessellate_at(document, 0.001, Path(self.tmp) / "fine")
        coarse, _ = self._tessellate_at(document, 0.1, Path(self.tmp) / "coarse")

        fresh_shape, fresh_document = self._fixture()
        alone, _ = self._tessellate_at(fresh_document, 0.1, Path(self.tmp) / "alone")

        self.assertEqual(coarse.payload["triangles"], alone.payload["triangles"])
        self.assertNotEqual(coarse.payload["triangles"], fine.payload["triangles"])

    def test_the_cache_clearing_flag_reaches_the_kernel(self):
        shape, document = self._fixture()
        self._tessellate_at(document, 0.01, Path(self.tmp) / "flag")
        self.assertEqual(shape.calls, [(0.01, True)])

    def test_the_file_carries_the_count_the_operation_reports(self):
        """§17.2 is a claim about the artifact, so the artifact is counted.

        A payload that agreed with the handler's own bookkeeping but not with
        the STL would still be a false description.
        """
        _, document = self._fixture()
        out = Path(self.tmp) / "file"
        artifact, _ = self._tessellate_at(document, 0.002, out)
        self.assertEqual(
            _stl_triangle_count(out / "geometry.stl"), artifact.payload["triangles"]
        )
        self.assertEqual(artifact.payload["triangles"], 500)

    def test_repeating_one_deviation_is_repeatable(self):
        _, document = self._fixture()
        first, _ = self._tessellate_at(document, 0.005, Path(self.tmp) / "r1")
        second, _ = self._tessellate_at(document, 0.005, Path(self.tmp) / "r2")
        self.assertEqual(first.payload["triangles"], second.payload["triangles"])

    def test_a_runtime_without_the_flag_falls_back_and_says_so(self):
        """A bounded limitation, published as one rather than crashed on.

        FoamCAD's `tessellate` grew the flag in 0.19. On an older runtime the
        publish still succeeds -- refusing would be worse -- but the caller is
        told the mesh may be finer than the deviation recorded beside it.
        """
        shape, document = self._fixture(_LegacyShape)
        shape.tessellate(0.001)  # something triangulated it earlier
        ctx = self.context(
            "PUB.GENERATE_TESSELLATION",
            document=document,
            output_dir=str(Path(self.tmp) / "legacy"),
            deviation_mm=Quantity(0.1, "mm"),
        )
        self.run_tessellation(ctx)
        self.assertTrue(
            any("cache-clearing flag" in w for w in ctx.warnings), ctx.warnings
        )


class TestTessellationArtifact(_ContextFixture):
    """What §17.2 records beside the mesh, and what it claims about it."""

    def _publish(self, deviation=None):
        self.surface("Skin")
        document = _Doc([_Obj("Solid", _CachingShape())])
        params = {"document": document, "output_dir": str(Path(self.tmp) / "a")}
        if deviation is not None:
            params["deviation_mm"] = Quantity(deviation, "mm")
        return self.run_tessellation(
            self.context("PUB.GENERATE_TESSELLATION", **params)
        )

    def test_records_both_criteria_and_labels_the_bound(self):
        artifact = self._publish(0.002)
        self.assertEqual(artifact.payload["deviation_mm"], 0.002)
        self.assertAlmostEqual(
            artifact.payload["angular_deflection_rad"], angular_deflection_rad(0.002)
        )
        self.assertIs(artifact.payload["deviation_is_upper_bound"], True)

    def test_the_recorded_deviation_is_in_millimetres_after_conversion(self):
        self.surface("Skin")
        document = _Doc([_Obj("Solid", _CachingShape())])
        artifact = self.run_tessellation(self.context(
            "PUB.GENERATE_TESSELLATION",
            document=document,
            output_dir=str(Path(self.tmp) / "u"),
            deviation_mm=Quantity(20.0, "um"),
        ))
        self.assertAlmostEqual(artifact.payload["deviation_mm"], 0.02)

    def test_the_default_is_recorded_when_none_is_asked_for(self):
        artifact = self._publish()
        self.assertEqual(artifact.payload["deviation_mm"], DEFAULT_DEVIATION_MM)

    def test_the_bound_claim_is_conservative_not_exact(self):
        """`deviation_is_upper_bound` is the honest form of the claim.

        Above the 0.019 mm threshold the angular criterion binds instead, so
        the mesh is finer than the request. Finer is inside the bound; the flag
        says the package promises a bound and not an achieved chordal error.
        """
        for deviation in (0.05, 0.5, 5.0):
            with self.subTest(deviation=deviation):
                self.assertEqual(angular_deflection_rad(deviation), 0.1)
        artifact = self._publish(5.0)
        self.assertIs(artifact.payload["deviation_is_upper_bound"], True)


# ------------------------------------------- §17.3 the volume-region volume


class TestVolumeRegionVolume(_ContextFixture):
    """A volume region's `volume` is the enclosed volume of its solids.

    It was the sum of the region's face-signature areas, which for a volume
    member is a sum over an empty dict. Every volume region ever published
    carried `"volume": 0` beside a `body_count` of 1.
    """

    def _manifest(self, body_volumes=None):
        return build_manifest(
            table=self.table,
            revision=self.rev,
            publication=new_publication_id(),
            project_id="p",
            document_name="d",
            software=SOFTWARE,
            body_volumes=body_volumes,
        )

    def test_publishes_the_measured_solid_volume(self):
        self.volume("Air")
        manifest = self._manifest({"Solid": 240000.0})
        self.assertEqual(len(manifest.volumes), 1)
        self.assertEqual(manifest.volumes[0].volume, 240000.0)
        self.assertEqual(manifest.volumes[0].body_count, 1)

    def test_is_not_the_signature_area_sum(self):
        """The regression, pinned by a number that cannot arrive by accident.

        The region carries face signatures totalling 777.0 mm^2 and solids
        totalling 240000 mm^3. A manifest reporting 777.0 -- or 0.0, the sum
        over an empty signature dict -- has reverted.
        """
        self.volume("Air", members=(("Solid", ""),), signature_area=777.0)
        manifest = self._manifest({"Solid": 240000.0})
        self.assertEqual(manifest.volumes[0].volume, 240000.0)
        self.assertNotEqual(manifest.volumes[0].volume, 777.0)
        self.assertNotEqual(manifest.volumes[0].volume, 0.0)

    def test_several_bodies_sum(self):
        self.volume("Air", members=(("A", ""), ("B", "")))
        manifest = self._manifest({"A": 1000.0, "B": 250.5})
        self.assertEqual(manifest.volumes[0].volume, 1250.5)
        self.assertEqual(manifest.volumes[0].body_count, 2)

    def test_a_body_listed_twice_is_counted_once(self):
        region = self.volume("Air", members=(("A", ""),))
        membership = self.table.membership(region.sem_id, self.rev)
        membership.members.append(TopologicalEntityRef("A", ""))
        self.assertEqual(membership.member_count, 2)
        manifest = self._manifest({"A": 1000.0})
        self.assertEqual(manifest.volumes[0].volume, 1000.0)

    def test_a_subelement_member_is_keyed_by_its_full_reference(self):
        self.volume("Air", members=(("Compound", "Solid2"),))
        manifest = self._manifest({"Compound.Solid2": 42.0, "Compound": 999.0})
        self.assertEqual(manifest.volumes[0].volume, 42.0)

    def test_unmeasured_publishes_null_not_zero(self):
        """`None` says "not measured"; `0.0` claims the domain is empty.

        A zero is reconciled downstream against a real cell zone and reported
        as a total mismatch, which sends a mesh engineer looking for a geometry
        fault that does not exist.
        """
        self.volume("Air")
        for body_volumes in (None, {}, {"Other": 1.0}):
            with self.subTest(body_volumes=body_volumes):
                manifest = self._manifest(body_volumes)
                self.assertIsNone(manifest.volumes[0].volume)

    def test_one_unmeasured_body_makes_the_whole_region_unmeasured(self):
        self.volume("Air", members=(("A", ""), ("B", "")))
        manifest = self._manifest({"A": 1000.0})
        self.assertIsNone(manifest.volumes[0].volume)

    def test_surface_regions_still_publish_area(self):
        """The area path is the one that was correct; it must stay correct."""
        self.surface("Walls", faces=("Face1", "Face2"), area=1200.0)
        self.volume("Air")
        manifest = self._manifest({"Solid": 240000.0})
        self.assertEqual(manifest.surfaces[0].area, 2400.0)

    def test_the_field_survives_serialization(self):
        self.volume("Air")
        payload = json.loads(self._manifest({"Solid": 240000.0}).to_json())
        volumes = payload["semantics"]["volumes"]
        self.assertEqual(volumes[0]["volume"], 240000.0)

    def test_null_survives_serialization_as_null(self):
        self.volume("Air")
        payload = json.loads(self._manifest(None).to_json())
        self.assertIsNone(payload["semantics"]["volumes"][0]["volume"])


class TestBodyVolumeMeasurement(_ContextFixture):
    """`_body_volumes`: the kernel side of the same field.

    `manifest.py` is pure Python by Contract 7, so the measurement is taken by
    the adapter and handed over. This is that hand-over.
    """

    def _measure(self, document):
        return handlers._body_volumes(
            self.context("PUB.GENERATE_MANIFEST", document=document)
        )

    def test_measures_each_published_volume_regions_solids(self):
        self.volume("Air", members=(("Solid", ""),))
        shape = _CachingShape()
        shape.Volume = 240000.0
        measured = self._measure(_Doc([_Obj("Solid", shape)]))
        self.assertEqual(measured["Solid"], 240000.0)

    def test_ignores_surface_regions(self):
        self.surface("Walls")
        measured = self._measure(_Doc([_Obj("Solid", _CachingShape())]))
        self.assertEqual(measured, {})

    def test_an_unmeasurable_shape_is_left_out_rather_than_zeroed(self):
        self.volume("Air", members=(("Ghost", ""),))

        class _NoShape:
            Name = "Ghost"
            Shape = None

        self.assertEqual(self._measure(_Doc([_NoShape()])), {})

    def test_a_missing_object_is_left_out(self):
        self.volume("Air", members=(("Gone", ""),))
        self.assertEqual(self._measure(_Doc([])), {})

    def test_end_to_end_the_measurement_reaches_the_manifest(self):
        """The adapter and the pure module, joined the way the handler joins them."""
        self.volume("Air", members=(("Solid", ""),), signature_area=777.0)
        shape = _CachingShape()
        shape.Volume = 240000.0
        measured = self._measure(_Doc([_Obj("Solid", shape)]))
        manifest = build_manifest(
            table=self.table,
            revision=self.rev,
            publication=new_publication_id(),
            project_id="p",
            document_name="d",
            software=SOFTWARE,
            body_volumes=measured,
        )
        self.assertEqual(manifest.volumes[0].volume, 240000.0)


class TestChordalBoundArithmetic(unittest.TestCase):
    """The tolerance the corpus derives, restated as arithmetic.

    corpus/publish's cylinder cases assert `0 <= deficit <= 1.5 d/R` from an
    inscribed-n-gon argument. The bound is only meaningful if the derivation
    holds, so the derivation is checked here rather than trusted in a comment.
    """

    def test_inscribed_polygon_deficit_is_within_the_published_bound(self):
        radius = 15.0
        for deviation in (0.001, 0.01, 0.1, 1.0):
            with self.subTest(deviation=deviation):
                bound = 1.5 * deviation / radius
                # The finest n-gon the chordal criterion still permits: the
                # worst case the bound must cover.
                ratio = max(-1.0, min(1.0, 1.0 - deviation / radius))
                half_angle = math.acos(ratio)
                deficit = 1.0 - math.sin(2 * half_angle) / (2 * half_angle)
                self.assertGreaterEqual(deficit, 0.0)
                self.assertLessEqual(deficit, bound)


if __name__ == "__main__":
    unittest.main()
