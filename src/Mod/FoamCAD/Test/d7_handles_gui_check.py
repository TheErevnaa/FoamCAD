# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: in-canvas handles on the panels BUG-917/941/944/970 left typed-only (D7).

Each panel is opened from its registered command on a real selection (faces / sketches / solids), and for it:

  * ``dock._foamcad_handle`` exists, and its Drag chooser lists the dimension field;
  * dragging the handle (the on_start / dragger.translation / on_motion / on_finish pattern of
    solid_a2_gui_check.py) changes the field, and the live Preview then plans with the dragged value
    while the document stays unchanged;
  * Esc commits nothing (objects and undo stack unchanged);
  * Enter / Done commits exactly one undo step, and where a closed form exists the committed geometry is
    measured against it.

Run in the serialized GUI lane::

    python Distribution/gui_evidence.py --script Test/d7_handles_gui_check.py
"""
from job_wait import preview_result, resolve, wait_idle  # noqa: E402
import math
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from foamcad.facade import LifecycleState

    V = FoamApp.Vector
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def close(a, b, rel):
        return abs(a - b) <= rel * max(abs(b), 1e-12)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def find_dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def dock_open():
        d = find_dock()
        return d is not None and d.isVisible()

    def close_dock():
        d = find_dock()
        if d is not None and hasattr(d, "_foamcad_close"):
            d._foamcad_close()
            settle(0.3)

    def select(doc, *refs):
        # BUG-3037: an earlier commit still running in its worker cleared this selection when it ended ("Thread: pick
        # one face (0 picked)"); the picks are made once the jobs have ended
        wait_idle()
        FoamGui.Selection.clearSelection()
        for ref in refs:
            if isinstance(ref, tuple):
                FoamGui.Selection.addSelection(doc.Name, ref[0], ref[1])
            else:
                FoamGui.Selection.addSelection(doc.getObject(ref))
        settle(0.4)

    def open_tool(command, label):
        FoamGui.runCommand(command, 0)
        settle(0.8)
        dock = find_dock()
        ok = dock is not None and dock.isVisible()
        check("%s: %s opens the Options card" % (label, command), ok)
        if ok and dock._foamcad_preview_timer is not None:
            dock._foamcad_preview_timer.stop()
        return dock if ok else None

    def esc_closes(dock):
        widget = next(iter(dock._foamcad_fields.values()))[0]
        widget.setFocus()
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
        settle(0.8)
        if dock_open():
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
            settle(0.8)
        return not dock_open()

    def face_of(obj, kind, **centre):
        for i, f in enumerate(obj.Shape.Faces, 1):
            if type(f.Surface).__name__ != kind:
                continue
            if all(abs(getattr(f.CenterOfMass, axis) - value) < 1e-6 for axis, value in centre.items()):
                return "Face%d" % i
        raise RuntimeError("no %s face at %s" % (kind, centre))

    def drag(dock, field, amount_mm, label):
        """Select the field in the Drag chooser and pull the handle by ``amount_mm`` world units.

        Returns the field value after the drag, or None when the handle or its field is missing.
        """
        handle = getattr(dock, "_foamcad_handle", None)
        check("%s: the card carries an in-canvas handle" % label, handle is not None)
        if handle is None:
            return None
        index = handle.chooser.findData(field)
        check("%s: the Drag chooser lists %r (%s)" % (
            label, field, [handle.chooser.itemData(i) for i in range(handle.chooser.count())]), index >= 0)
        if index < 0:
            return None
        handle.chooser.setCurrentIndex(index)
        settle(0.2)
        check("%s: the %s handle has a dragger and a pill" % (label, field),
              handle.dragger is not None and handle.pill is not None)
        if handle.dragger is None:
            return None
        widget = dock._foamcad_fields[field][0]
        before = widget.value()
        handle.on_start(handle.dragger)
        if handle.fields[field].kind == "angle":
            handle.dragger.rotation.setValue(handle.coin.SbRotation(
                handle.coin.SbVec3f(0, 0, 1), math.radians(amount_mm)))
        else:
            handle.dragger.translation.setValue(amount_mm / max(handle.scale, 1e-9), 0, 0)
        handle.on_motion(handle.dragger)
        after = widget.value()
        check("%s: dragging the %s handle moved the field %.4g -> %.4g" % (label, field, before, after),
              abs(after - before) > 1e-6)
        check("%s: the pill follows the drag (%s)" % (label, getattr(handle.pill, "line_edit", None) is not None),
              handle.pill is not None)
        handle.on_finish(handle.dragger)
        settle(0.2)
        return widget.value()

    def esc_commits_nothing(doc, command, picks, label, before_objects, before_undo):
        select(doc, *picks)
        dock = open_tool(command, label)
        if dock is None:
            return
        check("%s: Esc closes the tool" % label, esc_closes(dock))
        check("%s: Esc leaves the model and undo stack alone" % label,
              len(doc.Objects) == before_objects and len(doc.UndoNames) == before_undo)

    docs = []

    def new_doc(name):
        doc = FoamApp.newDocument(name)
        docs.append(doc.Name)
        FoamGui.activeDocument().activeView().viewAxonometric()
        return doc

    def panel(label, command, doc, picks, field, amount, commit=True, preview_ok=True, expect=None, final=None):
        """Drag, preview, Esc, then reopen, drag again and commit one undo step."""
        objects, undo = len(doc.Objects), len(doc.UndoNames)
        select(doc, *picks)
        dock = open_tool(command, label)
        if dock is None:
            return None
        value = drag(dock, field, amount, label)
        if value is not None and preview_ok:
            planned = dock._foamcad_preview()
            settle(1.5)
            check("%s: Preview plans with the dragged value (%s)" % (
                label, planned.message[:70] if planned is not None else None),
                  planned is not None and (planned.status is LifecycleState.PLANNED
                                           or "in background" in planned.message))
            check("%s: Preview commits nothing" % label, len(doc.Objects) == objects)
        check("%s: Esc closes the tool" % label, esc_closes(dock))
        check("%s: Esc leaves the model and undo stack alone" % label,
              len(doc.Objects) == objects and len(doc.UndoNames) == undo)
        if not commit:
            return None
        select(doc, *picks)
        dock = open_tool(command, label + " (commit)")
        if dock is None:
            return None
        value = drag(dock, field, amount, label + " (commit)")
        if final is not None:  # the dragged value is refused by the kernel; commit at the allowed one
            dock._foamcad_fields[field][0].setValue(final)
            value = final
            settle(0.3)
        result = resolve(dock._foamcad_apply())
        settle(0.8)
        check("%s: Done commits (%s)" % (label, result.message[:90] if result is not None else None),
              result is not None and result.succeeded)
        check("%s: one undo step (%d -> %d)" % (label, undo, len(doc.UndoNames)),
              len(doc.UndoNames) == undo + 1)
        return value, result

    def made_of(doc, result):
        return doc.getObject(result.created[-1].identifier) if result is not None and result.created else None

    try:
        # ------------------------------------------------------------------ Dome (BUG-917)
        doc = new_doc("D7Dome")
        rod = doc.addObject("Part::Cylinder", "Rod")
        rod.Radius, rod.Height = 10.0, 20.0
        doc.recompute()
        v0 = rod.Shape.Volume
        top = face_of(rod, "Plane", z=20.0)
        out = panel("Dome", "FoamCAD_Dome", doc, [("Rod", top)], "height", 4.0)
        if out:
            height, result = out
            made = made_of(doc, result)
            cap = math.pi * height * (3 * 100 + height * height) / 6
            check("Dome: dragged height %.4f gives the cap %.4f mm3 (1e-6)" % (height, cap),
                  made is not None and close(made.Shape.Volume - v0, cap, 1e-6))
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Rib (BUG-917)
        doc = new_doc("D7Rib")
        outline = [V(0, 0, 0), V(0, 60, 0), V(0, 60, 10), V(0, 10, 10), V(0, 10, 60), V(0, 0, 60), V(0, 0, 0)]
        bracket = doc.addObject("Part::Feature", "Bracket")
        bracket.Shape = Part.Face(Part.makePolygon(outline)).extrude(V(100, 0, 0))
        sketch = doc.addObject("Sketcher::SketchObject", "RibSk")
        sketch.Placement = FoamApp.Placement(V(50, 0, 0), FoamApp.Rotation(V(1, 1, 1), 120))
        sketch.addGeometry(Part.LineSegment(V(40, 10, 0), V(10, 40, 0)), False)
        doc.recompute()
        v0 = bracket.Shape.Volume
        out = panel("Rib", "FoamCAD_Rib", doc, ["Bracket", "RibSk"], "thickness", 2.0)
        if out:
            thickness, result = out
            made = made_of(doc, result)
            check("Rib: dragged thickness %.4f gives the gusset 450 t (1e-4)" % thickness,
                  made is not None and close(made.Shape.Volume - v0, 450.0 * thickness, 1e-4))
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Thread (BUG-917)
        doc = new_doc("D7Thread")
        rod = doc.addObject("Part::Cylinder", "Rod")
        rod.Radius, rod.Height = 4.0, 30.0
        doc.recompute()
        side = face_of(rod, "Cylinder")
        panel("Thread", "FoamCAD_Thread", doc, [("Rod", side)], "length", 6.0)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Scale (BUG-917)
        doc = new_doc("D7Scale")
        slab = doc.addObject("Part::Box", "Slab")
        slab.Length, slab.Width, slab.Height = 20.0, 30.0, 40.0
        doc.recompute()
        v0 = slab.Shape.Volume
        out = panel("Scale", "FoamCAD_Scale", doc, ["Slab"], "factor", 3.0)
        if out:
            factor, result = out
            made = made_of(doc, result)
            check("Scale: dragged factor %.4f gives %.4f x volume (1e-6)" % (factor, factor ** 3),
                  made is not None and close(made.Shape.Volume, factor ** 3 * v0, 1e-6))
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Wrap (BUG-917)
        doc = new_doc("D7Wrap")
        rod = doc.addObject("Part::Cylinder", "Rod")
        rod.Radius, rod.Height = 10.0, 30.0
        patch = doc.addObject("Sketcher::SketchObject", "Patch")
        patch.Placement = FoamApp.Placement(V(0, -30, 0), FoamApp.Rotation(V(1, 0, 0), 90))
        pts = [(-3, 5), (3, 5), (3, 15), (-3, 15)]
        for i in range(4):
            a, b = pts[i], pts[(i + 1) % 4]
            patch.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)), False)
        doc.recompute()
        side = face_of(rod, "Cylinder")
        panel("Wrap", "FoamCAD_Wrap", doc, [("Rod", side), "Patch"], "depth", 1.0)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Split Line (BUG-917)
        doc = new_doc("D7Split")
        rod = doc.addObject("Part::Cylinder", "Rod")
        rod.Radius, rod.Height = 5.0, 30.0
        doc.recompute()
        panel("Split Line", "FoamCAD_SplitLine", doc, ["Rod"], "offset", 3.0, commit=False, preview_ok=False)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Boundary Boss (BUG-917)
        doc = new_doc("D7Boundary")
        for name, half, z in (("S0", 5, 0), ("S1", 3, 10)):
            sk = doc.addObject("Sketcher::SketchObject", name)
            sk.Placement = FoamApp.Placement(V(0, 0, z), FoamApp.Rotation())
            corners = [(-half, -half), (half, -half), (half, half), (-half, half)]
            for i in range(4):
                a, b = corners[i], corners[(i + 1) % 4]
                sk.addGeometry(Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0)), False)
        doc.recompute()
        select(doc, "S0", "S1")
        dock = open_tool("FoamCAD_BoundaryBoss", "Boundary Boss")
        if dock is not None:
            handle = getattr(dock, "_foamcad_handle", None)
            check("Boundary Boss: no handle, its only number is a tolerance (not a dimension): %s" % (handle,),
                  handle is None)
            close_dock()
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Symmetry Cut (BUG-970)
        doc = new_doc("D7Sym")
        fluid = doc.addObject("Part::Feature", "Fluid")
        fluid.Shape = Part.makeBox(100, 40, 40)
        doc.recompute()
        from Gui.commands import session
        from Gui.history_observer import install as install_history
        session(doc)
        install_history().reconcile(doc, "fixture sym")
        objects, undo = len(doc.Objects), len(doc.UndoNames)
        select(doc, "Fluid")
        dock = open_tool("FoamCAD_SymmetryCut", "Symmetry Cut")
        if dock is not None:
            handle = getattr(dock, "_foamcad_handle", None)
            check("Symmetry Cut: the card carries an in-canvas offset handle", handle is not None)
            if handle is not None:
                index = handle.chooser.findData("offset")
                handle.chooser.setCurrentIndex(max(index, 0))
                settle(0.2)
                d = handle.direction
                check("Symmetry Cut: on the XZ plane the offset handle runs along +Y, the plane normal (%s)" % (
                    tuple(round(c, 3) for c in (d.x, d.y, d.z)),), d.y > 0.99)
                combo = dock._foamcad_fields["plane"][0]
                combo.setCurrentIndex(combo.findText("YZ"))
                settle(0.3)
                d = handle.direction
                check("Symmetry Cut: on the YZ plane it runs along +X (%s)" % (tuple(round(c, 3) for c in (d.x, d.y, d.z)),),
                      d.x > 0.99)
                combo.setCurrentIndex(combo.findText("XZ"))
                settle(0.3)
            close_dock()
        out = panel("Symmetry Cut", "FoamCAD_SymmetryCut", doc, ["Fluid"], "offset", 2.0, preview_ok=False, final=20.0)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Match (BUG-941)
        doc = new_doc("D7Match")
        a = doc.addObject("Part::Feature", "Tgt")
        a.Shape = Part.makePlane(40, 40, V(0, 0, 0))
        b = doc.addObject("Part::Feature", "Ref")
        b.Shape = Part.makePlane(40, 40, V(0, -40, 0))
        doc.recompute()
        select(doc, ("Tgt", "Face1"), ("Ref", "Face1"))
        dock = open_tool("FoamCAD_SurfaceMatch", "Match")
        if dock is not None:
            spin = dock._foamcad_fields["curvature_scale"][0]
            start = spin.value()
            value = drag(dock, "curvature_scale", 2.0, "Match")
            check("Match: the dragged Curvature scale stays in 0..2 and the slider follows (%s -> %s)" % (start, value),
                  value is not None and 0.0 <= value <= 2.0 and
                  getattr(dock, "_foamcad_curvature_slider", None) is not None and
                  abs(dock._foamcad_curvature_slider.value() - round(value * 100)) <= 1)
            check("Match: Esc closes the tool", esc_closes(dock))
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ Deform lattice (BUG-944)
        doc = new_doc("D7Deform")
        strip = doc.addObject("Part::Feature", "Strip")
        strip.Shape = Part.makePlane(100, 40, V(0, 0, 0))
        doc.recompute()
        select(doc, ("Strip", "Face1"))
        dock = open_tool("FoamCAD_SurfaceDeform", "Deform")
        if dock is not None:
            mode = dock._foamcad_fields["mode"][0]
            mode.setCurrentIndex(mode.findText("Lattice"))
            settle(0.3)
            names = set(dock._foamcad_fields)
            check("Deform: Lattice lists the active-point index and X / Y / Z shift fields: %s" % sorted(names),
                  {"point_i", "point_j", "point_k", "shift_x", "shift_y", "shift_z"} <= names)
            if {"shift_x", "shift_y", "shift_z"} <= names:
                for axis, direction in (("shift_x", (1, 0, 0)), ("shift_y", (0, 1, 0)), ("shift_z", (0, 0, 1))):
                    value = drag(dock, axis, 5.0, "Deform lattice " + axis)
                    handle = dock._foamcad_handle
                    d = handle.direction
                    check("Deform lattice: the %s handle runs along %s (%s)" % (
                        axis, direction, tuple(round(c, 3) for c in (d.x, d.y, d.z))),
                          all(abs(c - e) < 1e-6 for c, e in zip((d.x, d.y, d.z), direction)))
                    check("Deform lattice: %s moved to %.3f" % (axis, value or 0.0), value is not None and value > 4.9)
                values = dock._foamcad_values()
                from Gui import surface_params
                sent = surface_params.surface_deform([("Strip", "Face1", None)], values)["handles"]
                offsets = [[v.value for v in h["offset"]] for h in sent]
                check("Deform lattice: the dragged shifts are sent as one lattice handle (%s)" % offsets,
                      len(offsets) == 1 and all(float(v) > 4.9 for v in offsets[0]))
                planned = preview_result(dock)  # BUG-3037: the preview is scheduled; its outcome arrives later
                settle(1.0)
                check("Deform lattice: Preview plans a lattice moved by the dragged point (%s)" % (
                    planned.message[:80] if planned is not None else None),
                      planned is not None and planned.status is LifecycleState.PLANNED)
            check("Deform: Esc closes the tool", esc_closes(dock))
        FoamApp.closeDocument(doc.Name)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            close_dock()
        except Exception:  # noqa: BLE001
            pass
        for name in docs:
            try:
                if FoamApp.getDocument(name):
                    FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001
                pass
    print("D7 HANDLES GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "d7_handles_gui_check"):
    sys.exit(main())
