# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2804, BUG-2970: an operation routed to a worker names the user's document, not the worker's replica.

The worker runs on a replica opened from a scratch copy (``prime-p0-<hex>.FCStd``), so its document Name, Label and
FileName are the copy's. Files the GUI route wrote named it: IFCPROJECT, manifest.json ``document_name``,
cfd_geometry.json ``document``; and DOC.PACK_AND_GO / DOC.REFERENCES.QUERY with no ``source`` read the scratch copy,
which no longer exists ("...prime-p0-....FCStd does not exist").

Run: run_checks.py --filter worker_document_identity  (FoamCADCmd; skipped under plain CPython)
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _native import native_foamcad, native_reason  # noqa: E402

FoamApp = native_foamcad()
if FoamApp is None:
    def setUpModule():
        raise unittest.SkipTest(native_reason())
else:
    from foamcad.capability import CapabilityRegistry  # noqa: E402
    from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
    from foamcad.facade.envelope import Quantity  # noqa: E402
    from foamcad.replica.changeset_api import FoamAppApi  # noqa: E402
    from foamcad.revision import RevisionGraph  # noqa: E402
    from foamcad.sched import Priority, state_mirror  # noqa: E402
    from foamcad.sched.executors import LoopbackExecutor  # noqa: E402
    from foamcad.sched.scheduler import Scheduler  # noqa: E402
    from foamcad.semantic import RegionTable  # noqa: E402

    MM = lambda v: Quantity(float(v), "mm")  # noqa: E731


class WorkerDocumentIdentity(unittest.TestCase):
    def setUp(self):
        self.out = tempfile.mkdtemp(prefix="foamcad_bug2804_")
        self.doc = FoamApp.newDocument("Master%s" % uuid4().hex[:4])
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        for family in state_mirror.families():
            family.register_all(self.facade)
        self.queue = []
        self.executor = LoopbackExecutor(FoamAppApi(FoamApp), workers=2, verify=True)
        self.facade.scheduler = Scheduler(self.facade, self.executor, post=self.queue.append)

    def tearDown(self):
        self.executor.shutdown()
        FoamApp.closeDocument(self.doc.Name)
        shutil.rmtree(self.out, ignore_errors=True)

    def _run(self, op, params, priority=None):
        receipt = self.facade.submit(Command(op, Actor.USER, Source.GUI, self.facade.head, uuid4().hex, params),
                                     priority=Priority.BACKGROUND if priority is None else priority)
        deadline = time.monotonic() + 120
        while not receipt.done and time.monotonic() < deadline:
            while self.queue:
                self.queue.pop(0)()
            time.sleep(0.005)
        while self.queue:
            self.queue.pop(0)()
        self.assertTrue(receipt.done, op)
        self.assertEqual(str(receipt.outcome).upper(), "COMMITTED", "%s: %s %s" % (
            op, receipt.detail, getattr(receipt.result, "message", "")))
        return receipt

    def _model(self):
        self._run("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Plate", length=MM(100), width=MM(50), height=MM(20)))
        self._run("SEM.SURFACE.CREATE", dict(name="Inlet", role="inlet", members=["Plate.Face1"]))
        self._run("SEM.SURFACE.CREATE", dict(name="Housing wall", role="wall",
                                             members=["Plate.Face%d" % i for i in range(2, 7)]))
        self._run("SEM.VOLUME.CREATE", dict(name="Air", role="fluid_volume", members=["Plate"]))

    def _routed(self, op, params):
        before = len(self.executor.sync_log)
        receipt = self._run(op, params)
        self.assertGreater(len(self.executor.sync_log), before, "%s was not routed to a worker" % op)
        return receipt

    def test_published_files_name_the_document(self):
        self._model()
        self._routed("PUB.GENERATE_MANIFEST", dict(output_dir=os.path.join(self.out, "manifest")))
        manifest = json.loads(Path(self.out, "manifest", "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("document_name"), self.doc.Name, "manifest.json document_name")

        self._routed("PUB.CFD_GEOMETRY", dict(output_dir=os.path.join(self.out, "cfd")))
        cfd = json.loads(Path(self.out, "cfd", "cfd_geometry.json").read_text(encoding="utf-8"))
        self.assertEqual(cfd.get("document"), self.doc.Name, "cfd_geometry.json document")

    def test_ifc_project_is_the_document_label(self):
        self._model()
        self.doc.Label = "Plant room"
        path = os.path.join(self.out, "model.ifc")
        self._routed("PUB.IFC_EXPORT", dict(path=path))
        text = Path(path).read_text(encoding="utf-8")
        project = next(line for line in text.splitlines() if "IFCPROJECT(" in line)
        self.assertIn("'Plant room'", project, project)
        report = json.loads(Path(path + ".report.json").read_text(encoding="utf-8"))
        self.assertEqual(report.get("document"), self.doc.Name, "IFC report document")

    def test_pack_and_go_and_references_default_to_the_saved_file(self):
        self._model()
        saved = os.path.join(self.out, "Saved.foamcad")
        self._run("DOC.SAVE_AS", dict(path=saved), Priority.USER)
        receipt = self._routed("DOC.REFERENCES.QUERY", {})
        payload = next(a.payload for a in receipt.result.artifacts if a.kind == "document_references")
        self.assertEqual(os.path.normcase(payload["document"]), os.path.normcase(saved))
        target = os.path.join(self.out, "pack")
        self._routed("DOC.PACK_AND_GO", dict(target=target))
        self.assertTrue(any(name.lower().endswith(".foamcad") for name in os.listdir(target)), os.listdir(target))


if __name__ == "__main__":
    unittest.main()
