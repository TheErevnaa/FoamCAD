# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: the model changes while a builder that works in slices is between two of them (PLAN-037, BUG-5024).

FoamCAD crashed when joints of a large lightweight assembly were deleted just after it opened: `lightweight_draw`
kept scene nodes from one slice to the next, and the next one read a node that was gone. Each case opens the
assembly, stops its merged draw between two slices, changes the model, runs the slices that are left, and then lets
the draw be made again: what it draws must be what the document has. The curvature map reads its mesh in slices
too: it sent the points of a body that was gone.

FOAMCAD_BUG5024_CASES picks cases by name (a crash ends the run, so a red run shows the first one only).
"""
import gc
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

SIZE = 400  # occurrences; the merged draw starts at 200


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    for path in (str(src), str(src / "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from Gui import curvature_map as cm
    from Gui import lightweight_draw as lw
    import q20_scale_fixture as fixture

    app = QtWidgets.QApplication.instance()
    failed = 0

    def check(label, condition, detail=""):
        nonlocal failed
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " -- %s" % (detail,) if detail != "" else ""),
              flush=True)

    def wait(condition, seconds=20.0):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.005)
        return False

    def state_of(doc):
        return next((s for s in lw.states() if s.document_name == doc.Name), None)

    def opened(path):
        doc = FoamApp.openDocument(str(path))
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.SendMsgToActiveView("ViewFit")
        return doc

    def stopped(doc, slices):
        """The merged draw of *doc*, stopped after *slices* slices of its build."""
        def started():
            state = state_of(doc)
            if state is not None and state.building is not None and state.build_for != state.version:
                state.step()  # begun before the case changed the model: over, another one follows
                return False
            return state is not None and state.building is not None

        if not wait(started):
            raise RuntimeError("no build started")
        state = state_of(doc)
        for _ in range(slices):
            if not state.step():
                raise RuntimeError("the build was over after fewer slices: %s" % state.reason)
        return state

    def finish(state):
        """The slices that are left, then the event loop has the builds again."""
        while state.step():
            pass
        lw._pump = pump

    def joints(doc):
        return [o.Name for o in doc.Objects if hasattr(o, "ObjectToGround") or hasattr(o, "JointType")]

    def drawn(label, doc):
        """The draw is made again, and holds each part and each other child the document has, no more."""
        state = state_of(doc)
        ready = wait(lambda: state.current())
        assembly = doc.getObject("Assembly")
        links = {o.Name for o in assembly.Group if o.TypeId == "App::Link" and o.Visibility}
        merged = {n for _snap, _mirror, entries, _at in state.sources.values() for n, _m in entries}
        holder = state.mode.getChild(state.mode.whichChild.getValue())
        check("%s: the draw is made again" % label, ready, (state.reason, state.path))
        check("%s: it holds the parts the document has" % label, merged == links, (len(merged), len(links)))
        check("%s: and the joints" % label, len(state.others) == holder.getNumChildren() - len(links)
              and all(n.startswith("#") or doc.getObject(n) is not None for n in state.others),
              (len(state.others), holder.getNumChildren() - len(links)))
        FoamGui.updateGui()

    def delete_joints(path):
        doc = opened(path)
        state = stopped(doc, 1)
        names = joints(doc)
        for name in names:
            doc.removeObject(name)
        gc.collect()
        finish(state)
        check("joints deleted: FoamCAD goes on", len(names) >= 7 and not joints(doc), len(names))
        drawn("joints deleted", doc)
        return doc

    def delete_joints_after(path):
        """The draw stands; joints go, and a selected part is taken out of the merged block and put back."""
        lw._pump = pump
        doc = opened(path)
        wait(lambda: state_of(doc) is not None and state_of(doc).current())
        for name in joints(doc)[:3]:
            doc.removeObject(name)
        gc.collect()
        part = doc.getObject("Assembly").Group[-1]
        FoamGui.Selection.addSelection(part)
        wait(lambda: False, 0.5)
        FoamGui.Selection.clearSelection()
        drawn("joints deleted from a finished draw", doc)
        return doc

    def delete_parts(path):
        doc = opened(path)
        state = stopped(doc, 4)
        for name in joints(doc):
            doc.removeObject(name)
        assembly = doc.getObject("Assembly")
        links = [o for o in assembly.Group if o.TypeId == "App::Link"]
        proxies = {o.LinkedObject.Name for o in links[-60:]}
        gone = [o.Name for o in links if o.LinkedObject.Name in proxies][-150:]
        for name in gone:
            doc.removeObject(name)
        for name in proxies:
            if not [o for o in doc.getObject(name).InList if o.TypeId == "App::Link"]:
                doc.removeObject(name)
        gc.collect()
        finish(state)
        check("parts deleted: FoamCAD goes on", len(gone) == 150, len(gone))
        drawn("parts deleted", doc)
        return doc

    def undo(path):
        lw._pump = pump
        doc = opened(path)
        wait(lambda: state_of(doc) is not None and state_of(doc).current())
        doc.openTransaction("Delete joints and parts")
        links = [o.Name for o in doc.getObject("Assembly").Group if o.TypeId == "App::Link"]
        before = len(joints(doc))
        for name in joints(doc) + links[-40:]:
            doc.removeObject(name)
        doc.commitTransaction()
        lw._pump = lambda _state: None
        state = stopped(doc, 2)
        doc.undo()
        gc.collect()
        finish(state)
        check("undo: FoamCAD goes on", len(joints(doc)) == before, before)
        drawn("undo", doc)
        lw._pump = lambda _state: None
        state_of(doc).stale()
        lw._CHANGES[doc.Name] = lw._CHANGES.get(doc.Name, 0) + 1
        state = stopped(doc, 2)
        doc.redo()
        gc.collect()
        finish(state)
        check("redo: FoamCAD goes on", not joints(doc))
        drawn("redo", doc)
        return doc

    def slow_path(path):
        """A scaled part makes the build read every link's nodes, in slices as well."""
        doc = opened(path)
        links = [o for o in doc.getObject("Assembly").Group if o.TypeId == "App::Link"]
        links[0].ScaleVector = FoamApp.Vector(1.5, 1.5, 1.5)
        state = stopped(doc, 5)
        for name in joints(doc) + [o.Name for o in links[-40:]]:
            doc.removeObject(name)
        gc.collect()
        finish(state)
        check("every link read: FoamCAD goes on", not joints(doc), state.path)
        drawn("every link read", doc)
        return doc

    def close(path):
        doc = opened(path)
        state = stopped(doc, 3)
        building = state.building
        FoamApp.closeDocument(doc.Name)
        gc.collect()
        while state.step():  # a slice that was already on its way
            pass
        del building
        lw._pump = pump
        wait(lambda: False, 1.0)
        check("document closed: FoamCAD goes on, its draw is gone", state.building is None and not lw.states())
        return None

    def curvature(_path):
        """The mesh of a body, read for the curvature map: the body goes, then its shape changes, between slices."""
        import Part

        doc = FoamApp.newDocument("Bug5024Mesh")
        sent = []

        def invoke(_operation, **params):
            sent.append(params)

        def body(name, radius):
            made = doc.addObject("Part::Feature", name)
            made.Shape = Part.makeTorus(4 * radius, radius)
            doc.recompute()
            wait(lambda: cm.site(made) is not None and cm.site(made).count > 500, 5.0)
            return made

        def off(on):
            """How many points of the first read sent are not on the body."""
            return sum(not on(p) for rows in sent[0]["vertices"].values() for p in rows)

        def torus(p):
            return abs(((p[0] ** 2 + p[1] ** 2) ** 0.5 - 40) ** 2 + p[2] ** 2 - 100) < 1

        def cylinder(p):
            return (p[0] ** 2 + p[1] ** 2) ** 0.5 < 80.01 and min(abs(p[2]), abs(p[2] - 10)) < 0.01

        def reading(obj, slices):
            turns = []
            request = cm.MapRequest([cm.site(obj)], lambda _request: None, invoke, turns.append)
            for _ in range(slices):
                turns.pop()()
            return request, turns

        kept = cm.SLICE, cm.STEP_BUDGET_S
        cm.SLICE, cm.STEP_BUDGET_S = 64, 0.0
        try:
            obj = body("Held", 10)
            coords = cm._face_site(obj.ViewObject.RootNode)[2]
            coords.ref()
            doc.removeObject(obj.Name)
            gc.collect()
            print("[INFO] owners left of a deleted body's mesh, this check's one included: %d" % coords.getRefCount(),
                  flush=True)
            coords.unref()
            for slices in (0, 1, 25):
                obj = body("Gone%d" % slices, 10)
                request, turns = reading(obj, slices)
                doc.removeObject(obj.Name)
                gc.collect()
                while turns:
                    turns.pop()()
                check("curvature, body deleted after %d slices: nothing is sent, the reason is given" % slices,
                      request.done and request.failure and not sent,
                      (request.failure, "%d points not on the body" % off(torus) if sent else "nothing sent"))
                del sent[:]
            obj = body("Changed", 10)
            old = cm.site(obj)
            request, turns = reading(obj, 60)
            obj.Shape = Part.makeCylinder(80, 10)
            doc.recompute()
            wait(lambda: cm.site(obj).count != old.count, 5.0)
            while turns:
                turns.pop()()
            count = sum(map(len, sent[0]["vertices"].values())) if sent else 0
            now = cm.site(obj)
            check("curvature, shape changed: the new mesh is sent, whole", old.count != now.count
                  and count == sum(map(len, now.faces.values())) and not off(cylinder),
                  (old.count, now.count, count, "%d points not on the body" % off(cylinder) if sent else "nothing sent"))
        finally:
            cm.SLICE, cm.STEP_BUDGET_S = kept
        return doc

    cases = {f.__name__: f for f in (delete_joints, delete_joints_after, delete_parts, undo, slow_path, close,
                                     curvature)}
    wanted = [c for c in os.environ.get("FOAMCAD_BUG5024_CASES", "").split(",") if c] or list(cases)
    pump, slice_s = lw._pump, lw.SLICE_S
    FoamGui.activateWorkbench("AssemblyWorkbench")
    folder = tempfile.mkdtemp(prefix="bug5024-")
    try:
        info = fixture.write_fixtures(SIZE, folder)
        path = info["lightweight_file"]
        lw.SLICE_S = 0.0  # a slice after every chunk, so the build has many
        for name in wanted:
            print("[INFO] %s" % name, flush=True)
            lw._pump = lambda _state: None  # the check runs the slices
            started = time.perf_counter()
            doc = None
            try:
                doc = cases[name](path)
            except Exception as exc:  # noqa: BLE001 - reported, the next case runs
                traceback.print_exc()
                check("%s: ran to its end" % name, False, exc)
            lw._pump = pump
            for left in list(FoamApp.listDocuments()):
                FoamApp.closeDocument(left)
            wait(lambda: False, 0.3)
            print("[INFO] %s took %.1f s" % (name, time.perf_counter() - started), flush=True)
    finally:
        lw._pump, lw.SLICE_S = pump, slice_s
    print("BUG-5024: %d failed" % failed, flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug5024_sliced_build_gui_check"):
    sys.exit(main())
