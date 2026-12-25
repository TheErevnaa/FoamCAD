# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the Revolve panel's axis point and direction (BUG-2480), live Qt.

A 10 x 10 rectangle sketch on the XZ plane at x 40..50 is selected and Revolve is opened from the ribbon. The
Axis choice offers X / Y / Z / Direction / Picked edge / the sketch's axes; with Z the Axis point (x, y, z and
a pick) shows and the Axis edge and Axis direction hide; the axis is drawn in the view through the point.
Axis point (30, 0, 0) previews (PLANNED) and commits nothing; Esc closes and leaves the model and the undo
stack alone and takes the drawn axis away. Reopened, Enter commits one undo step: a Body whose solid is the
analytic 2 pi 15 100 mm3, about the datum line RevolutionAxis through (30, 0, 0). Direction shows the Axis
direction field and previews; an Axis point inside the profile is refused naming the axis.

Picks in the Axis edge box (Picked edge): a datum line (its view element "Line"), a straight edge of another
object and a sketch line each land in the box, draw the axis and commit a revolve about that line (its
ReferenceAxis, the analytic volume), one undo step each.

A Body moved and turned: the axis drawn for Z through (30, 0, 0) lies on the committed datum line in the world
(both end points of the drawn segment on it, the same direction), and the solid turns about it.

BUG-2485: in a second moved, turned Body, Pick on the Axis point and a vertex of an object outside it at the
world point W: the field shows W in the Body's coordinates, the drawn axis passes through W, and the committed
datum line passes through W in the world.

