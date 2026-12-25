# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 lane 3A: the pick boxes of the direct-edit and solid-feature forms, driven live (panel + viewport).

    python Distribution/gui_evidence.py --script Test/lane3a_picks_gui_check.py --json <out>

Each section drives one written P1 row through the real form, the way a user does:

* A1-16 / BUG-2339 (Pull up to, direction): the Up to box takes a picked face and Done stops the pull there; the
  Direction reference box switches the Direction choice to Reference and clearing it goes back to Face normal;
  Reverse direction pulls the face the other way. Each Done is one undo step.
* A2-04 (Hole placement): Hole with nothing selected arms; a real mouse click on the top face opens the form with
  the face in the Face box and the clicked point as the centre; Done drills there.
* A2-06 (Split Body / Split Face / Imprint): one picked body opens Split Body with the Cutter box empty; a pick
  fills it; Cutter face, Extend and (Split Body only) Keep are on the form; Done makes the pieces.
* A2-07 (re-edit a primitive): Edit feature on a Sphere opens its own form at the stored radius; Done sets the
  new radius in one undo step.
* BUG-2340 (Linear Pattern selection): a real mouse click on the body's face, then Linear Pattern, opens the form
  on that body; Done patterns it.
* A2-02 / A2-03 secondary references: Revolve axis edge, Mirror plane face, Combine 3+ tool bodies, Shell faces
  to open, Fillet kept faces, Replace Face target, Driven Pattern reference and Pocket scope bodies are each
  picked into their box while the form is open; the form's choice follows the pick and Done commits one undo step.
* A2-03 (Rib / Wrap arming): with nothing selected the tool arms; the first pick does not open it, the second
  opens the form with both boxes filled.
* A2-08 (Repair Check stepping): Next / Previous visit the problem instances, Exclude drops one, Fix this one
  and Fix all (with the excluded left alone) report.

View picks other than the two mouse clicks go through FoamGui.Selection.addSelection, the path a view click takes
into the active pick box. The section headings are printed; the record line ends the run.
"""

import importlib.util
import sys
import traceback
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtTest, QtWidgets

_THIS = Path(__file__).resolve().parent
sys.path.insert(0, str(_THIS))
sys.path.insert(0, str(_THIS.parent))
from job_wait import resolve, wait_idle  # noqa: E402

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


def _live():
    spec = importlib.util.spec_from_file_location("lane3a_live_pointer", str(_THIS / "live_pointer_drag_check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def panel(tool_id, timeout=4000):
    """The tool's own form. An armed tool also shows a card that only names what to pick (owner D14, BUG-3934 /
    BUG-4163: ``options_host.show_context_summary``); that is not its form."""
    window = FoamGui.getMainWindow()
    end = QtCore.QDateTime.currentMSecsSinceEpoch() + timeout
    while True:
        found = next((d for d in window.findChildren(QtWidgets.QDockWidget)
                      if getattr(d, "_foamcad_tool_id", "") == tool_id and d.isVisible()
                      and not getattr(d, "_foamcad_context_summary", False)), None)
        if found is not None or QtCore.QDateTime.currentMSecsSinceEpoch() > end:
            return found
        wait(50)


def close(dock):
    if dock is not None and dock.isVisible():
        dock._foamcad_close()
        wait(200)


def box_text(dock, name):
    widget = dock.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_" + name)
    return widget.text() if widget is not None else None


def pick_into(dock, name, doc, obj, sub=""):
    """Make `name` the active pick box (its Pick button), then pick `obj.sub` the way a view click does."""
    button = dock.findChild(QtWidgets.QAbstractButton, "FoamCADPickButton_" + name)
    if button is not None and not button.isChecked():
        button.click()
        wait(100)
    FoamGui.Selection.addSelection(doc.Name, obj, sub)
    wait(300)
    return box_text(dock, name)


def clear_box(dock, name):
    button = dock.findChild(QtWidgets.QAbstractButton, "FoamCADPickClear_" + name)
    if button is not None:
        button.click()
        wait(250)
    return box_text(dock, name)


def visible(dock, name):
    widget = dock._foamcad_fields[name][0]
    return widget.isVisible()


def commit(dock):
    result = resolve(dock._foamcad_apply())
    wait_idle(30.0)
    wait(400)
    return result


def ok(result):
    return result is not None and bool(getattr(result, "succeeded", False))


def message(result):
    return str(getattr(result, "message", result))[:120]


def status(dock):
    """The form's status line (why Done was refused), for a failing line."""
    label = getattr(dock, "_foamcad_status", None)
    try:
        return label.text() if label is not None else ""
    except RuntimeError:
        return "(form gone)"


def shown(dock, name):
    """The field is shown on its form (its row is not hidden); a collapsed group still counts as shown."""
    return not dock._foamcad_fields[name][0].isHidden()


def press_enter_if_waiting(tool_id, record, key):
    """A ready pick opens only the form-opening tools; the others wait for Enter (toolmode). Press it and
    record which happened."""
    from Gui import toolmode  # noqa: PLC0415

    dock = panel(tool_id, 1500)
    record[key] = "pick" if dock is not None else "Enter"
    if dock is None:
        toolmode.complete()
        dock = panel(tool_id)
    return dock


