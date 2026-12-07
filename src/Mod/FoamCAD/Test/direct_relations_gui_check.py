# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check: Move with Relations (CR-05, Q05) -- CLAUDE.md section 5.

Run with ``Distribution/gui_evidence.py --script Test/direct_relations_gui_check.py``.

Fixture: the Q05 flange (disc R60 x 20, bore r10, counterbore r15 x 4, six r4
holes on a 80 mm pitch circle), exported to STEP and imported as a dumb solid.
Expected positions are closed form, measured from OCC faces here, not from the
relation module.

1. Pick the bore wall, Design > Edit > Move > Move with Relations: the dock
   lists the inferred relations as checkboxes (mixed outline ties unticked), the
   orange highlight covers the faces that will move, the preview shows.
2. Esc leaves the document alone and removes the highlight.
3. Move X 2 mm + Enter-equivalent apply: bore and counterbore stay coaxial at
   (2, 0), the bolt circle slides with them, one undo step.
4. Unticking the bolt-circle link moves only the bore + counterbore.
5. Picking a bolt hole and Resize bolt circle to 90 mm: six holes on 45 mm *
   (cos 60k, sin 60k), equal radius.
6. A ticked relation that cannot be kept refuses the edit and adds nothing.
"""
import math
import tempfile
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

V = App.Vector
failed = []


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def info(text):
    print("[INFO] " + text, flush=True)


def settle(ms=80):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def wait_until(condition, timeout=30.0, step=100):
    end = time.monotonic() + timeout
    while True:
        settle(step)
        try:
            if condition():
                return True
        except RuntimeError:
            return False
        if time.monotonic() > end:
            return False


def option_dock():
    for dock in Gui.getMainWindow().findChildren(QtWidgets.QDockWidget):
        if dock.objectName() == "FoamCADOptions" and dock.isVisible():
            return dock
    return None


def set_field(dock, name, value):
    widget, units = dock._foamcad_fields[name]
    if units is not None:
        units.setCurrentText("mm")
    if isinstance(widget, QtWidgets.QComboBox):
        widget.setCurrentText(value)
    else:
        widget.setValue(value)
    settle(150)


def report_text():
    for dock in Gui.getMainWindow().findChildren(QtWidgets.QDockWidget):
        if dock.objectName() == "Report view":
            for cls in (QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit):
                w = dock.findChild(cls)
                if w is not None:
                    return w.toPlainText()
    return ""


DISC_R, HEIGHT = 60.0, 20.0
BORE_R, CBORE_R, CBORE_DEPTH = 10.0, 15.0, 4.0
BOLT_R, PITCH_R, BOLTS = 4.0, 40.0, 6


def make_flange():
    body = Part.makeCylinder(DISC_R, HEIGHT)
    tools = [Part.makeCylinder(BORE_R, HEIGHT + 2.0, V(0, 0, -1)),
             Part.makeCylinder(CBORE_R, CBORE_DEPTH + 1.0, V(0, 0, HEIGHT - CBORE_DEPTH))]
    for k in range(BOLTS):
        a = 2.0 * math.pi * k / BOLTS
        tools.append(Part.makeCylinder(BOLT_R, HEIGHT + 2.0,
                                       V(PITCH_R * math.cos(a), PITCH_R * math.sin(a), -1)))
    for tool in tools:
        body = body.cut(tool)
    return body.removeSplitter()


def walls(shape):
    """[(radius, x, y, is_bore)] of every cylindrical wall, from OCC directly."""
    out = []
    for face in shape.Faces:
        s = face.Surface
        if type(s).__name__ != "Cylinder":
            continue
        u0, u1, v0, v1 = face.ParameterRange
        point, normal = face.valueAt((u0 + u1) / 2, (v0 + v1) / 2), face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
        c, axis = s.Center, s.Axis
        on_axis = V(c.x, c.y, c.z) + axis * (point - c).dot(axis)
        out.append((round(float(s.Radius), 9), c.x, c.y, (point - on_axis).dot(normal) < 0))
    return out


def has(shape, r, x, y, tol=1e-6):
    return any(abs(a - r) < tol and abs(b - x) < tol and abs(c - y) < tol for a, b, c, _ in walls(shape))


def holes(shape):
    return sorted((x, y) for r, x, y, bore in walls(shape) if abs(r - BOLT_R) < 1e-6 and bore)


def wall_index(shape, r, x, y):
    for i, face in enumerate(shape.Faces, start=1):
        s = face.Surface
        if type(s).__name__ == "Cylinder" and abs(s.Radius - r) < 1e-6 \
                and abs(s.Center.x - x) < 1e-6 and abs(s.Center.y - y) < 1e-6:
            return i
    raise AssertionError("no wall r=%s at (%s, %s)" % (r, x, y))


def open_tool(obj, face):
    for d in Gui.getMainWindow().findChildren(QtWidgets.QDockWidget):
        if d.objectName() == "FoamCADOptions" and hasattr(d, "_foamcad_close"):
            d._foamcad_close()
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(obj.Document.Name, obj.Name, "Face%d" % face)
    settle(200)
    try:
        Gui.runCommand("FoamCAD_DirectEditRelations")
    except SystemError:  # surface the Python error the command swallowed
        import traceback
        from Gui import commands_direct
        try:
            commands_direct.EditWithRelations().Activated()
        except Exception:  # noqa: BLE001
            info(traceback.format_exc())
        raise
    wait_until(lambda: option_dock() is not None, timeout=10)
    settle(300)
    return option_dock()


def checks_of(dock):
    return {c.objectName()[len("FoamCADRelation_"):]: c
            for c in dock.findChildren(QtWidgets.QCheckBox)
            if c.objectName().startswith("FoamCADRelation_")}


def highlight_faces():
    from Gui import relations_view
    entry = relations_view._NODE[0]
    if entry is None:
        return 0
    return entry[1].getNumChildren() - 3  # pick style, material, polygon offset


def highlight_offsets():
    """The largest translation of any highlighted face (0 when none is drawn)."""
    from Gui import relations_view
    entry = relations_view._NODE[0]
    if entry is None:
        return 0.0
    node = entry[1]
    return max([max(abs(c) for c in node.getChild(i).getChild(0).translation.getValue())
                for i in range(3, node.getNumChildren())] or [0.0])


def main():
    doc = App.newDocument("RelationsGui")
    tmp = Path(tempfile.mkdtemp(prefix="foamcad_rel_gui_"))
    step = str(tmp / "flange.step")
    Part.Shape.exportStep(make_flange(), step)
    flange = doc.addObject("Part::Feature", "Flange")
    flange.Shape = Part.read(step)
    doc.recompute()
    Gui.ActiveDocument.ActiveView.fitAll()
    settle(300)
    shape0 = flange.Shape.copy()
    check(len(shape0.Solids) == 1 and not [o for o in doc.Objects if o is not flange],
          "imported STEP is one dumb solid, no feature tree")

    # ---- 1. the dock: checklist + highlight + preview -----------------------------------
    dock = open_tool(flange, wall_index(shape0, BORE_R, 0, 0))
    check(dock is not None, "Move with Relations opens its options dock")
    if dock is None:
        return finish()
    boxes = checks_of(dock)
    info("relations listed: %s" % {i: (c.text(), c.isChecked()) for i, c in boxes.items()})
    check(len(boxes) >= 6, "the dock lists the inferred relations as a checklist (%d)" % len(boxes))
    check(any("bolt circle" in c.text().lower() and c.isChecked() for c in boxes.values()),
          "the bolt circle relation is listed and ticked")
    check(any(not c.isChecked() for c in boxes.values()),
          "a relation that is only advisory (hole to outer wall) is unticked by default")
    check(any("coaxial" in c.text().lower() and c.isChecked() for c in boxes.values()),
          "bore and counterbore are listed as coaxial and ticked")
    n_objects = len(doc.Objects)
    set_field(dock, "move_x", 2.0)
    check(wait_until(lambda: highlight_faces() >= 8, timeout=15),
          "the highlight covers the faces that will move (%d)" % highlight_faces())
    from Gui import preview
    check(wait_until(lambda: preview._OVERLAY[0] is not None, timeout=40), "the live preview is on screen")
    check(len(doc.Objects) == n_objects, "preview adds nothing to the document")

    # ---- 2. Esc cancels cleanly ----------------------------------------------------------
    QtTest.QTest.keyClick(Gui.getMainWindow(), QtCore.Qt.Key_Escape)
    settle(300)
    if option_dock() is not None:
        QtTest.QTest.keyClick(option_dock(), QtCore.Qt.Key_Escape)
        settle(300)
    check(option_dock() is None, "Esc closes the dock")
    check(highlight_faces() == 0, "Esc removes the highlight")
    check(len(doc.Objects) == n_objects and has(flange.Shape, BORE_R, 0, 0)
          and abs(flange.Shape.Volume - shape0.Volume) < 1e-6, "Esc leaves the document unchanged")

    # ---- 3. commit: bore + counterbore + bolt circle move together, one undo --------------
    dock = open_tool(flange, wall_index(shape0, BORE_R, 0, 0))
    set_field(dock, "move_x", 2.0)
    wait_until(lambda: highlight_faces() >= 8, timeout=15)
    dock._foamcad_apply_button.click()
    wait_until(lambda: len(doc.Objects) == n_objects + 1, timeout=40)
    settle(500)
    top = doc.Objects[-1]
    s = top.Shape
    info("committed node %s; report tail: %s" % (top.Name, " ".join(report_text()[-400:].split())))
    check(len(doc.Objects) == n_objects + 1, "Apply adds exactly one feature node")
    check(has(s, BORE_R, 2, 0), "bore moved to (2, 0)")
    check(has(s, CBORE_R, 2, 0), "counterbore stayed coaxial with the bore at (2, 0)")
    moved = [(PITCH_R * math.cos(2 * math.pi * k / 6) + 2, PITCH_R * math.sin(2 * math.pi * k / 6))
             for k in range(6)]
    got = holes(s)
    check(len(got) == 6 and all(any(abs(a - x) < 1e-6 and abs(b - y) < 1e-6 for a, b in got) for x, y in moved),
          "six bolt holes at the closed-form positions (slid 2 mm with the bore)")
    check(has(s, DISC_R, 0, 0), "the outer wall did not move")
    check(abs(s.Volume - shape0.Volume) < 1e-3, "a pure move keeps the volume")
    # W7-X35: D9 C14 keeps the tool armed after Apply, re-opened on the result with Move back at 0, so its
    # highlight may show the new target's faces in place; the committed +2 mm preview must be gone.
    info("after Apply: tool open %s, %d highlighted faces, largest offset %.3f mm"
         % (option_dock() is not None, highlight_faces(), highlight_offsets()))
    check(highlight_faces() == 0 or (option_dock() is not None and highlight_offsets() < 1e-9),
          "the committed move's highlight is gone after Apply")
    if option_dock() is not None and hasattr(option_dock(), "_foamcad_close"):
        option_dock()._foamcad_close()
        settle(300)
    doc.undo()
    settle(500)
    check(len(doc.Objects) == n_objects and has(doc.getObject("Flange").Shape, BORE_R, 0, 0),
          "one undo step restores the flange")

    # ---- 4. unticking the bolt-circle link ------------------------------------------------
    dock = open_tool(flange, wall_index(shape0, BORE_R, 0, 0))
    boxes = checks_of(dock)
    link = [c for c in boxes.values() if "bolt circle" in c.text().lower() and "bore" in c.text().lower()
            and c.isChecked()] or [c for c in boxes.values() if "concentric" in c.text().lower()
                                   and "bolt" in c.text().lower() and c.isChecked()]
    check(bool(link), "found the bolt circle / bore concentricity checkbox: %s" % [c.text() for c in link])
    for c in link:
        c.setChecked(False)
    settle(200)
    set_field(dock, "move_x", 2.0)
    dock._foamcad_apply_button.click()
    wait_until(lambda: len(doc.Objects) == n_objects + 1, timeout=40)
    settle(500)
    s = doc.Objects[-1].Shape
    check(has(s, BORE_R, 2, 0) and has(s, CBORE_R, 2, 0), "bore and counterbore moved together")
    check(holes(s) == holes(shape0), "unticked: the bolt holes stayed where they were")
    doc.undo()
    settle(500)

    # ---- 5. resize the bolt circle --------------------------------------------------------
    hole = wall_index(shape0, BOLT_R, PITCH_R, 0)
    dock = open_tool(flange, hole)
    set_field(dock, "mode", "Resize bolt circle")
    set_field(dock, "pitch_diameter", 90.0)
    check(wait_until(lambda: highlight_faces() >= 6, timeout=15),
          "the highlight covers the whole bolt circle (%d faces)" % highlight_faces())
    dock._foamcad_apply_button.click()
    wait_until(lambda: len(doc.Objects) == n_objects + 1, timeout=40)
    settle(500)
    s = doc.Objects[-1].Shape
    expect = [(45.0 * math.cos(2 * math.pi * k / 6), 45.0 * math.sin(2 * math.pi * k / 6)) for k in range(6)]
    got = holes(s)
    check(len(got) == 6 and all(any(abs(a - x) < 1e-6 and abs(b - y) < 1e-6 for a, b in got) for x, y in expect),
          "six equal r4 holes at 45 mm * (cos 60k, sin 60k)")
    check(has(s, BORE_R, 0, 0) and has(s, CBORE_R, 0, 0), "bore and counterbore untouched")
    doc.undo()
    settle(500)

    # ---- 6. a ticked relation that cannot be kept refuses ---------------------------------
    dock = open_tool(flange, wall_index(shape0, BORE_R, 0, 0))
    boxes = checks_of(dock)
    outline = [c for c in boxes.values() if not c.isChecked()]
    for c in outline:
        c.setChecked(True)
    settle(200)
    set_field(dock, "move_x", 2.0)
    before_report = len(report_text())
    dock._foamcad_apply_button.click()
    settle(2500)
    new_report = " ".join(report_text()[before_report:].split())
    info("refusal text: %s" % new_report[:300])
    check(len(doc.Objects) == n_objects, "a refused edit adds nothing")
    check("cannot follow" in new_report or "protected relation" in new_report or "Cannot keep" in new_report,
          "the refusal names the relation it could not keep")
    d = option_dock()
    if d is not None:
        d._foamcad_close()
    return finish(doc)


def finish(doc=None):
    if doc is not None:
        App.closeDocument(doc.Name)
    print("RESULT %d failed" % len(failed) if failed else "RESULT all passed", flush=True)


main()
