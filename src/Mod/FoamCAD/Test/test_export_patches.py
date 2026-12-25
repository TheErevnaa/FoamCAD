# SPDX-License-Identifier: LGPL-2.1-or-later
"""Named-patch exports (IE-06 / IB-09), governed DOC.EXPORT (IE-07), IB-06 gate.

Plain CPython: the kernel is doubled. The FoamCADCmd round trip (real STEP,
real faces, feature edges) is exercised separately by the export probe.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.publish import handlers  # noqa: E402
from foamcad.publish.handlers import HANDLERS, PublishError  # noqa: E402
from foamcad.publish.patches import (  # noqa: E402
    distinct_patch_names,
    facet_normal,
    patch_name,
    write_edges_obj,
    write_obj,
    write_stl,
)
from foamcad.semantic.validate import Finding, Severity  # noqa: E402
from foamcad.semantic import TopologicalEntityRef  # noqa: E402
from Test.test_publication_contract import (  # noqa: E402
    _ContextFixture,
    _Vec,
)

UP = ((0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
DOWN = ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0))


def _solids(path):
    lines = Path(path).read_text(encoding="ascii").splitlines()
    return [line.split(None, 1)[1] for line in lines if line.startswith("solid ")]


class TestWriters(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="foamcad_patches_")

    def test_patch_names_are_reader_safe(self):
        self.assertEqual(patch_name("inlet"), "inlet")
        self.assertEqual(patch_name("Outlet Pipe-2"), "Outlet_Pipe_2")
        self.assertEqual(patch_name("2nd"), "_2nd")
        self.assertEqual(patch_name("", "body"), "body")

    def test_normals_are_unit_and_follow_winding(self):
        self.assertEqual(facet_normal(UP), (0.0, 0.0, 1.0))
        self.assertEqual(facet_normal(DOWN), (0.0, 0.0, -1.0))
        self.assertEqual(facet_normal((UP[0], UP[0], UP[1])), (0.0, 0.0, 0.0))

    def test_stl_has_one_named_solid_per_patch_with_real_normals(self):
        path = os.path.join(self.tmp, "s.stl")
        counts = write_stl(path, [("inlet", [UP]), ("wall", [DOWN, UP])])
        self.assertEqual(counts, {"inlet": 1, "wall": 2})
        self.assertEqual(_solids(path), ["inlet", "wall"])
        text = Path(path).read_text(encoding="ascii")
        self.assertIn("endsolid inlet\n", text)
        self.assertIn("facet normal 0.000000 0.000000 -1.000000", text)
        self.assertNotIn("facet normal 0 0 0", text)

    def test_obj_groups_share_welded_vertices(self):
        path = os.path.join(self.tmp, "s.obj")
        counts = write_obj(path, [("inlet", [UP]), ("wall", [DOWN])])
        self.assertEqual(counts, {"inlet": 1, "wall": 1})
        lines = Path(path).read_text(encoding="ascii").splitlines()
        self.assertEqual(sum(line.startswith("v ") for line in lines), 3)
        self.assertEqual([line for line in lines if line.startswith("g ")], ["g inlet", "g wall"])

    def test_feature_edges_are_an_obj_line_set(self):
        path = os.path.join(self.tmp, "e.obj")
        segments = write_edges_obj(path, [[(0, 0, 0), (1, 0, 0), (1, 1, 0)], [(5, 5, 5)]])
        self.assertEqual(segments, 2)
        lines = Path(path).read_text(encoding="ascii").splitlines()
        self.assertEqual([line for line in lines if line.startswith("l ")], ["l 1 2", "l 2 3"])


# ------------------------------------------------------------ kernel doubles


class _Face:
    def __init__(self, triangle):
        self._tri = triangle

    def tessellate(self, tolerance):  # noqa: ARG002
        return [_Vec(*p) for p in self._tri], [(0, 1, 2)]


class _FacedShape:
    def __init__(self, faces):
        self.Faces = [_Face(t) for t in faces]
        self.calls = []
        self.Volume = 0.0

    def tessellate(self, tolerance, clean=False):
        self.calls.append((tolerance, bool(clean)))
        points = [_Vec(*p) for f in self.Faces for p in f._tri]
        return points, [(3 * i, 3 * i + 1, 3 * i + 2) for i in range(len(self.Faces))]

    def countElement(self, kind):
        return len(getattr(self, kind + "s"))

    def isNull(self):
        return False


class _Obj:
    def __init__(self, name, shape, label=None):
        self.Name = name
        self.Label = label or name
        self.Shape = shape
        self.InList = []


class _Doc:
    Name = "ExportDoc"

    def __init__(self, objects):
        self.Objects = list(objects)

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


class TestNamedTessellation(_ContextFixture):
    def test_publication_stl_has_a_solid_per_surface_region(self):
        shape = _FacedShape([UP, DOWN, UP])
        document = _Doc([_Obj("Solid", shape, "Duct Body")])
        self.surface("Inlet", faces=("Face1",))
        self.surface("Walls", faces=("Face3",))
        artifact = self.run_tessellation(self.context("PUB.GENERATE_TESSELLATION", document))
        # Face2 belongs to no region: it lands in a patch named after its body.
        self.assertEqual(_solids(artifact.path), ["Duct_Body", "inlet", "walls"])
        self.assertEqual(artifact.payload["patches"], {"Duct_Body": 1, "inlet": 1, "walls": 1})
        self.assertEqual(artifact.payload["triangles"], 3)
        self.assertEqual(shape.calls, [(handlers.DEFAULT_DEVIATION_MM, True)])
        self.assertNotIn("extra_files", artifact.payload)

    def test_per_patch_files_are_opt_in(self):
        document = _Doc([_Obj("Solid", _FacedShape([UP, DOWN]))])
        self.surface("Inlet", faces=("Face1",))
        ctx = self.context("PUB.GENERATE_TESSELLATION", document, per_patch_files=True)
        artifact = self.run_tessellation(ctx)
        extra = artifact.payload["extra_files"]
        self.assertEqual(sorted(extra), ["patch:Solid", "patch:inlet"])
        self.assertEqual(_solids(extra["patch:inlet"]), ["inlet"])

    def test_feature_angle_must_carry_a_unit(self):
        document = _Doc([_Obj("Solid", _FacedShape([UP]))])
        self.surface("Inlet", faces=("Face1",))
        ctx = self.context("PUB.GENERATE_TESSELLATION", document, feature_angle=30)
        with self.assertRaisesRegex(PublishError, "Quantity"):
            self.run_tessellation(ctx)


class TestGovernedExport(_ContextFixture):
    def setUp(self):
        super().setUp()
        self.document = _Doc([_Obj("Duct", _FacedShape([UP, DOWN]), "Duct")])
        self.surface("Inlet", faces=("Face1",), object_name="Duct")

    def export(self, command_id, **params):
        ctx = self.context(command_id, self.document, **params)
        HANDLERS[command_id](ctx)
        return ctx.artifacts[-1]

    def test_every_export_format_is_bound(self):
        for op in ("STEP", "IGES", "BREP", "STL", "OBJ", "3MF", "PLY", "GLTF"):
            self.assertIs(HANDLERS[f"DOC.EXPORT.{op}"], handlers.export_document)

    def test_stl_export_writes_named_patches_and_a_receipt(self):
        path = os.path.join(self.tmp, "out", "duct.stl")
        artifact = self.export("DOC.EXPORT.STL", path=path)
        self.assertEqual(artifact.kind, "export")
        self.assertEqual(_solids(path), ["Duct", "inlet"])
        receipt = json.loads(Path(path + ".json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["patches"], {"Duct": 1, "inlet": 1})
        self.assertEqual(receipt["units"], "mm")
        self.assertEqual(len(receipt["sha256"]), 64)
        self.assertEqual(os.listdir(os.path.dirname(path)), ["duct.stl", "duct.stl.json"])

    def test_obj_export_groups_by_region(self):
        path = os.path.join(self.tmp, "duct.obj")
        self.export("DOC.EXPORT.OBJ", path=path)
        groups = [l for l in Path(path).read_text().splitlines() if l.startswith("g ")]
        self.assertEqual(groups, ["g Duct", "g inlet"])

    def test_existing_file_is_kept_unless_overwrite(self):
        path = os.path.join(self.tmp, "duct.stl")
        Path(path).write_text("keep", encoding="ascii")
        with self.assertRaisesRegex(PublishError, "overwrite=True"):
            self.export("DOC.EXPORT.STL", path=path)
        self.assertEqual(Path(path).read_text(encoding="ascii"), "keep")
        self.export("DOC.EXPORT.STL", path=path, overwrite=True)
        self.assertEqual(_solids(path), ["Duct", "inlet"])

    def test_a_failed_check_leaves_nothing_behind(self):
        path = os.path.join(self.tmp, "duct.stl")
        with mock.patch.object(handlers, "_check_export", side_effect=PublishError("bad")):
            with self.assertRaises(PublishError):
                self.export("DOC.EXPORT.STL", path=path)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_wrong_extension_is_refused(self):
        with self.assertRaisesRegex(PublishError, ".stl"):
            self.export("DOC.EXPORT.STL", path=os.path.join(self.tmp, "duct.step"))

    def test_consumed_objects_are_not_exported_twice(self):
        tool = _Obj("Tool", _FacedShape([UP]))
        tool.InList = [self.document.Objects[0]]
        self.document.Objects.append(tool)
        path = os.path.join(self.tmp, "duct.stl")
        artifact = self.export("DOC.EXPORT.STL", path=path)
        self.assertEqual(artifact.payload["objects"], ["Duct"])


class TestInterferenceGate(_ContextFixture):
    """IB-06: overlap and self-intersection block a publication."""

    def findings(self, severity):
        def finding(fid):
            return Finding(
                finding_id=fid, severity=severity, entity="Solid",
                explanation=fid, evidence={}, suggested_action="", auto_repair_available=False,
            )

        return SimpleNamespace(findings=[finding(f) for f in
                                         ("GEOM.SELF_INTERSECT", "GEOM.OVERLAP", "GEOM.THIN_GAP")])

    def test_overlap_and_self_intersection_block_thin_gap_keeps_its_severity(self):
        document = _Doc([_Obj("Solid", _FacedShape([UP]))])
        ctx = self.context("PUB.VALIDATE_PACKAGE", document)
        with mock.patch("foamcad.prep.diagnose.analyze", return_value=self.findings(Severity.WARNING)), \
                mock.patch("foamcad.prep.diagnose.scale_sanity", return_value=[]):
            findings, geometry_checked, _units, _why = handlers._kernel_findings(
                ctx, [TopologicalEntityRef("Solid", "Face1")]
            )
        severity = {f.finding_id: f.severity for f in findings}
        self.assertTrue(geometry_checked)
        self.assertIs(severity["GEOM.SELF_INTERSECT"], Severity.BLOCKING)
        self.assertIs(severity["GEOM.OVERLAP"], Severity.BLOCKING)
        self.assertIs(severity["GEOM.THIN_GAP"], Severity.WARNING)
        for fid in severity:
            self.assertEqual(handlers.finding_category(fid), "geometry")

    def test_a_body_built_on_a_wrong_loft_blocks_as_invalid_shape(self):
        """BUG-2722: OCC reports a loft over a section of no size valid; the publication gate does not."""
        from foamcad.cad import loft_precheck  # noqa: PLC0415

        loft = _Obj("Loft", _FacedShape([UP]))
        loft.TypeId, loft.Closed, loft.OutListRecursive = "Part::Loft", False, []
        loft.Sections = [
            {"name": name, "vertex": False, "closed": True, "edge_lengths": [side] * 4, "size": side * 1.4142,
             "centroid": (0.0, 0.0, z), "normal": (0.0, 0.0, 1.0), "ring": [], "start": (0.0, 0.0, z)}
            for name, z, side in (("A", 0.0, 20.0), ("B", 30.0, 1e-6), ("C", 60.0, 20.0))]
        cut = _Obj("Cut", _FacedShape([UP]))
        cut.OutListRecursive = [loft]
        sound = _Obj("Sound", _FacedShape([UP]))
        ctx = self.context("PUB.VALIDATE_PACKAGE", _Doc([loft, cut, sound]))
        with mock.patch("foamcad.prep.diagnose.analyze", return_value=SimpleNamespace(findings=[])),                 mock.patch("foamcad.prep.diagnose.scale_sanity", return_value=[]),                 mock.patch.object(loft_precheck, "describe", side_effect=lambda section: section):
            findings, _geometry, _units, _why = handlers._kernel_findings(
                ctx, [TopologicalEntityRef(name, "Face1") for name in ("Loft", "Cut", "Sound")])
        blocked = {f.entity: f for f in findings if f.finding_id == "GEOM.INVALID_SHAPE"}
        self.assertEqual(sorted(blocked), ["Cut", "Loft"])
        self.assertIs(blocked["Cut"].severity, Severity.BLOCKING)
        self.assertEqual(blocked["Cut"].evidence, {"loft": "Loft", "code": "LOFT_SECTION_DEGENERATE", "station": 1})


class DistinctPatchNamesTest(unittest.TestCase):
    """F-32-1: two bodies with different names never share one patch; a name that is alone stays as it was."""

    def test_names_that_work_today_stay(self):
        raws = ["Öl", "Part 1", "Wing", "2nd"]
        self.assertEqual(distinct_patch_names(raws), ({r: patch_name(r) for r in raws}, []))

    def test_second_name_gets_a_number(self):
        self.assertEqual(distinct_patch_names(["Öl", "Äl", "Ül"]),
                         ({"Öl": "_l", "Äl": "_l_2", "Ül": "_l_3"}, [("Öl", "Äl"), ("Öl", "Ül")]))

    def test_exact_name_goes_first_and_a_used_number_is_skipped(self):
        names, met = distinct_patch_names(["A B", "A_B", "A_B_2"])
        self.assertEqual(names, {"A_B": "A_B", "A_B_2": "A_B_2", "A B": "A_B_3"})
        self.assertEqual(met, [("A_B", "A B")])

    def test_a_region_keeps_its_name(self):
        self.assertEqual(distinct_patch_names(["in let", "wall"], {"in_let", "wall"}),
                         ({"in let": "in_let_2", "wall": "wall"}, [("in_let", "in let")]))


if __name__ == "__main__":
    unittest.main()