def disarm():
    from Gui import toolmode  # noqa: PLC0415

    toolmode.disarm()
    wait(200)


def make_box(doc, name, size, at=(0.0, 0.0, 0.0)):
    obj = doc.addObject("Part::Box", name)
    obj.Length, obj.Width, obj.Height = size
    obj.Placement.Base = FoamApp.Vector(*at)
    doc.recompute()
    return obj


def _in_body(obj):
    parent = obj.getParentGeoFeatureGroup()
    return parent is not None and parent.TypeId == "PartDesign::Body"


def solid_volume(doc, exclude=()):
    # BUG-2543: a Body shows its Tip's shape and the Tip is visible too: count the Body once, not its features.
    # BUG-4160: a group (the Pattern folder) shows its members' shapes; count the members, not the folder too
    return sum(o.Shape.Volume for o in doc.Objects if hasattr(o, "Shape") and o.Name not in exclude
               and o.ViewObject is not None and o.ViewObject.Visibility and o.Shape.Solids and not _in_body(o)
               and not o.isDerivedFrom("App::DocumentObjectGroup"))


def top_z(doc, exclude=()):
    zs = [o.Shape.BoundBox.ZMax for o in doc.Objects if hasattr(o, "Shape") and o.Name not in exclude
          and o.ViewObject is not None and o.ViewObject.Visibility and o.Shape.Solids]
    return round(max(zs), 4) if zs else None


def click_world(live, point):
    """A real mouse click in the 3D view at the world point; True when it selected something."""
    view = FoamGui.activeDocument().activeView()
    _gv, vp = live.viewport()
    if vp is None:
        return False
    FoamGui.Selection.clearSelection()
    pos = live.to_qt(view, vp, point)
    QtTest.QTest.mouseMove(vp, pos)
    wait(80)
    # BUG-2557: a pick uses the camera's clipping planes from the last render; after a GUI stall the camera can have
    # moved (viewTop/fitAll) with no render since, and the click went through the top face. Render now, synchronously.
    vp.repaint()
    QtTest.QTest.mouseClick(vp, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, pos)
    wait(400)
    return True


def fresh(name):
    doc = FoamApp.newDocument(name)
    FoamApp.setActiveDocument(doc.Name)
    wait(300)
    return doc


def section(title):
    print("\n%s" % title, flush=True)


def pull_up_to_and_direction(record):
    section("A1-16 / BUG-2339: Pull up to and direction")
    doc = fresh("Lane3APull")
    try:
        make_box(doc, "Block", (20.0, 20.0, 10.0))
        make_box(doc, "Roof", (40.0, 40.0, 5.0), at=(-10.0, -10.0, 30.0))
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Block", "Face6")
        FoamGui.runCommand("FoamCAD_Pull")
        dock = panel("Pull")
        if not check(dock is not None, "Pull opens on the top face"):
            return
        fields = dock._foamcad_fields
        check(all(n in fields for n in ("up_to", "up_to_offset", "direction", "direction_ref", "direction_flip")),
              "the form has Up to, Offset from face, Direction, Direction reference and Reverse direction")
        check([fields["direction"][0].itemText(i) for i in range(fields["direction"][0].count())]
              == ["Face normal", "X", "Y", "Z", "Reference"], "Direction offers Face normal, X, Y, Z, Reference")
        text = pick_into(dock, "up_to", doc, "Roof", "Face5")
        check(text == "Roof.Face5", "a picked face fills the Up to box (%r)" % text)
        undo0 = len(doc.UndoNames)
        result = commit(dock)
        check(ok(result), "Done pulls up to the face (%s)" % message(result))
        record["pull_up_to_top"] = top_z(doc, exclude=("Roof",))
        check(record["pull_up_to_top"] == 30.0, "the top face stops at the Roof underside, z = 30 (%s)"
              % record["pull_up_to_top"])
        check(len(doc.UndoNames) == undo0 + 1, "the pull up to is one undo step (%d -> %d)"
              % (undo0, len(doc.UndoNames)))
        close(panel("Pull", 200))
        doc.undo()
        wait_idle(30.0)
        wait(300)

        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Block", "Face6")
        FoamGui.runCommand("FoamCAD_Pull")
        dock = panel("Pull")
        if not check(dock is not None, "Pull opens again after undo"):
            return
        direction = dock._foamcad_fields["direction"][0]
        text = pick_into(dock, "direction_ref", doc, "Block", "Edge9")
        check(bool(text) and direction.currentText() == "Reference",
              "a picked direction reference selects Reference (%r, %s)" % (text, direction.currentText()))
        check(shown(dock, "direction_flip"), "Reverse direction is shown beside the reference (on screen: %s)"
              % visible(dock, "direction_flip"))
        text = clear_box(dock, "direction_ref")
        check(not text and direction.currentText() == "Face normal",
              "clearing the reference returns to Face normal (%r, %s)" % (text, direction.currentText()))
        clear_box(dock, "up_to")
        direction.setCurrentText("Z")
        dock._foamcad_fields["distance"][0].setValue(4.0)
        dock._foamcad_fields["direction_flip"][0].setChecked(True)
        wait(200)
        result = commit(dock)
        check(ok(result), "Done pulls along -Z with Reverse direction (%s)" % message(result))
        record["pull_reverse_top"] = top_z(doc, exclude=("Roof",))
        check(record["pull_reverse_top"] == 6.0, "Reverse direction pulls the top face down 4 mm, z = 6 (%s)"
              % record["pull_reverse_top"])
        close(panel("Pull", 200))
    finally:
        FoamApp.closeDocument(doc.Name)
        wait(200)


