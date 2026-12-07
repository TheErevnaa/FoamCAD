# SPDX-License-Identifier: LGPL-2.1-or-later
"""Part's view provider meshes a big shape on a worker thread (Mod/Part/BackgroundMeshFaces, ViewProviderExt.cpp).

Run through Distribution/gui_evidence.py. The shape is shared with the document, so this drives what an
edit can do while the worker thread is still writing triangulations onto it: delete the object, replace its
shape, undo, hide and show again, read/copy/export/boolean the very shape being meshed, close the document.
A crash loses the session record, which the runner reports as a failure.
"""
import os
import time

import FoamApp
import FoamGui
import Part
from PySide6 import QtWidgets

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def pump(seconds, until=None):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.005)
    return until is None


def plate(holes=30, pitch=12):
    base = Part.makeBox(holes * pitch + 40, holes * pitch + 40, 20)
    tools = [Part.makeCylinder(2, 40, FoamApp.Vector(20 + pitch * i, 20 + pitch * j, -10))
             for i in range(holes) for j in range(holes)]
    return base.cut(Part.makeCompound(tools))


def triangles(obj):
    """Triangles the view provider drew for obj (the face set's coordIndex, 4 per triangle)."""
    from pivy import coin
    search = coin.SoSearchAction()
    search.setType(coin.SoType.fromName("SoBrepFaceSet"))
    search.setInterest(coin.SoSearchAction.FIRST)
    search.apply(obj.ViewObject.RootNode)
    path = search.getPath()
    return 0 if path is None else len(path.getTail().coordIndex.getValues()) // 4


def hidden_feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.ViewObject.Visibility = False
    obj.Shape = shape
    FoamGui.updateGui()
    return obj


def start_meshing(obj):
    began = time.perf_counter()
    obj.ViewObject.Visibility = True
    return time.perf_counter() - began


