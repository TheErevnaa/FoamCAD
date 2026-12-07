# SPDX-License-Identifier: LGPL-2.1-or-later
"""GP7 capability, backend, and geometry evidence.

The GUI implementation plan promotes a deliberately bounded group of
post-V1 tools in GP7.  This module is the matrix corpus named by those rows.
It keeps the governance checks runnable in ordinary Python and adds kernel
evidence when the suite is running inside FoamCAD.

Run without FoamCAD::

    python Test/test_gp7.py

Run the complete geometry suite::

    FoamCADCmd Test/test_gp7.py
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path


MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import (  # noqa: E402
    AutomationSafety,
    Availability,
    CapabilityRegistry,
    ReleaseClass,
)
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import (  # noqa: E402
    Actor,
    Command,
    Facade,
    LifecycleState,
    Source,
)
from foamcad.naming import register_all as register_naming  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    IdKind,
    PublishIntent,
    RegionTable,
    ReviewState,
    SemanticRole,
)

try:  # The governance half of this suite intentionally runs without FoamCAD.
    import FoamApp  # type: ignore  # noqa: E402
    import Part  # type: ignore  # noqa: E402
except ImportError:  # pragma: no cover - selected by the host interpreter
    FoamApp = None
    Part = None


DIAGNOSTICS = frozenset(
    {
        "CAD.INTERFERENCE",
        "CAD.CLEARANCE",
        "CAD.WALL_THICKNESS",
        "CAD.CURVATURE",
    }
)
REPAIRS = frozenset(
    {
        "PREP.REMOVE_DUPLICATES",
        "PREP.REMOVE_EXTRA_EDGES",
        "PREP.FIX_INEXACT_EDGES",
        "PREP.SIMPLIFY",
        "PREP.MERGE_FACES",
    }
)
SEMANTIC_INTENTS = frozenset(
    {
        "SEM.BOUNDARY_GROUP.CREATE",
        "SEM.CELL_ZONE_INTENT.CREATE",
        "SEM.FACE_ZONE_INTENT.CREATE",
    }
)
DIRECT_EDITS = frozenset({"DIRECT.PULL.UP_TO"})
UI_CAPABILITIES = frozenset(
    {
        "UI.REGION.COLOR_BY_REGION",
        "UI.REGION.SHOW_UNASSIGNED",
        "UI.REGION.ISOLATE_DOMAIN",
        "UI.REGION.INTERFACE_XRAY",
        "UI.MODE.SKETCH",
        "UI.MODE.3D",
        "UI.SELECTION.FILTER",
    }
)
FACADE_OPERATIONS = DIAGNOSTICS | REPAIRS | SEMANTIC_INTENTS | DIRECT_EDITS
GP7_CAPABILITIES = FACADE_OPERATIONS | UI_CAPABILITIES


def _facade(*, document=None):
    """Return a minimal governed runtime and the mutable collaborators."""
    graph = RevisionGraph(root_actor="user")
    regions = RegionTable()
    facade = Facade(
        graph=graph,
        regions=regions,
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=document,
    )
    return facade, graph, regions


def _artifact(result, kind):
    return next((item.payload for item in result.artifacts if item.kind == kind), None)


class TestGP7CapabilityAssurance(unittest.TestCase):
    def setUp(self):
        self.registry = CapabilityRegistry.from_csv()

    def test_every_promoted_surface_has_a_post_v1_evidence_row(self):
        for operation in sorted(GP7_CAPABILITIES):
            with self.subTest(operation=operation):
                capability = self.registry.get(operation)
                self.assertIs(capability.release_class, ReleaseClass.POST_V1)
                self.assertIs(capability.gui, Availability.REQUIRED)
                self.assertTrue(capability.certification_corpus)

    def test_facade_operations_declare_complete_execution_surfaces(self):
        for operation in sorted(FACADE_OPERATIONS):
            with self.subTest(operation=operation):
                capability = self.registry.get(operation)
                self.assertIs(capability.facade, Availability.REQUIRED)
                self.assertIs(capability.headless, Availability.REQUIRED)
                self.assertEqual(capability.certification_corpus, "Test/test_gp7.py")

    def test_diagnostics_are_semantically_inert_and_automation_safe(self):
        for operation in sorted(DIAGNOSTICS):
            with self.subTest(operation=operation):
                capability = self.registry.get(operation)
                self.assertEqual(capability.capability_family, "inspection")
                self.assertTrue(capability.is_semantically_inert)
                self.assertIs(
                    capability.automation_safety,
                    AutomationSafety.AUTOMATION_SAFE,
                )
                self.assertEqual(capability.preview, "n/a")
                self.assertEqual(capability.undo_rollback, "n/a")

    def test_repairs_declare_preview_rollback_and_semantic_change(self):
        for operation in sorted(REPAIRS):
            with self.subTest(operation=operation):
                capability = self.registry.get(operation)
                self.assertEqual(capability.capability_family, "geometry_prep")
                self.assertEqual(capability.preview, "required")
                self.assertEqual(capability.undo_rollback, "required")
                self.assertIn("modifies", capability.semantic_impact)
                self.assertIs(
                    capability.automation_safety,
                    AutomationSafety.REVIEW_REQUIRED,
                )

    def test_explicit_intents_and_up_to_declare_their_real_impacts(self):
        for operation in sorted(SEMANTIC_INTENTS):
            with self.subTest(operation=operation):
                capability = self.registry.get(operation)
                self.assertEqual(capability.capability_family, "semantics")
                self.assertEqual(capability.preview, "required")
                self.assertEqual(capability.undo_rollback, "required")
                self.assertIn("creates", capability.semantic_impact)

        pull = self.registry.get("DIRECT.PULL.UP_TO")
        self.assertEqual(pull.capability_family, "direct_edit")
        self.assertEqual(pull.preview, "required")
        self.assertEqual(pull.parameterized, "required")
        self.assertEqual(pull.undo_rollback, "required")
        self.assertEqual(pull.semantic_impact, frozenset({"modifies", "creates"}))

    def test_view_only_capabilities_do_not_claim_a_facade_or_headless_path(self):
        for operation in sorted(UI_CAPABILITIES):
            with self.subTest(operation=operation):
                capability = self.registry.get(operation)
                self.assertEqual(capability.capability_family, "presentation")
                self.assertIs(capability.facade, Availability.NA)
                self.assertIs(capability.headless, Availability.NA)
                self.assertTrue(capability.is_semantically_inert)


class TestGP7BackendRegistration(unittest.TestCase):
    def test_every_facade_operation_is_bound_by_its_own_backend(self):
        facade, _graph, _regions = _facade()
        bound = {
            "cad": set(register_cad(facade)),
            "prep": set(register_prep(facade)),
            "naming": set(register_naming(facade)),
            "direct": set(register_direct(facade)),
        }

        self.assertLessEqual(DIAGNOSTICS, bound["cad"])
        self.assertLessEqual(REPAIRS, bound["prep"])
        self.assertLessEqual(SEMANTIC_INTENTS, bound["naming"])
        self.assertLessEqual(DIRECT_EDITS, bound["direct"])


class TestGP7ExplicitSemanticIntents(unittest.TestCase):
    def setUp(self):
        self.facade, self.graph, self.regions = _facade()
        register_naming(self.facade)
        self.counter = 0

    def command(self, operation, **params):
        self.counter += 1
        return self.facade.execute(
            Command(
                command_id=operation,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.graph.head,
                idempotency_key=f"gp7-sem-{self.counter}",
                params=params,
            )
        )

    def assert_intent(
        self,
        operation,
        *,
        name,
        artifact_kind,
        id_kind,
        intent,
        role,
        members,
    ):
        result = self.command(operation, name=name, members=members)
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertEqual(len(result.semantic_impacts), 1)
        region = self.regions.get_region(result.semantic_impacts[0].sem_id)
        self.assertIs(region.sem_id.kind, id_kind)
        self.assertIs(region.intent, intent)
        self.assertIs(region.role, role)
        self.assertIs(region.review_state, ReviewState.UNREVIEWED)

        membership = self.regions.membership(region.sem_id, self.graph.head)
        self.assertEqual(
            {str(member) for member in membership.members},
            set(members),
        )
        evidence = _artifact(result, artifact_kind)
        self.assertIsNotNone(evidence)
        self.assertEqual(evidence["sem_id"], str(region.sem_id))
        return region

    def test_boundary_group_is_an_explicit_published_surface_group(self):
        self.assert_intent(
            "SEM.BOUNDARY_GROUP.CREATE",
            name="Inlet boundary group",
            artifact_kind="boundary_group_intent",
            id_kind=IdKind.SURFACE_REGION,
            intent=PublishIntent.PUBLISH_AS_SURFACE,
            role=SemanticRole.WALL,
            members=["Domain.Face1", "Domain.Face2"],
        )

    def test_face_zone_records_mesh_intent_without_a_boundary_role(self):
        self.assert_intent(
            "SEM.FACE_ZONE_INTENT.CREATE",
            name="Baffle face zone",
            artifact_kind="face_zone_intent",
            id_kind=IdKind.SURFACE_REGION,
            intent=PublishIntent.PUBLISH_AS_MESH_INTENT,
            role=SemanticRole.ANALYSIS_GROUP,
            members=["Domain.Face3"],
        )

    def test_cell_zone_records_mesh_intent_on_a_volume_identity(self):
        self.assert_intent(
            "SEM.CELL_ZONE_INTENT.CREATE",
            name="Core cell zone",
            artifact_kind="cell_zone_intent",
            id_kind=IdKind.VOLUME_REGION,
            intent=PublishIntent.PUBLISH_AS_MESH_INTENT,
            role=SemanticRole.FLUID_VOLUME,
            members=["Domain"],
        )


@unittest.skipUnless(FoamApp is not None and Part is not None, "requires FoamCAD")
class _FoamCADCase(unittest.TestCase):
    registrations = ()

    def setUp(self):
        self.doc = FoamApp.newDocument("FoamCADGP7Test")
        self.facade, self.graph, self.regions = _facade(document=self.doc)
        for registration in self.registrations:
            registration(self.facade)
        self.counter = 0

    def tearDown(self):
        if self.doc is not None:
            FoamApp.closeDocument(self.doc.Name)
            self.doc = None

    def feature(self, name, shape):
        obj = self.doc.addObject("Part::Feature", name)
        obj.Shape = shape
        self.doc.recompute()
        return obj

    def command(self, operation, **params):
        self.counter += 1
        return self.facade.execute(
            Command(
                command_id=operation,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=self.graph.head,
                idempotency_key=f"gp7-geometry-{self.counter}",
                params=params,
            )
        )


class TestGP7Diagnostics(_FoamCADCase):
    registrations = (register_cad,)

    def setUp(self):
        super().setUp()
        self.left = self.feature("Left", Part.makeBox(10, 10, 10))
        self.overlap = self.feature(
            "Overlap",
            Part.makeBox(10, 10, 10, FoamApp.Vector(5, 0, 0)),
        )
        self.separate = self.feature(
            "Separate",
            Part.makeBox(10, 10, 10, FoamApp.Vector(15, 0, 0)),
        )

    def test_interference_reports_exact_common_volume(self):
        result = self.command(
            "CAD.INTERFERENCE", targets=[self.left.Name, self.overlap.Name]
        )
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        report = _artifact(result, "interference_report")
        self.assertEqual(report["interference_count"], 1)
        self.assertEqual(len(report["pairs"]), 1)
        self.assertTrue(report["pairs"][0]["interferes"])
        self.assertAlmostEqual(report["pairs"][0]["common_volume_mm3"], 500.0, places=6)

    def test_clearance_reports_closest_distance_and_witnesses(self):
        result = self.command(
            "CAD.CLEARANCE", targets=[self.left.Name, self.separate.Name]
        )
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        report = _artifact(result, "clearance_report")
        self.assertAlmostEqual(report["minimum_clearance_mm"], 5.0, places=7)
        self.assertEqual(len(report["pairs"][0]["witness_points_mm"]), 2)
        self.assertFalse(report["pairs"][0]["touching_or_interfering"])

    def test_wall_thickness_reports_the_smallest_opposed_face_gap(self):
        target = self.feature("WallSubject", Part.makeBox(10, 20, 30))
        result = self.command("CAD.WALL_THICKNESS", target=target.Name)
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        report = _artifact(result, "wall_thickness_report")
        self.assertGreaterEqual(report["candidate_count"], 3)
        self.assertAlmostEqual(report["minimum_thickness_mm"], 10.0, places=7)
        self.assertEqual(len(report["minimum_pair"]), 2)

    def test_curvature_identifies_an_analytic_cylinder_radius(self):
        target = self.feature("CylinderSubject", Part.makeCylinder(4, 12))
        cylindrical = next(
            index
            for index, face in enumerate(target.Shape.Faces, 1)
            if type(face.Surface).__name__ == "Cylinder"
        )
        result = self.command("CAD.CURVATURE", target=target.Name, faces=[cylindrical])
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        report = _artifact(result, "curvature_report")
        self.assertEqual(len(report["faces"]), 1)
        sample = report["faces"][0]
        self.assertEqual(sample["surface_type"], "Cylinder")
        self.assertAlmostEqual(sample["analytic_radius_mm"], 4.0, places=7)
        self.assertEqual(len(sample["principal_curvature_per_mm"]), 2)
        # SM-32: a grid of signed extremes; a convex cylinder is +1/r one way, flat the other.
        grid = sample["grid"]
        self.assertEqual((grid["samples_per_side"], grid["samples"]), (8, 64))
        self.assertAlmostEqual(grid["ranges_per_mm"]["max"][0], 0.25, places=9)
        self.assertAlmostEqual(grid["ranges_per_mm"]["min"][1], 0.0, places=9)
        self.assertAlmostEqual(grid["ranges_per_mm"]["mean"][0], 0.125, places=9)
        self.assertAlmostEqual(grid["min_radius_mm"], 4.0, places=7)
        bad = self.command("CAD.CURVATURE", target=target.Name, faces=[cylindrical], samples=0)
        self.assertIsNot(bad.status, LifecycleState.COMMITTED)
        self.assertIn("samples", bad.message)

    def test_curvature_reads_given_vertices_for_the_curvature_map(self):
        # BUG-2653: Curvature Map sends its view-mesh vertices here (a worker) instead of reading them on the GUI.
        target = self.feature("CylinderVertices", Part.makeCylinder(4, 12))
        cylindrical = next(
            index
            for index, face in enumerate(target.Shape.Faces, 1)
            if type(face.Surface).__name__ == "Cylinder"
        )
        points = [[4.0, 0.0, 3.0], [0.0, 4.0, 6.0], [-4.0, 0.0, 9.0]]
        result = self.command("CAD.CURVATURE", target=target.Name, vertices={str(cylindrical): points})
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        report = _artifact(result, "curvature_vertices")
        self.assertEqual((report["object"], report["points"]), (target.Name, 3))
        row = report["principal"][str(cylindrical)]
        self.assertEqual(len(row), 3)
        for k1, k2 in row:  # convex positive: 1/r around, flat along
            self.assertAlmostEqual(max(k1, k2), 0.25, places=7)
            self.assertAlmostEqual(min(k1, k2), 0.0, places=7)
        bad = self.command("CAD.CURVATURE", target=target.Name, vertices={"99": points})
        self.assertIsNot(bad.status, LifecycleState.COMMITTED)
        self.assertIn("Face99", bad.message)
        bad = self.command("CAD.CURVATURE", target=target.Name, vertices={str(cylindrical): [[1.0, 2.0]]})
        self.assertIsNot(bad.status, LifecycleState.COMMITTED)
        self.assertIn("[x, y, z]", bad.message)

    def test_curvature_uses_the_view_nodes_parameters_and_equals_the_projection(self):
        # BUG-2655: Curvature Map sends each vertex's triangulation-node (u, v); no projection, the same values.
        target = self.feature("CylinderNodes", Part.makeCylinder(4, 12))
        shape = target.Shape
        shape.tessellate(0.5)
        cylindrical = next(
            index for index, face in enumerate(shape.Faces, 1) if type(face.Surface).__name__ == "Cylinder"
        )
        face = shape.Faces[cylindrical - 1]
        uv = face.getUVNodes()[:20]
        points = [[p.x, p.y, p.z] for p in (face.valueAt(u, v) for u, v in uv)]
        noded = [p + [u, v] for p, (u, v) in zip(points, uv)]
        with_uv = self.command("CAD.CURVATURE", target=target.Name, vertices={str(cylindrical): noded})
        projected = self.command("CAD.CURVATURE", target=target.Name, vertices={str(cylindrical): points})
        self.assertIs(with_uv.status, LifecycleState.COMMITTED, with_uv.message)
        a = _artifact(with_uv, "curvature_vertices")["principal"][str(cylindrical)]
        b = _artifact(projected, "curvature_vertices")["principal"][str(cylindrical)]
        self.assertEqual(len(a), 20)
        for (a1, a2), (b1, b2) in zip(a, b):
            self.assertAlmostEqual(a1, b1, places=9)
            self.assertAlmostEqual(a2, b2, places=9)
        wrong = [p + [0.0, 0.0] for p in points[1:4]]  # parameters of another point: projected instead
        far = self.command("CAD.CURVATURE", target=target.Name, vertices={str(cylindrical): wrong})
        for k1, k2 in _artifact(far, "curvature_vertices")["principal"][str(cylindrical)]:
            self.assertAlmostEqual(max(k1, k2), 0.25, places=7)

    def test_curvature_reads_comb_teeth_for_the_curvature_map(self):
        # BUG-2656: the combs' teeth are read here (a worker); the GUI only scales them.
        target = self.feature("CylinderTeeth", Part.makeCylinder(4, 12))
        circle = next(index for index, edge in enumerate(target.Shape.Edges, 1)
                      if type(edge.Curve).__name__ == "Circle")
        result = self.command("CAD.CURVATURE", target=target.Name, teeth={"samples": 5, "edges": [circle]})
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        report = _artifact(result, "curvature_teeth")
        self.assertEqual(report["object"], target.Name)
        (row,) = report["edges"]
        self.assertEqual(len(row), 5)
        for tooth in row:
            self.assertEqual(len(tooth), 7)
            self.assertAlmostEqual(tooth[3], 0.25, places=7)
            self.assertAlmostEqual(tooth[4] * tooth[0] + tooth[5] * tooth[1], 4.0, places=6)  # away from the axis
        self.assertEqual(len(report["box"]), 6)
        every = _artifact(self.command("CAD.CURVATURE", target=target.Name, teeth={"samples": 3, "edges": []}),
                          "curvature_teeth")
        self.assertEqual(len(every["edges"]), len([e for e in target.Shape.Edges if not e.Degenerated]))
        bad = self.command("CAD.CURVATURE", target=target.Name, teeth={"samples": 5, "edges": [99]})
        self.assertIsNot(bad.status, LifecycleState.COMMITTED)
        self.assertIn("Edge99", bad.message)
        bad = self.command("CAD.CURVATURE", target=target.Name, teeth={"samples": 0, "edges": []})
        self.assertIsNot(bad.status, LifecycleState.COMMITTED)
        self.assertIn("teeth samples", bad.message)


class TestGP7Repairs(_FoamCADCase):
    registrations = (register_prep,)

    def split_box(self, name):
        """A box carrying a removable same-domain seam on common OCCT builds."""
        left = Part.makeBox(5, 10, 10)
        right = Part.makeBox(5, 10, 10, FoamApp.Vector(5, 0, 0))
        return self.feature(name, left.fuse(right))

    def test_same_domain_repairs_are_governed_and_geometry_preserving(self):
        operations = sorted(REPAIRS - {"PREP.FIX_INEXACT_EDGES"})
        for index, operation in enumerate(operations, 1):
            with self.subTest(operation=operation):
                base = self.split_box(f"RepairBase{index}")
                faces_before = len(base.Shape.Faces)
                volume_before = base.Shape.Volume
                result = self.command(operation, target=base.Name)
                self.assertIs(result.status, LifecycleState.COMMITTED, result.message)

                evidence = _artifact(result, "repair_intent")
                self.assertIsNotNone(evidence)
                self.assertEqual(evidence["operation"], operation)
                record = _artifact(result, "operation_record")
                self.assertIsNotNone(record)
                self.assertTrue(record["within_budget"])
                self.assertEqual(record["tolerance"]["policy"], "structural_only")

                repaired = self.doc.getObject(result.created[0].identifier)
                self.assertIsNotNone(repaired)
                self.assertTrue(repaired.Shape.isValid())
                self.assertAlmostEqual(repaired.Shape.Volume, volume_before, places=6)
                self.assertLessEqual(len(repaired.Shape.Faces), faces_before)
                if faces_before > 6:
                    self.assertLess(len(repaired.Shape.Faces), faces_before)

    def test_inexact_edge_fix_is_bounded_and_emits_an_operation_record(self):
        # A clean box has no inexact edge: the fix is a no-op and is refused (TD-L5-008).
        clean = self.feature("CleanSubject", Part.makeBox(10, 10, 10))
        refused = self.command("PREP.FIX_INEXACT_EDGES", target=clean.Name)
        self.assertIs(refused.status, LifecycleState.ROLLED_BACK, refused.message)
        self.assertIn("nothing to change", refused.message)

        # A real inexact edge: the boundary sits 5e-4 mm off its plane.
        top = Part.makeBox(10, 10, 10).Faces[5]
        wire = top.OuterWire.copy()
        wire.translate(FoamApp.Vector(0, 0, 5e-4))
        face = Part.Face(Part.Plane(top.CenterOfMass, FoamApp.Vector(0, 0, 1)), wire)
        self.assertFalse(face.isValid())
        base = self.feature("InexactSubject", face)
        result = self.command("PREP.FIX_INEXACT_EDGES", target=base.Name)
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        record = _artifact(result, "operation_record")
        self.assertIsNotNone(record)
        self.assertEqual(record["operation"], "PREP.FIX_INEXACT_EDGES")
        self.assertEqual(record["validation"], "valid")
        self.assertTrue(record["within_budget"])
        repaired = self.doc.getObject(result.created[0].identifier)
        self.assertTrue(repaired.Shape.isValid())


class TestGP7PullUpTo(_FoamCADCase):
    registrations = (register_direct,)

    def test_pull_up_to_captures_the_target_and_exact_plane_distance(self):
        from foamcad.direct.stack import outward_normal

        base = self.feature("PullBase", Part.makeBox(10, 10, 10))
        source_face = next(
            index
            for index, face in enumerate(base.Shape.Faces, 1)
            if type(face.Surface).__name__ == "Plane"
            and abs(face.CenterOfMass.z - 10.0) < 1.0e-7
            and abs(outward_normal(face).z - 1.0) < 1.0e-7
        )
        target = self.feature(
            "PullLimit",
            Part.makePlane(
                10,
                10,
                FoamApp.Vector(0, 0, 15),
                FoamApp.Vector(0, 0, 1),
            ),
        )

        result = self.command(
            "DIRECT.PULL.UP_TO",
            base=base.Name,
            faces=[source_face],
            target=target.Name,
            target_face=1,
        )
        self.assertIs(result.status, LifecycleState.COMMITTED, result.message)
        self.assertEqual(len(result.created), 1)
        pulled = self.doc.getObject(result.created[0].identifier)
        self.assertIs(pulled.Base, base)
        self.assertIs(pulled.UpToTarget, target)
        self.assertEqual(pulled.UpToFace, "Face1")
        self.assertAlmostEqual(pulled.Distance, 5.0, places=7)
        self.assertAlmostEqual(pulled.Shape.Volume, 1500.0, places=6)

        # The provenance properties above are written after the push has
        # already recomputed, and declaring a property touches its object. A
        # committed feature that is still Touched gets saved that way, and the
        # document reopens asking to be recomputed over geometry that is
        # already correct (LIVE-009).
        self.assertNotIn("Touched", pulled.State)
        self.assertFalse(self.doc.mustExecute())

        evidence = _artifact(result, "direct_edit")
        self.assertEqual(evidence["kind"], "pull_planar")
        self.assertAlmostEqual(evidence["distance_mm"], 5.0, places=7)
        self.assertEqual(evidence["up_to"]["target"], target.Name)
        self.assertEqual(evidence["up_to"]["face"], "Face1")
        self.assertAlmostEqual(
            evidence["up_to"]["captured_distance_mm"], 5.0, places=7
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
