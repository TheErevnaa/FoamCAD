# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for the repair tolerance policy and governance record (9.3, 3.8).

FC5's exit criterion is that repairs do not *silently* exceed tolerance policy.
These tests defend the "silently" -- that a budget is declared, enforced, and
receipted -- rather than that any particular repair produces nice geometry.

Runs without FoamCAD: the policy is pure Python, which is why it is a separate
module from the handlers that use it.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade  # noqa: E402
from foamcad.prep.handlers import (  # noqa: E402
    _IMPORT_FORMATS,
    _MESH_FORMATS,
    _obj_polygon_faces,
)
from foamcad.prep import (  # noqa: E402
    DEFAULT_TOLERANCE_MM,
    HANDLERS,
    KERNEL_TOLERANCE_MM,
    OperationRecord,
    RepairPolicy,
    Tolerance,
    ToleranceViolation,
    TopologyDelta,
    register_all,
)
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402


class TestToleranceBudget(unittest.TestCase):
    """9.3: working and maximum tolerance."""

    def test_default_is_small_enough_to_be_safe(self):
        """The default must not be able to quietly move a wall.

        0.01 mm is below any manufacturing tolerance a CFD model cares about,
        so a user who accepts the default has not accepted a shape change.
        """
        self.assertLessEqual(DEFAULT_TOLERANCE_MM, 0.01)
        self.assertEqual(Tolerance().ceiling_mm, DEFAULT_TOLERANCE_MM)

    def test_structural_only_permits_no_movement(self):
        self.assertEqual(Tolerance(policy=RepairPolicy.STRUCTURAL_ONLY, working_mm=0.0).ceiling_mm, 0.0)

    def test_kernel_tolerance_is_the_kernel_resolution(self):
        tolerance = Tolerance(
            policy=RepairPolicy.KERNEL_TOLERANCE, working_mm=KERNEL_TOLERANCE_MM
        )
        self.assertEqual(tolerance.ceiling_mm, KERNEL_TOLERANCE_MM)

    def test_unbounded_has_no_ceiling(self):
        self.assertIsNone(Tolerance(policy=RepairPolicy.UNBOUNDED).ceiling_mm)

    def test_explicit_maximum_overrides_the_policy_default(self):
        tolerance = Tolerance(
            policy=RepairPolicy.DECLARED_TOLERANCE, working_mm=0.5, maximum_mm=1.0
        )
        self.assertEqual(tolerance.ceiling_mm, 1.0)

    def test_a_strict_policy_rejects_a_loose_working_tolerance(self):
        """Asking STRUCTURAL_ONLY to move geometry is a contradiction, and it
        should fail at construction rather than at the first repair."""
        with self.assertRaises(ValueError) as ctx:
            Tolerance(policy=RepairPolicy.STRUCTURAL_ONLY, working_mm=0.5)
        self.assertIn("permits at most", str(ctx.exception))

    def test_negative_tolerance_rejected(self):
        with self.assertRaises(ValueError):
            Tolerance(working_mm=-1.0)


class TestToleranceEnforcement(unittest.TestCase):
    """FC5 exit criterion 2, in one method."""

    def test_within_budget_passes(self):
        Tolerance(working_mm=0.01).check(0.005)

    def test_at_the_boundary_passes(self):
        Tolerance(working_mm=0.01).check(0.01)

    def test_over_budget_raises(self):
        with self.assertRaises(ToleranceViolation):
            Tolerance(working_mm=0.01).check(0.02)

    def test_the_violation_explains_the_stakes(self):
        """A number alone does not tell a user why they should care.

        The failure mode is a model that is valid and wrong, so the message
        says so.
        """
        with self.assertRaises(ToleranceViolation) as ctx:
            Tolerance(working_mm=0.01).check(0.5, what="PREP.HEAL")
        message = str(ctx.exception)
        self.assertIn("PREP.HEAL", message)
        self.assertIn("0.5", message)
        self.assertIn("0.01", message)
        self.assertIn("unchanged", message)
        self.assertIn("valid and wrong", message)

    def test_structural_only_rejects_any_movement(self):
        tolerance = Tolerance(policy=RepairPolicy.STRUCTURAL_ONLY, working_mm=0.0)
        tolerance.check(0.0)
        with self.assertRaises(ToleranceViolation):
            tolerance.check(1e-6)

    def test_unbounded_permits_anything(self):
        """15.5 governs the consent; the policy just records it."""
        Tolerance(policy=RepairPolicy.UNBOUNDED).check(1e9)

    def test_unbounded_requires_confirmation(self):
        self.assertTrue(Tolerance(policy=RepairPolicy.UNBOUNDED).requires_confirmation)
        self.assertFalse(Tolerance().requires_confirmation)


