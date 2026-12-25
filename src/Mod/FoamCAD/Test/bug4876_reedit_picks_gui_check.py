# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 lane d1, second pass (live GUI, gui_evidence.py).

BUG-4876  Boundary with 3 or 6 edges: G1 finds the face each edge lies on, no typed Supports.
BUG-4877  A re-edited Pocket keeps its label and its base keeps its own.
BUG-4878  Replace Face, Offset: a Target face picked before and now hidden does not stop it.
BUG-4818  Re-edit of Hole, Pad and Pocket with up-to ends, thin walls and picked directions. The limit is clicked on
          the part, which the open form has to show.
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


def done(doc, dock, how="click"):
    """Done by the button or Enter; True once an undo step was added."""
    before = doc.UndoCount
    if how == "click":
        QtTest.QTest.mouseClick(dock._foamcad_apply_button, QtCore.Qt.LeftButton)
    else:
        edit = dock._foamcad_fields["diameter"][0]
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


def result_of(command, seconds=40.0, **params):
    """The final result of a facade command run as the panels run it."""
    from Gui.commands import invoke
    landed = []
    invoke(command, then=landed.append, **params)
    wait(lambda: landed, seconds)
    if not landed or not landed[0].succeeded:
        raise RuntimeError("%s: %s" % (command, landed[0].message if landed else "no result"))
    return landed[0]


def mm(value):
    from foamcad.facade import Quantity
    return Quantity(float(value), "mm")


def keep_open(dock):
    if not dock._foamcad_keep_box.isChecked():
        dock._foamcad_keep_box.click()


def number(dock, name):
    return float(dock._foamcad_fields[name][0].value())




def pick(dock, name, doc, ref):
    """Take the view pick *ref* ("Obj.SubN") into the pick box *name*."""
    button = dock.findChild(QtWidgets.QAbstractButton, "FoamCADPickButton_" + name)
    if button is not None and not button.isChecked():
        button.click()
        settle(100)
    obj, _, sub = ref.partition(".")
    Gui.Selection.addSelection(doc.Name, obj, sub)
    settle(300)
    return dock.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_" + name).text()


def status(dock):
    try:
        return dock._foamcad_status.text()
    except (AttributeError, RuntimeError):
        return ""


def boundary(doc):
    import json
    import Part
    for count in (3, 6):
        step = 2 * math.pi / count
        ring = [V(30 + 10 * math.cos(step * i), 30 + 10 * math.sin(step * i), 0) for i in range(count + 1)]
        plate = Part.Face([Part.makePolygon([V(0, 0, 0), V(60, 0, 0), V(60, 60, 0), V(0, 60, 0), V(0, 0, 0)]),
                           Part.makePolygon(ring)])
        plate.validate()
        plate.translate(V(100 * count, 0, 0))
        name = "Plate%d" % count
        doc.addObject("Part::Feature", name).Shape = plate
        doc.recompute()
        middle = V(100 * count + 30, 30, 0)
        inner = [i for i, e in enumerate(plate.Edges, 1) if (e.CenterOfMass - middle).Length < 11]
        inner.sort(key=lambda i: math.atan2(plate.Edges[i - 1].CenterOfMass.y - middle.y,
                                            plate.Edges[i - 1].CenterOfMass.x - middle.x))
        dock = start(doc, "FoamCAD_SurfaceBoundary")
        for index in inner:
            Gui.Selection.addSelection(doc.Name, name, "Edge%d" % index)
            settle(100)
        settle(300)
        for i in range(1, count + 1):
            put(dock, "c%d" % i, "G1")
        known = {o.Name for o in doc.Objects}
        ok = done(doc, dock)
        made = [o for o in doc.Objects if o.Name not in known and getattr(o, "Params", "")]
        levels = [e.get("continuity") if isinstance(e, dict) else "G0"
                  for o in made for e in json.loads(o.Params)["params"].get("boundary", ())]
        check(ok and levels == ["G1"] * count, "4876: %d edges, all G1, no Supports typed (%s %s)"
              % (count, levels, status(dock)))
        area = 0.5 * count * 100 * math.sin(step)
        check(any(abs(o.Shape.Area - area) < 0.5 for o in made if getattr(o, "Shape", None)),
              "4876: the patch fills the hole (%s, wanted %.1f)" % ([round(o.Shape.Area, 2) for o in made], area))


