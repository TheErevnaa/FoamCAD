# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the wave E7 GUI paths (BUG-535, BUG-970, BUG-1021, BUG-1023).

  * Move with Relations on a plate of 64 counterbored holes: the checklist lists every relation (it was
    capped at 60), in a scroll list with a working filter; Esc commits nothing.
  * Symmetry Cut, plane Custom: the normal fields drive the offset handle's direction; a cube cut on
    its x=y diagonal commits one undo step and keeps half the volume.
  * Remove Selected Holes, Similar by pattern: on a bolt-circle hole only the circle's six holes go, a
    lone hole of the same size stays.
  * Fix Topology: Close gaps defaults to the widest gap the snap must close and its handle spans that gap; the
    Anchor field keeps the chosen solid in place.

Run in the serialized GUI lane::

    python Distribution/gui_evidence.py --script Test/e7_gui_check.py
"""
from job_wait import resolve  # noqa: E402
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

    V = FoamApp.Vector
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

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
        FoamGui.Selection.clearSelection()
        for ref in refs:
            if isinstance(ref, tuple):
                FoamGui.Selection.addSelection(doc.Name, ref[0], ref[1])
            else:
                FoamGui.Selection.addSelection(doc.getObject(ref))
        settle(0.4)

    def open_tool(command, label):
        FoamGui.runCommand(command, 0)
        settle(1.0)
        dock = find_dock()
        ok = dock is not None and dock.isVisible()
        check("%s: %s opens the Options card" % (label, command), ok)
        if ok and getattr(dock, "_foamcad_preview_timer", None) is not None:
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

    docs = []

    def new_doc(name, shapes):
        doc = FoamApp.newDocument(name)
        docs.append(doc.Name)
        for label, shape in shapes:
            doc.addObject("Part::Feature", label).Shape = shape
        doc.recompute()
        FoamGui.activeDocument().activeView().viewAxonometric()
        from Gui.commands import session
        from Gui.history_observer import install as install_history
        session(doc)
        install_history().reconcile(doc, "fixture " + name)
        return doc

    def cyl_faces(shape, radius):
        return ["Face%d" % i for i, f in enumerate(shape.Faces, 1)
                if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - radius) < 1e-6]

    def set_value(dock, name, value):
        widget = dock._foamcad_fields[name][0]
        if hasattr(widget, "setCurrentIndex"):
            widget.setCurrentIndex(widget.findText(str(value)))
        elif hasattr(widget, "setChecked"):
            widget.setChecked(bool(value))
        else:
            widget.setValue(value)
        settle(0.3)

    def vec(d):
        return tuple(round(c, 4) for c in (d.x, d.y, d.z))

    try:
        # ------------------------------------------------------------------ BUG-535: relation checklist
        plate = Part.makeBox(100, 100, 10)
        cutters = []
        for a in range(8):
            for b in range(8):
                x, y = 15 + 10 * a, 15 + 10 * b
                cutters.append(Part.makeCylinder(1.5, 10, V(x, y, 0)))
                cutters.append(Part.makeCylinder(3.0, 3, V(x, y, 7)))
        plate = plate.cut(Part.makeCompound(cutters)).removeSplitter()
        doc = new_doc("E7Rel", [("Plate", plate)])
        from foamcad.direct import relations as rel
        from Gui import relations_view as view
        model = rel.model_of_shape(doc.Plate.Shape)
        hole = cyl_faces(doc.Plate.Shape, 1.5)[0]
        rows, hidden = view.relation_rows(model, [int(hole[4:])])
        total = len(model.relations)
        check("relations: the plate has more than 60 relations (%d; skipped=%r)" % (total, model.skipped),
              total > 60 and not model.skipped)
        objects, undo = len(doc.Objects), len(doc.UndoNames)
        select(doc, ("Plate", hole))
        dock = open_tool("FoamCAD_DirectEditRelations", "Move with Relations")
        if dock is not None:
            box = window.findChild(QtWidgets.QGroupBox, "FoamCADRelationsChecklist")
            checks = getattr(box, "_foamcad_checks", {}) if box is not None else {}
            check("relations: the checklist lists every relation (%d rows of %d, %d hidden)" % (
                len(checks), total, hidden), box is not None and len(checks) == total and hidden == 0)
            scroll = window.findChild(QtWidgets.QScrollArea, "FoamCADRelationsScroll")
            search = window.findChild(QtWidgets.QLineEdit, "FoamCADRelationsFilter")
            check("relations: the rows sit in a scroll list with a filter (%s, %s)" % (
                scroll is not None, search is not None), scroll is not None and search is not None)
            if search is not None and checks:
                search.setText("coaxial")
                settle(0.3)
                shown = [c for c in checks.values() if not c.isHidden()]
                coax = [r for r in model.relations if r.kind == rel.KIND_COAXIAL]
                check("relations: filter 'coaxial' shows the %d coaxial rows only (%d shown)" % (
                    len(coax), len(shown)), len(shown) == len(coax) and 0 < len(shown) < len(checks))
                search.setText("")
                settle(0.3)
                check("relations: clearing the filter shows every row again",
                      all(not c.isHidden() for c in checks.values()))
            check("relations: Esc closes the tool", esc_closes(dock))
            check("relations: Esc leaves the model and undo stack alone",
                  len(doc.Objects) == objects and len(doc.UndoNames) == undo)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ BUG-970: custom symmetry plane
        doc = new_doc("E7Sym", [("Fluid", Part.makeBox(40, 40, 40))])
        objects, undo = len(doc.Objects), len(doc.UndoNames)
        select(doc, "Fluid")
        dock = open_tool("FoamCAD_SymmetryCut", "Symmetry Cut")
        if dock is not None:
            names = set(dock._foamcad_fields)
            check("symmetry: the panel has the Custom plane and normal fields (%s)" % sorted(names),
                  {"normal_x", "normal_y", "normal_z"} <= names
                  and dock._foamcad_fields["plane"][0].findText("Custom") >= 0)
            set_value(dock, "plane", "Custom")
            set_value(dock, "normal_x", 1.0)
            set_value(dock, "normal_y", -1.0)
            set_value(dock, "normal_z", 0.0)
            set_value(dock, "offset", 0.0)
            handle = getattr(dock, "_foamcad_handle", None)
            if handle is not None:
                index = handle.chooser.findData("offset")
                handle.chooser.setCurrentIndex(max(index, 0))
                handle.rebuild()
                settle(0.3)
                d = handle.direction
                s = 1 / math.sqrt(2)
                check("symmetry: the offset handle runs along the custom normal (1,-1,0)/sqrt2 (%s)" % (vec(d),),
                      abs(d.x - s) < 1e-6 and abs(d.y + s) < 1e-6 and abs(d.z) < 1e-6)
                p = handle.handle_point()
                check("symmetry: at offset 0 the handle sits on the plane x=y (%s)" % (vec(p),),
                      abs(p.x - p.y) < 1e-6)
            else:
                check("symmetry: the card carries an in-canvas offset handle", False)
            result = resolve(dock._foamcad_apply())
            settle(1.0)
            check("symmetry: Done commits the diagonal cut (%s)" % (result.message[:90] if result else None),
                  result is not None and result.succeeded)
            check("symmetry: one undo step (%d -> %d)" % (undo, len(doc.UndoNames)), len(doc.UndoNames) == undo + 1)
            doc.recompute()
            made = [o for o in doc.Objects if o.Name != "Fluid" and hasattr(o, "Shape") and o.Shape.Solids
                    and o.TypeId == "Part::MultiCommon"]
            vol = made[-1].Shape.Volume if made else 0.0
            check("symmetry: the kept half is 40^3/2 = 32000 mm3 (%.6f)" % vol, abs(vol - 32000.0) < 1e-6)
        close_dock()
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ BUG-1021: similar by pattern
        part = Part.makeBox(120, 80, 5)
        holes = [Part.makeCylinder(2.0, 5, V(40 + 20 * math.cos(k * math.pi / 3),
                                             40 + 20 * math.sin(k * math.pi / 3), 0)) for k in range(6)]
        holes.append(Part.makeCylinder(2.0, 5, V(100, 40, 0)))
        part = part.cut(Part.makeCompound(holes)).removeSplitter()
        doc = new_doc("E7Holes", [("Part", part)])
        before = cyl_faces(doc.Part.Shape, 2.0)
        circle = [f for f in before
                  if abs(doc.Part.Shape.getElement(f).Surface.Center.x - 100) > 1e-6]
        objects, undo = len(doc.Objects), len(doc.UndoNames)
        select(doc, ("Part", circle[0]))
        dock = open_tool("FoamCAD_PrepDefeatureHole", "Remove Selected Holes")
        if dock is not None:
            combo = dock._foamcad_fields.get("similar_by", (None,))[0]
            choices = [combo.itemText(i) for i in range(combo.count())] if combo is not None else []
            check("holes: the panel offers Similar by %s" % choices, choices == ["size", "pattern"])
            set_value(dock, "similar", True)
            set_value(dock, "similar_by", "pattern")
            result = resolve(dock._foamcad_apply())
            settle(1.0)
            check("holes: Done commits (%s)" % (result.message[:90] if result else None),
                  result is not None and result.succeeded)
            check("holes: one undo step (%d -> %d)" % (undo, len(doc.UndoNames)), len(doc.UndoNames) == undo + 1)
            doc.recompute()
            out = [o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids and o.Visibility]
            left = cyl_faces(out[-1].Shape, 2.0) if out else before
            centres = [round(out[-1].Shape.getElement(f).Surface.Center.x, 6) for f in left] if out else []
            check("holes: the six bolt-circle holes are gone and the lone hole stays (%d -> %d, x=%s)" % (
                len(before), len(left), centres), len(before) == 7 and len(left) == 1 and centres == [100.0])
        close_dock()
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ BUG-1023: measured gap default
        row = Part.makeCompound([Part.makeBox(10, 10, 10, V(0, 0, 0)), Part.makeBox(10, 10, 10, V(10.3, 0, 0)),
                                 Part.makeBox(10, 10, 10, V(20.5, 0, 0))])
        doc = new_doc("E7Gap", [("Row", row)])
        objects, undo = len(doc.Objects), len(doc.UndoNames)
        select(doc, "Row")
        dock = open_tool("FoamCAD_PrepFixTopology", "Fix Topology")
        if dock is not None:
            names = set(dock._foamcad_fields)
            check("gap: the panel has Close gaps and Anchor (%s)" % sorted(names), {"close_gaps", "anchor"} <= names)
            limit = float(dock._foamcad_fields["close_gaps"][0].value())
            # in order, solid 2 snaps 0.3 onto solid 1 and then solid 3 is 0.5 from the moved solid 2
            check("gap: Close gaps defaults to the widest gap the snap must close, 0.5 mm (%.6f)" % limit,
                  0.5 <= limit <= 0.5006)
            set_value(dock, "mode", "gap")
            handle = getattr(dock, "_foamcad_handle", None)
            if handle is not None:
                index = handle.chooser.findData("close_gaps")
                check("gap: the Drag chooser lists close_gaps", index >= 0)
                handle.chooser.setCurrentIndex(max(index, 0))
                handle.rebuild()
                settle(0.3)
                d, p = handle.direction, handle.handle_point()
                check("gap: the handle runs across the gap along X (%s)" % (vec(d),), abs(abs(d.x) - 1) < 1e-6)
                check("gap: at the default limit the handle reaches the far side of that gap, x=20 (x=%.4f)" % p.x,
                      abs(p.x - 20.0) < 1e-3)
            else:
                check("gap: the card carries an in-canvas Close-gaps handle", False)
            set_value(dock, "anchor", 2)
            result = resolve(dock._foamcad_apply())
            settle(1.0)
            check("gap: Done commits with anchor 2 (%s)" % (result.message[:90] if result else None),
                  result is not None and result.succeeded)
            check("gap: one undo step (%d -> %d)" % (undo, len(doc.UndoNames)), len(doc.UndoNames) == undo + 1)
            doc.recompute()
            out = [o for o in doc.Objects if o.Name != "Row" and hasattr(o, "Shape") and len(o.Shape.Solids) == 3]
            xs = sorted(round(s.BoundBox.XMin, 6) for s in out[-1].Shape.Solids) if out else []
            check("gap: solid 2 stayed at x=10.3, its neighbours snapped onto it (%s)" % xs, xs == [0.3, 10.3, 20.3])
        close_dock()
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
    print("E7 GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "e7_gui_check"):
    sys.exit(main())