Judged by [PASS]/[FAIL] lines; the session record is the result.
"""
from job_wait import preview_result, wait_idle  # noqa: E402
import math
import sys
import time
import traceback
from pathlib import Path

TORUS = 2 * math.pi * 15.0 * 100.0


def main():
    import FoamApp
    import FoamGui
    import Part
    import Sketcher  # noqa: F401 - registers Sketcher::SketchObject
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    V = FoamApp.Vector
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.6):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)
        wait_idle()

    def wait_for(condition, seconds):
        end = time.time() + seconds
        while time.time() < end:
            if condition():
                return True
            app.processEvents()
            time.sleep(0.05)
        return condition()

    def find_dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def dock_open():
        d = find_dock()
        return d is not None and d.isVisible()

    def shown(dock, fields, name):
        return fields[name][0].isVisibleTo(dock.widget())

    def set_point(fields, x, y=0.0, z=0.0):
        for spin, value in zip(fields["axis_point"][0]._foamcad_parts, (x, y, z)):
            spin.setValue(value)

    def open_revolve(doc, axis="Z", x=30.0, profile="Prof"):
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.getObject(profile))
        settle(0.5)
        button = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Revolve")
        check("the Revolve ribbon button exists and is enabled", button is not None and button.isEnabled())
        button.click()
        settle()
        dock = find_dock()
        check("the Options dock opens", dock is not None and dock.isVisible())
        fields = dock._foamcad_fields
        fields["axis"][0].setCurrentText(axis)
        set_point(fields, x)
        settle(0.5)
        return dock, fields

    def close_dock():
        d = find_dock()
        if d is not None and d.isVisible() and hasattr(d, "_foamcad_close"):
            d._foamcad_close()
        settle(0.5)

    def drawn_segment(dock):
        """The world end points of the axis the form draws (the overlay line's SoCoordinate3)."""
        overlay = getattr(dock, "_foamcad_axis_overlay", None)
        if overlay is None or overlay.empty:
            return None
        coords = overlay._nodes[-1][1].getChild(5)
        return [V(*p.getValue()) for p in coords.point.getValues()]

    def off_line(p, base, direction):
        offset = p - base
        return (offset - direction * offset.dot(direction)).Length

    def bodies():
        return {o.Name for o in doc.Objects if o.TypeId == "PartDesign::Body"}

    doc = FoamApp.newDocument("RevolveAxisBaseGUI")
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.setActiveDocument(doc.Name)
    try:
        sketch = doc.addObject("Sketcher::SketchObject", "Prof")
        sketch.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(1, 0, 0), 90))  # the XZ plane
        corners = [(40, 0), (50, 0), (50, 10), (40, 10)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            sketch.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)), False)
        doc.recompute()
        FoamGui.activeDocument().activeView().viewAxonometric()
        FoamGui.activeDocument().activeView().fitAll()
        settle()

        dock, fields = open_revolve(doc)
        choices = [fields["axis"][0].itemText(i) for i in range(fields["axis"][0].count())]
        check("the Axis choice offers X, Y, Z, Direction and Picked edge (%s)" % choices,
              all(c in choices for c in ("X", "Y", "Z", "Direction", "Picked edge")))
        check("with Z the Axis point shows; Axis edge and Axis direction hide",
              shown(dock, fields, "axis_point") and not shown(dock, fields, "axis_ref")
              and not shown(dock, fields, "axis_direction"))
        overlay = getattr(dock, "_foamcad_axis_overlay", None)
        check("the axis is drawn in the view", overlay is not None and not overlay.empty)
        objects, undo_before = len(doc.Objects), len(doc.UndoNames)
        result = preview_result(dock)
        check("Z through (30, 0, 0) previews (%s)" % (getattr(result, "message", None) if result is not None else None),
              result is not None and str(result.status.value) == "PLANNED")
        check("the preview commits nothing", len(doc.Objects) == objects and len(doc.UndoNames) == undo_before)
        set_point(fields, 45.0)
        settle(0.3)
        result = preview_result(dock)
        message = str(getattr(result, "message", "") or "")
        check("an Axis point inside the profile is refused naming the axis (%s)" % message[:160],
              result is not None and str(result.status.value) != "PLANNED"
              and "crosses its revolve axis" in message and "Z axis" in message)
        set_point(fields, 30.0)
        settle(0.3)
        field = fields["axis_point"][0]._foamcad_parts[0]
        field.setFocus()
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Escape)
        settle(0.8)
        if dock_open():
            QtTest.QTest.keyClick(field, QtCore.Qt.Key_Escape)
            settle(0.8)
        check("Esc closes the tool", not dock_open())
        check("Esc leaves the model and undo stack alone",
              len(doc.Objects) == objects and len(doc.UndoNames) == undo_before)
        check("closing takes the drawn axis away", overlay is None or overlay.empty)

        dock, fields = open_revolve(doc)
        field = fields["axis_point"][0]._foamcad_parts[0]
        field.setFocus()
        settle(0.3)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        wait_for(lambda: doc.getObject("Revolution") is not None, 120)
        settle(1.0)
        feature = doc.getObject("Revolution")
        line = doc.getObject("RevolutionAxis")
        body = next((o for o in doc.Objects if o.TypeId == "PartDesign::Body"), None)
        # OD-1 (owner 2026-12-19, replaces D14's ticked default): one click on the ribbon is one use
        check("Enter commits and the tool closes (one click is one use, OD-1)", feature is not None and not dock_open())
        check("one undo step (%d -> %d)" % (undo_before, len(doc.UndoNames)), len(doc.UndoNames) == undo_before + 1)
        volume = body.Shape.Volume if body is not None and body.Shape.Solids else float("nan")
        check("one valid solid of the analytic volume (%.4f vs %.4f)" % (volume, TORUS),
              body is not None and body.Shape.isValid() and abs(volume - TORUS) <= 1e-6 * TORUS)
        check("about the datum line RevolutionAxis through (30, 0, 0) (%s)"
              % (line.Placement.Base if line is not None else None),
              line is not None and (line.Placement.Base - V(30, 0, 0)).Length < 1e-9)
        doc.undo()
        doc.recompute()
        check("one undo removes it", doc.getObject("Revolution") is None)

        dock, fields = open_revolve(doc, axis="Direction")
        check("Direction shows the Axis direction and the Axis point",
              shown(dock, fields, "axis_direction") and shown(dock, fields, "axis_point"))
        fields["axis_direction"][0]._foamcad_combo.setCurrentText("+Z")
        settle(0.3)
        result = preview_result(dock)
        check("a Direction +Z through (30, 0, 0) previews (%s)"
              % (getattr(result, "message", None) if result is not None else None),
              result is not None and str(result.status.value) == "PLANNED")
        close_dock()

        # Picks in the Axis edge box: a datum line, a straight edge of another object, a sketch line.
        datum_body = doc.addObject("PartDesign::Body", "DatumBody")
        datum = doc.addObject("PartDesign::Line", "DL")
        datum_body.addObject(datum)
        datum.MapMode = "Deactivated"
        datum.Placement = FoamApp.Placement(V(30, 0, 0), FoamApp.Rotation())
        box = doc.addObject("Part::Box", "Other")
        box.Length = box.Width = box.Height = 5
        axis_sketch = doc.addObject("Sketcher::SketchObject", "AxSk")
        axis_sketch.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(1, 0, 0), 90))
        axis_sketch.addGeometry(Part.LineSegment(V(30, 0, 0), V(30, 10, 0)), False)
        doc.recompute()
        settle()
        for obj_name, sub, radius, label in (("DL", "Line", 15.0, "a datum line"),
                                             ("Other", "Edge1", 45.0, "a straight edge of another object"),
                                             ("AxSk", "Edge1", 15.0, "a sketch line")):
            dock, fields = open_revolve(doc, axis="Picked edge")
            FoamGui.Selection.addSelection(doc.Name, obj_name, sub)
            settle(0.8)
            ref = str(dock._foamcad_values().get("axis_ref") or "")
            overlay = getattr(dock, "_foamcad_axis_overlay", None)
            check("%s picked (%s.%s) lands in the Axis edge box (%r) and draws the axis" % (label, obj_name, sub, ref),
                  ref.startswith(obj_name + ".") and overlay is not None and not overlay.empty)
            before, undo_before = bodies(), len(doc.UndoNames)
            field = fields["angle"][0]
            field.setFocus()
            settle(0.3)
            QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
            wait_for(lambda: bodies() - before, 120)
            settle(1.0)
            new = [doc.getObject(n) for n in bodies() - before]
            feature = next((o for b in new for o in b.Group if o.TypeId == "PartDesign::Revolution"), None)
            axis_link = getattr(feature, "ReferenceAxis", None) if feature is not None else None
            expected = 2 * math.pi * radius * 100.0
            volume = new[0].Shape.Volume if len(new) == 1 and new[0].Shape.Solids else float("nan")
            check("Enter revolves about %s (ReferenceAxis %s, volume %.4f vs %.4f, undo %d -> %d)"
                  % (label, (axis_link[0].Name, axis_link[1]) if axis_link else None, volume, expected,
                     undo_before, len(doc.UndoNames)),
                  axis_link is not None and abs(volume - expected) <= 1e-6 * expected
                  and (axis_link[0].Name == obj_name  # BUG-2485: an edge outside the Body is bound into it
                       or axis_link[0].Name.startswith("RevolutionAxisBinder")
                       or (axis_link[0].TypeId == "PartDesign::SubShapeBinder"
                           and axis_link[0].Support[0][0].Name == obj_name))
                  and len(doc.UndoNames) == undo_before + 1 and not dock_open())  # OD-1: one use
            close_dock()
            doc.undo()
            doc.recompute()
            settle(0.5)

        # A Body moved and turned: the drawn axis is the committed datum line, in the world.
        moved = doc.addObject("PartDesign::Body", "Moved")
        moved.Placement = FoamApp.Placement(V(100, 50, 20), FoamApp.Rotation(V(1, 1, 0), 35))
        inner = doc.addObject("Sketcher::SketchObject", "Prof2")
        moved.addObject(inner)
        inner.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(1, 0, 0), 90))
        for a, b in zip(corners, corners[1:] + corners[:1]):
            inner.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)), False)
        doc.recompute()
        FoamGui.activeDocument().activeView().fitAll()
        settle()
        dock, fields = open_revolve(doc, profile="Prof2")
        segment = drawn_segment(dock)
        field = fields["axis_point"][0]._foamcad_parts[0]
        field.setFocus()
        settle(0.3)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        wait_for(lambda: any(o.TypeId == "PartDesign::Line" for o in moved.Group), 120)
        settle(1.0)
        line = next((o for o in moved.Group if o.TypeId == "PartDesign::Line"), None)
        world = line.getGlobalPlacement() if line is not None else None
        base_w = world.Base if world is not None else None
        dir_w = world.Rotation.multVec(V(0, 0, 1)) if world is not None else None
        gaps = [off_line(p, base_w, dir_w) for p in segment] if segment and world is not None else []
        drawn_dir = (segment[1] - segment[0]).normalize() if segment else None
        check("in a moved, turned Body the drawn axis's end points lie on the datum line in the world "
              "(%s mm off; datum through %s)" % (["%.1e" % g for g in gaps], base_w),
              len(gaps) == 2 and max(gaps) < 1e-3 and abs(abs(drawn_dir.dot(dir_w)) - 1.0) < 1e-6)
        shape = moved.Shape
        centre = shape.Solids[0].CenterOfMass if shape.Solids else None
        gap = off_line(centre, base_w, dir_w) if centre is not None and world is not None else float("nan")
        check("the moved Body's solid (%.4f vs %.4f) turns about that line (centre %.1e mm off it)"
              % (shape.Volume if shape.Solids else float("nan"), TORUS, gap),
              shape.Solids and abs(shape.Volume - TORUS) <= 1e-6 * TORUS and gap < 1e-6)
        close_dock()

        # BUG-2485: a vertex picked into the Axis point of a revolve in a moved, turned Body.
        frame2 = FoamApp.Placement(V(-60, 40, 10), FoamApp.Rotation(V(1, 1, 0), 35))
        moved2 = doc.addObject("PartDesign::Body", "Moved2")
        moved2.Placement = frame2
        inner2 = doc.addObject("Sketcher::SketchObject", "Prof3")
        moved2.addObject(inner2)
        inner2.Placement = FoamApp.Placement(V(0, 0, 0), FoamApp.Rotation(V(1, 0, 0), 90))
        for a, b in zip(corners, corners[1:] + corners[:1]):
            inner2.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)), False)
        peg = doc.addObject("Part::Box", "Peg")  # outside the Body; Vertex1 is the Body's (30, 0, -15)
        peg.Length = peg.Width = peg.Height = 5
        peg.Placement = frame2.multiply(FoamApp.Placement(V(30, 0, -20), FoamApp.Rotation()))
        doc.recompute()
        FoamGui.activeDocument().activeView().fitAll()
        settle()
        w = peg.Shape.Vertex1.Point
        dock, fields = open_revolve(doc, profile="Prof3", x=0.0)
        fields["axis_point"][1]._foamcad_pick.click()
        settle(0.3)
        FoamGui.Selection.addSelection(doc.Name, "Peg", "Vertex1", w.x, w.y, w.z)
        settle(0.8)
        shown_point = tuple(round(s.value(), 3) for s in fields["axis_point"][0]._foamcad_parts)
        check("a vertex picked at W = %s fills the Axis point in the Body's coordinates (%s, expected (30, 0, -15))"
              % (w, shown_point), all(abs(a - b) < 1e-3 for a, b in zip(shown_point, (30.0, 0.0, -15.0))))
        segment = drawn_segment(dock)
        gap = off_line(w, segment[0], (segment[1] - segment[0]).normalize()) if segment else float("nan")
        check("the drawn axis passes through W (%.1e mm off)" % gap, gap < 1e-3)
        field = fields["angle"][0]
        field.setFocus()
        settle(0.3)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        wait_for(lambda: any(o.TypeId == "PartDesign::Line" for o in moved2.Group), 120)
        settle(1.0)
        line = next((o for o in moved2.Group if o.TypeId == "PartDesign::Line"), None)
        world = line.getGlobalPlacement() if line is not None else None
        gap = off_line(w, world.Base, world.Rotation.multVec(V(0, 0, 1))) if world is not None else float("nan")
        volume = moved2.Shape.Volume if moved2.Shape.Solids else float("nan")
        check("the committed datum line passes through W in the world (%.1e mm off; volume %.4f vs %.4f)"
              % (gap, volume, TORUS), gap < 1e-6 and abs(volume - TORUS) <= 1e-6 * TORUS)

        # BUG-2487: the Delete key on a revolve inside a Body goes through CAD.DELETE and takes its axis binder.
        dock, fields = open_revolve(doc, axis="Picked edge")
        FoamGui.Selection.addSelection(doc.Name, "Other", "Edge1")
        settle(0.8)
        before = bodies()
        field = fields["angle"][0]
        field.setFocus()
        settle(0.3)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Return)
        wait_for(lambda: bodies() - before, 120)
        settle(1.0)
        holder = next((doc.getObject(n) for n in bodies() - before), None)
        revolve = next((o for o in (holder.Group if holder is not None else ())
                        if o.TypeId == "PartDesign::Revolution"), None)
        binder_names = lambda: sorted(o.Name for o in (holder.Group if holder is not None else ())  # noqa: E731
                                      if o.TypeId == "PartDesign::SubShapeBinder")
        made = binder_names()
        check("fixture: a revolve about Other.Edge1 in %s with its binder %s"
              % (getattr(holder, "Name", None), made), revolve is not None and len(made) == 1)
        close_dock()  # an armed tool would take the Delete key
        settle(0.5)
        undo_before = len(doc.UndoNames)
        FoamGui.Selection.clearSelection()
        revolve_name = revolve.Name  # a deleted object's Name raises: keep the string (fixture fix)
        FoamGui.Selection.addSelection(doc.Name, revolve_name)
        view = FoamGui.ActiveDocument.ActiveView.graphicsView()
        target = view.viewport() if hasattr(view, "viewport") else view
        target.setFocus()
        QtWidgets.QApplication.sendEvent(target, QtGui.QKeyEvent(
            QtCore.QEvent.KeyPress, QtCore.Qt.Key_Delete, QtCore.Qt.NoModifier))
        wait_for(lambda: doc.getObject(revolve_name) is None, 30)
        settle(0.8)
        check("Delete on the revolve inside the Body removes it and its binder in one undo step (%s, binders %s, "
              "undo %d -> %d, last %r)" % (doc.getObject(revolve_name), binder_names(), undo_before,
                                         len(doc.UndoNames), (doc.UndoNames or [None])[0]),
              doc.getObject(revolve_name) is None and not binder_names()
              and len(doc.UndoNames) == undo_before + 1)
        doc.undo()
        doc.recompute()
        settle(0.5)
        check("one undo brings the revolve and its binder back (%s)" % binder_names(),
              doc.getObject(revolve_name) is not None and binder_names() == made)
        shots = Path(FoamApp.getUserAppDataDir()) / "evidence"
        shots.mkdir(parents=True, exist_ok=True)
        window.grab().save(str(shots / "gui-revolve-axis-base.png"))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        d = find_dock()
        if d is not None and hasattr(d, "_foamcad_close"):
            try:
                d._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001 - already closed
            pass
    print("REVOLVE AXIS BASE GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "revolve_axis_base_gui_check"):
    sys.exit(main())