def replace(doc):
    for name, x in (("A", 0), ("B", 50)):
        doc.addObject("Part::Box", name).Placement.Base = V(x, 0, 0)
    doc.recompute()
    dock = start(doc, "FoamCAD_DirectReplaceFace", face(doc, "A", "z", 10), face(doc, "B", "z", 10))
    check("target_ref" in shown(dock), "4878: opened with a face of B as the target")
    put(dock, "mode", "Offset")
    check("target_ref" not in shown(dock), "4878: Offset hides the Target face")
    put(dock, "offset", 5.0)
    known = {o.Name for o in doc.Objects}
    ok = done(doc, dock)
    check(ok and any(abs(o.Shape.Volume - 1500) < 0.5 for o in newest(doc, known) + [doc.getObject("A")]),
          "4878: Done offsets the face of A by 5 (%s)" % status(dock))
    check(abs(doc.getObject("B").Shape.Volume - 1000) < 0.5, "4878: B is not touched")


def ledge(doc, name, x):
    """60 x 40 x 20 with its lower 8 mm gone from the far half: 38400 mm3, an overhang 12 mm thick."""
    import Part
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = Part.makeBox(60, 40, 20, V(x, 0, 0)).cut(Part.makeBox(30, 40, 8, V(x + 30, 0, 0)))
    doc.recompute()
    return obj


def sketch(doc, name, size, at):
    import Part
    out = doc.addObject("Sketcher::SketchObject", name)
    out.Placement.Base = at
    x, y = size
    points = [V(0, 0, 0), V(x, 0, 0), V(x, y, 0), V(0, y, 0)]
    for i in range(4):
        out.addGeometry(Part.LineSegment(points[i], points[(i + 1) % 4]), False)
    doc.recompute()
    return out


def reopen(doc, obj):
    from Gui import feature_edit
    close()
    feature_edit.open_feature_edit(obj)
    if not wait(lambda: panel() is not None, 5):
        raise RuntimeError("no re-edit form for %s" % obj.Label)
    dock = panel()
    for toggle, _content, _names in dock._foamcad_groups.values():
        toggle.setChecked(True)
    settle(150)
    return dock


def solids(doc):
    return [o for o in doc.Objects if getattr(o, "Shape", None) is not None and o.Shape.Solids and o.Visibility]


def click(name, view, point):
    """A real click in the view at the world *point* into the pick box *name*; the box text then."""
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "live_pointer_drag_check.py")
    spec = importlib.util.spec_from_file_location("p37_live_pointer", path)
    live = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(live)
    dock = panel()
    button = dock.findChild(QtWidgets.QAbstractButton, "FoamCADPickButton_" + name)
    if button is not None and not button.isChecked():
        button.click()
    getattr(Gui.activeDocument().activeView(), view)()
    Gui.SendMsgToActiveView("ViewFit")
    settle(900)
    _graphics, port = live.viewport()
    pos = live.to_qt(Gui.activeDocument().activeView(), port, point)
    QtTest.QTest.mouseMove(port, pos)
    settle(150)
    port.repaint()
    QtTest.QTest.mouseClick(port, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, pos)
    settle(500)
    return dock.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_" + name).text()


def finish(doc, dock, wanted, text, how="click"):
    """Done; one of the visible solids then has a volume of *wanted* (one number or several allowed ones)."""
    wanted = wanted if isinstance(wanted, tuple) else (wanted,)
    before = doc.UndoCount
    ok = done(doc, dock, how)
    settle(300)
    volumes = [round(o.Shape.Volume, 1) for o in solids(doc)]
    check(ok and any(abs(v - w) < 1 for v in volumes for w in wanted), "4818: %s (volumes %s, wanted %s) %s"
          % (text, volumes, ["%.1f" % w for w in wanted], "" if ok else status(dock)))
    if ok:
        check(doc.UndoCount == before + 1, "4818: %s: one undo step" % text)


def recorded(doc, operation):
    from Gui import feature_edit
    return [o for o in doc.Objects if (feature_edit.creating_record(o) or ("",))[0] == operation][-1]


def back(doc, count):
    close()
    while doc.UndoCount > count:
        doc.undo()
        settle(100)


