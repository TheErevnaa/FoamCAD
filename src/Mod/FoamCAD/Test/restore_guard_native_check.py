"""Headless native check for BUG-086: no agent work on a document still being read.

Run with build/release/bin/FoamCADCmd.exe on this file.

FoamCAD reads a .FCStd in two passes: Document.xml, then the shape files
(readFiles). The GUI pumps events during both, so a queued agent request used
to run against the half-read model. Its session checkpoint (saveCopy) stored
every shape not yet read as an empty file and dropped the element maps, and its
mutation could not be rolled back (no undo transaction during a restore).

The check saves a document of boxes and offset sketches, reopens it, and from a
document observer -- at a shape change inside readFiles, with Restoring true --
does what the live session did for an agent request. It must be refused with
BUSY_DOCUMENT, write no checkpoint, create nothing, and run normally once the
open has finished. On the pre-fix code the mid-restore request writes a
checkpoint with empty shapes and creates its box, so the check fails.
"""

from __future__ import annotations

import os
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.errors import ErrorCode  # noqa: E402
from foamcad.agent.protocol import ApiRequest  # noqa: E402
from foamcad.agent.session import SessionService  # noqa: E402
from foamcad.agent.workflow import WorkflowService  # noqa: E402
from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Facade  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

BOXES = 12
TRIGGER = 6  # the 6th shape read from a .brp file: half the model is still empty

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def build_model(path):
    doc = FoamApp.newDocument("RestoreGuardSource")
    for index in range(BOXES):
        box = doc.addObject("Part::Box", "Box%02d" % index)
        box.Placement.Base = FoamApp.Vector(20 * index, 0, 0)
    sketch = doc.addObject("Sketcher::SketchObject", "Tray_Sk")
    sketch.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, -23), FoamApp.Rotation())
    sketch.addGeometry(Part.LineSegment(FoamApp.Vector(0, 0, 0), FoamApp.Vector(10, 0, 0)))
    doc.recompute()
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)


def session_for(doc, checkpoint_dir):
    """What the GUI's live agent session builds, minus Qt."""
    facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    service = SessionService(facade, owner_mode="live_gui")
    service.set_owner_dispatcher(lambda callback: callback())  # already on the owner thread
    service._workflow = WorkflowService(facade, checkpoint_dir)
    return service


def request():
    return ApiRequest(operation_id="CAD.PRIMITIVE.CREATE", request_id="bug086-retry",
                      params={"kind": "box", "name": "Agent_Box", "length": Quantity(5.0, "mm"),
                              "width": Quantity(5.0, "mm"), "height": Quantity(5.0, "mm")})


def checkpoints(directory):
    return sorted(p for p in os.listdir(directory) if p.endswith(".foamcad"))


def emptied_shapes(path, reference):
    """Shape files that hold geometry in *reference* but are empty in *path*."""
    with zipfile.ZipFile(reference) as archive:
        full = {i.filename for i in archive.infolist()
                if i.filename.endswith(".brp") and i.file_size > 0}
    with zipfile.ZipFile(path) as archive:
        return [i.filename for i in archive.infolist()
                if i.filename in full and i.file_size == 0]


class MidRestore:
    """Fires once, at the TRIGGER-th shape read from file while Restoring."""

    def __init__(self, checkpoint_dir):
        self.checkpoint_dir = checkpoint_dir
        self.count = 0
        self.seen = None

    def slotChangedObject(self, obj, prop):  # noqa: N802
        doc = obj.Document
        if prop != "Shape" or not doc.Restoring or self.seen is not None:
            return
        if obj.Shape.isNull():  # the Document.xml pass; the shape files come later
            return
        self.count += 1
        if self.count != TRIGGER:
            return
        seen = self.seen = {}
        try:
            seen["null"] = sum(1 for o in doc.Objects
                               if o.TypeId == "Part::Box" and o.Shape.isNull())
            service = session_for(doc, self.checkpoint_dir)
            seen["status"] = service.status()
            response = service.execute_command(request())
            seen["response"] = response
            seen["created"] = doc.getObject("Agent_Box") is not None
            seen["checkpoints"] = checkpoints(self.checkpoint_dir)
            try:
                service.workflow_call("checkpoint", {"label": "mid-restore"})
                seen["workflow"] = "saved"
            except Exception as exc:  # noqa: BLE001
                seen["workflow"] = "%s: %s" % (type(exc).__name__, exc)
            seen["checkpoints_after_workflow"] = checkpoints(self.checkpoint_dir)
        except Exception as exc:  # noqa: BLE001
            seen["exception"] = repr(exc)


def main():
    root = tempfile.mkdtemp(prefix="foamcad-bug086-")
    source = os.path.join(root, "model.FCStd")
    checkpoint_dir = os.path.join(root, "checkpoints")
    os.makedirs(checkpoint_dir)
    build_model(source)

    hook = MidRestore(checkpoint_dir)
    FoamApp.addDocumentObserver(hook)
    try:
        doc = FoamApp.openDocument(source)
    finally:
        FoamApp.removeDocumentObserver(hook)
    try:
        seen = hook.seen or {}
        check("observer fired inside readFiles with shapes still unread "
              "(null boxes %s of %d)" % (seen.get("null"), BOXES),
              hook.seen is not None and 0 < (seen.get("null") or 0) < BOXES)
        check("no exception escaped the mid-restore request: %s" % seen.get("exception"),
              "exception" not in seen)
        check("session_status reports restoring true mid-load",
              (seen.get("status") or {}).get("restoring") is True)
        response = seen.get("response")
        error = (response.errors[0] if response is not None and response.errors else {})
        check("mid-restore execute refused BUSY_DOCUMENT, retryable: %s"
              % (error.get("message") or getattr(response, "message", None)),
              response is not None and not response.ok
              and error.get("code") == ErrorCode.BUSY_DOCUMENT.value and error.get("retryable"))
        check("mid-restore execute created nothing", seen.get("created") is False)
        check("mid-restore execute wrote no checkpoint: %s" % seen.get("checkpoints"),
              seen.get("checkpoints") == [])
        check("mid-restore workflow checkpoint refused: %s" % seen.get("workflow"),
              "BUSY_DOCUMENT" in str(seen.get("workflow")) or "still opening" in str(seen.get("workflow")))
        check("no checkpoint file at all after the load: %s" % checkpoints(checkpoint_dir),
              checkpoints(checkpoint_dir) == [])

        check("open finished: Restoring false", not doc.Restoring)
        check("loaded model is intact (no null box shapes)",
              any(o.TypeId == "Part::Box" for o in doc.Objects)
              and all(not o.Shape.isNull() for o in doc.Objects if o.TypeId == "Part::Box"))
        sketch = doc.getObject("Tray_Sk")
        check("sketch kept its offset placement (z=-23)",
              sketch is not None and abs(sketch.Placement.Base.z + 23) < 1e-9)

        service = session_for(doc, checkpoint_dir)
        retry = service.execute_command(request())
        check("same request after the load runs: %s" % (retry.message or retry.errors),
              retry.ok and doc.getObject("Agent_Box") is not None)
        files = checkpoints(checkpoint_dir)
        check("the retry's session checkpoint was written: %s" % files, len(files) == 1)
        if files:
            empties = emptied_shapes(os.path.join(checkpoint_dir, files[0]), source)
            check("that checkpoint emptied no saved shape: %s" % empties[:5], empties == [])
    finally:
        FoamApp.closeDocument(doc.Name)

    print("RESTORE GUARD: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
