# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 lane d1 (live): each panel does what it shows (first part: ``Gui/commands.py`` and its neighbours).

Run with ``Distribution/gui_evidence.py --script Test/bug4745_panel_options_gui_check.py``.

BUG-4745  Hole: Counterbore + ISO 4762, then Simple: a plain hole of the shown Diameter. Enter, Undo and Esc too.
BUG-4752  Move Face: Name set, then Target = Body: the body moves; a hole with Grow selection left set still moves.
BUG-4786  Linear Pattern: Count 2 / Spacing 2 / Variable spacing 2 only show with a Second direction.
BUG-4787  Create Enclosure, Per face with Inlet / outlet ticked: the Flow axis that places them is in view.
BUG-4784  Auto-Prep: Remove rounds shows what the preset does; a tick put back by hand removes rounds.
BUG-4789  Chamfer has Name, Sweep Pull has Name and Grow selection, Scale has the bounding box centre.
BUG-4819  Symmetry Cut: an untouched Offset follows the plane; a typed one stays.
New       Pull: a Reverse direction tick hidden by Face normal does not turn the pull round.

Tools are opened by their commands, fields are set in their own widgets and Done is clicked.
"""
import math

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

V = App.Vector
failed = []


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def wait(until, seconds=20.0):
    for _ in range(int(seconds / 0.05)):
        settle(50)
        if until():
            return True
    return False


def panel():
    dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    return dock if dock is not None and dock.isVisible() and getattr(dock, "_foamcad_fields", None) else None


def close():
    dock = panel()
    if dock is not None:
        dock._foamcad_close()
        settle(100)


def start(doc, command, *picks):
    close()
    Gui.Selection.clearSelection()
    for pick in picks:
        name, _, sub = pick.partition(".")
        Gui.Selection.addSelection(doc.Name, name, sub)
    settle()
    Gui.runCommand(command, 0)
    if not wait(lambda: panel() is not None, 5):
        raise RuntimeError("%s opened no panel" % command)
    dock = panel()
    for toggle, _content, _names in dock._foamcad_groups.values():
        toggle.setChecked(True)
    settle(150)
    return dock


def put(dock, name, value):
    widget = dock._foamcad_fields[name][0]
    if isinstance(widget, QtWidgets.QComboBox):
        index = widget.findText(value)
        if index < 0:
            raise RuntimeError("%s has no choice %r" % (name, value))
        widget.setCurrentIndex(index)
    elif isinstance(widget, QtWidgets.QAbstractButton):
        if widget.isChecked() != value:
            widget.click()
    elif isinstance(widget, QtWidgets.QLineEdit):
        widget.setText(value)
        widget.textEdited.emit(value)
    else:
        widget.setValue(value)
    settle(40)


def shown(dock):
    return set(dock._foamcad_fields_on_screen())


def done(doc, dock, how="click", field="diameter"):
    """Done by the button or Enter in *field* (the first Enter on an untouched form only asks); True once an undo
    step was added."""
    before = doc.UndoCount
    if how == "click":
        QtTest.QTest.mouseClick(dock._foamcad_apply_button, QtCore.Qt.LeftButton)
    else:
        edit = dock._foamcad_fields[field][0]
        edit.setFocus()
        settle(50)
        QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Return)
        settle(200)
        if doc.UndoCount == before and panel() is not None:
            QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Return)
    return wait(lambda: doc.UndoCount > before, 30)


def face(doc, name, axis, value):
    faces = doc.getObject(name).Shape.Faces
    return "%s.Face%d" % (name, next(i for i, f in enumerate(faces, 1) if type(f.Surface).__name__ == "Plane"
                                     and abs(getattr(f.CenterOfMass, axis) - value) < 1e-6))


def newest(doc, known):
    return [o for o in doc.Objects if o.Name not in known and getattr(o, "Shape", None) is not None
            and o.Shape.Solids]


def box(doc, name, size, at=V(0, 0, 0)):
    obj = doc.addObject("Part::Box", name)
    obj.Length, obj.Width, obj.Height = size
    obj.Placement.Base = at
    doc.recompute()
    return obj


def hole(doc):
    block = box(doc, "Block", (60, 40, 20))
    plain = math.pi * 4.5 ** 2 * 20
    for how in ("click", "enter", "esc"):
        known, count = {o.Name for o in doc.Objects}, doc.UndoCount
        dock = start(doc, "FoamCAD_Hole", face(doc, "Block", "z", 20))
        put(dock, "diameter", 9.0)
        put(dock, "hole_type", "Counterbore")
        put(dock, "cut_type", "ISO 4762")
        put(dock, "hole_type", "Tapped")
        put(dock, "modelled_thread", True)
        put(dock, "hole_type", "Simple")
        check(not {"cut_type", "modelled_thread"} & shown(dock), "4745 %s: a Simple hole shows neither option" % how)
        if how == "esc":
            QtTest.QTest.keyClick(dock._foamcad_fields["diameter"][0], QtCore.Qt.Key_Escape)
            wait(lambda: panel() is None, 5)
            check(doc.UndoCount == count and {o.Name for o in doc.Objects} == known, "4745: Esc leaves the model as it was")
            continue
        if not check(done(doc, dock, how), "4745 %s: the hole commits" % how):
            print("[INFO] status:", [w.text() for w in dock.findChildren(QtWidgets.QLabel) if w.text()][-3:])
            continue
        made = newest(doc, known)
        cut = [block.Shape.Volume - o.Shape.Volume for o in made]
        check(any(abs(c - plain) < 0.5 for c in cut),
              "4745 %s: a plain hole of diameter 9 (removed %s, wanted %.1f)" % (how, ["%.1f" % c for c in cut], plain))
        close()
        doc.undo()
        settle(200)
        check({o.Name for o in doc.Objects} == known, "4745 %s: one Undo takes it back" % how)


def move(doc):
    body = box(doc, "Mover", (20, 20, 10))
    dock = start(doc, "FoamCAD_MoveFace", face(doc, "Mover", "z", 10))
    put(dock, "name", "Shifted")
    put(dock, "target", "Body")
    check("name" not in shown(dock), "4752: Name is hidden for a body move")
    put(dock, "position_x", 35.0)
    ok = done(doc, dock)
    check(ok and abs(doc.getObject("Mover").Shape.BoundBox.Center.x - 35) < 1e-6,
          "4752: the body's centre moves to x = 35 (undo step %s, x %.2f)" % (ok, body.Shape.BoundBox.Center.x))
    import Part
    drilled = doc.addObject("Part::Feature", "Drilled")
    drilled.Shape = Part.makeBox(40, 40, 10, V(0, 60, 0)).cut(Part.makeCylinder(3, 12, V(20, 80, -1)))
    doc.recompute()
    wall = next(i for i, f in enumerate(drilled.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")
    dock = start(doc, "FoamCAD_MoveFace", "Drilled.Face%d" % wall)
    put(dock, "target", "Face")
    put(dock, "intent", dock._foamcad_fields["intent"][0].itemText(1))
    put(dock, "target", "Feature")
    check("intent" not in shown(dock), "4752: Grow selection is hidden for a feature move")
    put(dock, "feature_x", 5.0)
    known = {o.Name for o in doc.Objects}
    ok = done(doc, dock)
    centres = [f.Surface.Center.x for o in [doc.getObject("Drilled")] + newest(doc, known) for f in o.Shape.Faces
               if type(f.Surface).__name__ == "Cylinder"]
    check(ok and any(abs(c - 25) < 1e-6 for c in centres), "4752: the hole moves to x = 25 (%s, %s)" % (ok, centres))


def pattern(doc):
    box(doc, "Seed", (10, 10, 10))
    dock = start(doc, "FoamCAD_PatternLinear", "Seed")
    second = {"count2", "spacing2", "spacings2"}
    check(not second & shown(dock), "4786: no second-direction fields with Second direction None: %s"
          % sorted(second & shown(dock)))
    check("skip" in shown(dock), "4786: Skip instances stays, it works in one direction too")
    put(dock, "axis2", "Y")
    check(second <= shown(dock), "4786: they show once a Second direction is chosen")
    put(dock, "spacings2", "junk")
    put(dock, "axis2", "None")
    check(not second & shown(dock), "4786: and go again with None")
    known = {o.Name for o in doc.Objects}
    ok = done(doc, dock)
    made = newest(doc, known)
    check(ok and any(len(o.Shape.Solids) == 3 for o in made),
          "4786: a hidden Variable spacing 2 does not stop the pattern (3 solids: %s)" % [len(o.Shape.Solids) for o in made])


def enclosure(doc):
    box(doc, "Car", (40, 20, 10))
    dock = start(doc, "FoamCAD_EnclosureBox", "Car")
    put(dock, "clearance_mode", "Per face")
    check("flow_axis" not in shown(dock), "4787: Per face alone needs no Flow axis")
    put(dock, "tag_flow_ends", True)
    check("flow_axis" in shown(dock), "4787: Inlet / outlet on the flow ends shows the Flow axis")
    if "flow_axis" in shown(dock):
        put(dock, "flow_axis", "+y")
        check(done(doc, dock), "4787: the enclosure commits")
        from Gui.commands import session
        regions = session(doc)._regions
        names = {r.display_name: [(m.object_name, m.subelement) for m in regions.memberships[key].members]
                 for key in regions.memberships for r in [regions.regions[key[0]]]}
        inlet = [(doc.getObject(o).Shape.getElement(s).CenterOfMass.y, doc.getObject(o).Shape.BoundBox.YMin)
                 for n, members in names.items() if "inlet" in n.lower() for o, s in members]
        check(bool(inlet) and all(abs(y - low) < 1e-6 for y, low in inlet),
              "4787: with +y the inlet is the -Y side (%s, %s)" % (names, inlet))
    else:
        put(dock, "tag_flow_ends", False)
    close()
    dock = start(doc, "FoamCAD_EnclosureBox", "Car")
    for name, value in (("tag_flow_ends", False), ("clearance_mode", "Flow-relative")):
        put(dock, name, value)
    check("flow_axis" in shown(dock), "4787: Flow-relative keeps its Flow axis")


def autoprep(doc):
    import Part
    rounded = doc.addObject("Part::Feature", "Rounded")
    solid = Part.makeBox(100, 100, 100)
    rounded.Shape = solid.makeFillet(0.4, [solid.Edges[0]])
    doc.recompute()
    dock = start(doc, "FoamCAD_PrepAuto", "Rounded")
    rounds = dock._foamcad_fields["remove_rounds"][0]
    put(dock, "preset", "external_aero")
    check(rounds.isChecked(), "4784: External aero removes rounds: the box is on")
    put(dock, "preset", "cht")
    check(not rounds.isChecked(), "4784: CHT keeps rounds: the box is off")
    put(dock, "preset", "internal_flow")
    check(not rounds.isChecked(), "4784: Internal flow keeps rounds: the box is off")
    put(dock, "remove_rounds", True)
    put(dock, "max_fillet_radius", 1.0)
    known = {o.Name for o in doc.Objects}
    ok = done(doc, dock, "enter", "max_fillet_radius")
    faces = [len(o.Shape.Faces) for o in newest(doc, known)]
    check(ok and 6 in faces, "4784: ticked by hand, Enter: the round goes (faces %s, from 7)" % faces)
    dock = start(doc, "FoamCAD_PrepAuto", "Rounded")
    preset = dock._foamcad_fields["preset"][0].currentText()
    keeps = preset != "external_aero"
    check(dock._foamcad_fields["remove_rounds"][0].isChecked() != keeps,
          "4784: the box agrees with the preset the form opens on (%s)" % preset)


def parity(doc):
    box(doc, "Cham", (20, 20, 10))
    dock = start(doc, "FoamCAD_Chamfer", "Cham.Edge1")
    if check("name" in shown(dock), "4789: Chamfer has a Name"):
        put(dock, "name", "Bevel")
        ok = done(doc, dock)
        check(ok and doc.getObject("Bevel") is not None, "4789: the chamfer is called Bevel")
    import Part
    path = doc.addObject("Part::Feature", "Path")
    path.Shape = Part.makePolygon([V(110, 10, 10), V(110, 10, 40)])
    box(doc, "Sweep", (20, 20, 10), V(100, 0, 0))
    dock = start(doc, "FoamCAD_DirectPullSweep", face(doc, "Sweep", "z", 10), "Path")
    if check({"name", "intent", "seed"} <= shown(dock), "4789: Sweep Pull has Name and Grow selection: %s"
             % sorted(shown(dock))):
        known = {o.Name for o in doc.Objects}
        put(dock, "name", "Riser")
        ok = done(doc, dock)
        made = [(o.Name, round(o.Shape.Volume)) for o in newest(doc, known)]
        check(ok and ("Riser", 16000) in made, "4789: the sweep is called Riser, 20 x 20 x 40 (%s)" % made)
    import Part as _p
    lump = doc.addObject("Part::Feature", "Lump")
    lump.Shape = _p.makeBox(10, 10, 10, V(200, 0, 0)).fuse(_p.makeBox(30, 10, 2, V(200, 0, 0))).removeSplitter()
    doc.recompute()
    dock = start(doc, "FoamCAD_Scale", "Lump")
    about = dock._foamcad_fields["about"][0]
    if check(about.findText("Bounding box centre") >= 0, "4789: Scale about offers the bounding box centre"):
        put(dock, "about", "Bounding box centre")
        known = {o.Name for o in doc.Objects}
        ok = done(doc, dock)
        boxes = [o.Shape.BoundBox for o in newest(doc, known) + [doc.getObject("Lump")] if o is not None]
        check(ok and any(abs(b.XMin - 185) < 1e-6 and abs(b.XMax - 245) < 1e-6 for b in boxes),
              "4789: scaled by 2 about it, x runs 185 to 245 (%s)" % [(b.XMin, b.XMax) for b in boxes])


def symmetry(doc):
    box(doc, "Duct", (40, 60, 100))
    dock = start(doc, "FoamCAD_SymmetryCut", "Duct")
    offset = dock._foamcad_fields["offset"][0]
    check(abs(offset.value() - 30) < 1e-6, "4819: XZ opens at the Y centre, 30 (%g)" % offset.value())
    for plane, wanted in (("XY", 50), ("YZ", 20), ("XZ", 30), ("XY", 50)):
        put(dock, "plane", plane)
        check(abs(offset.value() - wanted) < 1e-6, "4819: untouched, %s goes to %g (%g)" % (plane, wanted, offset.value()))
    known = {o.Name for o in doc.Objects}
    ok = done(doc, dock, "enter", "offset")
    made = [round(o.Shape.Volume) for o in newest(doc, known)]
    check(ok and 120000 in made, "4819: Enter keeps half the duct (%s)" % made)
    close()
    doc.undo()
    settle(200)
    check({o.Name for o in doc.Objects} == known, "4819: one Undo takes the cut back")
    dock = start(doc, "FoamCAD_SymmetryCut", "Duct")
    offset = dock._foamcad_fields["offset"][0]
    offset.setFocus()
    offset.selectAll()
    QtTest.QTest.keyClicks(offset, "12")
    settle(100)
    put(dock, "plane", "YZ")
    check(abs(offset.value() - 12) < 1e-6, "4819: a typed offset stays (%g)" % offset.value())


def pull(doc):
    box(doc, "Puller", (20, 20, 10))
    dock = start(doc, "FoamCAD_Pull", face(doc, "Puller", "z", 10))
    put(dock, "direction", "Z")
    put(dock, "direction_flip", True)
    put(dock, "direction", "Face normal")
    check("direction_flip" not in shown(dock), "Pull: Reverse direction is hidden for Face normal")
    put(dock, "distance", 5.0)
    known = {o.Name for o in doc.Objects}
    ok = done(doc, dock)
    volumes = [round(o.Shape.Volume) for o in newest(doc, known) + [doc.getObject("Puller")]]
    check(ok and 6000 in volumes, "Pull: +5 along the face normal adds material (%s)" % volumes)


def run():
    Gui.activateWorkbench("FoamCADModel")
    from Gui.history_observer import install
    for part in (hole, move, pattern, enclosure, autoprep, parity, symmetry, pull):
        doc = App.newDocument("P37" + part.__name__)
        install().reconcile(doc, "PLAN-037 fixtures")
        Gui.SendMsgToActiveView("ViewFit")
        settle(200)
        try:
            part(doc)
        except Exception as exc:  # noqa: BLE001 - the next part still runs
            import traceback
            traceback.print_exc()
            check(False, "%s raised %r" % (part.__name__, exc))
        try:
            close()
        except Exception:  # noqa: BLE001
            pass
        settle(200)
        App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, "check raised %r" % exc)
print("BUG-4745 PANEL OPTIONS GUI: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
