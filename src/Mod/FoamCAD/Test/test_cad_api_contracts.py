# SPDX-License-Identifier: LGPL-2.1-or-later
"""Unit and contract tests for FoamCAD CAD API, Session IPC, and Handoff (§1-§9)."""

import json
import os
from pathlib import Path
import tempfile
import unittest

import sys as _sys
from pathlib import Path as _P
_sys.path.insert(0, str(_P(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

# Module-level SkipTest, not a bare `import FoamApp`. These imports cannot be
# deferred into setUp, and without the native runtime the loader reports the
# module as an ERROR -- which reads as a broken product. A stub FoamCAD left in
# sys.modules by another test module satisfies a bare import and makes it worse:
# the module loads, then dies on the first `Part` reference. See _native.py.
if native_foamcad() is None:
    def setUpModule():  # a SkipTest raised at import escapes `python -m unittest Test.test_cad_api_contracts`
        raise unittest.SkipTest(native_reason())
else:

    import FoamApp
    import Part

    from foamcad.agent.errors import CadApiError, ErrorCode
    from foamcad.agent.handoff import export_step
    from foamcad.agent.inspection import inspect_document
    from foamcad.agent.protocol import ApiRequest, ApiResponse
    from foamcad.agent.references import resolve_reference
    from foamcad.agent.session import SessionClient, SessionServer, SessionService
    from foamcad.cad import register_all
    from foamcad.capability import CapabilityRegistry
    from foamcad.facade import Facade, Quantity
    from foamcad.revision import RevisionGraph
    from foamcad.semantic import RegionTable


class TestCadApiContracts(unittest.TestCase):

    def setUp(self):
        self.doc = FoamApp.newDocument("ApiContractTest")
        self.doc.UndoMode = 1
        self.facade = Facade(
            graph=RevisionGraph(),
            regions=RegionTable(),
            capabilities=CapabilityRegistry.from_csv(),
            document=self.doc,
        )
        register_all(self.facade)
        self.service = SessionService(self.facade, owner_mode="headless")

    def tearDown(self):
        if self.doc:
            FoamApp.closeDocument(self.doc.Name)

    def test_cad_only_scope_enforcement(self):
        """Verify that simulation meshing and solvers are refused (§1)."""
        req_mesh = ApiRequest(
            operation_id="MESH.GENERATE_TETRA",
            expected_revision=str(self.facade.head),
            params={},
        )
        resp = self.service.execute_command(req_mesh)
        self.assertFalse(resp.ok)
        self.assertEqual(resp.errors[0]["code"], ErrorCode.UNSUPPORTED_OPERATION.value)
        self.assertIn("CAD modeling and assembly", resp.errors[0]["message"])

        req_solver = ApiRequest(
            operation_id="SOLVER.RUN_OPENFOAM",
            expected_revision=str(self.facade.head),
            params={},
        )
        resp_solver = self.service.execute_command(req_solver)
        self.assertFalse(resp_solver.ok)
        self.assertEqual(resp_solver.errors[0]["code"], ErrorCode.UNSUPPORTED_OPERATION.value)

    def test_error_classification_and_retryability(self):
        """Verify standard error codes and retryable attribute (§4)."""
        err_busy = CadApiError(ErrorCode.BUSY_DOCUMENT, "Locked")
        self.assertTrue(err_busy.retryable)
        self.assertEqual(err_busy.to_dict()["code"], "BUSY_DOCUMENT")

        err_input = CadApiError(ErrorCode.INVALID_INPUT, "Bad params")
        self.assertFalse(err_input.retryable)

        err_ambig = CadApiError(ErrorCode.AMBIGUOUS_REFERENCE, "Multiple matches", candidates=[{"id": "Face1"}, {"id": "Face2"}])
        self.assertFalse(err_ambig.retryable)
        self.assertEqual(len(err_ambig.details["candidates"]), 2)

    def test_document_inspection_and_reference_resolution(self):
        """Verify rich inspection and conservative reference resolution (§4, §7)."""
        # Create a box primitive
        req_box = ApiRequest(
            operation_id="CAD.PRIMITIVE.CREATE",
            expected_revision=str(self.facade.head),
            params={
                "kind": "box",
                "name": "TestCube",
                "length": Quantity(20.0, "mm"),
                "width": Quantity(20.0, "mm"),
                "height": Quantity(20.0, "mm"),
            },
            request_id="req-box-1",
        )
        resp = self.service.execute_command(req_box)
        self.assertTrue(resp.ok)
        self.assertEqual(resp.status, "COMMITTED")

        # Inspect
        inspection = inspect_document(self.doc, self.facade)
        self.assertEqual(len(inspection["objects"]), 1)
        cube = inspection["objects"][0]
        self.assertEqual(cube["id"], "TestCube")
        self.assertTrue(cube["geometry"]["valid"])
        self.assertEqual(cube["geometry"]["solids"], 1)
        self.assertEqual(cube["geometry"]["volume_mm3"], 8000.0)
        self.assertEqual(len(cube["faces"]), 6)

        # Resolve top face (+Z normal)
        ref_top = resolve_reference(self.doc, {"body": "TestCube", "type": "face", "normal": "+z"}, facade=self.facade)
        self.assertEqual(ref_top["body"], "TestCube")
        self.assertTrue(ref_top["reference"].startswith("Face"))

        # Ambiguous query: plane face with no normal matches 6 faces -> AMBIGUOUS_REFERENCE
        with self.assertRaises(CadApiError) as ctx:
            resolve_reference(self.doc, {"body": "TestCube", "type": "face", "surface": "plane"}, facade=self.facade)
        self.assertEqual(ctx.exception.code, ErrorCode.AMBIGUOUS_REFERENCE)
        self.assertEqual(len(ctx.exception.details["candidates"]), 6)

        # Missing object
        with self.assertRaises(CadApiError) as ctx:
            resolve_reference(self.doc, {"body": "NonExistentObject", "type": "face"}, facade=self.facade)
        self.assertEqual(ctx.exception.code, ErrorCode.MISSING_REFERENCE)

    def test_named_pipe_ipc_communication(self):
        """Verify live session server and client communication over Named Pipe (§3)."""
        server = SessionServer(self.service)
        server.start()
        try:
            client = SessionClient(self.service.session_id)
            try:
                # 1. Status check
                st = client.status()
                self.assertTrue(st.get("ok"))
                self.assertEqual(st.get("session_id"), self.service.session_id)

                # 2. Inspect over IPC
                insp = client.inspect()
                self.assertEqual(insp.get("document"), self.doc.Name)

                # 3. Create primitive over IPC
                rev = str(self.facade.head)
                req = ApiRequest(
                    operation_id="CAD.PRIMITIVE.CREATE",
                    expected_revision=rev,
                    request_id="ipc-box-1",
                    params={
                        "kind": "box",
                        "name": "IpcBox",
                        "length": Quantity(30.0, "mm"),
                        "width": Quantity(15.0, "mm"),
                        "height": Quantity(10.0, "mm"),
                    },
                )
                resp = client.execute(req)
                self.assertTrue(resp.ok)
                self.assertEqual(resp.status, "COMMITTED")
                self.assertNotEqual(resp.after_revision, rev)

                # 4. Replay exact same request -> idempotent receipt returned
                replay = client.execute(req)
                self.assertTrue(replay.ok)
                self.assertEqual(replay.receipt_id, "ipc-box-1")

                # 5. Stale revision refusal
                req_stale = ApiRequest(
                    operation_id="CAD.PRIMITIVE.CREATE",
                    expected_revision=rev,  # old revision
                    request_id="ipc-box-2",
                    params={"kind": "box", "name": "Box2"},
                )
                resp_stale = client.execute(req_stale)
                self.assertFalse(resp_stale.ok)
                self.assertEqual(resp_stale.errors[0]["code"], ErrorCode.STALE_REVISION.value)

            finally:
                client.close()
        finally:
            server.stop()

    def test_step_export_with_sidecar_and_manifest(self):
        """Verify STEP export, geometric validation, sidecar and manifest (§9)."""
        box_obj = self.doc.addObject("Part::Box", "ExportSolid")
        box_obj.Length = 50.0
        box_obj.Width = 30.0
        box_obj.Height = 20.0
        self.doc.recompute()

        with tempfile.TemporaryDirectory() as tmpdir:
            res = export_step([box_obj], tmpdir, filename="part.step", document=self.doc, revision=str(self.facade.head))
            self.assertTrue(res["ok"])
            self.assertTrue(res["roundtrip_verified"])
            self.assertAlmostEqual(res["volume_mm3"], 30000.0, places=2)

            step_path = Path(tmpdir) / "part.step"
            sidecar_path = Path(tmpdir) / "part.step.json"
            manifest_path = Path(tmpdir) / "manifest.json"

            self.assertTrue(step_path.is_file())
            self.assertTrue(sidecar_path.is_file())
            self.assertTrue(manifest_path.is_file())

            # Verify manifest
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "SUCCESS")
            self.assertTrue(manifest["cad_only"])
            self.assertIn("part.step", manifest["files"])
            self.assertIn("part.step.json", manifest["files"])

            # Verify sidecar
            sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
            self.assertEqual(sidecar["format"], "foamcad.step-sidecar")
            self.assertEqual(len(sidecar["bodies"]), 1)
            self.assertEqual(sidecar["bodies"][0]["id"], "ExportSolid")

            # Verify rejection of mesh format
            with self.assertRaises(CadApiError) as ctx:
                export_step([box_obj], tmpdir, filename="mesh.msh")
            self.assertEqual(ctx.exception.code, ErrorCode.UNSUPPORTED_OPERATION)


if __name__ == "__main__":
    unittest.main()