def hole(doc):
    ledge(doc, "Block", 0)
    bore = lambda d, h: 38400 - math.pi * d * d / 4 * h  # noqa: E731
    top, under = face(doc, "Block", "z", 20).partition(".")[2], face(doc, "Block", "z", 8)
    corner = next("Block.Vertex%d" % i for i, v in enumerate(doc.Block.Shape.Vertexes, 1) if abs(v.Z - 8) < 1e-6)
    common = dict(base="Block", face=top, position=[mm(45), mm(20), mm(20)], body=False, diameter=mm(6))
    start_count = doc.UndoCount
    for end, extra in (("Up To Surface", dict(up_to=under)), ("Up To Vertex", dict(up_to=corner)),
                       ("Offset", dict(up_to=under, end_offset=mm(2)))):
        result_of("CAD.HOLE", name="Drill", end_condition=end.lower().replace(" ", "_"), **common, **extra)
        obj = recorded(doc, "CAD.HOLE")
        depth = (38400 - obj.Shape.Volume) / (math.pi * 9)
        dock = reopen(doc, obj)
        fields = dock._foamcad_fields
        check(fields["end_condition"][0].currentText() == end
              and dock.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_up_to").text() == extra["up_to"],
              "4818: a hole %s opens on its end and limit" % end)
        put(dock, "diameter", 8.0)
        finish(doc, dock, bore(8, depth), "hole %s takes a new diameter" % end, "enter")
        back(doc, start_count)
    result_of("CAD.HOLE", name="Drill", end_condition="blind", depth=mm(5), **common)
    result = recorded(doc, "CAD.HOLE")
    dock = reopen(doc, result)
    QtTest.QTest.keyClick(dock._foamcad_fields["diameter"][0], QtCore.Qt.Key_Escape)
    settle(300)
    if panel() is not None:  # the first Esc leaves the value box
        QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
        settle(300)
    check(panel() is None and result.Visibility and not doc.Block.Visibility,
          "4818: Esc leaves the hole in view and the part it was cut from hidden")
    dock = reopen(doc, result)
    put(dock, "end_condition", "Up To Surface")
    text = click("up_to", "viewBottom", V(45, 5, 8))
    check(text == under, "4818: a click on the part takes the face it goes up to (%s)" % text)
    finish(doc, dock, bore(6, 12), "a blind hole goes up to a face clicked on the part")
    close()
    check(not doc.Block.Visibility, "4818: the part it is cut from is hidden after Done")
    doc.undo()
    settle(300)
    check(recorded(doc, "CAD.HOLE").Visibility and not doc.Block.Visibility
          and abs(recorded(doc, "CAD.HOLE").Shape.Volume - bore(6, 5)) < 1,
          "4818: one Undo gives the blind hole back, alone in view (%s)"
          % [(o.Name, o.Visibility, round(o.Shape.Volume, 1)) for o in doc.Objects if getattr(o, "Shape", None)])


def pad(doc):
    import Part
    stop = doc.addObject("Part::Box", "Stop")
    stop.Length, stop.Width, stop.Height = 40, 30, 5
    stop.Placement.Base = V(90, -10, 15)
    doc.addObject("Part::Feature", "Slope").Shape = Part.makeLine(V(100, -30, 0), V(100, -20, 10))
    sketch(doc, "PadSketch", (20, 10), V(100, 0, 0))
    count = doc.UndoCount
    slanted = (200 * 10, 200 * 10 / math.sqrt(2))

    def fresh(**extra):
        back(doc, count)
        result_of("CAD.PAD", profile="PadSketch", length=mm(10), name="Slab", body=False, **extra)
        return reopen(doc, recorded(doc, "CAD.PAD"))

    for end, sub, wanted in (("Up To Face", face(doc, "Stop", "z", 15), 3000), ("Up To Vertex", "Stop.Vertex1", (3000, 4000)),
                             ("Up To Body", "Stop.Face1", 3000)):
        dock = fresh()
        put(dock, "end_condition", end)
        pick(dock, "up_to", doc, sub)
        finish(doc, dock, wanted, "Pad becomes %s" % end)
    dock = fresh()
    put(dock, "thin", True)
    put(dock, "thin_thickness", 2.0)
    finish(doc, dock, (200 - 16 * 6) * 10, "Pad becomes a 2 mm wall")
    from Gui import feature_edit
    close()
    wall = [o for o in doc.Objects if o.TypeId == "PartDesign::Pad"][-1]
    feature_edit.open_feature_edit(wall)
    settle(500)
    edited = Gui.getDocument(doc.Name).getInEdit()
    check(feature_edit.editor_of(wall) == "native" and edited is not None and edited.Object.Name == wall.Name,
          "4818: the wall, now in a Body, re-opens in the PartDesign panel")
    Gui.getDocument(doc.Name).resetEdit()
    settle(300)
    dock = fresh()
    pick(dock, "direction_ref", doc, "Slope.Edge1")
    check(dock._foamcad_fields["direction"][0].currentText() == "Reference", "4818: a picked edge chooses Reference")
    finish(doc, dock, slanted, "Pad runs along a picked edge")
    dock = fresh(direction="Slope.Edge1")
    check(dock._foamcad_fields["direction"][0].currentText() == "Reference"
          and dock.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_direction_ref").text() == "Slope.Edge1",
          "4818: a pad along an edge opens on that edge")
    put(dock, "length", 20.0)
    finish(doc, dock, tuple(2 * v for v in slanted), "it takes a new length along the edge")