class TestOperationRecord(unittest.TestCase):
    """9.3 enumerates what must be recorded. This is that list."""

    def test_records_every_required_field(self):
        record = OperationRecord(operation="PREP.HEAL", input_revision="rev_x")
        payload = record.to_dict()
        for field in (
            "operation",
            "input_revision",
            "entities",
            "tolerance",
            "changed_entity_count",
            "max_deviation_mm",
            "topology",
            "created",
            "deleted",
            "semantic_impacts",
            "validation",
        ):
            with self.subTest(field=field):
                self.assertIn(field, payload, f"9.3 requires {field}")

    def test_before_and_after_measurements(self):
        """3.8: before/after measurements."""
        record = OperationRecord(
            operation="PREP.HEAL",
            input_revision="rev_x",
            volume_before_mm3=1000.0,
            volume_after_mm3=999.5,
        )
        self.assertAlmostEqual(record.volume_delta_mm3, -0.5)

    def test_volume_delta_is_none_without_both_measurements(self):
        record = OperationRecord(operation="x", input_revision="r", volume_before_mm3=1.0)
        self.assertIsNone(record.volume_delta_mm3)

    def test_within_budget_reflects_the_policy(self):
        over = OperationRecord(
            operation="x",
            input_revision="r",
            tolerance=Tolerance(working_mm=0.01),
            max_deviation_mm=0.5,
        )
        self.assertFalse(over.within_budget)

        under = OperationRecord(
            operation="x",
            input_revision="r",
            tolerance=Tolerance(working_mm=0.01),
            max_deviation_mm=0.001,
        )
        self.assertTrue(under.within_budget)


class TestTopologyDelta(unittest.TestCase):
    """9.3: topology changes."""

    def test_detects_a_change(self):
        delta = TopologyDelta(faces_before=6, faces_after=5)
        self.assertTrue(delta.changed)
        self.assertEqual(delta.faces_changed, -1)

    def test_no_change(self):
        delta = TopologyDelta(
            faces_before=6, faces_after=6, edges_before=12, edges_after=12,
            solids_before=1, solids_after=1,
        )
        self.assertFalse(delta.changed)

    def test_describe_names_only_what_changed(self):
        """D-B050-3: Sew of six loose faces read "6 -> 6 faces"; the edges were what changed."""
        delta = TopologyDelta(faces_before=6, faces_after=6, edges_before=24, edges_after=12,
                              solids_before=0, solids_after=1)
        self.assertEqual(delta.describe(), "edges 24 -> 12, solids 0 -> 1")


class TestPrepRegistration(unittest.TestCase):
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

    def test_every_v1_prep_operation_has_a_handler(self):
        from foamcad.publish.handlers import HANDLERS as PUBLISH_HANDLERS  # noqa: PLC0415

        registry = CapabilityRegistry.from_csv()
        for family in ("geometry_prep", "project_document"):
            with self.subTest(family=family):
                v1 = {
                    c.operation_id
                    for c in registry.family(family)
                    if c.release_class.value == "V1"
                }
                # PUB.IFC_IMPORT (DR-7) is a project_document row whose handler lives with the publish family.
                self.assertEqual(sorted(v1 - set(HANDLERS) - set(PUBLISH_HANDLERS)), [])

    def test_defeaturing_declares_its_semantic_impact(self):
        """9.3: a repair affecting named geometry must remap before publishing.

        The matrix rows must say so, or the Facade cannot know to reconcile.
        """
        registry = CapabilityRegistry.from_csv()
        for operation_id in (
            "PREP.DEFEATURE.HOLE",
            "PREP.DEFEATURE.FILLET",
            "PREP.REMOVE_SMALL",
        ):
            with self.subTest(op=operation_id):
                impact = registry.get(operation_id).semantic_impact
                self.assertIn("deletes", impact)

    def test_obj_is_registered_and_declared_a_mesh_format(self):
        """DOC.IMPORT.OBJ is post-V1, so nothing above asserts it exists.

        The V1 sweeps skip it by construction, which is how a post-V1 row ends
        up shipped, registered and untested.
        """
        self.assertIn("DOC.IMPORT.OBJ", HANDLERS)
        row = CapabilityRegistry.from_csv().get("DOC.IMPORT.OBJ")
        self.assertEqual(row.release_class.value, "post_v1")
        self.assertIn("mesh", row.geometry_class)

    def test_repairs_require_a_preview(self):
        """3.8: healing and defeaturing must produce a preview."""
        registry = CapabilityRegistry.from_csv()
        for operation_id in ("PREP.HEAL", "PREP.SEW", "PREP.DEFEATURE.HOLE"):
            with self.subTest(op=operation_id):
                self.assertEqual(registry.get(operation_id).preview, "required")