def hole_placement(live, record):
    section("A2-04: Hole placement by a view click")
    doc = fresh("Lane3AHole")
    try:
        make_box(doc, "Block", (40.0, 30.0, 10.0))
        view = FoamGui.activeDocument().activeView()
        view.viewTop()
        view.fitAll()
        wait(400)
        before = solid_volume(doc)
        FoamGui.Selection.clearSelection()
        FoamGui.runCommand("FoamCAD_Hole")
        wait(300)
        check(panel("Hole", 300) is None, "Hole with nothing selected arms instead of opening an empty form")
        click_world(live, (10.0, 10.0, 10.0))
        dock = press_enter_if_waiting("Hole", record, "hole_opened_on")
        if not check(dock is not None, "a click on the top face opens the Hole form (on %s)"
                     % record["hole_opened_on"]):
            return
        check(box_text(dock, "face") == "Block.Face6", "the Face box holds the clicked face (%r)"
              % box_text(dock, "face"))
        values = dock._foamcad_values()
        position = values.get("position")
        record["hole_position"] = position
        near = position is not None and abs(position[0] - 10.0) < 1.5 and abs(position[1] - 10.0) < 1.5
        check(values.get("centre") == "Picked point" and near,
              "the centre is the clicked point near (10, 10) (%s, %s)" % (values.get("centre"), position))
        sizes = dock._foamcad_fields["size"][0]
        check(sizes.count() > 3, "Standard size lists the standard's sizes (%d)" % sizes.count())
        undo0 = len(doc.UndoNames)
        result = commit(dock)
        check(ok(result), "Done drills the hole (%s)" % message(result))
        after = solid_volume(doc)
        record["hole_volume"] = (round(before, 3), round(after, 3))
        check(after < before - 1.0, "the solid lost the hole's volume (%.1f -> %.1f)" % (before, after))
        check(len(doc.UndoNames) == undo0 + 1, "the hole is one undo step")
        close(panel("Hole", 200))
    finally:
        disarm()
        FoamApp.closeDocument(doc.Name)
        wait(200)


def stale_camera_pick(live, record):
    section("BUG-2567: a click right after a camera change, with no render since, picks the face in front")
    doc = fresh("Lane3AStale")
    try:
        make_box(doc, "Block", (40.0, 30.0, 10.0))
        view = FoamGui.activeDocument().activeView()
        view.viewTop()
        view.fitAll()
        wait(600)
        _gv, vp = live.viewport()
        if not check(vp is not None, "the 3D view has a viewport"):
            return
        pos = live.to_qt(view, vp, (10.0, 10.0, 10.0))
        x, y = view.getPointOnScreen(10.0, 10.0, 10.0)
        FoamGui.Selection.clearSelection()
        # The camera moves inside the box along the view axis (as a GUI stall after viewTop/fitAll left it) and no
        # render runs before the pick: no wait, no repaint, so the near/far planes are the last render's.
        view.getCameraNode().position.setValue(20.0, 15.0, 6.0)
        infos = view.getObjectsInfo((int(round(x)), int(round(y)))) or []
        first = infos[0].get("Component") if infos else None
        record["stale_first_pick"] = first
        QtTest.QTest.mouseMove(vp, pos)
        QtTest.QTest.mouseClick(vp, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, pos)
        wait(400)
        picked = [(s.ObjectName, list(s.SubElementNames)) for s in FoamGui.Selection.getSelectionEx("", 0)]
        record["stale_click"] = picked
        check(first == "Face6", "getObjectsInfo at the top face returns Face6 first (%s)" % first)
        check(picked == [("Block", ["Face6"])], "the click selects Block.Face6 (%s)" % picked)
    finally:
        FoamGui.Selection.clearSelection()
        FoamApp.closeDocument(doc.Name)
        wait(200)