def pocket(doc):
    import Part
    ledge(doc, "Base", 200)
    doc.addObject("Part::Feature", "Slope").Shape = Part.makeLine(V(245, 60, 10), V(245, 70, 0))
    sketch(doc, "PocketSketch", (10, 10), V(240, 15, 20))
    count = doc.UndoCount

    def fresh():
        back(doc, count)
        result_of("CAD.POCKET", base="Base", profile="PocketSketch", depth=mm(5), name="Recess", body=False)
        return reopen(doc, recorded(doc, "CAD.POCKET"))

    dock = fresh()
    put(dock, "depth", 8.0)
    finish(doc, dock, 38400 - 800, "Pocket takes a new depth")
    labels = (recorded(doc, "CAD.POCKET").Label, doc.Base.Label)
    check(labels == ("Recess", "Base"), "4877: the pocket stays Recess and its base Base (%s)" % (labels,))
    dock = reopen(doc, recorded(doc, "CAD.POCKET"))
    put(dock, "depth", 6.0)
    finish(doc, dock, 38400 - 600, "Pocket again")
    labels = (recorded(doc, "CAD.POCKET").Label, doc.Base.Label)
    check(labels == ("Recess", "Base"), "4877: and again (%s)" % (labels,))
    close()
    doc.undo()
    settle(300)
    check(abs(recorded(doc, "CAD.POCKET").Shape.Volume - 37600) < 1, "4877: one Undo gives the 8 mm pocket back")
    back(doc, count)
    result_of("CAD.POCKET", base="Base", profile="PocketSketch", depth=mm(5), body=False)
    first = (recorded(doc, "CAD.POCKET").Label, doc.Base.Label)
    dock = reopen(doc, recorded(doc, "CAD.POCKET"))
    put(dock, "depth", 6.0)
    finish(doc, dock, 38400 - 600, "an unnamed Pocket takes a new depth")
    labels = (recorded(doc, "CAD.POCKET").Label, doc.Base.Label)
    check(labels == first, "4877: an unnamed pocket keeps the labels %s (%s)" % (first, labels))
    dock = fresh()
    put(dock, "end_condition", "Up To Face")
    text = click("up_to", "viewBottom", V(255, 5, 8))
    check(text == face(doc, "Base", "z", 8), "4818: a click takes the Pocket's end face (%s)" % text)
    finish(doc, dock, 38400 - 1200, "Pocket goes up to a face clicked on the part")
    dock = fresh()
    put(dock, "thin", True)
    put(dock, "thin_thickness", 1.0)
    finish(doc, dock, 38400 - 36 * 5, "Pocket becomes a 1 mm groove")
    dock = fresh()
    pick(dock, "direction_ref", doc, "Slope.Edge1")
    finish(doc, dock, (38400 - 500, 38400 - 500 / math.sqrt(2)), "Pocket runs along a picked edge")


def run():
    Gui.activateWorkbench("FoamCADModel")
    from Gui.history_observer import install
    for part in (boundary, replace, hole, pad, pocket):
        doc = App.newDocument("P37" + part.__name__)
        doc.UndoMode = 1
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
print("BUG-4876 REEDIT PICKS GUI: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
