# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2442: Pull on a curved face, driven live (Pull card + viewport).

    python Distribution/gui_evidence.py --script Test/pull_curved_face_gui_check.py --json <out>

On a block with a freeform (BSpline) top, on a ball, and on a freeform top drilled with a normal and an oblique hole
(the band route: the kernel cannot offset a face with holes):

* Pull opens its card on the curved face (no refusal at the click), Action reads "Offset face", the distance has
  its unit box, and the in-canvas handle points along the face normal at the pick;
* typing 5 mm shows the live preview and commits nothing;
* Esc cancels cleanly: the card closes, the preview is gone, nothing is committed;
* typing 5 mm and Enter commits one undo step: the moved face lies 5 mm from the old one, material is added and the
  body is hidden behind the edit;
* one Ctrl+Z removes the edit and shows the body again.

The section headings are printed; the record line ends the run.
"""

import math
import sys
import time
import traceback
from pathlib import Path

import FoamApp
import FoamGui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

_THIS = Path(__file__).resolve().parent
sys.path.insert(0, str(_THIS))
sys.path.insert(0, str(_THIS.parent))
from job_wait import resolve, wait_idle  # noqa: E402

V = FoamApp.Vector
_failures = []
_passes = [0]


def check(condition, text):
    condition = bool(condition)
    print("  [%s] %s" % ("PASS" if condition else "FAIL", text), flush=True)
    if condition:
        _passes[0] += 1
    else:
        _failures.append(text)
    return condition


def wait(ms=200):
    QtTest.QTest.qWait(ms)


def until(condition, timeout_s):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if condition():
            return True
        wait(50)
    return bool(condition())


def panel(timeout_s=4.0):
    window = FoamGui.getMainWindow()
    found = []

    def look():
        found[:] = [d for d in window.findChildren(QtWidgets.QDockWidget)
                    if getattr(d, "_foamcad_tool_id", "") == "Pull" and d.isVisible()]
        return bool(found)

    until(look, timeout_s)
    return found[0] if found else None


def overlay():
    from Gui import preview  # noqa: PLC0415

    return preview._OVERLAY[0]


def bspline_block():
    points = [[V(x * 10.0, y * 10.0, 20.0 + 3.0 * math.sin(x * 0.8) * math.cos(y * 0.9)) for y in range(4)]
              for x in range(5)]
    surface = Part.BSplineSurface()
    surface.interpolate(points)
    return Part.makeBox(40, 30, 50).common(surface.toShape().extrude(V(0, 0, -40))).Solids[0]


def fixture(doc, name, solid):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = solid
    doc.recompute()
    return obj


def face_of(obj, kind):
    return next(i for i, f in enumerate(obj.Shape.Faces, 1) if type(f.Surface).__name__ == kind)


def gap(old_face, new_shape, kind):
    faces = [f for f in new_shape.Faces if type(f.Surface).__name__ in (kind, "OffsetSurface")]
    u0, u1, v0, v1 = old_face.ParameterRange
    points = [Part.Vertex(old_face.valueAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b))
              for a, b in ((0.5, 0.5), (0.3, 0.6), (0.7, 0.3))]
    return [round(min(f.distToShape(p)[0] for f in faces), 6) for p in points]


def type_distance(dock, text):
    field = dock._foamcad_fields["distance"][0]
    field.setFocus()
    wait(100)
    QtTest.QTest.keyClick(field, QtCore.Qt.Key_A, QtCore.Qt.ControlModifier)
    QtTest.QTest.keyClicks(field, text)
    wait(100)
    return field


def open_pull(doc, name, face):
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, name, "Face%d" % face)
    wait(200)
    started = time.monotonic()
    FoamGui.runCommand("FoamCAD_Pull")
    dock = panel()
    return dock, time.monotonic() - started


def fresh(name):
    doc = FoamApp.newDocument(name)
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.activeDocument().activeView().viewAxonometric()
    wait(300)
    return doc


def section(title):
    print("\n%s" % title, flush=True)


def freeform(record):
    section("BUG-2442: Pull on a freeform face")
    doc = fresh("PullCurvedGui")
    try:
        body = fixture(doc, "Freeform", bspline_block())
        index = face_of(body, "BSplineSurface")
        old_face, volume = body.Shape.Faces[index - 1].copy(), body.Shape.Volume
        FoamGui.SendMsgToActiveView("ViewFit")
        dock, took = open_pull(doc, "Freeform", index)
        if not check(dock is not None, "Pull opens its card on Face%d (BSplineSurface) (%.2f s)" % (index, took)):
            return
        fields = dock._foamcad_fields
        check(fields["mode"][0].currentText() == "Offset face", "Action reads Offset face (%s)"
              % fields["mode"][0].currentText())
        check(fields["distance"][1] is not None, "the distance has its unit box")
        handle = getattr(dock, "_foamcad_handle", None)
        if check(handle is not None and getattr(handle, "normal", None) is not None, "the card carries a handle"):
            from foamcad.cad.pick_anchor import face_normal_at  # noqa: PLC0415

            normal = V(handle.normal)
            normal.normalize()
            expected = face_normal_at(old_face, handle.position)
            record["handle_dot"] = round(normal.dot(expected), 6)
            check(record["handle_dot"] > 0.999, "the handle points along the face normal at the pick (dot %s)"
                  % record["handle_dot"])
        undo, objects = doc.UndoCount, len(doc.Objects)
        type_distance(dock, "5")
        shown = until(lambda: overlay() is not None, 60.0)
        check(shown, "typing 5 mm shows the live preview (60 s limit)")
        check(doc.UndoCount == undo and len(doc.Objects) == objects, "the preview commits nothing")
        QtTest.QTest.keyClick(dock._foamcad_fields["distance"][0], QtCore.Qt.Key_Escape)
        wait(300)
        still = panel(0.3)
        if still is not None:  # the first Esc may only revert the typed value
            QtTest.QTest.keyClick(still._foamcad_fields["distance"][0], QtCore.Qt.Key_Escape)
            wait(300)
        check(panel(0.3) is None, "Esc closes the card")
        check(until(lambda: overlay() is None, 5.0), "Esc removes the preview")
        check(doc.UndoCount == undo and len(doc.Objects) == objects and body.Visibility,
              "Esc commits nothing (undo %d, objects %d)" % (doc.UndoCount, len(doc.Objects)))

        dock, took = open_pull(doc, "Freeform", index)
        if not check(dock is not None, "Pull opens again (%.2f s)" % took):
            return
        field = type_distance(dock, "5")
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        check(wait_idle(120.0), "the commit ends within 120 s")
        wait(500)
        edits = [o for o in doc.Objects if o.Name not in ("Freeform",) and hasattr(o, "Shape") and o.Shape.Solids]
        check(doc.UndoCount == undo + 1, "Enter commits one undo step (%d -> %d)" % (undo, doc.UndoCount))
        if check(len(edits) == 1, "one edit node (%s)" % [o.Name for o in edits]):
            edit = edits[0]
            record["gaps"] = gap(old_face, edit.Shape, "BSplineSurface")
            check(all(abs(g - 5.0) < 1e-4 for g in record["gaps"]), "the moved face is 5 mm from the old one (%s)"
                  % record["gaps"])
            record["dV"] = round(edit.Shape.Volume - volume, 3)
            check(record["dV"] > 0, "material is added (dV %s)" % record["dV"])
            check(not body.ViewObject.Visibility and edit.ViewObject.Visibility, "the body is hidden behind the edit")
        window = FoamGui.getMainWindow()
        # W7-X35: as on the perforated case below (D-DIRECT), Ctrl+Z only acts once Std_Undo is enabled; the
        # tool kept armed on the result (D9 C14) may still hold it after wait_idle, and a key sent earlier is dropped
        undo_ready = until(lambda: any(a.isEnabled() for a in window.findChildren(QtGui.QAction)
                                       if a.objectName() == "Std_Undo"), 10.0)
        window.activateWindow()
        window.setFocus()
        QtTest.QTest.keyClick(window, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        until(lambda: len(doc.Objects) == objects, 5.0)
        check(len(doc.Objects) == objects and abs(body.Shape.Volume - volume) < 1e-6 and body.ViewObject.Visibility,
              "one Ctrl+Z removes the edit and shows the body (objects %d, undo %d, Std_Undo ready %s)"
              % (len(doc.Objects), doc.UndoCount, undo_ready))
    finally:
        dock = panel(0.2)
        if dock is not None:
            dock._foamcad_close()
            wait(200)
        FoamApp.closeDocument(doc.Name)
        wait(200)


def ball(record):
    section("BUG-2442: Pull on a sphere")
    doc = fresh("PullCurvedBall")
    try:
        fixture(doc, "Ball", Part.makeSphere(10))
        FoamGui.SendMsgToActiveView("ViewFit")
        undo = doc.UndoCount
        dock, took = open_pull(doc, "Ball", 1)
        if not check(dock is not None, "Pull opens its card on a sphere (%.2f s)" % took):
            return
        check(dock._foamcad_fields["mode"][0].currentText() == "Offset face", "Action reads Offset face")
        field = type_distance(dock, "2")
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        check(wait_idle(60.0), "the commit ends within 60 s")
        wait(400)
        edit = next((o for o in doc.Objects if o.Name != "Ball" and hasattr(o, "Shape") and o.Shape.Solids), None)
        record["ball_volume"] = round(edit.Shape.Volume, 3) if edit is not None else None
        check(edit is not None and abs(edit.Shape.Volume - 4.0 / 3.0 * math.pi * 12 ** 3) < 1e-3,
              "the ball grows to radius 12 (%s)" % record["ball_volume"])
        check(doc.UndoCount == undo + 1, "one undo step (%d -> %d)" % (undo, doc.UndoCount))
    finally:
        dock = panel(0.2)
        if dock is not None:
            dock._foamcad_close()
            wait(200)
        FoamApp.closeDocument(doc.Name)
        wait(200)


def perforated_block():
    points = [[V(x * 20.0, y * 20.0, 30.0 + 4.0 * math.sin(x * 0.7) * math.cos(y * 0.8)) for y in range(4)]
              for x in range(5)]
    surface = Part.BSplineSurface()
    surface.interpolate(points)
    body = Part.makeBox(80, 60, 60).common(surface.toShape().extrude(V(0, 0, -50))).Solids[0]
    for x, y, tilt in ((25, 30, 0.0), (55, 30, 0.3)):
        body = body.cut(Part.makeCylinder(4, 100, V(x - 20 * tilt, y, -20), V(tilt, 0, 1))).Solids[0]
    return body


def perforated(record):
    section("BUG-2442: Pull on a freeform face with holes")
    doc = fresh("PullPerforatedGui")
    try:
        body = fixture(doc, "Perforated", perforated_block())
        faces = body.Shape.Faces
        index = max((i for i, f in enumerate(faces, 1) if type(f.Surface).__name__ == "BSplineSurface"),
                    key=lambda i: faces[i - 1].Area)
        old_face, volume = body.Shape.Faces[index - 1].copy(), body.Shape.Volume
        FoamGui.SendMsgToActiveView("ViewFit")
        undo, objects = doc.UndoCount, len(doc.Objects)
        dock, took = open_pull(doc, "Perforated", index)
        if not check(dock is not None, "Pull opens its card on the holed Face%d (%.2f s)" % (index, took)):
            return
        check(dock._foamcad_fields["mode"][0].currentText() == "Offset face", "Action reads Offset face")
        field = type_distance(dock, "3")
        check(until(lambda: overlay() is not None, 60.0), "typing 3 mm shows the live preview (60 s limit)")
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        check(wait_idle(120.0), "the commit ends within 120 s")
        wait(400)
        edit = next((o for o in doc.Objects if o.Name != "Perforated" and hasattr(o, "Shape") and o.Shape.Solids),
                    None)
        check(doc.UndoCount == undo + 1, "Enter commits one undo step (%d -> %d)" % (undo, doc.UndoCount))
        if check(edit is not None, "one edit node"):
            shape = edit.Shape
            u0, u1, v0, v1 = old_face.ParameterRange
            gaps = []
            for a, b in ((0.5, 0.2), (0.2, 0.8), (0.8, 0.8)):
                point = old_face.valueAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b)
                if old_face.isInside(point, 1e-6, True):
                    landed = point + old_face.normalAt(u0 + (u1 - u0) * a, v0 + (v1 - v0) * b) * 3.0
                    gaps.append(round(min(sh.distToShape(Part.Vertex(landed))[0] for sh in shape.Shells), 6))
            record["perforated_gaps"] = gaps
            check(gaps and all(g < 1e-4 for g in gaps), "points moved 3 mm along the normal lie on the new face (%s)"
                  % gaps)
            moved = min(shape.Faces, key=lambda f: f.distToShape(Part.Vertex(landed))[0])
            check(len(moved.Wires) - 1 == 2, "the moved face keeps its 2 holes (%d)" % (len(moved.Wires) - 1))
            check(shape.isValid() and len(shape.Solids) == 1 and shape.Volume > volume,
                  "one valid solid, material added (dV %.2f)" % (shape.Volume - volume))
        window = FoamGui.getMainWindow()
        # D-DIRECT: Ctrl+Z only acts once Std_Undo is enabled (the commit's follow-up may still hold it after
        # wait_idle); a key sent before that is dropped, so wait for it as the user would see it
        undo_ready = until(lambda: any(a.isEnabled() for a in window.findChildren(QtGui.QAction)
                                       if a.objectName() == "Std_Undo"), 10.0)
        window.activateWindow()
        window.setFocus()
        QtTest.QTest.keyClick(window, QtCore.Qt.Key_Z, QtCore.Qt.ControlModifier)
        until(lambda: len(doc.Objects) == objects, 5.0)
        focus = QtWidgets.QApplication.focusWidget()
        check(len(doc.Objects) == objects and body.ViewObject.Visibility,
              "one Ctrl+Z removes the edit (objects %d of %d, undo %d, Std_Undo ready %s, focus %s, active %s)"
              % (len(doc.Objects), objects, doc.UndoCount, undo_ready, type(focus).__name__ if focus else None,
                 window.isActiveWindow()))
    finally:
        dock = panel(0.2)
        if dock is not None:
            dock._foamcad_close()
            wait(200)
        FoamApp.closeDocument(doc.Name)
        wait(200)


def main():
    window = FoamGui.getMainWindow()
    window.resize(1600, 1000)
    wait(400)
    record = {}
    for step in (lambda: freeform(record), lambda: ball(record), lambda: perforated(record)):
        try:
            step()
        except Exception:  # noqa: BLE001 - one broken section must not hide the other
            traceback.print_exc()
            check(False, "the section ran without an exception")
    print("\n  record: %s" % record, flush=True)
    print("PULL CURVED FACE GUI: %d pass, %d fail" % (_passes[0], len(_failures)), flush=True)
    return 1 if _failures else 0


if __name__ in ("__main__", "pull_curved_face_gui_check") or globals().get("__spec__") is None:
    raise SystemExit(main())