def split_picks(record):
    section("A2-06: Split Body / Split Face / Imprint pick boxes")
    for command, tool_id in (("FoamCAD_DirectSplitBody", "Split"), ("FoamCAD_DirectSplitFace", "Split"),
                             ("FoamCAD_DirectImprint", "Split")):
        doc = fresh("Lane3A" + command.split("_")[1])
        try:
            make_box(doc, "Block", (20.0, 20.0, 10.0))
            make_box(doc, "Cutter", (2.0, 40.0, 40.0), at=(9.0, -10.0, -10.0))
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(doc.Name, "Block")
            faces_before = len(doc.getObject("Block").Shape.Faces)
            FoamGui.runCommand(command)
            dock = panel(tool_id)
            if not check(dock is not None, "%s opens with one body picked" % command):
                continue
            fields = dock._foamcad_fields
            check(box_text(dock, "base") == "Block" and not box_text(dock, "tool"),
                  "%s: the Body box holds Block and the Cutter box waits (%r, %r)"
                  % (command, box_text(dock, "base"), box_text(dock, "tool")))
            wanted = {"extend", "keep"} if command == "FoamCAD_DirectSplitBody" else {"extend"}
            check(wanted <= set(fields) and ("keep" in fields) == (command == "FoamCAD_DirectSplitBody"),
                  "%s: Extend%s on the form" % (command, " and Keep" if command == "FoamCAD_DirectSplitBody" else ""))
            text = pick_into(dock, "tool", doc, "Cutter")
            check(text == "Cutter", "%s: a pick fills the Cutter box (%r)" % (command, text))
            undo0 = len(doc.UndoNames)
            result = commit(dock)
            check(ok(result), "%s: Done commits (%s)" % (command, message(result)))
            check(len(doc.UndoNames) == undo0 + 1, "%s: one undo step" % command)
            if command == "FoamCAD_DirectSplitBody":
                solids = sum(len(o.Shape.Solids) for o in doc.Objects if o.Name not in ("Block", "Cutter")
                             and hasattr(o, "Shape") and o.ViewObject.Visibility)
                record["split_body_solids"] = solids
                check(solids >= 2, "Split Body made the pieces (%d solids)" % solids)
            else:
                shown = [o for o in doc.Objects if hasattr(o, "Shape") and o.Name != "Cutter"
                         and o.ViewObject.Visibility and o.Shape.Solids]
                faces = max((len(o.Shape.Faces) for o in shown), default=0)
                record[command] = (faces_before, faces)
                check(faces > faces_before, "%s: the body has more faces (%d -> %d)" % (command, faces_before, faces))
            close(panel(tool_id, 200))
        finally:
            FoamApp.closeDocument(doc.Name)
            wait(200)


def primitive_re_edit(record):
    section("A2-07 / A2-22: re-edit a primitive in its own form")
    doc = fresh("Lane3APrimitive")
    try:
        FoamGui.Selection.clearSelection()
        FoamGui.runCommand("FoamCAD_CreateSphere")
        dock = panel("Sphere")
        if not check(dock is not None, "Sphere opens its form"):
            return
        result = commit(dock)
        check(ok(result), "Done creates the sphere (%s)" % message(result))
        close(panel("Sphere", 200))
        sphere = next((o for o in doc.Objects if o.TypeId == "Part::Sphere"), None)
        if not check(sphere is not None, "a Part::Sphere is in the document"):
            return
        radius0 = float(sphere.Radius.Value)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, sphere.Name)
        from Gui import viewport_menu  # noqa: PLC0415

        viewport_menu.activate("@edit_feature")
        dock = panel("FeatureEdit")
        if not check(dock is not None, "Edit feature opens the sphere's form"):
            return
        radius = dock._foamcad_fields["radius"][0]
        check(abs(radius.value() - radius0) < 1e-6, "the form opens at the stored radius (%s)" % radius.value())
        radius.setValue(radius0 + 3.0)
        wait(200)
        undo0 = len(doc.UndoNames)
        result = commit(dock)
        check(ok(result), "Done applies the edit (%s)" % message(result))
        record["sphere_radius"] = (radius0, float(sphere.Radius.Value))
        check(abs(float(sphere.Radius.Value) - (radius0 + 3.0)) < 1e-6, "the sphere has the new radius (%s)"
              % sphere.Radius.Value)
        check(len(doc.UndoNames) == undo0 + 1, "the edit is one undo step")
        close(panel("FeatureEdit", 200))
    finally:
        FoamApp.closeDocument(doc.Name)
        wait(200)


def linear_pattern_selection(live, record):
    section("BUG-2340: Linear Pattern on a body picked in the view")
    doc = fresh("Lane3APattern")
    try:
        make_box(doc, "Block", (10.0, 10.0, 10.0))
        view = FoamGui.activeDocument().activeView()
        view.viewTop()
        view.fitAll()
        wait(400)
        click_world(live, (5.0, 5.0, 10.0))
        picked = [(e.ObjectName, tuple(e.SubElementNames)) for e in FoamGui.Selection.getSelectionEx()]
        check(picked and picked[0][0] == "Block", "a mouse click picks the body's face (%s)" % picked)
        FoamGui.runCommand("FoamCAD_PatternLinear")
        dock = panel("Pattern")
        if not check(dock is not None, "Linear Pattern opens on the picked body"):
            return
        dock._foamcad_fields["count"][0].setValue(3)
        wait(200)
        undo0 = len(doc.UndoNames)
        result = commit(dock)
        check(ok(result), "Done patterns the body (%s)" % message(result))
        volume = solid_volume(doc)
        record["pattern_volume"] = round(volume, 3)
        check(abs(volume - 3000.0) < 1.0, "three instances, 3000 mm3 (%.1f)" % volume)
        check(len(doc.UndoNames) == undo0 + 1, "the pattern is one undo step")
        close(panel("Pattern", 200))
    finally:
        FoamApp.closeDocument(doc.Name)
        wait(200)


