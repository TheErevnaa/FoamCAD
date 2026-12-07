# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live Qt check (wave V, V5): multi-object commands from a viewport selection (PLAN-016 4.2.1).

Run in Distribution/gui_evidence.py. Faces and edges on several bodies are picked with real mouse
clicks on the GL canvas (click, then Ctrl+click for the next); each command is then run from its
ribbon command, its panel is read and applied. For every row this checks that EVERY selected body
changed (not just the first), that the commit is one undo step, that undo restores every body and
redo brings the results back, and that a failing step rolls the whole batch back.

Whole bodies for Combine are selected through the selection API (a click picks a face, not a body).
"""
from job_wait import resolve  # noqa: E402
import math
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    ok = bool(condition)
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)
    return ok


def main():
    import FoamApp
    import FoamGui
    import Part
    import shiboken6
    from PySide6 import QtTest

    from Gui import commands, options_host
    from viewport_fixture import Fixture

    V = FoamApp.Vector
    fx = Fixture("multisel")
    doc = fx.doc

    def add(name, shape):
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = shape
        return obj

    # a second plate with a through hole (Fill), and three overlapping tools (Combine)
    add("Plate2", Part.makeBox(20, 20, 10, V(40, -40, 0)).cut(Part.makeCylinder(4, 10, V(50, -30, 0))))
    add("TA", Part.makeBox(30, 30, 30, V(-60, 0, 0)))
    add("TB", Part.makeBox(30, 30, 30, V(-50, 10, 10)))
    add("TC", Part.makeCylinder(8, 60, V(-40, 20, -10)))
    doc.recompute()
    # W7-X23 (BUG-3170): the fixture's viewAxonometric starts the navigation animation and its fitAll ends it at once,
    # so the camera stayed at the new document's Top view: hole walls and vertical edges were edge-on (unpickable).
    fx.view.viewAxonometric()
    QtTest.QTest.qWait(1200)
    fx.view.fitAll()
    fx.settle(40)
    fx._points = None

    def stats(obj):
        s = obj.Shape
        return (round(abs(s.Volume), 3), len(s.Faces), len(s.Edges)) if s.Solids else (0.0, len(s.Faces), len(s.Edges))

    def snapshot():
        return {o.Name: (o.TypeId, stats(o)) for o in doc.Objects if hasattr(o, "Shape") and not o.Shape.isNull()}

    # ---------------------------------------------------------- real picking
    def hit(info, root, sub):
        if not info:
            return False
        parent = info.get("ParentObject")
        got_root = parent.Name if parent is not None else info.get("Object")
        got_sub = str(info.get("SubName") if parent is not None else (info.get("Component") or ""))
        return got_root == root and got_sub == sub

    clearances = {}
    seen = []  # what the first missed samples picked instead (diagnostic)

    def screen_point(root, kind, index):
        """A canvas point where the real pick returns ``<root>.<kind><index>`` (None when hidden)."""
        shape = doc.getObject(root).Shape
        sub = "%s%d" % (kind, index)
        samples = []
        if kind == "Face":
            face = shape.Faces[index - 1]
            u0, u1, v0, v1 = face.ParameterRange
            for i in range(1, 10):
                for j in range(1, 10):
                    u, v = u0 + (u1 - u0) * i / 10, v0 + (v1 - v0) * j / 10
                    if face.isPartOfDomain(u, v):
                        samples.append(face.valueAt(u, v))
        else:
            edge = shape.Edges[index - 1]
            t0, t1 = edge.FirstParameter, edge.LastParameter
            samples = [edge.valueAt(t0 + (t1 - t0) * k / 12) for k in range(1, 12)]
        found = []
        seen.clear()
        for point in samples:
            qt = fx.to_qt(point)
            info = fx.pick_at(qt)
            if hit(info, root, sub):
                found.append(qt)
            elif len(seen) < 6:
                parent = (info or {}).get("ParentObject")
                seen.append((qt.x(), qt.y(), parent.Name if parent is not None else (info or {}).get("Object"),
                             (info or {}).get("SubName") if parent is not None else (info or {}).get("Component")))
        if kind != "Face" or not found:
            return found[0] if found else None
        # a real click prefers an edge near the pointer: take the face point farthest from every edge of the body
        edge_points = []
        for edge in shape.Edges:
            t0, t1 = edge.FirstParameter, edge.LastParameter
            edge_points.extend(fx.to_qt(edge.valueAt(t0 + (t1 - t0) * k / 80)) for k in range(81))

        def clearance(qt):
            return min((qt.x() - e.x()) ** 2 + (qt.y() - e.y()) ** 2 for e in edge_points)

        best = max(found, key=clearance)
        clearances[root + str(index)] = round(clearance(best) ** 0.5, 1)
        return best

    def canvas_state():
        canvas = fx.canvas
        corner = canvas.mapToGlobal(canvas.rect().topLeft())
        camera = fx.view.getCameraNode()
        return (corner.x(), corner.y(), canvas.width(), canvas.height(),
                tuple(round(c, 6) for c in camera.position.getValue().getValue()))

    def stable(timeout=4.0):
        """W7-X23 (BUG-3170): wait until the canvas stops moving. A dock closing (the last tool's panel) resizes
        and moves the canvas over several event-loop turns; a point computed before that landed off the face, so
        the click picked nothing or the Ctrl+click missed its body."""
        import time as _time
        last, same, end = None, 0, _time.monotonic() + timeout
        while _time.monotonic() < end and same < 3:
            QtTest.QTest.qWait(100)
            now = canvas_state()
            same = same + 1 if now == last else 0
            last = now
        return same >= 3

    def pick_all(*targets):
        """Click the first, Ctrl+click the rest. Returns True when each target has a real pick point.

        Each point is found on the settled canvas just before its own click (W7-X23, BUG-3170)."""
        FoamGui.Selection.clearSelection()
        fx.settle()
        points = []
        for number, (root, kind, index) in enumerate(targets):
            stable()
            point = screen_point(root, kind, index)
            vo = doc.getObject(root).ViewObject
            check("%s.%s%d can be picked on the canvas" % (root, kind, index), point is not None,
                  "" if point is not None else "visible %s selectable %s; samples picked %s" % (
                      vo.Visibility, getattr(vo, "Selectable", None), seen))
            if point is None:
                return False
            points.append(point)
            if kind == "Face" and clearances.get(root + str(index), 99) < 5:
                # a hole wall is a sliver on screen: a click within a few pixels of its rim picks the rim edge, so
                # this one face is added through the selection API (the other targets are real clicks)
                FoamGui.Selection.addSelection(doc.Name, root, "%s%d" % (kind, index))
                fx.settle()
            elif number == 0:
                fx.left_click(point)
            else:
                fx.ctrl_click(point)
        stable()
        want = sorted("%s.%s%d" % t for t in targets)
        got = sorted("%s.%s" % item for item in fx.selection_items())
        check("real clicks selected %s (got %s) at %s %s" % (want, got, clearances, [(q.x(), q.y(), (fx.pick_at(q) or {}).get("SubName") or (fx.pick_at(q) or {}).get("Component")) for q in points]), got == want)
        return got == want

    def top_face(root):
        shape = doc.getObject(root).Shape
        best = max((i for i, f in enumerate(shape.Faces, 1) if f.Surface.__class__.__name__ == "Plane"),
                   key=lambda i: shape.Faces[i - 1].CenterOfMass.z + shape.Faces[i - 1].normalAt(0, 0).z * 1000)
        return best

    def hole_face(root):
        shape = doc.getObject(root).Shape
        return next(i for i, f in enumerate(shape.Faces, 1) if f.Surface.__class__.__name__ == "Cylinder")

    def corner_edge(root):
        """A vertical outer edge nearest the axonometric camera (the +X -Y corner)."""
        shape = doc.getObject(root).Shape
        box = shape.BoundBox
        return next(i for i, e in enumerate(shape.Edges, 1)
                    if e.Length > 9 and abs(e.CenterOfMass.x - box.XMax) < 1e-6 and abs(e.CenterOfMass.y - box.YMin) < 1e-6
                    and abs(e.Vertexes[0].X - e.Vertexes[-1].X) < 1e-6 and abs(e.Vertexes[0].Y - e.Vertexes[-1].Y) < 1e-6)

    # ---------------------------------------------------------- panel driving
    def open_tool(command):
        FoamGui.runCommand(command)
        QtTest.QTest.qWait(300)
        return options_host._find()

    def field(dock, name):
        return dock._foamcad_fields[name][0]

    def apply(dock):
        result = resolve(dock._foamcad_apply())
        QtTest.QTest.qWait(300)
        return result

    def close(dock):
        """End the tool as Esc does. W7-X23 (BUG-3170): after Apply the tool stays armed with a new panel (and the
        Face selection filter), so closing the panel read before Apply left it running: later edge picks and the
        whole body added beside faces were rejected by the armed tool's filter."""
        if dock is not None and shiboken6.isValid(dock) and dock.isVisible():
            dock.close()
        current = options_host._find()
        if current is not None and shiboken6.isValid(current) and current.isVisible():
            current.close()
        from Gui import toolmode
        if toolmode._ARMED[0] is not None:
            toolmode.disarm("check: Esc")
        fx.settle()

    def exercise(label, command, targets, setup, originals, minimum=0.5):
        """Pick *targets*, run *command*, apply, and check every body changed, one undo step, undo, redo."""
        ok = pick_all(*targets)
        if not ok:
            return None
        before, undo = snapshot(), doc.UndoCount
        names_before = {o.Name for o in doc.Objects}
        dock = open_tool(command)
        if not check("%s: the panel opens for the several-body selection" % label, dock is not None):
            return None
        setup(dock)
        result = apply(dock)
        check("%s: applied (%s)" % (label, getattr(result, "message", "")), result is not None and result.succeeded)
        if result is None or not result.succeeded:
            close(dock)
            return None
        check("%s: one undo step (%d -> %d)" % (label, undo, doc.UndoCount), doc.UndoCount == undo + 1)
        made = [e.identifier for e in result.created]
        check("%s: one result per body (%s)" % (label, made), len(made) == len(originals))
        if len(made) == len(originals):
            was = [before[n][1][0] for n in originals]
            now = [stats(doc.getObject(n))[0] for n in made]
            check("%s: every body changed (%s -> %s)" % (label, was, now),
                  all(abs(a - b) >= minimum for a, b in zip(was, now)))
        after = snapshot()
        close(dock)
        FoamGui.Selection.clearSelection()
        doc.undo()
        fx.settle()
        check("%s: undo restores every body" % label,
              {o.Name for o in doc.Objects} == names_before and snapshot() == before)
        doc.redo()
        doc.recompute()
        fx.settle()
        check("%s: redo brings every result back" % label, snapshot() == after)
        doc.undo()
        fx.settle()
        return made

    print("[INFO] camera at start: %s %s" % (fx.view.getCameraType(), fx.view.getCameraOrientation().toEuler()),
          flush=True)
    try:
        # ------------------------------------------------ the legacy single-object reader, for the record
        pick_all(("Box", "Face", top_face("Box")), ("Cyl", "Face", top_face("Cyl")))
        obj, faces = commands._selected_faces()
        groups = commands._selected_faces_by_object()
        check("_selected_faces sees one body (%s); _selected_faces_by_object sees both (%s)"
              % (obj.Name if obj else None, [o.Name for o, _ in groups]),
              obj is not None and len(groups) == 2)

        # ------------------------------------------------ Offset Face: three bodies
        offset_targets = [(r, "Face", top_face(r)) for r in ("Box", "Cyl", "Plate")]
        exercise("Offset Face x3", "FoamCAD_OffsetFace", offset_targets,
                 lambda dock: field(dock, "distance").setValue(2.0), ["Box", "Cyl", "Plate"], minimum=1.0)

        print("[INFO] camera before Fill: %s" % (fx.view.getCameraOrientation().toEuler(),), flush=True)
        # ------------------------------------------------ Fill: the holes of two plates
        fill_targets = [("Plate", "Face", hole_face("Plate")), ("Plate2", "Face", hole_face("Plate2"))]
        exercise("Fill holes x2", "FoamCAD_Fill", fill_targets,
                 lambda dock: field(dock, "variant").setCurrentText("Face set"), ["Plate", "Plate2"], minimum=10.0)

        # ------------------------------------------------ Fillet and Chamfer: one edge on each of two bodies
        edge_targets = [("Box", "Edge", corner_edge("Box")), ("Plate2", "Edge", corner_edge("Plate2"))]
        exercise("Fillet x2", "FoamCAD_Fillet", edge_targets,
                 lambda dock: field(dock, "radius").setValue(2.0), ["Box", "Plate2"])
        exercise("Chamfer x2", "FoamCAD_Chamfer", edge_targets,
                 lambda dock: field(dock, "distance").setValue(2.0), ["Box", "Plate2"])

        # ------------------------------------------------ a body selected whole beside the faces is refused
        pick_all(("Box", "Face", top_face("Box")), ("Cyl", "Face", top_face("Cyl")))
        FoamGui.Selection.addSelection(doc.Name, "Plate")
        fx.settle()
        before, undo = snapshot(), doc.UndoCount
        chosen = fx.selection()
        from Gui import statusbar, toolmode
        print("[INFO] Plate visible %s selectable %s filter %s armed %s prompt %s" % (
            doc.Plate.ViewObject.Visibility, getattr(doc.Plate.ViewObject, "Selectable", None),
            statusbar.selection_filter(), toolmode._ARMED[0], ""), flush=True)
        dock = open_tool("FoamCAD_OffsetFace")
        after = snapshot()
        check("Offset Face: a whole body beside the faces opens no panel and changes nothing",
              (dock is None or not dock.isVisible()) and after == before and doc.UndoCount == undo,
              "selection %s, panel %s, undo %d -> %d, changed %s" % (
                  chosen, dock is not None and dock.isVisible(), undo, doc.UndoCount,
                  sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))))
        close(dock)

        # ------------------------------------------------ Pull stays one body, and says so
        pick_all(("Box", "Face", top_face("Box")), ("Cyl", "Face", top_face("Cyl")))
        before, undo = snapshot(), doc.UndoCount
        dock = open_tool("FoamCAD_Pull")
        check("Pull: faces on two bodies are refused, no panel, nothing changed",
              (dock is None or not dock.isVisible()) and snapshot() == before and doc.UndoCount == undo)
        close(dock)

        # ------------------------------------------------ a failing step rolls back the whole batch
        before, undo = snapshot(), doc.UndoCount
        result = resolve(commands.invoke_each([  # BUG-2421: the batch's result once it ended
            ("DIRECT.OFFSET.FACE", dict(base="Box", faces=[top_face("Box")], distance=2.0)),
            ("DIRECT.OFFSET.FACE", dict(base="Cyl", faces=[999], distance=2.0))]))
        fx.settle()
        check("a failing step fails the batch (%s)" % getattr(result, "message", ""),
              result is not None and not result.succeeded)
        check("nothing kept: Box is unchanged, no new body, undo stack unchanged",
              snapshot() == before and doc.UndoCount == undo)

        # ------------------------------------------------ Combine: three bodies
        def select_bodies(*names):
            FoamGui.Selection.clearSelection()
            for name in names:
                FoamGui.Selection.addSelection(doc.Name, name)
            fx.settle()

        a, b, c = doc.TA.Shape, doc.TB.Shape, doc.TC.Shape
        references = {"Merge": a.fuse([b, c]).removeSplitter(), "Subtract": a.cut([b, c])}
        for operation, command in (("Merge", "FoamCAD_DirectCombineMerge"), ("Subtract", "FoamCAD_DirectCombineSubtract")):
            select_bodies("TA", "TB", "TC")
            before, undo = snapshot(), doc.UndoCount
            names_before = {o.Name for o in doc.Objects}
            dock = open_tool(command)
            ok = dock is not None and "tools" in dock._foamcad_fields
            check("Combine %s x3: the panel lists the tool bodies (%s)" % (
                operation, field(dock, "tools").text() if ok else None), ok and field(dock, "tools").text() == "TB, TC")
            if not ok:
                close(dock)
                continue
            choices = [field(dock, "operation").itemText(i) for i in range(field(dock, "operation").count())]
            check("Combine x3: the panel offers Merge and Subtract only (%s)" % choices, choices == ["Merge", "Subtract"])
            check("Combine x3: no Swap operands and no Intersect regions", "swap" not in dock._foamcad_fields
                  and "keep_overlap" not in dock._foamcad_fields)
            field(dock, "operation").setCurrentText(operation)
            result = apply(dock)
            check("Combine %s x3: applied (%s)" % (operation, getattr(result, "message", "")),
                  result is not None and result.succeeded)
            if result is not None and result.succeeded:
                check("Combine %s x3: one undo step (%d -> %d)" % (operation, undo, doc.UndoCount),
                      doc.UndoCount == undo + 1)
                final = doc.getObject(result.created[-1].identifier)
                want = references[operation]
                got = (round(abs(final.Shape.Volume), 3), len(final.Shape.Solids), len(final.Shape.Faces),
                       len(final.Shape.Edges))
                ref = (round(abs(want.Volume), 3), len(want.Solids), len(want.Faces), len(want.Edges))
                check("Combine %s x3: the result is one boolean over all three bodies (%s vs %s)" % (operation, got, ref),
                      got == ref)
                doc.undo()
                fx.settle()
                check("Combine %s x3: undo restores every body" % operation,
                      {o.Name for o in doc.Objects} == names_before and snapshot() == before)
            close(dock)

        # two bodies keep the old two-body panel
        select_bodies("TA", "TB")
        dock = open_tool("FoamCAD_DirectCombineMerge")
        check("Combine x2: the panel is unchanged (Swap, three operations, no tool list)",
              dock is not None and "swap" in dock._foamcad_fields and "tools" not in dock._foamcad_fields
              and field(dock, "operation").count() == 3)
        close(dock)

        # Intersect of three bodies is not offered
        select_bodies("TA", "TB", "TC")
        before, undo = snapshot(), doc.UndoCount
        dock = open_tool("FoamCAD_DirectCombineIntersect")
        check("Intersect x3: no panel, nothing changed (the row is absent by design)",
              (dock is None or not dock.isVisible()) and snapshot() == before and doc.UndoCount == undo)
        close(dock)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("live fixture completes without exception", False)
    finally:
        fx.close()
    print("MULTISEL GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "viewport_multisel_gui_check"):
    sys.exit(main())
