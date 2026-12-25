# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 round 2, H-5: small GUI items BUG-1801, 1802, 1804, 1805, 1843, driven with real input.

Run: bash Plan/artifacts/plan015-W4-20261024/run.sh H-5 gui Test/w4_h5_gui_check.py h5
Oracle: Plan/artifacts/plan015-W4-20261024/H-5/ORACLE.md (declared before the run).
Steps:
  P  BUG-1843  File > Export through commands_export.inject_path(): no native dialog, dock opens, Done writes STEP
  S  BUG-1804  Parameter Study: Run button clicked; the model, the undo list and the revision head stay as they were
  R  BUG-1805  Sized Rectangle in Sketch Mode: the status line names the sketch
  U  BUG-1801  Pull Radius on a counterbore wall: the panel names the walls tied to it; ticked resizes them all, unticked one
  D  BUG-1802  Edit Dimension reached by a real canvas click on the dimension label, and by the menu route
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import os
import re
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("FOAMCAD_W4_N9_22_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h5_gui_check"))

import FoamApp
import FoamGui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

import w4_n9_22_lib as L
from w4_n9_22_lib import Invalid, Q, close, mm, record, run_step, wait, wait_for

GUI = "GUI real input"
FACADE = "headless facade (declared setup)"


def in_edit(doc):
    return FoamGui.getDocument(doc.Name).getInEdit() is not None


def leave_sketch(doc):
    L.close_tool()
    gd = FoamGui.getDocument(doc.Name)
    if gd.getInEdit() is not None:
        gd.resetEdit()
        wait(500)


def click_button(root, text):
    button = next((b for b in root.findChildren(QtWidgets.QPushButton) if b.text() == text and b.isVisible()), None)
    if button is None:
        raise Invalid("no visible %r button" % text)
    QtTest.QTest.mouseClick(button, Q.LeftButton)
    wait(400)


# ---------------------------------------------------------------------- P  BUG-1843
def step_p():
    from Gui import commands_export

    doc = L.new_doc("H5Export")
    _settled(L.invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Block", length=mm(30), width=mm(20), height=mm(10)))
    folder = Path(tempfile.mkdtemp(prefix="h5_export_"))
    target = folder / "block.step"
    native_calls = []
    original = QtWidgets.QFileDialog.getSaveFileName
    QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: native_calls.append(a) or ("", ""))
    try:
        commands_export.inject_path(str(target), "")
        FoamGui.Selection.clearSelection()
        L.trigger_action("FoamCAD_ExportWithOptions")
        if not wait_for(lambda: L.options_dock() is not None and L.options_dock().isVisible(), 6.0):
            raise Invalid("Export did not open its options dock (native dialog calls: %d)" % len(native_calls))
        dock = L.options_dock()
        title = dock.windowTitle()
        consumed = not commands_export._INJECTED_PATH
        L.click_done(dock)
        wait_for(lambda: target.is_file(), 8.0)
        size = 0.0
        if target.is_file():
            size = Part.read(str(target)).Volume
        record("P1 inject_path drives File > Export", GUI + " (file dialog answered by inject_path)",
               "no native dialog call, injection consumed, dock titled for block.step, STEP written, volume 6000",
               not native_calls and consumed and "block.step" in title and target.is_file() and close(size, 6000.0, 1e-6),
               "native calls %d, consumed %s, dock %r, file %s, volume %.6f" % (
                   len(native_calls), consumed, title, target.is_file(), size))
        # an empty injected path is the user pressing Cancel: nothing opens, nothing is written
        L.close_tool()
        commands_export.inject_path("", "")
        L.trigger_action("FoamCAD_ExportWithOptions")
        wait(600)
        dock = L.options_dock()
        opened = dock is not None and dock.isVisible() and "Export" in dock.windowTitle()
        record("P2 an empty injected path cancels", GUI, "no dock, injection consumed, no native dialog",
               not opened and not commands_export._INJECTED_PATH and not native_calls,
               "dock open %s, pending %s, native calls %d" % (opened, commands_export._INJECTED_PATH, len(native_calls)))
    finally:
        QtWidgets.QFileDialog.getSaveFileName = original
        commands_export._INJECTED_PATH[:] = []