def one_undo(doc, undo0, text):
    return check(len(doc.UndoNames) == undo0 + 1, "%s is one undo step (%d -> %d)" % (text, undo0, len(doc.UndoNames)))


def choice(dock, name):
    return dock._foamcad_fields[name][0].currentText()


def set_choice(dock, name, text):
    widget = dock._foamcad_fields[name][0]
    widget.setCurrentIndex(widget.findText(text))
    wait(200)


def revolve_axis_pick(record):
    section("A2-02: Revolve about a picked edge")
    import Part  # noqa: PLC0415

    doc = fresh("Lane3ARevolve")
    try:
        make_box(doc, "AxisBar", (2.0, 2.0, 30.0), at=(-1.0, -1.0, 0.0))
        profile = doc.addObject("Sketcher::SketchObject", "RevolveSk")
        profile.Placement = FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), 90))
        corners = [(10, 0), (20, 0), (20, 10), (10, 10)]
        for i in range(4):
            a, b = corners[i], corners[(i + 1) % 4]
            profile.addGeometry(Part.LineSegment(FoamApp.Vector(a[0], a[1], 0), FoamApp.Vector(b[0], b[1], 0)), False)
        doc.recompute()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "RevolveSk")
        FoamGui.runCommand("FoamCAD_Revolve")
        dock = panel("Revolve")
        if not check(dock is not None, "Revolve opens on the profile"):
            return
        text = pick_into(dock, "axis_ref", doc, "AxisBar", "Edge1")
        check(text == "AxisBar.Edge1" and choice(dock, "axis") == "Picked edge",
              "a picked edge fills Axis edge and Axis follows to Picked edge (%r, %s)" % (text, choice(dock, "axis")))
        undo0 = len(doc.UndoNames)
        result = commit(dock)
        check(ok(result), "Done revolves about the picked edge (%s)" % message(result))
        one_undo(doc, undo0, "the revolve")
        close(panel("Revolve", 200))
    finally:
        FoamApp.closeDocument(doc.Name)
        wait(200)


def mirror_plane_pick(record):
    section("A2-02: Mirror about a picked face")
    doc = fresh("Lane3AMirror")
    try:
        make_box(doc, "Block", (10.0, 10.0, 10.0))
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Block")
        FoamGui.runCommand("FoamCAD_Mirror")
        dock = panel("Mirror")
        if not check(dock is not None, "Mirror opens on the body"):
            return
        text = pick_into(dock, "plane_ref", doc, "Block", "Face2")
        check(text == "Block.Face2" and choice(dock, "plane") == "Picked face",
              "a picked face fills Plane face and the plane follows to Picked face (%r, %s)"
              % (text, choice(dock, "plane")))
        undo0 = len(doc.UndoNames)
        result = commit(dock)
        check(ok(result), "Done mirrors about x = 10 (%s)" % message(result))
        xs = [o.Shape.BoundBox.XMax for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids
              and o.ViewObject is not None and o.ViewObject.Visibility]
        record["mirror_xmax"] = round(max(xs), 4) if xs else None
        check(record["mirror_xmax"] == 20.0, "the mirror image reaches x = 20 (%s)" % record["mirror_xmax"])
        one_undo(doc, undo0, "the mirror")
        close(panel("Mirror", 200))
    finally:
        FoamApp.closeDocument(doc.Name)
        wait(200)


def combine_tools_pick(record):
    section("A2-02: Combine 3+ tool bodies box")
    doc = fresh("Lane3ACombine")
    try:
        make_box(doc, "A", (10.0, 10.0, 10.0))
        for name, x in (("B", 8.0), ("C", 16.0), ("D", 24.0)):
            make_box(doc, name, (10.0, 10.0, 10.0), at=(x, 0.0, 0.0))
        FoamGui.Selection.clearSelection()
        for name in ("A", "B", "C"):
            FoamGui.Selection.addSelection(doc.Name, name)
        FoamGui.runCommand("FoamCAD_DirectCombineMerge")
        dock = panel("Combine")
        if not check(dock is not None, "Combine opens on three bodies"):
            return
        check(box_text(dock, "tools") == "B, C", "the Tool bodies box lists B, C (%r)" % box_text(dock, "tools"))
        text = pick_into(dock, "tools", doc, "D")
        check(text == "B, C, D", "a picked body joins the Tool bodies box (%r)" % text)
        undo0 = len(doc.UndoNames)
        result = commit(dock)
        check(ok(result), "Done merges the four bodies (%s)" % message(result))
        volume = solid_volume(doc)
        record["combine_volume"] = round(volume, 3)
        check(abs(volume - 3400.0) < 1.0, "one body of 34 x 10 x 10 = 3400 mm3 (%.1f)" % volume)
        one_undo(doc, undo0, "the merge")
        close(panel("Combine", 200))
    finally:
        FoamApp.closeDocument(doc.Name)
        wait(200)


