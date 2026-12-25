# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 lane d1 (live), second part: panels that keep, save or re-open a value.

Run with ``Distribution/gui_evidence.py --script Test/bug4751_panel_values_gui_check.py``.

BUG-4751  Boundary Surface opened with nothing picked, then six edges: six continuity boxes, all six applied.
BUG-4753  Edit parameter, Length to Angle: a maximum of 30 deg is accepted, a bare 30 is degrees.
BUG-4785  Selection Rules, Save as selection: the saved rule holds the quick filters.
BUG-4788  Edit Link Array: the axis (and a circular array's centre) can be changed; an untouched one is kept.
BUG-4817  A rotational pair of 7 sectors made in the model records 7 sectors.
BUG-4818  Re-edit of a recorded Hole, Pad, Pocket and Shell offers the options of the create form.
BUG-4821  Light panel and Scene Settings, Keep tool open: 0.5 to 0.8, Done, back to 0.5, Done: applied.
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


def boundary(doc):
    import json
    import Part
    points = [V(30 + 10 * math.cos(math.radians(60 * i)), 30 + 10 * math.sin(math.radians(60 * i)), 0) for i in range(7)]
    plate = Part.Face([Part.makePolygon([V(0, 0, 0), V(60, 0, 0), V(60, 60, 0), V(0, 60, 0), V(0, 0, 0)]),
                       Part.makePolygon(points)])
    plate.validate()
    obj = doc.addObject("Part::Feature", "Plate")
    obj.Shape = plate
    doc.recompute()
    hexagon = [i for i, e in enumerate(plate.Edges, 1) if abs(e.Length - 10) < 1e-6]
    hexagon.sort(key=lambda i: math.atan2(plate.Edges[i - 1].CenterOfMass.y - 30, plate.Edges[i - 1].CenterOfMass.x - 30))
    dock = start(doc, "FoamCAD_SurfaceBoundary")
    boxes = lambda: sorted(n for n in shown(dock) if n[0] == "c" and n[1:].isdigit())  # noqa: E731
    check(boxes() == ["c1", "c2", "c3", "c4"], "4751: four continuity boxes before any pick (%s)" % boxes())
    for index in hexagon:
        Gui.Selection.addSelection(doc.Name, "Plate", "Edge%d" % index)
        settle(100)
    settle(400)
    if not check(boxes() == ["c%d" % i for i in range(1, 7)], "4751: six edges picked, six continuity boxes (%s)" % boxes()):
        return
    for i in range(1, 7):
        put(dock, "c%d" % i, "G1")
    put(dock, "supports", "; ".join("%d=Plate.Face1" % i for i in range(1, 7)))
    known = {o.Name for o in doc.Objects}
    ok = done(doc, dock)
    made = [o for o in doc.Objects if o.Name not in known and getattr(o, "Params", "")]
    levels = [e.get("continuity") if isinstance(e, dict) else "G0"
              for o in made for e in json.loads(o.Params)["params"].get("boundary", ())]
    check(ok and levels == ["G1"] * 6, "4751: all six are applied (%s)" % levels)


def parameter(doc):
    from Gui import panel_param
    from Gui.commands_param import parameter_rows
    from foamcad.facade import Quantity
    result_of("PARAM.REGISTER", name="Lean", value=mm(20))
    row = next(r for r in parameter_rows() if r.get("display_name") == "Lean" or r.get("export_name") == "Lean")
    for typed in ("30 deg", "30"):
        dialog, read = panel_param.build_replace_dialog(row)
        fields = dialog._foamcad_fields
        fields["dimension"].setCurrentIndex(next(i for i in range(fields["dimension"].count())
                                                 if fields["dimension"].itemText(i).lower() == "angle"))
        fields["default"].setText("20 deg")
        fields["maximum"].setText(typed)
        try:
            params = read()
        except ValueError as exc:
            check(False, "4753: maximum %r for an Angle is accepted (%s)" % (typed, exc))
            continue
        top = params.get("maximum")
        check(isinstance(top, Quantity) and str(top.unit) == "deg" and abs(top.value - 30) < 1e-9,
              "4753: maximum %r is 30 deg (%r)" % (typed, top))
        if typed == "30 deg":
            from Gui.commands import invoke
            landed = []
            invoke("PARAM.REPLACE", then=landed.append, **params)
            wait(lambda: landed, 20)
            check(landed and landed[0].succeeded, "4753: PARAM.REPLACE takes it (%s)" % (landed and landed[0].message))


def saved_rule(doc):
    from Gui import panel_rules
    from Gui.commands import session
    from foamcad.semantic.rules import SelectionRuleDefinition
    doc.addObject("Part::Box", "Block").Length = 40  # 40 x 10 x 10: two faces of 100 mm2, four of 400 mm2
    doc.recompute()
    dock = panel_rules.show_rules_panel("Block")
    settle(200)
    dock._foamcad_target.setText("Block")
    dock._foamcad_rule_name.setText("Small")
    dock._foamcad_max_area.setValue(150.0)
    panel_rules.preview_rule(dock)
    wait(lambda: dock._foamcad_match is not None, 40)
    match = dock._foamcad_match
    check(match is not None and len(match[1].get("faces", ())) == 2, "4785: Max area 150 previews two faces (%s)"
          % (match and match[1].get("faces")))
    before = doc.UndoCount
    QtTest.QTest.mouseClick(dock._foamcad_save_button, QtCore.Qt.LeftButton)
    def find():
        return next((s for s in getattr(getattr(session(doc)._regions, "selections", None), "selections", {}).values() if s.name == "Small"), None)
    wait(lambda: find() is not None or doc.UndoCount > before, 20)
    saved = find()
    text = repr(saved.rule.to_dict()) if saved is not None and saved.rule is not None else None
    print("[INFO] saved rule:", text)
    check(text is not None and "150" in text, "4785: the saved rule holds the Max area")
    if saved is not None and saved.rule is not None:
        same = SelectionRuleDefinition.from_dict(saved.rule.to_dict())
        check(same.to_dict() == saved.rule.to_dict() and match[1]["rule"]["predicate"] == saved.rule.to_dict()["predicate"],
              "4785: it is the rule the preview ran")
    dock.close()


def link_array(doc):
    from Gui.commands_link_array import open_link_array_edit
    names = lambda dock: set(dock._foamcad_fields)  # noqa: E731

    def edit(obj):
        close()
        open_link_array_edit(obj)
        wait(lambda: panel() is not None, 5)
        return panel()

    centres = lambda o: sorted(tuple(round(c, 3) for c in s.CenterOfMass) for s in o.Shape.Solids)  # noqa: E731
    result_of("CAD.PRIMITIVE.CREATE", kind="box", name="Seed", length=mm(4), width=mm(4), height=mm(4))
    made = result_of("CAD.PATTERN.LINK_LINEAR", base="Seed", count=3, spacing=mm(10), axis="X", name="Row")
    row = doc.getObject(made.created[0].identifier)
    dock = edit(row)
    if check({"axis", "axis2"} <= names(dock), "4788: a linear array's edit form has Axis and Second direction"):
        check(dock._foamcad_fields["axis"][0].currentText() == "X", "4788: Axis opens on X")
        put(dock, "axis", "Z")
        ok = done(doc, dock)
        check(ok and centres(row) == [(2, 2, 2), (2, 2, 12), (2, 2, 22)], "4788: Axis Z turns the row up (%s)" % centres(row))
        doc.undo()
        settle(200)
        check(centres(row) == [(2, 2, 2), (12, 2, 2), (22, 2, 2)], "4788: one Undo turns it back (%s)" % centres(row))
        row.IntervalX = V(6, 8, 0)  # a direction that is no world axis
        doc.recompute()
        dock = edit(row)
        put(dock, "count", 2)
        ok = done(doc, dock)
        check(ok and centres(row) == [(2, 2, 2), (8, 10, 2)], "4788: an untouched slanted Axis is kept (%s)" % centres(row))
        dock = edit(row)
        put(dock, "axis", "Y")
        QtTest.QTest.keyClick(dock._foamcad_fields["spacing"][0], QtCore.Qt.Key_Escape)
        wait(lambda: panel() is None, 5)
        check(centres(row) == [(2, 2, 2), (8, 10, 2)], "4788: Esc keeps the array")
    result_of("CAD.PRIMITIVE.CREATE", kind="box", name="Seed2", length=mm(4), width=mm(4), height=mm(4),
              position=[mm(18), mm(98), mm(0)])
    made = result_of("CAD.PATTERN.LINK_CIRCULAR", base="Seed2", count=2, axis="Z", name="Ring",
                     centre=[mm(0), mm(100), mm(0)])
    ring = doc.getObject(made.created[0].identifier)
    dock = edit(ring)
    if check({"axis", "centre_x", "centre_y", "centre_z"} <= names(dock), "4788: a circular array's has Axis and Centre"):
        check(dock._foamcad_fields["axis"][0].currentText() == "Z" and abs(number(dock, "centre_y") - 100) < 1e-6,
              "4788: they open on Z and the stored centre")
        put(dock, "centre_x", 10.0)
        ok = done(doc, dock)
        check(ok and centres(ring) == [(0, 100, 2), (20, 100, 2)], "4788: Centre X 10 moves the ring (%s)" % centres(ring))
        dock = edit(ring)
        put(dock, "axis", "Y")
        ok = done(doc, dock)
        check(ok and centres(ring) == [(0, 100, -2), (20, 100, 2)], "4788: Axis Y turns it (%s)" % centres(ring))


def sectors(doc):
    import Part
    from Gui.commands import session
    from Gui.history_observer import install
    for count in (7, 2):
        doc = App.newDocument("P37sector%d" % count)
        install().reconcile(doc, "PLAN-037 fixtures")
        sector = doc.addObject("Part::Feature", "Sector%d" % count)
        sector.Shape = Part.makeCylinder(50, 20, V(0, 0, 0), V(0, 0, 1), 360.0 / count).cut(Part.makeCylinder(10, 20))
        doc.recompute()
        flat = [i for i, f in enumerate(sector.Shape.Faces, 1) if type(f.Surface).__name__ == "Plane"
                and abs(f.normalAt(0, 0).z) < 1e-6]
        sides = []
        for side, index in zip(("Left", "Right"), flat):
            name = "%s%d" % (side, count)
            result_of("SEM.SURFACE.CREATE", name=name, members=["%s.Face%d" % (sector.Name, index)],
                      role="periodic_side")
            sides.append(next(k for k, r in session(doc)._regions.regions.items() if r.display_name == name))
        name = "Cyclic%d" % count
        result_of("SEM.INTERFACE.CREATE", name=name, kind="periodic", role="periodic_side",
                  side_a=str(sides[0]), side_b=str(sides[1]))
        pair = next(r for r in session(doc)._regions.regions.values() if r.display_name == name).pair
        check(pair.sector_count == count, "4817: a pair of 360/%d degrees records %d sectors (%s, %s)"
              % (count, count, pair.sector_count, pair.transform))


def light(doc):
    from Gui.scene_fx import panels
    doc.addObject("Part::Box", "Box")
    doc.recompute()
    made = result_of("CAD.SCENE.LIGHT.ADD", kind="Directional", label="Sun")
    sun = doc.getObject(made.created[-1].identifier)
    close()
    panels.open_light_panel(doc, sun)  # the route of a double-click on the light's handle
    wait(lambda: panel() is not None, 5)
    dock = panel()
    keep_open(dock)
    begin = float(sun.Intensity)
    for value in (0.5, 0.8, 0.5, begin):
        put(dock, "intensity", value)
        done_quietly(doc, dock)
        check(abs(float(sun.Intensity) - value) < 1e-9, "4821 light: intensity %g is applied (%g)" % (value, sun.Intensity))
        dock = panel()
        if not check(dock is not None, "4821 light: Keep tool open keeps the panel"):
            return
    from foamcad.scene import objects as so
    for value in (False, True):
        put(dock, "on", value)
        done_quietly(doc, dock)
        check(so.light_on(sun) == value, "4821 light: On %s is applied" % value)
        dock = panel()
    for value in ("Lamp", "Sun"):
        put(dock, "label", value)
        done_quietly(doc, dock)
        check(str(sun.Label) == value, "4821 light: the name %s is applied (%s)" % (value, sun.Label))
        dock = panel()
    close()
    panels.open_scene_settings(doc)
    wait(lambda: panel() is not None, 5)
    dock = panel()
    keep_open(dock)
    row = "light_%s_intensity" % sun.Name
    for value in (0.5, 0.8, 0.5):
        put(dock, row, value)
        done_quietly(doc, dock)
        check(abs(float(sun.Intensity) - value) < 1e-9, "4821 scene: intensity %g is applied (%g)" % (value, sun.Intensity))
        dock = panel()


def done_quietly(doc, dock):
    """Done, then two seconds at most for its undo step (a skipped one adds none)."""
    before = doc.UndoCount
    QtTest.QTest.mouseClick(dock._foamcad_apply_button, QtCore.Qt.LeftButton)
    wait(lambda: doc.UndoCount > before, 2)
    settle(150)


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


def reedit(doc):
    from Gui import feature_edit

    def edit(label, wanted):
        """The re-edit form of the newest result of that tool (a re-run pocket may take its base's label)."""
        close()
        operation = {"Drill": "CAD.HOLE", "Slab": "CAD.PAD", "Recess": "CAD.POCKET", "Tray": "CAD.SHELL"}[label]
        obj = [o for o in doc.Objects if (feature_edit.creating_record(o) or ("",))[0] == operation][-1]
        feature_edit.open_feature_edit(obj)
        wait(lambda: panel() is not None, 5)
        dock = panel()
        for toggle, _content, _names in dock._foamcad_groups.values():
            toggle.setChecked(True)
        settle(150)
        missing = sorted(set(wanted) - set(dock._foamcad_fields))
        return dock if check(not missing, "4818: %s re-edit offers %s (missing %s)" % (label, ", ".join(wanted), missing)) \
            else None

    def finish(dock, wanted, label, text):
        known = {o.Name for o in doc.Objects}
        ok = done(doc, dock)
        settle(300)
        solids = [o for o in doc.Objects if getattr(o, "Shape", None) is not None and o.Shape.Solids and o.Visibility]
        volumes = [round(o.Shape.Volume, 2) for o in solids]
        good = check(ok and any(abs(v - wanted) < 0.5 for v in volumes),
                     "4818: %s %s (volumes %s, wanted %.1f)" % (label, text, volumes, wanted))
        print("[INFO] objects before %d, after %d; labels %s" % (len(known), len(doc.Objects), [o.Label for o in solids]))
        return good

    def boxed(name, size, at):
        obj = doc.addObject("Part::Box", name)
        obj.Length, obj.Width, obj.Height = size
        obj.Placement.Base = at
        doc.recompute()
        return obj

    # Hole: 6 mm, 10 deep in a 60 x 40 x 20 block
    boxed("Block", (60, 40, 20), V(0, 0, 0))
    result_of("CAD.HOLE", base="Block", face=face(doc, "Block", "z", 20).partition(".")[2], diameter=mm(6), depth=mm(10),
              position=[mm(30), mm(20), mm(20)], name="Drill", body=False)
    dock = edit("Drill", ("hole_type", "end_condition", "cut_type", "modelled_thread", "size", "series", "start_offset"))
    if dock is not None:
        check(dock._foamcad_fields["hole_type"][0].currentText() == "Simple"
              and dock._foamcad_fields["end_condition"][0].currentText() == "Blind"
              and abs(number(dock, "depth") - 10) < 1e-6 and abs(number(dock, "tip_angle")) < 1e-6,
              "4818: Hole opens on the stored type, end, depth and flat bottom")
        put(dock, "hole_type", "Counterbore")
        check({"cut_type", "cbore_diameter"} <= shown(dock) and "modelled_thread" not in shown(dock),
              "4818: Counterbore shows its own options and the screw cut")
        put(dock, "cbore_diameter", 12.0)
        put(dock, "cbore_depth", 4.0)
        count = doc.UndoCount
        finish(dock, 48000 - math.pi * (9 * 10 + 27 * 4), "Hole", "becomes a counterbore")
        check(doc.UndoCount == count + 1, "4818: one undo step")
        dock = edit("Drill", ("cut_type",))
        check(dock is not None and dock._foamcad_fields["hole_type"][0].currentText() == "Counterbore"
              and abs(number(dock, "cbore_diameter") - 12) < 1e-6, "4818: and re-opens as one")
        put(dock, "size", "M6")
        put(dock, "cut_type", "ISO 4762")
        ok = done(doc, dock)
        cuts = [str(o.HoleCutType) for o in doc.Objects if o.TypeId == "PartDesign::Hole"]
        check(ok and any("4762" in c for c in cuts), "4818: Screw cut ISO 4762 is applied (%s)" % cuts)
    for obj in [o for o in doc.Objects]:
        obj.Visibility = False
    # Pad: 20 x 10 x 10
    sketch(doc, "PadSketch", (20, 10), V(100, 0, 0))
    result_of("CAD.PAD", profile="PadSketch", length=mm(10), name="Slab", body=False)
    dock = edit("Slab", ("length", "end_condition", "direction", "reversed", "symmetric", "taper", "thin", "length2",
                         "merge"))
    if dock is not None:
        put(dock, "length", 12.0)
        finish(dock, 2400, "Pad", "takes a new length")
        dock = edit("Slab", ("length",))
        check(abs(number(dock, "length") - 12) < 1e-6, "4818: Pad re-opens on 12")
        put(dock, "end_condition", "Two Sides")
        put(dock, "length2", 5.0)
        finish(dock, 3400, "Pad", "becomes two-sided")
    for obj in [o for o in doc.Objects]:
        obj.Visibility = False
    # Pocket: 10 x 10 x 5 out of 40 x 40 x 20
    boxed("Base", (40, 40, 20), V(200, 0, 0))
    sketch(doc, "PocketSketch", (10, 10), V(210, 10, 20))
    result_of("CAD.POCKET", base="Base", profile="PocketSketch", depth=mm(5), name="Recess", body=False)
    dock = edit("Recess", ("depth", "end_condition", "direction", "reversed", "symmetric", "taper", "thin", "depth2",
                           "scope"))
    if dock is not None:
        check(not dock._foamcad_fields["reversed"][0].isChecked(), "4818: Pocket opens cutting into the part")
        put(dock, "depth", 8.0)
        finish(dock, 31200, "Pocket", "takes a new depth")
        dock = edit("Recess", ("depth",))
        put(dock, "end_condition", "Through All")
        finish(dock, 30000, "Pocket", "goes through all")
    for obj in [o for o in doc.Objects]:
        obj.Visibility = False
    # Shell: a 30 mm cube, 2 mm walls, open at the top
    boxed("Cube", (30, 30, 30), V(300, 0, 0))
    top = int(face(doc, "Cube", "z", 30).rpartition("Face")[2])
    front = int(face(doc, "Cube", "y", 0).rpartition("Face")[2])
    result_of("CAD.SHELL", base="Cube", faces=[top], thickness=mm(2), name="Tray")
    dock = edit("Tray", ("thickness", "direction", "openings", "open_faces", "face_thickness"))
    if dock is not None:
        put(dock, "face_thickness", "%d:4" % front)
        finish(dock, 27000 - 26 * 24 * 28, "Shell", "takes a 4 mm wall on one face")
        dock = edit("Tray", ("face_thickness",))
        check("%d:4" % front in dock._foamcad_fields["face_thickness"][0].text(), "4818: Shell re-opens with that wall")
        put(dock, "face_thickness", "")
        put(dock, "openings", "None (closed skin)")
        finish(dock, 27000 - 26 ** 3, "Shell", "becomes a closed skin")
        before = doc.UndoCount
        dock = edit("Tray", ("thickness",))
        put(dock, "thickness", 3.0)
        QtTest.QTest.keyClick(dock._foamcad_fields["thickness"][0], QtCore.Qt.Key_Escape)
        wait(lambda: panel() is None, 5)
        check(doc.UndoCount == before, "4818: Esc keeps the Shell")


def run():
    Gui.activateWorkbench("FoamCADModel")
    from Gui.history_observer import install
    for part in (boundary, parameter, saved_rule, link_array, sectors, light, reedit):
        doc = App.newDocument("P37" + part.__name__.replace("_", ""))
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
print("BUG-4751 PANEL VALUES GUI: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