# ---------------------------------------------------------------------- S  BUG-1804
def step_s():
    from Gui import panel_param

    doc = L.new_doc("H5Study")
    inv = L.invoke
    sk = inv("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(60), height=mm(40), plane="XY").created[0].identifier
    inv("CAD.SKETCH.CONSTRAINT.REMOVE", sketch=sk, constraint_index=8)
    inv("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk, constraint="distance_x", geometry=0, point=1, other_geometry=0,
        other_point=2, value=mm(60), name="Width")
    r = inv("CAD.PAD", profile=sk, length=mm(6), name="PlatePad", body=True)
    inv("PARAM.REGISTER", name="Plate width", value=mm(60), minimum=mm(10))
    bind = inv("PARAM.BIND.SKETCH", parameter="plate_width", object=sk, constraint="Width")
    body = L.bodies(doc)[-1]
    from Gui.commands import session

    def snapshot():
        return (round(body.Shape.Volume, 9), round(doc.getObject(sk).Shape.BoundBox.XLength, 9),
                list(doc.UndoNames), doc.UndoCount, str(session(doc).head))

    dock = panel_param.show_parameters_panel()
    wait(800)
    axes = dock._foamcad_study_axes
    axes.setRowCount(0)
    panel_param.study_add_axis("plate_width", "60 mm", "100 mm", 5)
    run = L.window.findChild(QtWidgets.QPushButton, "FoamCADParamStudy_run_study")
    if run is None:
        raise Invalid("no Run Study button")
    before = snapshot()
    QtTest.QTest.mouseClick(run, Q.LeftButton)
    wait(2500)
    results = dock._foamcad_study_results
    statuses = [results.item(i, [results.horizontalHeaderItem(c).text() for c in range(results.columnCount())]
                             .index("status")).text() for i in range(results.rowCount())] if results.rowCount() else []
    after = snapshot()
    record("S1 a Parameter Study run leaves no undo entry", GUI + " (Run clicked) + document read-back",
           "5 ok rows; volume, width, undo list, undo count and revision head identical",
           statuses == ["ok"] * 5 and after == before and bind.succeeded and r.succeeded,
           "statuses %s; before %s; after %s" % (statuses, before, after))
    # the next real edit is still one undo step named for itself
    _settled(L.invoke("PARAM.SET", parameter="plate_width", value=mm(70), rebuild=True))
    wait(500)
    names = list(doc.UndoNames)
    record("S2 the next edit is its own single undo step", FACADE, "undo count +1 and the top entry is not a study",
           doc.UndoCount == before[3] + 1 and names and "Study" not in names[0],
           "undo count %d -> %d; names %s" % (before[3], doc.UndoCount, names[:2]))


# ---------------------------------------------------------------------- R  BUG-1805
def step_r():
    doc = L.new_doc("H5SketchStatus")
    made = _settled(L.invoke("CAD.SKETCH.CREATE", name="StatusSk", plane="XY"))
    name = made.created[0].identifier
    from Gui import draw_session

    draw_session.begin(doc, name)
    wait(900)
    if not in_edit(doc):
        raise Invalid("sketch did not open for edit")
    L.click_ribbon("FoamCAD_SketchConstrain")
    # BUG-2744: Sized Rectangle is an Options form now (FoamCADOptions), not its own FoamCADSketchConstrain dock
    dock = L.options_dock()
    if dock is None or not dock.isVisible() or "width" not in getattr(dock, "_foamcad_fields", {}):
        raise Invalid("Sized Rectangle did not open its Options form")
    target = dock._foamcad_fields["target"][0].currentText() if "target" in dock._foamcad_fields else ""
    L.type_number(dock._foamcad_fields["width"][0], 20.0)
    L.type_number(dock._foamcad_fields["height"][0], 10.0)
    before = doc.UndoCount
    L.click_done(dock)
    wait_for(lambda: doc.UndoCount != before, 8.0)
    from job_wait import wait_idle  # noqa: PLC0415 - the commit may run in a worker
    wait_idle()
    wait(300)
    text = L.status_text()
    sketch = doc.getObject(name)
    bb = sketch.Shape.BoundBox
    record("R1 Sized Rectangle in Sketch Mode names the sketch", GUI,
           "20 x 10 rectangle in %s, the form targets %s, one undo step, the sketch is fully constrained"
           % (name, name),
           close(bb.XLength, 20.0) and close(bb.YLength, 10.0) and target == name
           and doc.UndoCount == before + 1 and sketch.FullyConstrained,
           "bbox %.3f x %.3f; target %r; undo %d -> %d; fully constrained %s; status %r"
           % (bb.XLength, bb.YLength, target, before, doc.UndoCount, sketch.FullyConstrained, text))
    L.close_tool()
    leave_sketch(doc)


# ---------------------------------------------------------------------- U  BUG-1801
def counterbore(offset):
    """Block with a through bore r3 and a chamber r6 between: two r3 walls on one axis, which since BUG-4541 are two
    walls that do not follow each other."""
    block = Part.makeBox(40, 40, 30, FoamApp.Vector(offset - 20, -20, 0))
    bore = Part.makeCylinder(3, 30, FoamApp.Vector(offset, 0, 0))
    chamber = Part.makeCylinder(6, 10, FoamApp.Vector(offset, 0, 10))
    return block.cut(bore).cut(chamber)


def ring(offset):
    """Plate with a centre bore r6 and four r3 holes equally spaced round it: the four are tied by equal radius."""
    plate = Part.makeBox(60, 60, 10, FoamApp.Vector(offset - 30, -30, 0))
    plate = plate.cut(Part.makeCylinder(6, 10, FoamApp.Vector(offset, 0, 0)))
    for x, y in ((20, 0), (0, 20), (-20, 0), (0, -20)):
        plate = plate.cut(Part.makeCylinder(3, 10, FoamApp.Vector(offset + x, y, 0)))
    return plate


def radii(shape):
    return sorted(round(f.Surface.Radius, 6) for f in shape.Faces if f.Surface.__class__.__name__ == "Cylinder")


def walls_of(shape, radius):
    """Face numbers of the cylinders of `radius`."""
    return [i for i, f in enumerate(shape.Faces, 1) if f.Surface.__class__.__name__ == "Cylinder"
            and abs(f.Surface.Radius - radius) < 1e-6]


def step_u():
    doc = L.new_doc("H5PullRadius")
    parts = {}
    for key, offset, build in (("tied", 0.0, ring), ("alone", 100.0, ring), ("port", 200.0, counterbore)):
        feature = doc.addObject("Part::Feature", "Wall" + key.capitalize())
        feature.Shape = build(offset)
        parts[key] = feature
    doc.recompute()
    wait(400)

    results = {}
    for key, tick in (("tied", True), ("alone", False), ("port", True)):
        feature = parts[key]
        small, *others = walls_of(feature.Shape, 3.0)
        before = {o.Name for o in doc.Objects}
        L.select(doc, (feature.Name, "Face%d" % small, tuple(feature.Shape.Faces[small - 1].CenterOfMass)))
        route = L.trigger_action("FoamCAD_PullRadius")
        if not wait_for(lambda: L.options_dock() is not None and L.options_dock().isVisible(), 5.0):
            raise Invalid("Pull Radius did not open its card (%s)" % route)
        dock = L.options_dock()
        box = dock._foamcad_fields.get("maintain_relations")
        if box is None:
            results[key] = dict(box=None, radii=radii(feature.Shape), text="no 'Apply to coaxial faces' field")
            L.type_number(L.field(dock, "distance"), 1.0)
            L.commit(doc)
        else:
            widget = box[0]
            label = box[1].text() if hasattr(box[1], "text") else ""
            default = widget.isChecked()
            told = (dock.findChild(QtWidgets.QLabel, "FoamCADOptionsInstructions").text()
                                           if dock.findChild(QtWidgets.QLabel, "FoamCADOptionsInstructions") else
                                           " ".join(l.text() for l in dock.findChildren(QtWidgets.QLabel)))
            shown = [re.search(r"Face%d\b" % other, told) is not None for other in others]
            L.tick(widget, tick)
            L.type_number(L.field(dock, "distance"), 1.0)
            L.commit(doc)
            results[key] = dict(box=label, default=default, shown=shown)
        new = [o for o in doc.Objects if o.Name not in before and getattr(o, "Shape", None) is not None
               and not o.Shape.isNull()]
        node = new[-1] if new else feature
        results[key]["radii"] = radii(node.Shape)
        L.close_tool()
    t, a, p = results["tied"], results["alone"], results["port"]
    # the two port walls of the counterbore were the tied case until BUG-4541 (two walls on one axis with another wall
    # between them do not follow each other); the equal holes of a ring still do
    record("U1 Pull Radius panel names the tied walls", GUI + "; selection via API",
           "field 'Apply to coaxial faces' ticked by default and the three other holes named in the panel",
           t.get("box") is not None and t.get("default") is True and t.get("shown") == [True] * 3,
           "tied: %s; alone: %s" % (t, a))
    record("U2 ticked: the tied walls follow", GUI + " + document read-back",
           "radii [4, 4, 4, 4, 6] (the four r3 holes +1, the centre bore untouched)",
           t["radii"] == [4.0] * 4 + [6.0], "radii %s" % t["radii"])
    record("U3 unticked: only the picked wall changes", GUI + " + document read-back", "radii [3, 3, 3, 4, 6]",
           a["radii"] == [3.0] * 3 + [4.0, 6.0], "radii %s" % a["radii"])
    record("U4 the other port of a counterbore is not tied (BUG-4541)", GUI + " + document read-back",
           "the other wall not named, radii [3, 4, 6]",
           p.get("shown") == [False] and p["radii"] == [3.0, 4.0, 6.0], "port: %s" % p)


# ---------------------------------------------------------------------- D  BUG-1802
def find_canvas():
    best = None
    for w in L.window.findChildren(QtWidgets.QWidget):
        if "QuarterWidget" in w.metaObject().className() and w.isVisible():
            if best is None or w.width() * w.height() > best.width() * best.height():
                best = w
    return best


def label_spots(view):
    """Pixel candidates for the dimension labels, read from the Sketcher's SoDatumLabel nodes in the scene graph."""
    from pivy import coin

    sa = coin.SoSearchAction()
    sa.setType(coin.SoType.fromName("SoDatumLabel"))
    sa.setInterest(coin.SoSearchAction.ALL)
    sa.setSearchingAll(True)
    sa.apply(view.getSceneGraph())
    paths = sa.getPaths()
    spots, facts = [], []
    for i in range(paths.getLength()):
        node = paths[i].getTail()
        info = {}
        for field in ("string", "pnts", "datumtype", "param1", "param2"):
            try:
                value = getattr(node, field)
                if field == "pnts":
                    info[field] = [tuple(round(c, 3) for c in value[j].getValue()) for j in range(min(3, value.getNum()))]
                elif field == "string":
                    info[field] = value[0] if value.getNum() else ""
                else:
                    info[field] = value.getValue()
            except Exception as exc:  # noqa: BLE001 - diagnostic only
                info[field] = "unreadable: %s" % exc
        if isinstance(info.get("pnts"), list) and len(info["pnts"]) >= 2:
            # SoDatumLabel::getLabelTextCenterDistance: param1 is the normal offset,
            # param2 the distance along the dimension. textOffset itself is private.
            # A fixed pixel search about the measured edge misses a label as zoom changes.
            a, b = info["pnts"][0], info["pnts"][1]
            kind = info.get("datumtype")
            delta = [b[k] - a[k] for k in range(3)]
            if kind == 1:  # DISTANCE
                length = sum(c * c for c in delta) ** 0.5
                direction = [c / length for c in delta] if length else [1.0, 0.0, 0.0]
            elif kind == 2:  # DISTANCEX
                direction = [1.0 if delta[0] >= 1.1920929e-7 else -1.0, 0.0, 0.0]
            elif kind == 3:  # DISTANCEY
                direction = [0.0, 1.0 if delta[1] >= 1.1920929e-7 else -1.0, 0.0]
            else:
                facts.append(info)
                continue
            normal = [-direction[1], direction[0], 0.0]
            projection = sum(delta[k] * normal[k] for k in range(3))
            center = tuple((a[k] + projection * normal[k] + b[k]) / 2.0
                           + normal[k] * info["param1"] + direction[k] * info["param2"] for k in range(3))
            info["label_center"] = center
            spots.append(center)
        facts.append(info)
    return spots, facts


def to_qt(view, vp, world):
    """FoamCAD projects with a GL (bottom-left) origin and device pixels; Qt wants top-left logical pixels."""
    x, y = view.getPointOnScreen(float(world[0]), float(world[1]), float(world[2]))
    ratio = vp.devicePixelRatioF()
    return QtCore.QPoint(round(x / ratio), round(vp.height() - (y + 1) / ratio))


def send_mouse(vp, kind, pos, buttons=Q.NoButton):
    ev = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                           (Q.NoButton if kind == QtCore.QEvent.MouseMove else Q.LeftButton),
                           buttons, Q.NoModifier)
    QtWidgets.QApplication.sendEvent(vp, ev)