def shell_open_faces_pick(record):
    section("A2-03: Shell faces to open")
    doc = fresh("Lane3AShell")
    try:
        make_box(doc, "Block", (20.0, 20.0, 10.0))
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Block")
        FoamGui.runCommand("FoamCAD_Shell")
        dock = panel("Shell")
        if not check(dock is not None, "Shell opens on the body"):
            return
        check(choice(dock, "openings") == "None (closed skin)", "a body alone opens as a closed skin")
        set_choice(dock, "openings", "Selected faces")
        text = pick_into(dock, "open_faces", doc, "Block", "Face6")
        check(text == "Block.Face6", "a picked face fills Faces to open (%r)" % text)
        dock._foamcad_fields["thickness"][0].setValue(2.0)
        undo0 = len(doc.UndoNames)
        result = commit(dock)
        check(ok(result), "Done shells with the top open (%s)" % message(result))
        volume = solid_volume(doc)
        record["shell_volume"] = round(volume, 3)
        check(abs(volume - (4000.0 - 16.0 * 16.0 * 8.0)) < 1.0, "an open box with 2 mm walls, 1952 mm3 (%.1f)"
              % volume)
        one_undo(doc, undo0, "the shell")
        close(panel("Shell", 200))
    finally:
        FoamApp.closeDocument(doc.Name)
        wait(200)


def fillet_keep_pick(record):
    section("A2-03: Fillet kept faces and hold line boxes")
    doc = fresh("Lane3AFillet")
    try:
        make_box(doc, "Block", (20.0, 20.0, 10.0))
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Block", "Edge1")
        FoamGui.runCommand("FoamCAD_Fillet")
        dock = panel("Fillet")
        if not check(dock is not None, "Fillet opens on an edge"):
            return
        fields = dock._foamcad_fields
        check("keep_features" in fields and "hold_line" in fields, "Kept faces and Hold line are on the form")
        text = pick_into(dock, "keep_features", doc, "Block", "Face1")
        check(text == "Block.Face1", "a picked face fills Kept faces (%r)" % text)
        check(not clear_box(dock, "keep_features"), "clearing Kept faces empties it")
        fields["radius"][0].setValue(2.0)
        undo0 = len(doc.UndoNames)
        result = commit(dock)
        check(ok(result), "Done rounds the edge (%s | status %r)" % (message(result), status(dock)))
        one_undo(doc, undo0, "the fillet")
        close(panel("Fillet", 200))
    finally:
        FoamApp.closeDocument(doc.Name)
        wait(200)


def replace_target_pick(record):
    section("A2-03: Replace Face target box")
    doc = fresh("Lane3AReplace")
    try:
        make_box(doc, "Block", (20.0, 20.0, 10.0))
        make_box(doc, "Ceiling", (30.0, 30.0, 2.0), at=(-5.0, -5.0, 15.0))
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Block", "Face6")
        FoamGui.runCommand("FoamCAD_DirectReplaceFace")
        dock = panel("Pull")
        if not check(dock is not None, "Replace Face opens on the top face"):
            return
        # BUG-4160: the Target face box shows only in Target face mode, as a user would choose it
        set_choice(dock, "mode", "Target face")
        text = pick_into(dock, "target_ref", doc, "Ceiling", "Face5")
        check(text == "Ceiling.Face5", "a picked face fills the target box (%r)" % text)
        undo0 = len(doc.UndoNames)
        result = commit(dock)
        check(ok(result), "Done replaces the top face (%s)" % message(result))
        record["replace_top"] = top_z(doc, exclude=("Ceiling",))
        check(record["replace_top"] == 15.0, "the top face moves to the target, z = 15 (%s)" % record["replace_top"])
        one_undo(doc, undo0, "the replace")
        close(panel("Pull", 200))
    finally:
        FoamApp.closeDocument(doc.Name)
        wait(200)


def driven_reference_pick(record):
    section("A2-03: Driven Pattern reference box")
    doc = fresh("Lane3ADriven")
    try:
        make_box(doc, "Block", (4.0, 4.0, 4.0))
        make_box(doc, "Rail", (100.0, 1.0, 1.0), at=(0.0, 20.0, 0.0))
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Block")
        FoamGui.runCommand("FoamCAD_PatternDriven")
        dock = panel("Pattern")
        if not check(dock is not None, "Driven Pattern opens on the body"):
            return
        set_choice(dock, "driver", "Along curve")
        text = pick_into(dock, "reference", doc, "Rail", "Edge9")
        check(text == "Rail.Edge9", "a picked edge fills Driver reference (%r)" % text)
        dock._foamcad_fields["count"][0].setValue(3)
        undo0 = len(doc.UndoNames)
        result = commit(dock)
        check(ok(result), "Done patterns along the edge (%s)" % message(result))
        one_undo(doc, undo0, "the pattern")
        close(panel("Pattern", 200))
    finally:
        FoamApp.closeDocument(doc.Name)
        wait(200)


