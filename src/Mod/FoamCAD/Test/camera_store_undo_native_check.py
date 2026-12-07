# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: a stored camera is one undo step (BUG-3070, last clause of BUG-2750).

PLAN-024 D9: Done/Enter commits exactly one undo step, on the GUI and the MCP route alike. Both routes store a camera
with CAD.CAMERA.SET, so this checks the operation on a real document:

- CAD.CAMERA.SET, CAD.CAMERA.DELETE and CAD.CAMERA.SOLVE each add exactly one undo step;
- Undo removes the stored camera (GET no longer lists it), Redo restores it;
- cameras a file saved before kept in ``Document.Meta["FoamCAD.Cameras"]`` stay readable, survive the first store,
  and are back after Undo of that store;
- save and reopen keeps the store;
- the store is no feature: the store object is hidden from the tree and has no shape.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/camera_store_undo_native_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import camera as cam  # noqa: E402
from foamcad.cad import camera_ops  # noqa: E402
from foamcad.cad.camera_ops import CAMERA_HANDLERS  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def facade_for(doc):
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    for op, handler in CAMERA_HANDLERS.items():
        facade.register(op, handler)
    keys = [0]

    def run(op, **params):
        keys[0] += 1
        return facade.execute(Command(command_id=op, actor=Actor.USER, source=Source.API,
                                      expected_revision=graph.head, mode=ExecutionMode.EXECUTE,
                                      idempotency_key="camundo-%s-%d" % (doc.Name, keys[0]), params=params))
    return run


def names(run):
    r = run("CAD.CAMERA.GET")
    return sorted(next((a.payload for a in r.artifacts if a.kind == "cameras"), {}).get("names", []))


def main():
    doc = FoamApp.newDocument("CameraUndo")
    box = doc.addObject("Part::Feature", "Block")
    box.Shape = Part.makeBox(100, 50, 20)
    doc.recompute()
    # A file saved before this change: its cameras are in Document.Meta.
    legacy = {"Legacy": {"camera": {"eye": [0, 0, 500], "target": [0, 0, 0]}, "photo": None}}
    meta = dict(doc.Meta)
    meta[camera_ops.STORE_KEY] = json.dumps(legacy)
    doc.Meta = meta
    run = facade_for(doc)
    check("a camera kept in Document.Meta (older file) is listed", names(run) == ["Legacy"], names(run))

    u0 = doc.UndoCount
    r = run("CAD.CAMERA.SET", name="Hero", eye=[100, -200, 50], target=[0, 0, 10])
    check("CAD.CAMERA.SET commits", r.succeeded, r.message)
    check("CAD.CAMERA.SET adds exactly one undo step (%d -> %d)" % (u0, doc.UndoCount), doc.UndoCount == u0 + 1)
    check("after the first store both the older camera and the new one are listed", names(run) == ["Hero", "Legacy"],
          names(run))
    store = doc.getObject(getattr(camera_ops, "STORE_OBJECT", "FoamCADCameras"))
    check("the store is a hidden object without a shape",
          store is not None and not hasattr(store, "Shape") and not store.Visibility, store)

    doc.undo()
    check("Undo removes the stored camera; the older camera stays", names(run) == ["Legacy"], names(run))
    doc.redo()
    check("Redo restores the stored camera", names(run) == ["Hero", "Legacy"], names(run))

    u1 = doc.UndoCount
    r = run("CAD.CAMERA.SET", name="Hero", fov=20)
    check("changing a stored camera adds one undo step (%d -> %d)" % (u1, doc.UndoCount),
          r.succeeded and doc.UndoCount == u1 + 1, r.message)
    doc.undo()
    r = run("CAD.CAMERA.GET", name="Hero")
    fov = next((a.payload for a in r.artifacts if a.kind == "cameras"), {}).get("cameras", {}).get(
        "Hero", {}).get("camera", {}).get("fov")
    check("Undo puts the camera's previous field of view back (not 20)", fov is not None and abs(fov - 20) > 1e-6,
          fov)

    u2 = doc.UndoCount
    r = run("CAD.CAMERA.DELETE", name="Hero")
    check("CAD.CAMERA.DELETE adds one undo step (%d -> %d)" % (u2, doc.UndoCount),
          r.succeeded and doc.UndoCount == u2 + 1, r.message)
    check("the deleted camera is gone", names(run) == ["Legacy"], names(run))
    doc.undo()
    check("Undo of the delete restores the camera", names(run) == ["Hero", "Legacy"], names(run))
    r = run("CAD.CAMERA.DELETE", name="Legacy")
    check("an older camera can be deleted", r.succeeded and names(run) == ["Hero"], names(run))
    doc.undo()
    check("Undo of that delete restores the older camera", names(run) == ["Hero", "Legacy"], names(run))

    truth = cam.Camera(eye=(300, -400, 200), target=(0, 0, 10), fov=40, width=640, height=480)
    corners = [(v.X, v.Y, v.Z) for v in box.Shape.Vertexes]
    u3 = doc.UndoCount
    r = run("CAD.CAMERA.SOLVE", name="Photo", points=corners, pixels=[truth.project(p)[:2] for p in corners],
            width=640, height=480)
    check("CAD.CAMERA.SOLVE adds one undo step (%d -> %d)" % (u3, doc.UndoCount),
          r.succeeded and doc.UndoCount == u3 + 1, r.message)

    folder = tempfile.mkdtemp(prefix="foamcad-camundo-")
    path = os.path.join(folder, "cameras.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    run = facade_for(doc)
    check("save and reopen keeps every stored camera", names(run) == ["Hero", "Legacy", "Photo"], names(run))
    FoamApp.closeDocument(doc.Name)
    print("CAMERA STORE UNDO NATIVE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if main():
    raise SystemExit(1)