def real_click(vp, pos):
    """The pointer moves there first (preselection), then a genuine press and release (same route as the other pointer checks)."""
    send_mouse(vp, QtCore.QEvent.MouseMove, pos)
    wait(150)
    send_mouse(vp, QtCore.QEvent.MouseButtonPress, pos, Q.LeftButton)
    wait(80)
    send_mouse(vp, QtCore.QEvent.MouseButtonRelease, pos)
    wait(250)


def find_label(view, target, key=None):
    """Move + click near each candidate label (a few, spaced apart); return {"ConstraintN": (x, y)} on a hit."""
    import FoamApp as _fc

    spots, facts = label_spots(view)
    L.info("D2: %d SoDatumLabel nodes: %s" % (len(facts), facts))
    w, h = target.width(), target.height()
    found = {}
    modal = [0]
    interval = L.app.doubleClickInterval()
    L.app.setDoubleClickInterval(1)
    guard = QtCore.QTimer()

    def close_modal():
        dialog = L.app.activeModalWidget()
        if dialog is not None:
            modal[0] += 1
            dialog.reject()

    guard.timeout.connect(close_modal)
    guard.start(300)
    try:
        # Project the native label center, then tolerate small text/picking offsets around it.
        candidates = []
        for x3, y3, z3 in spots:
            point = to_qt(view, target, (x3, y3, z3))
            L.info("D2: spot %s -> viewport (%d, %d) canvas %dx%d" % ((x3, y3, z3), point.x(), point.y(), w, h))
            candidates.append((point.x(), point.y()))
        for px, py in candidates:
            for y in (py,):
                for dx, dy in [(0, 0), (14, 0), (-14, 0)] + [(dx0, dy0) for dy0 in range(-72, 73, 8) for dx0 in (0, 24, -24)]:
                    pos = QtCore.QPoint(int(px + dx), int(y + dy))
                    if not (2 <= pos.x() < w - 2 and 2 <= pos.y() < h - 2):
                        continue
                    FoamGui.Selection.clearSelection()
                    real_click(target, pos)
                    if dx == 0 and dy == 0:
                        L.info("D2: at %s preselection %s selection %s" % (
                            (pos.x(), pos.y()), (FoamGui.Selection.getPreselection().SubElementNames if FoamGui.Selection.getPreselection() else None),
                            [(e.ObjectName, list(e.SubElementNames)) for e in FoamGui.Selection.getSelectionEx()]))
                    for entry in FoamGui.Selection.getSelectionEx():
                        for sub in entry.SubElementNames:
                            if sub.split(".")[-1].startswith("Constraint"):
                                found[sub.split(".")[-1]] = (pos.x(), pos.y())
                    if found and (key is None or key in found):
                        return found, modal[0]
    finally:
        guard.stop()
        L.app.setDoubleClickInterval(interval)
    return found, modal[0]