class TestObjImportHonesty(unittest.TestCase):
    """DOC.IMPORT.OBJ says what OBJ cannot do (3.8, 3.10, 8.1).

    Pure Python: the parts of the handler that need no kernel. The geometry
    itself is certified against corpus/import/obj by fc5_prepare_check.
    """

    def test_the_extension_is_bound_to_the_obj_command_alone(self):
        """8.2 step 2: the translator is chosen by command, not by sniffing.

        STL and OBJ are both triangle meshes and both would load through the
        same reader, so nothing but this table stops DOC.IMPORT.STL from
        silently accepting an OBJ and reporting the wrong provenance.
        """
        self.assertEqual(_IMPORT_FORMATS["DOC.IMPORT.OBJ"], (".obj",))
        for operation_id, suffixes in _IMPORT_FORMATS.items():
            if operation_id != "DOC.IMPORT.OBJ":
                self.assertNotIn(".obj", suffixes)

    def test_obj_is_treated_as_a_mesh_format(self):
        """Part.insert cannot read it; routing it there would raise instead."""
        self.assertIn("DOC.IMPORT.OBJ", _MESH_FORMATS)
        self.assertIn("DOC.IMPORT.STL", _MESH_FORMATS)

    def test_the_matrix_row_admits_there_is_no_exact_geometry(self):
        """3.10: the limitation is published, not folded into a footnote."""
        row = CapabilityRegistry.from_csv().get("DOC.IMPORT.OBJ")
        self.assertIn("No exact geometry", row.known_limitations)
        self.assertFalse(row.is_automation_safe)

    def test_a_triangle_only_file_reports_no_triangulation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tri.obj"
            path.write_text(
                "# comment\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\nf 3 2 1\n",
                encoding="utf-8",
            )
            self.assertEqual(
                _obj_polygon_faces(path),
                {"obj_faces": 2, "polygon_faces": 0,
                 "triangles_added_by_triangulation": 0},
            )

    def test_polygon_faces_are_counted_so_they_can_be_reported(self):
        """3.8: an n-gon arrives as n-2 triangles, which is a topology change.

        Six quads and one pentagon: 6*(4-3) + (5-3) = 8 triangles added.
        """
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "poly.obj"
            path.write_text(
                "\n".join(["f 1 2 3 4"] * 6 + ["f 1 2 3 4 5", "f 1 2 3"]) + "\n",
                encoding="utf-8",
            )
            self.assertEqual(
                _obj_polygon_faces(path),
                {"obj_faces": 8, "polygon_faces": 7,
                 "triangles_added_by_triangulation": 8},
            )

    def test_face_records_are_counted_with_their_index_syntax(self):
        """OBJ writes `v/vt/vn`; a corner is a whitespace token either way.

        Splitting on '/' instead would count a textured quad as 12 corners and
        report a triangulation that never happened.
        """
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "textured.obj"
            path.write_text(
                "f 1/1/1 2/2/2 3/3/3 4/4/4\nf 1//1 2//2 3//3\n", encoding="utf-8"
            )
            counted = _obj_polygon_faces(path)
            self.assertEqual(counted["obj_faces"], 2)
            self.assertEqual(counted["polygon_faces"], 1)
            self.assertEqual(counted["triangles_added_by_triangulation"], 1)

    def test_a_file_with_no_faces_counts_nothing(self):
        """A vertex cloud has no geometry, and must not read as one face."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cloud.obj"
            path.write_text("v 0 0 0\nv 1 0 0\nvn 0 0 1\n", encoding="utf-8")
            self.assertEqual(_obj_polygon_faces(path)["obj_faces"], 0)

    def test_undecodable_bytes_do_not_stop_the_disclosure(self):
        """A disclosure that raises on a stray byte is a disclosure nobody gets.

        The reader below is the authority on whether the file loads; this
        count only has to survive long enough to report what it saw.
        """
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "latin.obj"
            path.write_bytes(b"# caf\xe9\nf 1 2 3 4\n")
            self.assertEqual(_obj_polygon_faces(path)["polygon_faces"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