def pocket_scope_pick(record):
    section("A2-03: Pocket scope bodies")
    from foamcad.facade import Quantity  # noqa: PLC0415
    from Gui.commands import invoke  # noqa: PLC0415

    def mm(value):
        return Quantity(float(value), "mm")

    doc = fresh("Lane3APocket")
    try:
        plate_sk = resolve(invoke("CAD.SKETCH.CONSTRAIN", name="PlateSk", width=mm(40), height=mm(40),
                                  plane="XY")).created[0].identifier
        resolve(invoke("CAD.PAD", profile=plate_sk, length=mm(10), name="Plate"))
        wait_idle(30.0)  # build 2 live: the next invoke, sent while the pad still ran, returned None
        make_box(doc, "Other", (10.0, 10.0, 10.0), at=(-5.0, -5.0, 10.0))
        cut_sk = resolve(invoke("CAD.SKETCH.CONSTRAIN", name="CutSk", width=mm(10), height=mm(10), plane="XY",
                                position=(mm(0), mm(0), mm(20)))).created[0].identifier
        wait_idle(30.0)
        plate = next((o for o in doc.Objects if o.Label == "Plate"), None)
        if not check(plate is not None, "the plate is padded"):
            return
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, plate.Name)
        FoamGui.Selection.addSelection(doc.Name, cut_sk)
        FoamGui.runCommand("FoamCAD_Pocket")
        dock = panel("Pocket")
        if not check(dock is not None, "Pocket opens on the plate and the sketch"):
            return
        set_choice(dock, "scope", "Picked bodies")
        check(visible(dock, "scope_bodies"), "Picked bodies shows the Scope bodies box")
        text = pick_into(dock, "scope_bodies", doc, "Other")
        check(text == "Other", "a picked body fills Scope bodies (%r)" % text)
        set_choice(dock, "end_condition", "Through All")
        undo0 = len(doc.UndoNames)
        result = commit(dock)
        check(ok(result), "Done cuts the picked body (%s) %s" % (message(result), "" if ok(result) else status(dock)))
        one_undo(doc, undo0, "the pocket")
        close(panel("Pocket", 200))
    finally:
        FoamApp.closeDocument(doc.Name)
        wait(200)


def two_pick_arming(record):
    section("A2-03: Rib and Wrap arm for two picks")
    import Part  # noqa: PLC0415

    V = FoamApp.Vector
    doc = fresh("Lane3ARib")
    try:
        outline = [V(0, 0, 0), V(0, 60, 0), V(0, 60, 10), V(0, 10, 10), V(0, 10, 60), V(0, 0, 60), V(0, 0, 0)]
        bracket = doc.addObject("Part::Feature", "Bracket")
        bracket.Shape = Part.Face(Part.makePolygon(outline)).extrude(V(100, 0, 0))
        sketch = doc.addObject("Sketcher::SketchObject", "RibSk")
        sketch.Placement = FoamApp.Placement(V(50, 0, 0), FoamApp.Rotation(V(1, 1, 1), 120))
        sketch.addGeometry(Part.LineSegment(V(40, 10, 0), V(10, 40, 0)), False)
        doc.recompute()
        FoamGui.Selection.clearSelection()
        FoamGui.runCommand("FoamCAD_Rib")
        wait(300)
        check(panel("Rib", 300) is None, "Rib with nothing selected arms")
        FoamGui.Selection.addSelection(doc.Name, "Bracket")
        wait(300)
        check(panel("Rib", 300) is None, "the first pick (the solid) does not open the form yet")
        FoamGui.Selection.addSelection(doc.Name, "RibSk")
        dock = press_enter_if_waiting("Rib", record, "rib_opened_on")
        if check(dock is not None, "the second pick (the profile) opens Rib (on %s)" % record["rib_opened_on"]):
            check(box_text(dock, "base") == "Bracket" and box_text(dock, "profile") == "RibSk",
                  "both boxes hold the picks (%r, %r)" % (box_text(dock, "base"), box_text(dock, "profile")))
            close(dock)
    finally:
        disarm()
        FoamApp.closeDocument(doc.Name)
        wait(200)

    doc = fresh("Lane3AWrap")
    try:
        rod = doc.addObject("Part::Cylinder", "Rod")
        rod.Radius, rod.Height = 10.0, 30.0
        patch = doc.addObject("Sketcher::SketchObject", "Patch")
        patch.Placement = FoamApp.Placement(V(0, -30, 0), FoamApp.Rotation(V(1, 0, 0), 90))
        pts = [(-3, 5), (3, 5), (3, 15), (-3, 15)]
        for i in range(4):
            a, b = pts[i], pts[(i + 1) % 4]
            patch.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)), False)
        doc.recompute()
        side = next("Face%d" % (i + 1) for i, f in enumerate(rod.Shape.Faces) if "Cylinder" in str(f.Surface))
        FoamGui.Selection.clearSelection()
        FoamGui.runCommand("FoamCAD_Wrap")
        wait(300)
        check(panel("Wrap", 300) is None, "Wrap with nothing selected arms")
        FoamGui.Selection.addSelection(doc.Name, "Rod", side)
        wait(300)
        check(panel("Wrap", 300) is None, "the first pick (the face) does not open the form yet")
        FoamGui.Selection.addSelection(doc.Name, "Patch")
        dock = press_enter_if_waiting("Wrap", record, "wrap_opened_on")
        if check(dock is not None, "the second pick (the sketch) opens Wrap (on %s)" % record["wrap_opened_on"]):
            check(box_text(dock, "face") == "Rod." + side and box_text(dock, "sketch") == "Patch",
                  "both boxes hold the picks (%r, %r)" % (box_text(dock, "face"), box_text(dock, "sketch")))
            close(dock)
    finally:
        disarm()
        FoamApp.closeDocument(doc.Name)
        wait(200)