def dimension_index(sk, value):
    return next(i for i, c in enumerate(sk.Constraints) if c.Type in ("DistanceX", "Distance") and close(abs(c.Value), value))


def step_d():
    doc = L.new_doc("H5EditDim")
    made = _settled(L.invoke("CAD.SKETCH.CONSTRAIN", name="DimSk", width=mm(60), height=mm(40), plane="XY"))
    name = made.created[0].identifier
    sk = doc.getObject(name)
    idx = dimension_index(sk, 60.0)
    from Gui import draw_session

    # route 1: the harness route of N9-22 B7 (menu action, selection set through the API with a string)
    draw_session.begin(doc, name)
    wait(900)
    if not in_edit(doc):
        raise Invalid("sketch did not open for edit")
    L.select(doc, "%s.Constraint%d" % (name, idx + 1))
    how = L.trigger_action("FoamCAD_SketchEditDimension")
    ok_open = wait_for(lambda: L.options_dock() is not None and L.options_dock().isVisible(), 5.0)
    note = "card %s" % ("opened" if ok_open else "did not open")
    if ok_open:
        dock = L.options_dock()
        before = doc.UndoCount
        L.type_number(L.field(dock, "value"), 70.0)
        L.commit(doc)
        note += "; status %r" % L.status_text()
        added = doc.UndoCount - before
    else:
        added = 0
    width = doc.getObject(name).Shape.BoundBox.XLength
    record("D1 Edit Dimension by menu route with an API string selection", GUI + "; menu action; selection via API",
           "width 70 and one undo step", close(width, 70.0) and added == 1,
           "%s; route %s; width %.4f; undo steps +%d" % (note, how, width, added))
    L.close_tool()

    # route 2: a real mouse click on the dimension label in the canvas
    FoamGui.Selection.clearSelection()
    FoamGui.SendMsgToActiveView("ViewFit")
    wait(500)
    view = FoamGui.getDocument(doc.Name).activeView()
    canvas = view.graphicsView()
    if canvas is None:
        raise Invalid("no 3D canvas widget found")
    target = canvas.viewport()
    L.window.activateWindow()
    L.window.raise_()
    wait(300)
    key = "Constraint%d" % (dimension_index(doc.getObject(name), 70.0) + 1)
    found, modal_closed = find_label(view, target, key)
    L.info("D2: label click found %s (modal dialogs closed by the guard: %d)" % (found, modal_closed))
    if key not in found:
        raise Invalid("no click near a label selected %s (found %s)" % (key, sorted(found)))
    x, y = found[key]
    FoamGui.Selection.clearSelection()
    real_click(target, QtCore.QPoint(x, y))
    picked = [(e.ObjectName, list(e.SubElementNames)) for e in FoamGui.Selection.getSelectionEx()]
    record("D2 a real canvas click selects the dimension", GUI + " (mouse click on the label)",
           "selection holds %s" % key, any(key in sub for _o, subs in picked for sub in subs), "selection %s" % picked)
    # Edit Dimension is an entry of the Dimension split button's drop-down (ribbon_spec), not a button of its own:
    # open that menu (non-blocking popup) and click the entry with the mouse
    button = L.ribbon_button("Sketcher_Dimension")
    menu = button.menu()
    if menu is None:
        raise Invalid("the Dimension ribbon button has no drop-down menu")
    menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
    wait(400)
    entry = next((a for a in menu.actions() if a.objectName().endswith("FoamCAD_SketchEditDimension")), None)
    if entry is None or not entry.isEnabled():
        raise Invalid("Edit Dimension is not an enabled entry of the Dimension menu (%s)" % [a.objectName() for a in menu.actions()])
    QtTest.QTest.mouseClick(menu, Q.LeftButton, Q.NoModifier, menu.actionGeometry(entry).center())
    wait(400)
    ok_open = wait_for(lambda: L.options_dock() is not None and L.options_dock().isVisible(), 5.0)
    if not ok_open:
        raise Invalid("Edit Dimension menu entry (real click) opened no card after the canvas click")
    dock = L.options_dock()
    before = doc.UndoCount
    L.type_number(L.field(dock, "value"), 80.0)
    L.commit(doc)
    added = doc.UndoCount - before
    width = doc.getObject(name).Shape.BoundBox.XLength
    record("D3 Edit Dimension after the canvas click", GUI, "width 80 and one undo step", close(width, 80.0) and added == 1,
           "width %.4f; undo steps +%d; status %r" % (width, added, L.status_text()))
    leave_sketch(doc)