def main():
    FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part").SetInt("BackgroundMeshFaces", 20)
    shape = plate()
    faces = len(shape.Faces)
    print("BGMESH fixture: %d faces" % faces, flush=True)
    doc = FoamApp.newDocument("BgMesh")
    doc.UndoMode = 1
    try:
        # 1. shown: returns at once, the mesh arrives later
        obj = hidden_feature(doc, "A", shape)
        took = start_meshing(obj)
        print("BGMESH Visibility=True took %.3f s" % took, flush=True)
        check("showing a big shape returns without meshing it on the GUI thread (%.0f ms)" % (took * 1000), took < 1.0)
        waited = time.perf_counter()
        pump(60, lambda: triangles(obj) > 0)
        print("BGMESH first mesh drawn after %.2f s" % (time.perf_counter() - waited), flush=True)
        check("the worker's mesh is drawn afterwards (%d triangles)" % triangles(obj), triangles(obj) > 0)
        doc.removeObject("A")

        # 2. use the shape while the worker meshes it
        obj = hidden_feature(doc, "B", shape)
        start_meshing(obj)
        errors = []
        for step in range(40):
            try:
                live = obj.Shape
                live.copy()
                _ = live.Volume, live.Area, live.BoundBox, len(live.Faces)
                if step % 8 == 0:
                    live.exportBrep(os.path.join(os.environ.get("TEMP", "."), "bgmesh_probe.brep"))
                if step % 10 == 0:
                    live.cut(Part.makeBox(5, 5, 5)).isValid()
                    live.tessellate(5.0)
            except Exception as error:  # noqa: BLE001
                errors.append(repr(error))
            QtWidgets.QApplication.processEvents()
        check("reading, copying, exporting, cutting and tessellating the shape while it is meshed raises nothing %s"
              % errors[:2], not errors)
        pump(60, lambda: triangles(obj) > 0)
        check("and the mesh is still drawn afterwards (%d triangles)" % triangles(obj), triangles(obj) > 0)
        doc.removeObject("B")

        # 3. delete the object while the worker runs
        for round_ in range(3):
            obj = hidden_feature(doc, "C%d" % round_, shape)
            start_meshing(obj)
            pump(0.05 * (round_ + 1))
            doc.removeObject(obj.Name)
            pump(8)
        check("deleting the object while the worker meshes it leaves the application running", True)

        # 4. replace the shape while the worker runs
        obj = hidden_feature(doc, "D", shape)
        start_meshing(obj)
        pump(0.1)
        replacement = Part.makeBox(30, 30, 30).cut(Part.makeCylinder(5, 50, FoamApp.Vector(15, 15, -5)))
        obj.Shape = replacement
        doc.recompute()
        pump(20)
        FoamGui.updateGui()
        check("an edit that replaces the shape mid-mesh draws the new shape (%d triangles)" % triangles(obj),
              0 < triangles(obj) < 5000)
        doc.removeObject("D")

        # 5. undo of the object's creation while the worker runs
        doc.openTransaction("add")
        obj = hidden_feature(doc, "E", shape)
        doc.commitTransaction()
        start_meshing(obj)
        pump(0.1)
        doc.undo()
        pump(8)
        check("undo while the worker meshes leaves the application running", doc.getObject("E") is None)

        # 6. hide and show again while the worker runs
        obj = hidden_feature(doc, "F", shape)
        for _ in range(4):
            obj.ViewObject.Visibility = True
            pump(0.05)
            obj.ViewObject.Visibility = False
            pump(0.05)
        obj.ViewObject.Visibility = True
        pump(60, lambda: triangles(obj) > 0)
        check("hide/show cycles during the mesh still end with it drawn (%d triangles)" % triangles(obj),
              triangles(obj) > 0)

        # 7. close the document while the worker runs
        late = FoamApp.newDocument("BgMeshClose")
        hidden = hidden_feature(late, "G", shape)
        start_meshing(hidden)
        pump(0.1)
        FoamApp.closeDocument(late.Name)
        pump(10)
        check("closing the document while the worker meshes it leaves the application running", True)

        # 8. many short-lived views
        for index in range(6):
            quick = hidden_feature(doc, "H%d" % index, shape)
            start_meshing(quick)
            doc.removeObject(quick.Name)
            QtWidgets.QApplication.processEvents()
        pump(15)
        check("six objects created and deleted straight away leave the application running", True)
        # 9. the adopted mesh is the stock mesh: same triangle count as the GUI-thread path for the same shape
        part = Part.makeBox(40, 40, 10).cut(Part.makeCylinder(6, 30, FoamApp.Vector(20, 20, -5)))
        wide = Part.makeCompound([part.translated(FoamApp.Vector(60 * i, 0, 0)) for i in range(10)])
        FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part").SetInt("BackgroundMeshFaces", 0)
        stock = hidden_feature(doc, "Stock", wide.copy())
        stock.ViewObject.Visibility = True
        pump(10, lambda: triangles(stock) > 0)
        FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part").SetInt("BackgroundMeshFaces", 20)
        threaded = hidden_feature(doc, "Threaded", wide.copy())
        threaded.ViewObject.Visibility = True
        # BUG-3521: a shown body first gets a coarse preview (BUG-3061, about an eighth of the triangles) while the
        # pool is busy with earlier steps' builds; compare the fine mesh, i.e. once MeshStale clears.
        pump(30, lambda: triangles(threaded) > 0 and not threaded.ViewObject.MeshStale)
        print("BGMESH triangles stock %d threaded %d" % (triangles(stock), triangles(threaded)), flush=True)
        check("the threaded mesh has the stock triangle count (%d vs %d)" % (triangles(threaded), triangles(stock)),
              triangles(stock) > 0 and triangles(threaded) == triangles(stock))

        # 10. randomized hammering: edits of every kind while workers mesh, fixed seed
        import random
        rng = random.Random(20261018)
        variants = [shape, plate(12, 14), part, wide, Part.makeSphere(10)]
        live, serial, rounds = [], 0, int(os.environ.get("FOAMCAD_BGMESH_ROUNDS", "60"))
        errors = []
        for _ in range(rounds):
            action = rng.choice(["add", "add", "show", "hide", "delete", "replace", "undo", "read", "pump", "recompute"])
            try:
                if action == "add" or not live:
                    serial += 1
                    obj = hidden_feature(doc, "R%d" % serial, rng.choice(variants))
                    obj.ViewObject.Visibility = True
                    live.append(obj.Name)
                    continue
                target = doc.getObject(rng.choice(live))
                if target is None:
                    live = [n for n in live if doc.getObject(n) is not None]
                    continue
                if action == "show":
                    target.ViewObject.Visibility = True
                elif action == "hide":
                    target.ViewObject.Visibility = False
                elif action == "delete":
                    live.remove(target.Name)
                    doc.removeObject(target.Name)
                elif action == "replace":
                    target.Shape = rng.choice(variants)
                elif action == "undo":
                    doc.undo()
                    live = [n for n in live if doc.getObject(n) is not None]
                elif action == "read":
                    target.Shape.copy().Volume
                    target.Shape.tessellate(2.0)
                elif action == "recompute":
                    doc.recompute()
            except Exception as error:  # noqa: BLE001
                errors.append("%s: %r" % (action, error))
            pump(rng.choice([0.0, 0.02, 0.1, 0.3]))
        pump(60, lambda: all(triangles(doc.getObject(n)) > 0 for n in live
                             if doc.getObject(n) is not None and doc.getObject(n).ViewObject.Visibility))
        shown = [n for n in live if doc.getObject(n) is not None and doc.getObject(n).ViewObject.Visibility]
        undrawn = [n for n in shown if triangles(doc.getObject(n)) == 0]
        print("BGMESH hammering: %d rounds, %d objects left, %d shown" % (rounds, len(live), len(shown)), flush=True)
        check("%d randomized edit rounds during meshing raise nothing %s" % (rounds, errors[:2]), not errors)
        check("every object still shown is drawn after the dust settles (undrawn %s)" % undrawn[:3], not undrawn)
    finally:
        FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part").SetInt("BackgroundMeshFaces", 0)
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
    print("BACKGROUND MESH GUI: %d pass, %d fail" % (passed, failed), flush=True)
    if failed:
        raise RuntimeError("background mesh GUI check failed")


main()
