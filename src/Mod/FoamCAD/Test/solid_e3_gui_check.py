# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: wave E3 solid-feature fixes, driven from the panels.

  * BUG-1053: Sweep's Helix axis edge slot winds the helix about a picked edge anywhere;
  * BUG-912: the Thread panel's Run-out and Tolerance class fields;
  * BUG-911/1073: a Dome is parametric; Fix Feature offers "Edit in its options panel...", which opens a
    Parameters panel that previews and commits the edit; a double-click opens the same panel;
  * BUG-872: Circular Pattern's Up to + Angle spacing.

Screenshots go to FOAMCAD_SOLID_E3_OUT.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import resolve  # noqa: E402
import math
import os
import tempfile
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke, session
    from foamcad.facade import Quantity

    output = Path(os.environ.get("FOAMCAD_SOLID_E3_OUT") or (
        Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-solid_e3_gui_check"))))
    output.mkdir(parents=True, exist_ok=True)
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
        return condition

    def mm(v):
        return Quantity(float(v), "mm")

    def settle():
        for _ in range(20):
            app.processEvents()

    def close(a, b, rel=1e-6):
        return abs(a - b) <= rel * max(1.0, abs(b))

    def new_doc(name):
        doc = FoamApp.newDocument(name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.activeDocument().activeView().viewAxonometric()
        from Gui.history_observer import install as install_history
        session(doc)
        install_history().reconcile(doc, "fixture " + name)
        return doc

    def select(doc, *items):
        FoamGui.Selection.clearSelection()
        for item in items:
            name, _, sub = item.partition(".")
            if sub:
                FoamGui.Selection.addSelection(doc.Name, name, sub)
            else:
                FoamGui.Selection.addSelection(doc.Name, name)
        settle()

    def options():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def opened(label):
        dock = options()
        ok = dock is not None and dock.isVisible()
        check("%s opens the Options card" % label, ok)
        if ok and getattr(dock, "_foamcad_preview_timer", None) is not None:
            dock._foamcad_preview_timer.stop()
        if ok:
            for group in getattr(dock, "_foamcad_groups", {}).values() or ():
                try:
                    (group[0] if isinstance(group, tuple) else group).setChecked(True)
                except Exception:  # noqa: BLE001
                    pass
            settle()
        return dock if ok else None

    def open_tool(command):
        FoamGui.runCommand(command, 0)
        settle()
        return opened(command)

    def set_field(dock, name, value):
        widget = dock._foamcad_fields[name][0]
        if isinstance(widget, QtWidgets.QCheckBox):
            widget.setChecked(bool(value))
        elif isinstance(widget, QtWidgets.QComboBox):
            widget.setCurrentIndex(widget.findText(str(value)))
        elif isinstance(widget, QtWidgets.QLineEdit):
            widget.setText(str(value))
        else:
            widget.setValue(value)
        if getattr(dock, "_foamcad_preview_timer", None) is not None:
            dock._foamcad_preview_timer.stop()
        settle()

    def shown(dock, name):
        widget = dock._foamcad_fields[name][0]
        row = widget.parentWidget()
        return not widget.isHidden() and not (row is not None and row is not dock and row.isHidden())

    def shot(dock, name):
        FoamGui.updateGui()
        settle()
        check("saved " + name, dock.grab().save(str(output / name)))

    def commit(dock, label):
        result = resolve(dock._foamcad_apply())
        ok = result is not None and (result.succeeded or result.needs_review)
        check("%s commits (%s)" % (label, getattr(result, "message", None)), ok)
        settle()
        return result if ok else None

    def close_dock(dock):
        if dock is not None and getattr(dock, "_foamcad_close", None):
            try:
                dock._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        settle()

    def cyl_face(obj):
        return next("Face%d" % i for i, f in enumerate(obj.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")

    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance")
    background = prefs.GetBool("BackgroundPreview", True)
    prefs.SetBool("BackgroundPreview", False)
    docs = []
    try:
        # ---- 1. BUG-1053: helix about a picked edge that does not pass through the origin
        doc = new_doc("E3Helix")
        docs.append(doc)
        tooth = _settled(invoke("CAD.SKETCH.CONSTRAIN", name="Tooth", width=mm(2), height=mm(2), plane="XZ",
                       position=(mm(40), mm(30), mm(0)))).created[0].identifier
        axis = doc.addObject("Part::Feature", "AxisLine")
        axis.Shape = Part.Edge(Part.LineSegment(FoamApp.Vector(30, 30, -5), FoamApp.Vector(30, 30, 5)))
        doc.recompute()
        select(doc, tooth)
        dock = open_tool("FoamCAD_Sweep")
        if dock is not None:
            model = dock._foamcad_picks[0]
            check("Sweep has a Helix axis edge list", "helix_axis_edge" in model.rows)
            set_field(dock, "helix_pitch", 6.0)
            set_field(dock, "helix_turns", 3.0)
            model.add_to("helix_axis_edge", "AxisLine.Edge1")
            settle()
            shot(dock, "e3-sweep-helix-axis-edge.png")
            known = {o.Name for o in doc.Objects}
            r = commit(dock, "helix Sweep about the picked edge")
            if r is not None:
                fresh = [o for o in doc.Objects if o.Name not in known and o.Shape.Solids]
                want = 4 * 2 * math.pi * 10 * 3
                if check("a swept solid was made", bool(fresh)):
                    bb = fresh[-1].Shape.optimalBoundingBox()
                    check("Pappus about the edge: V %.3f = %.3f, centre (%.3f, %.3f) = (30, 30)" % (
                        fresh[-1].Shape.Volume, want, bb.Center.x, bb.Center.y),
                        close(fresh[-1].Shape.Volume, want, 0.01) and close(bb.Center.x, 30, 0.01)
                        and close(bb.Center.y, 30, 0.01))
            close_dock(dock)

        # ---- 2. BUG-912: Thread run-out and tolerance class from the panel
        doc = new_doc("E3Thread")
        docs.append(doc)
        _settled(invoke("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Rod", radius=mm(4), height=mm(30)))
        rod = doc.getObject("Rod")
        select(doc, "Rod." + cyl_face(rod))
        dock = open_tool("FoamCAD_Thread")
        if dock is not None:
            check("Thread lists Run-out and Tolerance class",
                  {"runout", "tolerance_class"} <= set(dock._foamcad_fields))
            set_field(dock, "size", "M8")
            set_field(dock, "length", 15.0)
            set_field(dock, "runout", 5.0)
            set_field(dock, "tolerance_class", "6g")
            shot(dock, "e3-thread-runout.png")
            known = {o.Name for o in doc.Objects}
            r = commit(dock, "M8-6g thread with a 5 mm run-out")
            if r is not None:
                made = [o for o in doc.Objects if o.Name not in known and "ThreadDesignation" in o.PropertiesList]
                if check("a threaded result was made", bool(made)):
                    t = made[-1]
                    check("designation %s carries the class" % t.ThreadDesignation, t.ThreadDesignation == "M8x1.25-6g")
                    check("the thread is parametric (%s) with Runout %s" % (
                        type(getattr(t, "Proxy", None)).__name__, getattr(t, "Runout", None)),
                        type(getattr(t, "Proxy", None)).__name__ == "ReplayFeature"
                        and abs(float(t.Runout.Value) - 5.0) < 1e-9)
            close_dock(dock)

        # ---- 3. BUG-911 / 1073: a Dome re-opens a Parameters panel from Fix Feature and on double-click
        doc = new_doc("E3Dome")
        docs.append(doc)
        _settled(invoke("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Boss", radius=mm(10), height=mm(20)))
        boss = doc.getObject("Boss")
        top = next("Face%d" % i for i, f in enumerate(boss.Shape.Faces, 1)
                   if type(f.Surface).__name__ == "Plane" and close(f.CenterOfMass.z, 20))
        select(doc, "Boss." + top)
        dock = open_tool("FoamCAD_Dome")
        dome = None
        cap = lambda h, a=10: math.pi * h * (3 * a * a + h * h) / 6  # noqa: E731
        if dock is not None:
            set_field(dock, "height", 5.0)
            known = {o.Name for o in doc.Objects}
            r = commit(dock, "Dome of height 5")
            close_dock(dock)
            made = [o for o in doc.Objects if o.Name not in known and o.Shape.Solids]
            dome = made[-1] if made else None
        if check("the dome is a parametric feature (%s)" % (dome.TypeId if dome else None),
                 dome is not None and type(getattr(dome, "Proxy", None)).__name__ == "ReplayFeature"):
            from Gui import commands_history, feature_edit

            offered = []
            # Fix Feature asks through commands_history._ask (a named modal QInputDialog run with exec()), so
            # the choice is answered there; a QInputDialog.getItem patch is never reached and the modal waits.
            original = commands_history._ask

            def pick_panel(parent, name, title, text, items=None, value=None):
                offered.extend(items or [])
                return (items[0], True) if items else (value, False)

            commands_history._ask = pick_panel
            try:
                commands_history.fix_feature(None, dome.Name)
            finally:
                commands_history._ask = original
            settle()
            check("Fix Feature offers 'Edit in its options panel...' first (%s)" % offered[:3],
                  bool(offered) and offered[0] == "Edit in its options panel...")
            dock = opened("Fix Feature -> Edit in its options panel")
            if dock is not None:
                check("the panel is titled for the dome (%s)" % dock.windowTitle(), dome.Label in dock.windowTitle())
                check("it lists the Height parameter at 5", "Height" in dock._foamcad_fields
                      and abs(dock._foamcad_fields["Height"][0].value() - 5.0) < 1e-9)
                check("the committed dome is hidden while the panel previews", not dome.ViewObject.Visibility)
                set_field(dock, "Height", 8.0)
                result = dock._foamcad_preview() if getattr(dock, "_foamcad_preview", None) else None
                check("the preview reruns the dome with the edit (%s)" % getattr(result, "message", result),
                      result is not None and "model unchanged" in str(getattr(result, "message", "")))
                shot(dock, "e3-dome-parameters-panel.png")
                undo_before = doc.UndoCount
                r = commit(dock, "Height 8 from the Parameters panel")
                if r is not None:
                    check("the dome rebuilt: cap %.4f = %.4f" % (dome.Shape.Volume - boss.Shape.Volume, cap(8)),
                          close(dome.Shape.Volume - boss.Shape.Volume, cap(8), 1e-6))
                    check("one undo step (%d -> %d)" % (undo_before, doc.UndoCount), doc.UndoCount == undo_before + 1)
                close_dock(dock)
                check("the dome is shown again after the panel closes", dome.ViewObject.Visibility)
            check("the history editor knows the dome's panel", feature_edit.editor_of(dome) == "parameters")
            dome.ViewObject.doubleClicked()
            settle()
            dock = opened("double-click on the dome")
            if dock is not None:
                check("double-click opens the same Parameters panel (Height %.1f)" % dock._foamcad_fields["Height"][0].value(),
                      "Height" in dock._foamcad_fields and abs(dock._foamcad_fields["Height"][0].value() - 8.0) < 1e-9)
                close_dock(dock)
            # A native PartDesign feature: Fix Feature's panel entry opens its stock task panel
            sk = _settled(invoke("CAD.SKETCH.CONSTRAIN", name="PB", width=mm(10), height=mm(10), plane="XY",
                        position=(mm(40), mm(0), mm(0)))).created[0].identifier
            _settled(invoke("CAD.PAD", profile=sk, length=mm(5), body=True, name="PadPB"))
            pad = doc.getObject("PadPB")
            check("a PartDesign Pad has its stock panel as editor", feature_edit.editor_of(pad) == "native")

        # ---- 4. BUG-872: Circular Pattern up to a reference
        doc = new_doc("E3Pattern")
        docs.append(doc)
        _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Seed", length=mm(4), width=mm(4), height=mm(4),
               position=(mm(18), mm(-2), mm(0))))
        _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Marker", length=mm(2), width=mm(2), height=mm(2),
               position=(mm(-1), mm(19), mm(0))))
        marker = doc.getObject("Marker")
        mtop = next("Face%d" % i for i, f in enumerate(marker.Shape.Faces, 1) if close(f.CenterOfMass.z, 2))
        # BUG-4243 (Q-A1 (b)): a face picked beside the seed patterns that body too, so Up to is filled in the form
        select(doc, "Seed")
        dock = open_tool("FoamCAD_PatternCircular")
        if dock is not None:
            check("Circular Pattern lists Up to and Angle spacing",
                  {"up_to", "angle_spacing"} <= set(dock._foamcad_fields))
            for name in ("centre_x", "centre_y", "centre_z"):  # BUG-3936: the axis starts at the seed's centroid
                set_field(dock, name, 0.0)
            set_field(dock, "up_to", "Marker." + mtop)
            check("the marker face is in Up to (%s)" % dock._foamcad_fields["up_to"][0].text(),
                  dock._foamcad_fields["up_to"][0].text() == "Marker." + mtop)
            set_field(dock, "angle_spacing", 20.0)
            shot(dock, "e3-circular-up-to.png")
            known = {o.Name for o in doc.Objects}
            r = commit(dock, "circular pattern up to the marker")
            if r is not None:
                made = [o for o in doc.Objects if o.Name not in known and o.Shape.Solids]
                n = len(made[-1].Shape.Solids) if made else 0
                check("0..80 deg fit before 90: %d instances" % n, n == 5)
            close_dock(dock)

        # ---- 5. BUG-910 / 913 / 871: drafted arc rib, dome on a holed face, shell with a curved wall
        V = FoamApp.Vector
        doc = new_doc("E3Curved")
        docs.append(doc)
        outline = [V(0, 0, 0), V(0, 60, 0), V(0, 60, 10), V(0, 10, 10), V(0, 10, 60), V(0, 0, 60), V(0, 0, 0)]
        bracket = doc.addObject("Part::Feature", "Bracket")
        bracket.Shape = Part.Face(Part.makePolygon(outline)).extrude(V(100, 0, 0))
        sketch = doc.addObject("Sketcher::SketchObject", "ArcSk")
        sketch.Placement = FoamApp.Placement(V(50, 0, 0), FoamApp.Rotation(V(1, 1, 1), 120))
        sketch.addGeometry(Part.ArcOfCircle(Part.Circle(V(40, 40, 0), V(0, 0, 1), 30.0), math.pi, 1.5 * math.pi), False)
        doc.recompute()
        v0 = bracket.Shape.Volume
        select(doc, "Bracket", "ArcSk")
        dock = open_tool("FoamCAD_Rib")
        if dock is not None:
            set_field(dock, "thickness", 6.0)
            set_field(dock, "draft", 3.0)
            known = {o.Name for o in doc.Objects}
            r = commit(dock, "a 3 deg drafted rib on an arc profile")
            close_dock(dock)
            made = [o for o in doc.Objects if o.Name not in known and o.Shape.Solids]
            plain = (900.0 - math.pi * 900.0 / 4.0) * 6.0
            gain = made[-1].Shape.Volume - v0 if made else -1
            check("the drafted arc rib adds %.2f mm3, more than the undrafted %.2f" % (gain, plain),
                  r is not None and made and made[-1].Shape.isValid() and plain < gain < plain * 1.3)
        plate = doc.addObject("Part::Feature", "Holed")
        plate.Shape = Part.makeBox(40, 40, 10, V(200, 0, 0)).cut(Part.makeCylinder(3, 10, V(220, 20, 0)))
        doc.recompute()
        ptop = next("Face%d" % i for i, f in enumerate(plate.Shape.Faces, 1)
                    if type(f.Surface).__name__ == "Plane" and close(f.CenterOfMass.z, 10) and len(f.Wires) == 2)
        # D9: the Rib stays armed after its commit and takes whole bodies, so a face picked now would arrive as
        # its body. As in the ribbon, Dome is started first (it replaces the armed Rib, BUG-3514), then the face
        # is picked through it and its form opens.
        FoamGui.Selection.clearSelection()
        settle()
        FoamGui.runCommand("FoamCAD_Dome", 0)
        settle()
        from Gui import toolmode
        armed = toolmode.armed()
        check("Dome started with the Rib armed replaces it (armed %s)" % (armed.command if armed else None),
              armed is not None and armed.command == "FoamCAD_Dome")
        select(doc, "Holed." + ptop)
        dock = opened("FoamCAD_Dome")
        if dock is not None:
            set_field(dock, "height", 3.0)
            known = {o.Name for o in doc.Objects}
            r = commit(dock, "a dome on a face with a hole")
            close_dock(dock)
            made = [o for o in doc.Objects if o.Name not in known and o.Shape.Solids]
            check("the domed plate keeps its hole open",
                  r is not None and made and made[-1].Shape.isValid()
                  and not made[-1].Shape.isInside(V(220, 20, 12), 1e-6, True)
                  and made[-1].Shape.isInside(V(224, 20, 12), 1e-6, True))
        cyl = doc.addObject("Part::Feature", "Can")
        cyl.Shape = Part.makeCylinder(10, 20, V(400, 0, 0))
        doc.recompute()
        ctop = next("Face%d" % i for i, f in enumerate(cyl.Shape.Faces, 1)
                    if type(f.Surface).__name__ == "Plane" and close(f.CenterOfMass.z, 20))
        side = next(i for i, f in enumerate(cyl.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")
        select(doc, "Can." + ctop)
        dock = open_tool("FoamCAD_Shell")
        if dock is not None:
            set_field(dock, "thickness", 2.0)
            set_field(dock, "face_thickness", "%d:3" % side)
            shot(dock, "e3-shell-curved-wall.png")
            known = {o.Name for o in doc.Objects}
            r = commit(dock, "a shell with a 3 mm curved wall")
            close_dock(dock)
            made = [o for o in doc.Objects if o.Name not in known and o.Shape.Solids]
            want = math.pi * (100 * 20 - 49 * 18)
            got = made[-1].Shape.Volume if made else -1
            check("shell: curved side 3 mm, bottom 2 mm: %.3f = %.3f" % (got, want), close(got, want, 1e-3))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        prefs.SetBool("BackgroundPreview", background)
        dock = options()
        if dock is not None and getattr(dock, "_foamcad_close", None):
            try:
                dock._foamcad_close()
            except Exception:  # noqa: BLE001
                pass
        for doc in docs:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("SOLID E3 GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "solid_e3_gui_check"):
    sys.exit(main())