def repair_check_stepping(record):
    section("A2-08: Repair Check steps through the problems")
    import Part  # noqa: PLC0415

    V = FoamApp.Vector
    doc = fresh("Lane3ARepair")
    try:
        # a 0.5 x 0.4 mm notch in one side: short edges the Check lists at a 1 mm minimum feature
        outline = [V(0, 0, 0), V(20, 0, 0), V(20, 10, 0), V(10.5, 10, 0), V(10.5, 10.4, 0), V(10, 10.4, 0),
                   V(10, 10, 0), V(0, 10, 0), V(0, 0, 0)]
        notched = doc.addObject("Part::Feature", "Notched")
        notched.Shape = Part.Face(Part.makePolygon(outline)).extrude(V(0, 0, 5))
        doc.recompute()
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Notched")
        FoamGui.runCommand("FoamCAD_RepairCheck")
        wait_idle(30.0)
        wait(400)
        window = FoamGui.getMainWindow()
        dock = next((d for d in window.findChildren(QtWidgets.QDockWidget)
                     if d.findChild(QtWidgets.QPushButton, "FoamCADRepairNext") is not None), None)
        if not check(dock is not None, "Check opens its dock"):
            return
        dock._foamcad_min_feature.setValue(1.0)
        dock._foamcad_min_feature.editingFinished.emit()
        wait_idle(30.0)
        wait(400)
        count = len(dock._foamcad_instances)
        record["repair_instances"] = count
        if not check(count >= 2, "the Check lists at least two problem instances (%d)" % count):
            return

        def picked():
            return [(e.ObjectName, tuple(e.SubElementNames)) for e in FoamGui.Selection.getSelectionEx()]

        following = dock.findChild(QtWidgets.QPushButton, "FoamCADRepairNext")
        previous = dock.findChild(QtWidgets.QPushButton, "FoamCADRepairPrevious")
        following.click()
        wait(200)
        first = picked()
        following.click()
        wait(200)
        second = picked()
        check(first and second and first != second, "Next selects each instance in turn (%s, %s)" % (first, second))
        previous.click()
        wait(200)
        check(picked() == first, "Previous goes back to the first (%s)" % picked())
        dock.findChild(QtWidgets.QPushButton, "FoamCADRepairExclude").click()
        wait(200)
        check(len(dock._foamcad_instances) == count - 1, "Exclude drops the current instance (%d -> %d)"
              % (count, len(dock._foamcad_instances)))
        # Fix this one: PREP.FIX `instances`; a stage that cannot be limited says it works on the whole body
        following.click()
        wait(200)
        dock.findChild(QtWidgets.QPushButton, "FoamCADRepairFixOne").click()
        wait_idle(60.0)
        wait(600)
        status = dock._foamcad_status.text()
        record["repair_fix_one"] = status[:120]
        check(status.startswith(("fixed", "refused: ")), "Fix this one reports its outcome (%s)" % status[:100])
        # Fix all leaves the excluded problems alone (PREP.FIX `exclude`)
        dock._foamcad_fix_all.click()
        wait_idle(60.0)
        wait(600)
        status = dock._foamcad_status.text()
        record["repair_status"] = status[:120]
        check(status.startswith(("fixed", "refused")), "Fix all reports its outcome (%s)" % status[:100])
    finally:
        FoamApp.closeDocument(doc.Name)
        wait(200)


def main():
    live = _live()
    window = FoamGui.getMainWindow()
    window.resize(1600, 1000)
    wait(400)
    record = {}
    for step in (lambda: pull_up_to_and_direction(record), lambda: hole_placement(live, record),
                 lambda: stale_camera_pick(live, record),
                 lambda: split_picks(record), lambda: primitive_re_edit(record),
                 lambda: linear_pattern_selection(live, record), lambda: revolve_axis_pick(record),
                 lambda: mirror_plane_pick(record), lambda: combine_tools_pick(record),
                 lambda: shell_open_faces_pick(record), lambda: fillet_keep_pick(record),
                 lambda: replace_target_pick(record), lambda: driven_reference_pick(record),
                 lambda: pocket_scope_pick(record), lambda: two_pick_arming(record),
                 lambda: repair_check_stepping(record)):
        try:
            step()
        except Exception:  # noqa: BLE001 - one broken section must not hide the others
            traceback.print_exc()
            check(False, "the section ran without an exception")
    print("\n  record: %s" % record, flush=True)
    print("LANE 3A PICKS GUI: %d pass, %d fail" % (_passes[0], len(_failures)), flush=True)
    return 1 if _failures else 0


if __name__ in ("__main__", "lane3a_picks_gui_check") or globals().get("__spec__") is None:
    raise SystemExit(main())
