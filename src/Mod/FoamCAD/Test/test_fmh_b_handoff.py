# SPDX-License-Identifier: LGPL-2.1-or-later
"""The FoamMesh/ section writer's pure parts (F1, F6, F9), plain CPython.

Role mapping (table 4.4, Q4), pair kinds, the token gate, unnamed-face refusal, the pinned BREP format, the STL and
feature writers in metres, the validation block, and handoff.json against foammesh_schema.json.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
MOD = os.path.dirname(HERE)
sys.path.insert(0, MOD)

from foamcad.publish import foammesh_handoff as fh  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402

TOPOSHAPE_CPP = os.path.join(MOD, "..", "..", "Mod", "Part", "App", "TopoShape.cpp")

try:
    import jsonschema  # noqa: F401
    HAVE_JSONSCHEMA = True
except ImportError:
    HAVE_JSONSCHEMA = False


class RoleMapping(unittest.TestCase):
    def test_table_4_4(self):
        self.assertEqual(fh.surface_mapping("wall"), ("externalBoundary", "wall", "wall"))
        self.assertEqual(fh.surface_mapping("inlet"), ("externalBoundary", "inlet", "patch"))
        self.assertEqual(fh.surface_mapping("outlet"), ("externalBoundary", "outlet", "patch"))
        self.assertEqual(fh.surface_mapping("farfield"), ("externalBoundary", "far_field", "patch"))
        self.assertEqual(fh.surface_mapping("baffle"), ("blockingBaffle", "wall", "wall"))
        self.assertEqual(fh.surface_mapping("fan_disk")[0], "jumpSurface")

    def test_symmetry_defaults_to_symmetry_plane(self):  # Q4
        self.assertEqual(fh.surface_mapping("symmetry")[2], "symmetryPlane")
        self.assertEqual(fh.surface_mapping("symmetry", "symmetry")[2], "symmetry")

    def test_person_override_and_wedge(self):
        self.assertEqual(fh.surface_mapping("wall", "patch")[2], "patch")
        self.assertEqual(fh.surface_mapping("external_boundary", "wedge")[1:], ("wedge", "wedge"))
        self.assertEqual(fh.surface_mapping("wall", "cyclic")[2], "wall", "a coupled type is never a person's type")

    def test_pair_side_has_no_patch_type(self):
        self.assertIsNone(fh.surface_mapping("periodic_side", relation="periodic")[2])
        self.assertIsNone(fh.surface_mapping("wall", "wall", relation="slidingInterface")[2])
        self.assertEqual(fh.surface_mapping("interface_side", relation="regionInterfaceConformal")[0],
                         "regionInterfaceConformal")
        self.assertEqual(fh.surface_mapping("interface_side", relation="slidingInterface")[0],
                         "regionInterfaceNonConformal")

    def test_unknown_role_is_unclassified_patch(self):
        self.assertEqual(fh.surface_mapping("no_such_role"), ("externalBoundary", "unclassified", "patch"))

    def test_pair_kinds(self):
        self.assertEqual(fh.pair_kind("periodic"), "cyclic")
        self.assertEqual(fh.pair_kind("interface"), "regionInterface")
        self.assertEqual(fh.pair_kind("coupled"), "mapped")
        self.assertEqual(fh.pair_kind("slidingInterface"), "slidingInterface")
        self.assertIsNone(fh.pair_kind("overset"))
        self.assertEqual(fh.RELATION_KINDS["cyclic"], "periodic")


class TokenGate(unittest.TestCase):
    def test_safe_text(self):
        self.assertEqual(fh.safe_text("body Solid001 and Face12"), "body Solid 001 and Face 12")
        self.assertFalse(fh.has_token(fh.safe_text("Edge3 Vertex7 Wire2 Shell1")))
        self.assertEqual(fh.safe_text("Surface12 Facet3"), "Surface12 Facet3")

    def test_findings_never_carry_a_token(self):
        f = fh.finding("X", "warning", "Face3 of Solid2 is small", ["surfreg_A"])
        self.assertFalse(fh.has_token(f["message"]))

    def test_gate_catches_values_and_keys(self):
        self.assertTrue(fh.token_findings({"a": ["ok", "Face12"]}))
        self.assertTrue(fh.token_findings({"Edge3": 1}))
        self.assertEqual(fh.token_findings({"name": "inlet_1", "n": "Surface12"}), [])


class Validation(unittest.TestCase):
    def test_step_readback_counts_inner_and_outer_faces_with_the_same_name(self):
        faces = {"Fluid": {f"Face{i}": "wall" for i in range(1, 13)}}
        occurrences = [{"face_names": ["wall"] * 6}]
        found, differences = fh._step_face_counts(faces, occurrences)
        self.assertEqual(found, {"wall": 6})
        self.assertEqual(differences, ["wall: expected 12, read 6"])
        occurrences.append({"face_names": ["wall"] * 6})
        self.assertEqual(fh._step_face_counts(faces, occurrences), ({"wall": 12}, []))

    def test_worker_document_name_uses_the_saved_master_file(self):
        from foamcad.replica.header import standing_in

        doc = SimpleNamespace(Name="worker", FileName="base-1234.foamcad")
        with standing_in(doc, name="master", file="C:/models/FluidDomain.foamcad"):
            self.assertEqual(fh.document_label(doc), "FluidDomain.foamcad")
        with standing_in(doc, name="unsaved"):
            self.assertIsNone(fh.document_label(doc))
        self.assertEqual(fh.document_label(doc), "base-1234.foamcad")

    def test_status(self):
        self.assertEqual(fh.validation_block([], {})["status"], "passed")
        self.assertEqual(fh.validation_block([fh.finding("W", "warning", "w")], {})["status"], "warnings")
        block = fh.validation_block([fh.finding("W", "warning", "w"), fh.finding("B", "blocking", "b", ["x"])],
                                    {"allFacesNamed": False})
        self.assertEqual(block["status"], "failed")
        self.assertFalse(block["allFacesNamed"])
        self.assertEqual(set(block["findings"][1]), {"code", "severity", "message", "ids"})


class BrepFormat(unittest.TestCase):
    """The hand-off BREP is version 1, has no triangulation and no FoamCAD trailer (F6, pinned)."""

    GOOD = (fh.BREP_HEADER + "\nCASCADE Topology V1, (c) Matra-Datavision\nLocations 0\nCurve2ds 0\n"
            "Curves 0\nPolygon3D 0\nPolygonOnTriangulations 0\nSurfaces 0\nTriangulations 0\n\nTShapes 0\n")

    def test_good_text_passes(self):
        self.assertEqual(fh.check_brep_text(self.GOOD), [])
        self.assertEqual(fh.brep_format_version(self.GOOD), 1)

    def test_trailer_is_stripped(self):
        raw = self.GOOD.rstrip("\n") + "\nFoamCADExactLocations 2\n1 0 0 0 0 1 0 0 0 0 1 0\n"
        self.assertTrue(fh.check_brep_text(raw))
        stripped = fh.strip_brep_trailer(raw)
        self.assertEqual(fh.check_brep_text(stripped), [])
        self.assertTrue(stripped.endswith("\n"))
        self.assertEqual(fh.strip_brep_trailer(self.GOOD), self.GOOD)

    def test_other_versions_and_triangles_fail(self):
        self.assertTrue(fh.check_brep_text(self.GOOD.replace("Topology V1", "Topology V3")))
        self.assertTrue(fh.check_brep_text(self.GOOD.replace("Triangulations 0", "Triangulations 4")))
        self.assertTrue(fh.check_brep_text(self.GOOD[len(fh.BREP_HEADER):]))

    def test_writer_in_the_kernel_writes_v1_without_triangles(self):
        """TopoShape::exportBrep(std::ostream&) is what exportBrepToString runs: pin V1 and no triangles."""
        with open(TOPOSHAPE_CPP, encoding="utf-8", errors="replace") as handle:
            text = handle.read()
        start = text.index("void TopoShape::exportBrep(std::ostream& out)")
        body = text[start:text.index("\n}\n", start)]
        self.assertIn("SetFormatNb(VERSION_1)", body)
        self.assertIn("VERSION_1 = 1", body)
        self.assertIn("ExactShapeSet SS;", body)
        shape_set = text[text.index("class ExactShapeSet"):start]
        self.assertIn("BRepTools_ShapeSet(Standard_False)", shape_set,
                      "the shape set must be built without triangles")

    def test_export_goes_through_the_check(self):
        class Shape:
            def __init__(self, text):
                self.text = text

            def exportBrepToString(self):  # noqa: N802
                return self.text

        tmp = tempfile.mkdtemp(prefix="fmh-b-")
        try:
            path = os.path.join(tmp, "g.brep")
            body = self.GOOD[len(fh.BREP_HEADER):]
            info = fh.export_brep_for_foammesh(Shape(body.rstrip("\n") + "\nFoamCADExactLocations 0\n"), path)
            self.assertEqual(info["brepFormatVersion"], 1)
            with open(path, encoding="ascii") as handle:
                self.assertEqual(fh.check_brep_text(handle.read()), [])
            with self.assertRaises(RuntimeError):
                fh.export_brep_for_foammesh(Shape(body.replace("Triangulations 0", "Triangulations 1")), path)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class Writers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fmh-b-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_stl_is_one_ascii_solid_in_metres(self):
        tri = ((0.0, 0.0, 0.0), (0.001, 0.0, 0.0), (0.0, 0.002, 0.0))
        path = os.path.join(self.tmp, "inlet.stl")
        self.assertEqual(fh.write_ascii_stl(path, "inlet", [tri, tri]), 2)
        with open(path, encoding="ascii") as handle:
            lines = handle.read().splitlines()
        self.assertEqual(lines[0], "solid inlet")
        self.assertEqual(lines[-1], "endsolid inlet")
        self.assertEqual(sum(1 for line in lines if line.startswith("solid")), 1)
        self.assertIn("    vertex 0.001000000 0.000000000 0.000000000", lines)
        self.assertAlmostEqual(fh._triangle_area(tri), 1e-6, places=15)

    def test_edges_obj_in_metres(self):
        path = os.path.join(self.tmp, "edges.obj")
        n = fh.write_edges(path, [[(0, 0, 0), (0.5, 0, 0), (1, 0, 0)], [(1, 0, 0), (1, 1, 0)]])
        self.assertEqual(n, 3)
        with open(path, encoding="ascii") as handle:
            text = handle.read()
        self.assertIn("units m", text)
        self.assertEqual(text.count("\nv "), 4)

    def test_sha256(self):
        path = os.path.join(self.tmp, "a")
        with open(path, "wb") as handle:
            handle.write(b"abc")
        self.assertEqual(fh.file_sha256(path),
                         "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")

    def test_transform_scaled_to_metres(self):
        t = fh.scale_transform({"type": "translational", "separationVector": [0, 0, 250.0]})
        self.assertEqual(t["separationVector"], [0.0, 0.0, 0.25])
        r = fh.scale_transform({"type": "rotational", "rotationAxis": [0, 0, 1], "rotationCentre": [10, 0, 0],
                                "rotationAngleDegrees": 45.0})
        self.assertEqual(r["rotationCentre"], [0.01, 0.0, 0.0])
        self.assertEqual(r["rotationAngleDegrees"], 45.0)
        self.assertEqual(r["rotationAxis"], [0, 0, 1])
        self.assertIsNone(fh.scale_transform(None))


# --------------------------------------------------------------------------- fakes for the model reader

def _sid(kind, tail):
    return SemanticId(kind, "01J2M6W3JK8N8R4ZVX2E0B7H" + tail)


class _Region(SimpleNamespace):
    pass


def _region(kind, tail, name, role, pair=None):
    sid = _sid(kind, tail)
    return _Region(sem_id=sid, export_name=name, display_name=name.replace("_", " "),
                   role=SimpleNamespace(value=role), tags=frozenset(), pair=pair, is_published=True, remainder_of=())


class _Table:
    def __init__(self, rev, rows):
        self.regions = {r.sem_id: r for r, _m in rows}
        self.memberships = {(r.sem_id, rev): SimpleNamespace(members=m) for r, m in rows if m is not None}

    def regions_for_revision(self, rev):
        return [self.regions[s] for (s, r) in self.memberships if r == rev]


class _Shape:
    def __init__(self, faces):
        self.Faces = list(range(faces))
        self.Solids = [self]

    def isNull(self):  # noqa: N802
        return False


class _Doc:
    FileName = ""

    def __init__(self, objects):
        self.objects = {name: SimpleNamespace(Name=name, Label=name, Shape=_Shape(n)) for name, n in objects.items()}

    def getObject(self, name):  # noqa: N802
        return self.objects.get(name)


def _ref(obj, face):
    return SimpleNamespace(object_name=obj, subelement=face)


class ModelReader(unittest.TestCase):
    def setUp(self):
        self.rev = _sid(IdKind.REVISION, "AA")
        self.inlet = _region(IdKind.SURFACE_REGION, "A1", "inlet", "inlet")
        self.walls = _region(IdKind.SURFACE_REGION, "A2", "walls", "wall")
        self.body = _region(IdKind.VOLUME_REGION, "B1", "fluid", "fluid_volume")
        self.doc = _Doc({"Box": 6})

    def _model(self, wall_faces=(2, 3, 4, 5, 6), extra=()):
        rows = [(self.inlet, [_ref("Box", "Face1")]),
                (self.walls, [_ref("Box", f"Face{i}") for i in wall_faces]),
                (self.body, [_ref("Box", "")]), *extra]
        return fh.Model(self.doc, _Table(self.rev, rows), self.rev)

    def test_all_named(self):
        model = self._model()
        self.assertEqual(model.unnamed_findings(), [])
        self.assertEqual(model.name_findings(), [])
        self.assertEqual(model.face_names()["Box"]["Face1"], "inlet")
        self.assertEqual(model.body_of(str(self.walls.sem_id)), str(self.body.sem_id))

    def test_unnamed_faces_refuse(self):
        found = self._model(wall_faces=(2, 3)).unnamed_findings()
        self.assertEqual([f["code"] for f in found], ["UNNAMED_FACES"])
        self.assertEqual(found[0]["severity"], "blocking")
        self.assertIn("3 face(s)", found[0]["message"])
        self.assertFalse(fh.has_token(found[0]["message"]))
        self.assertIn("Regions tab > Check > Find Unassigned", found[0]["message"])  # D-B037-5: a real ribbon path

    def test_overlap_names_the_surfaces_as_shown(self):
        """D-B037-5: the finding names the display names, not the export names."""
        other = _region(IdKind.SURFACE_REGION, "A3", "inlet_copy", "wall")
        model = self._model(extra=[(other, [_ref("Box", "Face1")])])
        message = next(f["message"] for f in model.findings if f["code"] == "FACE_IN_TWO_SURFACES")
        self.assertIn("with inlet copy;", message)
        self.assertNotIn("inlet_copy", message)

    def test_face_in_two_surfaces_blocks(self):
        other = _region(IdKind.SURFACE_REGION, "A3", "inlet_copy", "wall")
        model = self._model(extra=[(other, [_ref("Box", "Face1")])])
        self.assertIn("FACE_IN_TWO_SURFACES", [f["code"] for f in model.findings])

    def test_names_unique_without_case_and_file_safe(self):
        dup = _region(IdKind.SURFACE_REGION, "A3", "Inlet", "wall")
        bad = _region(IdKind.SURFACE_REGION, "A4", "Face7", "wall")
        model = self._model(wall_faces=(2, 3, 4), extra=[(dup, [_ref("Box", "Face5")]),
                                                           (bad, [_ref("Box", "Face6")])])
        codes = [f["code"] for f in model.name_findings()]
        self.assertIn("DUPLICATE_NAME", codes)
        self.assertIn("TOPOLOGY_TOKEN_IN_NAME", codes)

    def test_pairs_gate_and_metres(self):
        a = _region(IdKind.SURFACE_REGION, "C1", "per_a", "periodic_side")
        b = _region(IdKind.SURFACE_REGION, "C2", "per_b", "periodic_side")
        pair = SimpleNamespace(side_a=a.sem_id, side_b=b.sem_id, parent_a=None, parent_b=None, kind="cyclic",
                               transform={"type": "rotational", "rotationAxis": [0, 0, 1],
                                          "rotationCentre": [0, 0, 0], "rotationAngleDegrees": 60.0},
                               match_tolerance=0.01, check=None)
        iface = _region(IdKind.INTERFACE, "D1", "sector", "unclassified", pair=pair)
        model = self._model(wall_faces=(2, 3, 4), extra=[(a, [_ref("Box", "Face5")]), (b, [_ref("Box", "Face6")]),
                                                           (iface, None)])
        pairs, findings, relation = fh._pair_records(model)
        self.assertEqual(len(pairs), 1, "an interface without a membership row is still a pair")
        self.assertEqual(pairs[0]["kind"], "cyclic")
        self.assertEqual(pairs[0]["relationKind"], "periodic")
        self.assertEqual(pairs[0]["sectorCount"], 6)
        self.assertAlmostEqual(pairs[0]["matchTolerance"], 1e-5)
        self.assertEqual([f["code"] for f in findings], ["PAIR_UNCHECKED"])
        self.assertEqual(relation[str(a.sem_id)], "periodic")
        pair.check = {"status": "passed", "revision": str(self.rev), "maxDeviation": 0.002}
        pairs, findings, _relation = fh._pair_records(model)
        self.assertEqual(findings, [])
        self.assertAlmostEqual(pairs[0]["check"]["maxDeviation"], 2e-6)
        pair.check = {"status": "passed", "revision": "rev_OLDER"}
        self.assertEqual([f["code"] for f in fh._pair_records(model)[1]], ["PAIR_CHECK_STALE"])

    def test_fingerprinted_check_survives_a_later_revision(self):
        # fmh-fix6: Re-check, then Delete + native Undo (a checkpoint revision) left an unchanged pair "stale"
        from unittest import mock  # noqa: PLC0415

        a = _region(IdKind.SURFACE_REGION, "C1", "per_a", "periodic_side")
        b = _region(IdKind.SURFACE_REGION, "C2", "per_b", "periodic_side")
        pair = SimpleNamespace(side_a=a.sem_id, side_b=b.sem_id, parent_a=None, parent_b=None, kind="cyclic",
                               zone=None, transform=None, match_tolerance=0.01,
                               check={"status": "passed", "revision": "rev_OLDER", "fingerprint": "fp1"})
        iface = _region(IdKind.INTERFACE, "D1", "sector", "unclassified", pair=pair)
        model = self._model(wall_faces=(2, 3, 4), extra=[(a, [_ref("Box", "Face5")]), (b, [_ref("Box", "Face6")]),
                                                           (iface, None)])
        with mock.patch("foamcad.semantic.pair_checks.fingerprint", return_value="fp1"):
            self.assertEqual(fh._pair_records(model)[1], [])
        with mock.patch("foamcad.semantic.pair_checks.fingerprint", return_value="fp2"):
            self.assertEqual([f["code"] for f in fh._pair_records(model)[1]], ["PAIR_CHECK_STALE"])


@unittest.skipUnless(HAVE_JSONSCHEMA, "jsonschema is not installed in this Python")
class Schema(unittest.TestCase):
    def _record(self):
        sid = "surfreg_01J2M6W3JK8N8R4ZVX2E0B7HA1"
        return {
            "schema": "foamcad-handoff", "schemaVersion": 1,
            "producer": {"application": "FoamCAD", "version": "1.1.1", "writtenAt": "2026-12-06T10:00:00Z"},
            "source": {"document": "fan.foamcad", "section": "FoamMesh/", "documentSha256": None,
                       "revision": "rev_X", "publication": None},
            "units": {"length": "m", "angle": "deg", "modelUnit": "mm", "scaleToLength": 0.001},
            "frame": {"handedness": "right", "up": "+Z"},
            "geometry": [{"role": "gmsh", "priority": 1, "format": "brep", "file": "geometry.brep", "unit": "m",
                          "brepFormatVersion": 1, "sha256": "0" * 64}],
            "bodies": [{"id": "volreg_01J2M6W3JK8N8R4ZVX2E0B7HB1", "name": "fluid", "role": "stationary",
                        "insidePoint": [0.0, 0.0, 0.0], "boundarySurfaces": [sid]}],
            "surfaces": [{"id": sid, "name": "inlet", "surfaceRole": "externalBoundary",
                          "boundaryCategory": "inlet", "meshPatchType": "patch", "area": 0.01, "faceCount": 1,
                          "centroid": [0.0, 0.0, 0.0], "bbox": None,
                          "in": {"brep": {"faces": [{"index": 1, "area": 0.01, "centroid": [0, 0, 0],
                                                     "surfaceType": "plane"}]},
                                 "step": {"faceName": "inlet", "faces": 1},
                                 "stl": {"solid": "inlet", "file": "surfaces/inlet.stl"}}}],
            "pairs": [], "unsupported": [], "setup": {"version": 1},
            "validation": fh.validation_block([], {"allFacesNamed": True}),
        }

    def test_schema_id_and_version(self):
        schema = fh.load_schema()
        self.assertEqual(schema["$id"], fh.SCHEMA_ID)
        self.assertEqual(schema["properties"]["schemaVersion"]["const"], fh.SCHEMA_VERSION)

    def test_good_record_passes(self):
        self.assertEqual(fh.schema_errors(self._record()), [])

    def test_failure_record_passes(self):
        record = fh.failure_handoff(SimpleNamespace(FileName="C:/x/fan.foamcad"), None, "Face3 broke")
        self.assertEqual(fh.schema_errors(record), [])
        self.assertEqual(record["validation"]["status"], "failed")
        self.assertEqual(fh.token_findings(record), [])

    def test_bad_records_fail(self):
        record = self._record()
        record["units"]["length"] = "mm"
        self.assertTrue(fh.schema_errors(record))
        record = self._record()
        record["surfaces"][0]["name"] = "in let"
        self.assertTrue(fh.schema_errors(record))
        record = self._record()
        record["validation"]["findings"].append({"code": "x", "severity": "fatal", "message": "", "ids": []})
        self.assertTrue(fh.schema_errors(record))
        record = self._record()
        record["setup"]["rotationSpeed"] = 1000
        self.assertTrue(fh.schema_errors(record))

    def test_record_round_trips_as_json(self):
        record = self._record()
        self.assertEqual(json.loads(json.dumps(record)), record)


if __name__ == "__main__":
    unittest.main()