def step_d4():
    """The N9-22 B7 case: the earliest dimension of a bracket with pocket, holes and a corner fillet behind it."""
    import math

    doc = L.new_doc("H5EditDimBracket")
    inv = L.invoke
    sk = inv("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(60), height=mm(40), plane="XY").created[0].identifier
    inv("CAD.SKETCH.CONSTRAINT.REMOVE", sketch=sk, constraint_index=8)
    inv("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk, constraint="distance_x", geometry=0, point=1, other_geometry=0,
        other_point=2, value=mm(60), name="Width")
    r = inv("CAD.PAD", profile=sk, length=mm(6), name="PlatePad", body=True)
    body = next(doc.getObject(x.identifier) for x in r.created + r.modified
                if doc.getObject(x.identifier) is not None and doc.getObject(x.identifier).TypeId == "PartDesign::Body")
    slot = inv("CAD.SKETCH.CONSTRAIN", name="SlotSk", width=mm(20), height=mm(10), plane="XY",
               offset=mm(6)).created[0].identifier
    inv("CAD.POCKET", base=body.Name, profile=slot, depth=mm(6), body=body.Name)
    face = L.face_at_z(body.Shape, 6.0)
    for sign in (1, -1):
        inv("CAD.HOLE", base=body.Name, face="Face%d" % face, diameter=mm(6), end_condition="through_all",
            position=(mm(sign * 22), mm(0), mm(6)), body=body.Name)
    edges = [i for i, e in enumerate(body.Shape.Edges, 1)
             if abs(e.BoundBox.XLength) < 1e-6 and abs(e.BoundBox.YLength) < 1e-6 and abs(e.BoundBox.ZLength - 6) < 1e-6
             and abs(abs(e.BoundBox.XMin) - 30) < 1e-6 and abs(abs(e.BoundBox.YMin) - 20) < 1e-6]
    inv("CAD.FILLET", base=body.Name, edges=edges, radius=mm(4), name="CornerFillet")
    v0 = body.Shape.Volume
    sketch = doc.getObject(sk)
    idx = dimension_index(sketch, 60.0)
    from Gui import draw_session

    draw_session.begin(doc, sk)
    wait(900)
    if not in_edit(doc):
        raise Invalid("plate sketch did not open for edit")
    L.select(doc, "%s.Constraint%d" % (sk, idx + 1))
    how = L.trigger_action("FoamCAD_SketchEditDimension")
    if not wait_for(lambda: L.options_dock() is not None and L.options_dock().isVisible(), 5.0):
        raise Invalid("Edit Dimension card did not open (%s)" % how)
    dock = L.options_dock()
    before = doc.UndoCount
    L.type_number(L.field(dock, "value"), 80.0)
    n = L.commit(doc)
    status = L.status_text()
    leave_sketch(doc)
    width = sketch.Shape.BoundBox.XLength
    want = 80 * 40 * 6 - 20 * 10 * 6 - 2 * math.pi * 9 * 6 - 4 * (1 - math.pi / 4) * 16 * 6
    v = body.Shape.Volume
    record("D4 Edit Dimension on the earliest dimension of the bracket", GUI + "; menu action; selection via API",
           "width 80, one undo step, volume %.3f (fillet follows)" % want,
           close(width, 80.0) and n == 1 and close(v, want, 1e-5),
           "width %.4f; undo +%d; volume %.4f (was %.4f); card status %r" % (width, n, v, v0, status))
    if not close(width, 80.0):
        again = inv("CAD.SKETCH.CONSTRAINT.SET", sketch=sk, constraint=idx, value=mm(80))
        L.info("D4 facade repeat of the same edit: succeeded=%s status=%s message=%r" % (
            again.succeeded, again.status, (again.message or "")[:600]))


def main():
    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    background = prefs.GetBool("BackgroundPreview", True)
    prefs.SetBool("BackgroundPreview", False)
    try:
        for name, fn in (("P", step_p), ("S", step_s), ("R", step_r), ("U", step_u), ("D", step_d), ("D4", step_d4)):
            run_step(name, fn)
    finally:
        prefs.SetBool("BackgroundPreview", background)


try:
    main()
except Exception:
    import traceback
    traceback.print_exc()
    L.check("H-5 check ran to the end", False)
finally:
    L.finish("w4_h5_gui")
