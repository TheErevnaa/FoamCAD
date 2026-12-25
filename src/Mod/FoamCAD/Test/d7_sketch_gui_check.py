# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the sketch tools of D7, driven through the ribbon commands on real picks.

  * R1-m8  Corner Trim (two picked lines meet at their corner, one undo step, parallel refused)
  * R1-m9  Offset Entities (open chain, both sides, round caps; the Distance handle's release fills the box and Enter applies it (D9, BUG-3017); Esc commits nothing;
           Enter commits one undo step)
  * R1-m10 Convert Entities (project a picked face, intersect a picked body, link as external geometry)
  * R1-B39 / R5-m8 Edit Dimension (a picked dimension: typed value and the drag handle; radius and length)
  * R1-m20 Autoconstraints are on by default while drawing
  * R1-m21 the Block constraint is in the ribbon (Lock menu) and adds a Block constraint to a picked line
  * R1-B38 Sketch Fillet reads a corner picked before the tool opens and remembers its radius
  * R1-C3   New Sketch on a picked planar face attaches there and opens for drawing in one command

Run in the serialized GUI lane::

    python Distribution/gui_evidence.py --script Test/d7_sketch_gui_check.py
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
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
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import draw_session
    from Gui.commands import invoke
    from foamcad.facade import LifecycleState, Quantity

    V = FoamApp.Vector
    MM = lambda v: Quantity(v, "mm")  # noqa: E731
    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def find_dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def close_dock():
        d = find_dock()
        if d is not None and hasattr(d, "_foamcad_close"):
            d._foamcad_close()
            settle(0.3)

    def run_command(name, label):
        FoamGui.runCommand(name, 0)
        settle(0.8)
        dock = find_dock()
        if dock is None or not dock.isVisible():
            try:  # the command did not open its card: show why
                from Gui.commands_sketch import COMMANDS
                cmd = COMMANDS[name]()
                print("diagnostic: %s IsActive=%s" % (name, cmd.IsActive()), flush=True)
                from Gui.sketch_fillet import sketch_in_edit
                print("diagnostic: sketch_in_edit=%r inEdit=%r" % (sketch_in_edit(), [
                    (d.Document.Name, d.getInEdit()) for d in map(FoamGui.getDocument, FoamApp.listDocuments())]), flush=True)
                from Gui import options_host as _oh
                _orig_retire = _oh._retire

                def _spy(dock, *a, **k):
                    print("diagnostic: _retire called from:\n" + "".join(traceback.format_stack(limit=8)), flush=True)
                    return _orig_retire(dock, *a, **k)

                _oh._retire = _spy
                _orig_show = _oh.show_options

                def _show_spy(*a, **k):
                    r = _orig_show(*a, **k)
                    print("diagnostic: show_options(%r) -> %r visible=%r" % (a[0], r, r is not None and r.isVisible()),
                          flush=True)
                    return r

                _oh.show_options = _show_spy
                import Gui.sketch_tools as _st
                _st.__dict__.get("show_options")
                cmd.Activated()
                settle(0.5)
                _oh._retire = _orig_retire
                _oh.show_options = _orig_show
                print("diagnostic: docks=%r" % [d.objectName() for d in window.findChildren(QtWidgets.QDockWidget)],
                      flush=True)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            dock = find_dock()
        if dock is not None and dock.isVisible() and getattr(dock, "_foamcad_preview_timer", None) is not None:
            dock._foamcad_preview_timer.stop()
        return dock

    def select(doc, *refs):
        FoamGui.Selection.clearSelection()
        for ref in refs:
            if isinstance(ref, tuple):
                FoamGui.Selection.addSelection(doc.Name, ref[0], ref[1])
            else:
                FoamGui.Selection.addSelection(doc.getObject(ref))
        settle(0.4)

    def edit(doc, name):
        FoamGui.Selection.clearSelection()
        draw_session.begin(doc, name)
        settle(0.9)

    def leave(doc):
        close_dock()
        if FoamGui.getDocument(doc.Name).getInEdit() is not None:
            FoamGui.getDocument(doc.Name).resetEdit()
            settle(0.5)

    def line(sk, a, b):
        r = invoke("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk, geometry="line", start=[MM(a[0]), MM(a[1])],
                   end=[MM(b[0]), MM(b[1])])
        assert r is not None and r.succeeded, r.message if r is not None else "no result"

    def length_of(sk, indices):
        return sum(sk.Geometry[i].length() for i in indices)

    def new_sketch(doc, name, **extra):
        r = _settled(invoke("CAD.SKETCH.CREATE", name=name, plane="XY", **extra))
        assert r is not None and r.succeeded, r.message if r is not None else "no result"
        return doc.getObject(name)

    def esc_closes(dock):
        widget = next(iter(dock._foamcad_fields.values()))[0]
        widget.setFocus()
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
        settle(0.8)
        if find_dock() is not None and find_dock().isVisible():
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_Escape)
            settle(0.8)
        d = find_dock()
        return d is None or not d.isVisible()

    def drag(dock, field, amount, label):
        handle = getattr(dock, "_foamcad_handle", None)
        check("%s: the card carries an in-canvas handle" % label, handle is not None)
        if handle is None:
            return None
        index = handle.chooser.findData(field)
        check("%s: the Drag chooser lists %r" % (label, field), index >= 0)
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
                handle.coin.SbVec3f(0, 0, 1), math.radians(amount)))
        else:
            handle.dragger.translation.setValue(amount / max(handle.scale, 1e-9), 0, 0)
        handle.on_motion(handle.dragger)
        after = widget.value()
        check("%s: dragging the %s handle moved the field %.4g -> %.4g" % (label, field, before, after),
              abs(after - before) > 1e-6)
        handle.on_finish(handle.dragger)
        settle(0.2)
        return widget.value()

    docs = []

    def new_doc(name):
        doc = FoamApp.newDocument(name)
        docs.append(doc.Name)
        FoamGui.activeDocument().activeView().viewAxonometric()
        return doc

    try:
        # ------------------------------------------------------------------ R1-m20, R1-m21, R1-m8
        doc = new_doc("D7SketchA")
        sk = new_sketch(doc, "CT")
        line("CT", (0, 0), (8, 0))
        line("CT", (10, 2), (10, 10))
        edit(doc, "CT")
        vp = sk.ViewObject
        check("R1-m20: Autoconstraints are on by default while drawing (%r)" % vp.Autoconstraints,
              vp.Autoconstraints is True)
        check("R1-m21: a Block entry exists in the ribbon (Lock menu)",
              any(a.objectName().endswith("Sketcher_ConstrainBlock") for a in window.findChildren(QtGui.QAction)))
        select(doc, ("CT", "Edge1"))
        FoamGui.runCommand("Sketcher_ConstrainBlock", 0)
        settle(0.6)
        check("R1-m21: Block on a picked line adds a Block constraint (%s)" % [c.Type for c in sk.Constraints],
              any(c.Type == "Block" for c in sk.Constraints))
        doc.undo()
        settle(0.3)
        check("R1-m21: one undo removes the Block constraint", not any(c.Type == "Block" for c in sk.Constraints))

        undo = doc.UndoCount
        select(doc, ("CT", "Edge1"), ("CT", "Edge2"))
        FoamGui.runCommand("FoamCAD_SketchCornerTrim", 0)
        settle(0.8)
        a, b = sk.Geometry[0], sk.Geometry[1]
        ok = (abs(a.EndPoint.x - 10) < 1e-6 and abs(a.EndPoint.y) < 1e-6 and abs(b.StartPoint.x - 10) < 1e-6
              and abs(b.StartPoint.y) < 1e-6 and abs(b.EndPoint.y - 10) < 1e-6)
        check("R1-m8: Corner Trim joins the two picked lines at (10, 0): (%s) (%s)" % (a.EndPoint, b.StartPoint), ok)
        check("R1-m8: Corner Trim joins them with a Coincident constraint",
              any(c.Type == "Coincident" for c in sk.Constraints))
        check("R1-m8: Corner Trim is one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
        doc.undo()
        settle(0.3)
        check("R1-m8: one undo restores the gap", abs(sk.Geometry[0].EndPoint.x - 8) < 1e-6)
        leave(doc)
        sk2 = new_sketch(doc, "CTpar")
        line("CTpar", (0, 0), (8, 0))
        line("CTpar", (0, 2), (8, 2))
        edit(doc, "CTpar")
        undo = doc.UndoCount
        select(doc, ("CTpar", "Edge1"), ("CTpar", "Edge2"))
        FoamGui.runCommand("FoamCAD_SketchCornerTrim", 0)
        settle(0.6)
        check("R1-m8: parallel lines are refused and nothing changes",
              doc.UndoCount == undo and sk2.GeometryCount == 2)
        leave(doc)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ R1-m9 Offset Entities
        doc = new_doc("D7SketchOffset")
        so = new_sketch(doc, "OffSk")
        line("OffSk", (0, 0), (10, 0))
        line("OffSk", (10, 0), (10, 10))
        edit(doc, "OffSk")
        select(doc, ("OffSk", "Edge1"), ("OffSk", "Edge2"))
        dock = run_command("FoamCAD_SketchOffsetEntities", "Offset Entities")
        if dock is not None:
            dock._foamcad_keep_box.setChecked(True)  # OD-1: as started by a double click, to go on after Enter
        check("R1-m9: Offset Entities opens the Options card", dock is not None)
        undo = doc.UndoCount
        if dock is not None:
            names = sorted(dock._foamcad_fields)
            check("R1-m9: the card shows distance, both sides and end caps (%s)" % names,
                  {"distance", "both", "cap"} <= set(names))
            dock._foamcad_fields["distance"][0].setValue(1.0)
            value = drag(dock, "distance", 1.5, "Offset Entities")
            # D9 (BUG-3017): releasing the handle only fills the value box; Enter applies the dragged distance as one
            # undo step. Undo it so the Preview / Esc steps start from the chain.
            check("R1-m9: releasing the dragged handle applies nothing yet",
                  so.GeometryCount == 2 and doc.UndoCount == undo)
            resolve(dock._foamcad_apply())
            settle(0.8)
            made = list(range(2, so.GeometryCount))
            check("R1-m9: Enter applies the dragged offset at %s mm: %.4f (undo %d -> %d)" % (
                value, length_of(so, made), undo, doc.UndoCount),
                  value is not None and doc.UndoCount == undo + 1
                  and abs(length_of(so, made) - 2 * (10.0 - value)) < 1e-6)
            settle(0.5)  # D5: two context polls; the commit's own change must not read as a stale model
            after_commit = dock._foamcad_status.text()
            check("D5: after the applied drag the open tool does not call the model changed (%r)" % after_commit,
                  "model changed" not in after_commit)
            doc.undo()
            settle(0.5)
            check("R1-m9: one undo removes the dragged offset", so.GeometryCount == 2 and doc.UndoCount == undo)
            # G-D7: the undo changed the model under the open tool, which then refuses a Preview ("The model
            # changed. Reopen this tool ..."); reopen it on the chain, as a user would.
            after_undo = dock._foamcad_status.text()
            check("D5: after the undo the open tool says the model changed, not 'committed' (%r)" % after_undo,
                  "model changed" in after_undo and "committed" not in after_undo)
            select(doc, ("OffSk", "Edge1"), ("OffSk", "Edge2"))
            dock = run_command("FoamCAD_SketchOffsetEntities", "Offset Entities (reopened)") or dock
            dock._foamcad_fields["distance"][0].setValue(2.5)
            planned = dock._foamcad_preview()
            settle(1.5)
            check("R1-m9: Preview plans the offset (%s)" % (planned.message[:60] if planned is not None else None),
                  planned is not None and (planned.status is LifecycleState.PLANNED
                                           or "in background" in planned.message))
            check("R1-m9: Preview commits nothing", so.GeometryCount == 2)
            from Gui import sketch_tools  # noqa: PLC0415 - PLAN-021 A3-08
            check("A3-08: the preview draws the offset curves as a ghost in the view",
                  sketch_tools._GHOST["node"] is not None and sketch_tools._GHOST["node"].getNumChildren() > 3)
            check("R1-m9: Esc closes the tool", esc_closes(dock))
            check("A3-08: closing the tool drops the ghost", sketch_tools._GHOST["node"] is None)
            check("R1-m9: Esc leaves the sketch and undo stack alone",
                  so.GeometryCount == 2 and doc.UndoCount == undo)
        select(doc, ("OffSk", "Edge1"), ("OffSk", "Edge2"))
        dock = run_command("FoamCAD_SketchOffsetEntities", "Offset Entities (commit)")
        if dock is not None:
            dock._foamcad_fields["distance"][0].setValue(2.0)
            result = resolve(dock._foamcad_apply())
            settle(0.8)
            check("R1-m9: Enter commits (%s)" % (result.message[:60] if result is not None else None),
                  result is not None and result.succeeded)
            check("R1-m9: one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
            made = list(range(2, so.GeometryCount))
            check("R1-m9: open chain offset 2 mm on its left: 8 + 8 = %.4f over %d curves" % (
                length_of(so, made), len(made)), abs(length_of(so, made) - 16.0) < 1e-6)
            doc.undo()
            settle(0.3)
            check("R1-m9: one undo removes the copies", so.GeometryCount == 2)
        select(doc, ("OffSk", "Edge1"), ("OffSk", "Edge2"))
        dock = run_command("FoamCAD_SketchOffsetEntities", "Offset Entities (both)")
        if dock is not None:
            dock._foamcad_fields["distance"][0].setValue(1.0)
            dock._foamcad_fields["both"][0].setChecked(True)
            settle(0.2)
            result = resolve(dock._foamcad_apply())
            settle(0.8)
            made = list(range(2, so.GeometryCount))
            expect = 18.0 + 20.0 + math.pi / 2
            check("R1-m9: both sides of the chain: 18 + 21.5708 = %.4f (got %.4f)" % (expect, length_of(so, made)),
                  result is not None and result.succeeded and abs(length_of(so, made) - expect) < 1e-4)
            doc.undo()
            settle(0.3)
        select(doc, ("OffSk", "Edge1"))
        dock = run_command("FoamCAD_SketchOffsetEntities", "Offset Entities (cap)")
        if dock is not None:
            dock._foamcad_fields["distance"][0].setValue(1.0)
            combo = dock._foamcad_fields["cap"][0]
            combo.setCurrentIndex(combo.findText("round"))
            settle(0.2)
            result = resolve(dock._foamcad_apply())
            settle(0.8)
            made = list(range(2, so.GeometryCount))
            expect = 20.0 + 2 * math.pi
            check("R1-m9: round caps close a line into a slot: 20 + 2 pi = %.4f (got %.4f)" % (
                expect, length_of(so, made)),
                  result is not None and result.succeeded and abs(length_of(so, made) - expect) < 1e-4)
            doc.undo()
            settle(0.3)
        select(doc)
        dock = run_command("FoamCAD_SketchOffsetEntities", "Offset Entities (nothing picked)")
        if dock is not None:
            undo = doc.UndoCount
            result = resolve(dock._foamcad_apply())
            settle(0.4)
            check("R1-m9: Enter with nothing picked is refused and changes nothing",
                  (result is None or not result.succeeded) and doc.UndoCount == undo and so.GeometryCount == 2)
            close_dock()
        leave(doc)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ R1-m10 Convert Entities
        doc = new_doc("D7SketchConvert")
        box = doc.addObject("Part::Box", "CBox")
        box.Length, box.Width, box.Height = 10.0, 20.0, 30.0
        doc.recompute()
        sp = new_sketch(doc, "ConvP")
        edit(doc, "ConvP")
        select(doc, ("CBox", "Face6"))
        dock = run_command("FoamCAD_SketchConvertEntities", "Convert Entities")
        check("R1-m10: Convert Entities opens the Options card", dock is not None)
        undo = doc.UndoCount
        if dock is not None:
            check("R1-m10: the card shows mode and keep-linked (%s)" % sorted(dock._foamcad_fields),
                  {"mode", "link"} <= set(dock._foamcad_fields))
            planned = dock._foamcad_preview()
            settle(1.5)
            check("R1-m10: Preview plans the projection (%s)" % (planned.message[:60] if planned else None),
                  planned is not None and (planned.status is LifecycleState.PLANNED
                                           or "in background" in planned.message))
            check("R1-m10: Preview commits nothing", sp.GeometryCount == 0)
            result = resolve(dock._foamcad_apply())
            settle(0.8)
            check("R1-m10: Enter commits the projection (%s)" % (result.message[:60] if result else None),
                  result is not None and result.succeeded)
            check("R1-m10: the top face became 4 lines, perimeter 60 (%d, %.4f)" % (
                sp.GeometryCount, length_of(sp, range(sp.GeometryCount))),
                  sp.GeometryCount == 4 and abs(length_of(sp, range(4)) - 60.0) < 1e-6)
            check("R1-m10: one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
            doc.undo()
            settle(0.3)
            check("R1-m10: one undo removes the lines", sp.GeometryCount == 0)
        select(doc, ("CBox", "Face6"))
        dock = run_command("FoamCAD_SketchConvertEntities", "Convert Entities (link)")
        if dock is not None:
            dock._foamcad_fields["link"][0].setChecked(True)
            settle(0.2)
            result = resolve(dock._foamcad_apply())
            settle(0.8)
            linked = sum(len(n) for _o, n in sp.ExternalGeometry)
            check("R1-m10: keep linked attaches the 4 edges as external geometry (%d ext, %d geo)" % (
                linked, sp.GeometryCount), result is not None and result.succeeded and linked == 4
                  and sp.GeometryCount == 0)
            doc.undo()
            settle(0.3)
        leave(doc)
        si = new_sketch(doc, "ConvI", offset=MM(15))
        edit(doc, "ConvI")
        select(doc, "CBox")
        dock = run_command("FoamCAD_SketchConvertEntities", "Convert Entities (intersect)")
        if dock is not None:
            combo = dock._foamcad_fields["mode"][0]
            combo.setCurrentIndex(combo.findText("intersect"))
            settle(0.2)
            result = resolve(dock._foamcad_apply())
            settle(0.8)
            check("R1-m10: Intersect cuts the body at z = 15: 4 lines, perimeter 60 (%d, %.4f)" % (
                si.GeometryCount, length_of(si, range(si.GeometryCount)) if si.GeometryCount else -1),
                  result is not None and result.succeeded and si.GeometryCount == 4
                  and abs(length_of(si, range(4)) - 60.0) < 1e-6, result.message[:80] if result else "")
        leave(doc)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ R1-B39 / R5-m8 Edit Dimension
        doc = new_doc("D7SketchDim")
        sd = new_sketch(doc, "DimSk")
        line("DimSk", (0, 0), (10, 0))
        invoke("CAD.SKETCH.CONSTRAINT.ADD", sketch="DimSk", constraint="horizontal", geometry=0)
        invoke("CAD.SKETCH.CONSTRAINT.ADD", sketch="DimSk", constraint="lock", geometry=0, point=1)
        invoke("CAD.SKETCH.CONSTRAINT.ADD", sketch="DimSk", constraint="distance", geometry=0, value=MM(10),
               name="Width")
        index = next(i for i, c in enumerate(sd.Constraints) if c.Name == "Width")
        edit(doc, "DimSk")
        select(doc, ("DimSk", "Constraint%d" % (index + 1)))
        undo = doc.UndoCount
        dock = run_command("FoamCAD_SketchEditDimension", "Edit Dimension")
        check("R1-B39: Edit Dimension opens the Options card on the picked dimension", dock is not None)
        if dock is not None:
            dock._foamcad_keep_box.setChecked(True)  # OD-1: as started by a double click, to go on
            check("R1-B39: the card holds the dimension's current value 10 (%s)" % dock._foamcad_fields["value"][0].value(),
                  abs(dock._foamcad_fields["value"][0].value() - 10.0) < 1e-9)
            value = drag(dock, "value", 4.0, "Edit Dimension")
            check("R5-m8: the dragged handle value reached the field (%s)" % value, value is not None and abs(value - 10) > 1e-6)
            # D9 (BUG-3017): the release only fills the box; Enter applies it
            check("R1-B39: releasing the dragged handle applies nothing yet",
                  abs(sd.Geometry[0].length() - 10.0) < 1e-6 and doc.UndoCount == undo)
            resolve(dock._foamcad_apply())
            settle(0.8)
            check("R1-B39: Enter applies the dragged value: line %.4f (undo %d -> %d)" % (
                sd.Geometry[0].length(), undo, doc.UndoCount),
                  value is not None and abs(sd.Geometry[0].length() - value) < 1e-6 and doc.UndoCount == undo + 1)
            check("R1-B39: Esc closes the tool", esc_closes(dock))
            check("R1-B39: Esc keeps the applied drag and adds no undo step",
                  value is not None and abs(sd.Geometry[0].length() - value) < 1e-6 and doc.UndoCount == undo + 1)
            doc.undo()
            settle(0.3)
            check("R1-B39: one undo restores the line to 10 and the undo stack",
                  abs(sd.Geometry[0].length() - 10.0) < 1e-6 and doc.UndoCount == undo)
        select(doc, ("DimSk", "Constraint%d" % (index + 1)))
        dock = run_command("FoamCAD_SketchEditDimension", "Edit Dimension (commit)")
        if dock is not None:
            dock._foamcad_fields["value"][0].setValue(14.0)
            planned = dock._foamcad_preview()
            settle(1.2)
            check("R1-B39: Preview plans the new value (%s)" % (planned.message[:60] if planned else None),
                  planned is not None and (planned.status is LifecycleState.PLANNED
                                           or "in background" in planned.message))
            check("R1-B39: Preview leaves the line at 10", abs(sd.Geometry[0].length() - 10.0) < 1e-9)
            result = resolve(dock._foamcad_apply())
            settle(0.8)
            check("R1-B39: Enter sets the dimension: line length %.4f" % sd.Geometry[0].length(),
                  result is not None and result.succeeded and abs(sd.Geometry[0].length() - 14.0) < 1e-6)
            check("R1-B39: one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
            doc.undo()
            settle(0.3)
            check("R1-B39: one undo restores 10", abs(sd.Geometry[0].length() - 10.0) < 1e-6)
        leave(doc)
        sr = new_sketch(doc, "RadSk")
        invoke("CAD.SKETCH.GEOMETRY.CREATE", sketch="RadSk", geometry="circle", center=[MM(0), MM(0)], radius=MM(5))
        invoke("CAD.SKETCH.CONSTRAINT.ADD", sketch="RadSk", constraint="radius", geometry=0, value=MM(5))
        edit(doc, "RadSk")
        select(doc)
        dock = run_command("FoamCAD_SketchEditDimension", "Edit Dimension (radius, the only dimension)")
        check("R1-B39: with one dimension in the sketch the tool opens without a pick", dock is not None)
        if dock is not None:
            value = drag(dock, "value", 3.0, "Edit Dimension (radius)")
            handle = getattr(dock, "_foamcad_handle", None)
            print("  radius handle: frame=%r dragger=%r pill=%r constraints=%r" % (
                getattr(dock, "_foamcad_frame", None) and dock._foamcad_frame(handle, "value"),
                getattr(handle, "dragger", None), getattr(handle, "pill", None),
                [(c.Type, c.First, c.Value) for c in sr.Constraints]), flush=True)
            dock._foamcad_fields["value"][0].setValue(8.0)
            result = resolve(dock._foamcad_apply())
            settle(0.8)
            try:
                shown = dock._foamcad_status.text()
            except (RuntimeError, AttributeError):
                shown = "(dock closed)"
            print("  radius apply: %r status %r" % (getattr(result, "message", result), shown), flush=True)
            check("R1-B39: radius set to 8 mm (%.4f)" % sr.Geometry[0].Radius,
                  result is not None and result.succeeded and abs(sr.Geometry[0].Radius - 8.0) < 1e-6)
        leave(doc)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ R1-B38 Sketch Fillet
        doc = new_doc("D7SketchFillet")
        sf = new_sketch(doc, "FilSk")
        line("FilSk", (0, 0), (10, 0))
        line("FilSk", (10, 0), (10, 10))
        invoke("CAD.SKETCH.CONSTRAINT.ADD", sketch="FilSk", constraint="coincident", geometry=0, point=2,
               other_geometry=1, other_point=1)
        edit(doc, "FilSk")
        corner = None
        for i in range(1, 8):
            try:
                g, p = sf.getGeoVertexIndex(i - 1)
            except Exception:
                break
            if g == 0 and p == 2:
                corner = i
        select(doc, ("FilSk", "Vertex%d" % (corner or 2)))
        from Gui import options_host as _od1
        _od1.launched(True)  # OD-1: as started by a double click, to go on
        FoamGui.runCommand("FoamCAD_SketchFillet", 0)
        settle(0.8)
        fdock = window.findChild(QtWidgets.QDockWidget, "FoamCADSketchFillet")
        check("R1-B38: Sketch Fillet opens", fdock is not None and fdock.isVisible())
        if fdock is not None:
            targets = fdock._foamcad_targets.text()
            check("R1-B38: the corner picked BEFORE the tool opened is already read (%r)" % targets,
                  "corner" in targets)
            # A3-07: the fillet arc is ghosted at the typed radius, follows a change, and nothing is committed
            from Gui import sketch_tools
            geometry, undo = sf.GeometryCount, doc.UndoCount
            first_ghost = sketch_tools._GHOST["node"]
            check("A3-07: the fillet arc is ghosted before Enter", first_ghost is not None)
            fdock._foamcad_radius.setValue(fdock._foamcad_radius.value() + 0.5)  # a different value: one signal
            settle(0.3)
            check("A3-07: the ghost follows the radius (a new arc drawn)",
                  sketch_tools._GHOST["node"] is not None and sketch_tools._GHOST["node"] is not first_ghost)
            check("A3-07: the ghost commits nothing (%d -> %d geometries, undo %d -> %d)"
                  % (geometry, sf.GeometryCount, undo, doc.UndoCount),
                  sf.GeometryCount == geometry and doc.UndoCount == undo)
            fdock._foamcad_radius.setValue(2.5)
            undo = doc.UndoCount
            result = resolve(fdock._foamcad_apply())
            settle(0.8)
            check("R1-B38: Enter fillets in one undo step (%d -> %d)" % (undo, doc.UndoCount),
                  result is not None and result.succeeded and doc.UndoCount == undo + 1)
            check("A3-07: the ghost is gone after Enter", sketch_tools._GHOST["node"] is None)
            # BUG-2603: the tool stays armed after a fillet (A3-07: each further pick is filleted at once), so
            # close it before picking the corner again; otherwise that pick fillets and nothing is left to ghost
            fdock._foamcad_close()
            settle(0.2)
            doc.undo()
            settle(0.3)
            select(doc, ("FilSk", "Vertex%d" % (corner or 2)))
            FoamGui.runCommand("FoamCAD_SketchFillet", 0)
            settle(0.8)
            fdock = window.findChild(QtWidgets.QDockWidget, "FoamCADSketchFillet")
            check("R1-B38: the radius is remembered for the next fillet (%s)" % (
                fdock._foamcad_radius.value() if fdock else None),
                  fdock is not None and abs(fdock._foamcad_radius.value() - 2.5) < 1e-9)
            if fdock is not None:
                geometry, undo = sf.GeometryCount, doc.UndoCount
                check("A3-07: the ghost is back on the second open", sketch_tools._GHOST["node"] is not None)
                QtTest.QTest.keyClick(fdock._foamcad_radius, QtCore.Qt.Key_Escape)
                settle(0.4)
                check("A3-07: Esc removes the ghost and commits nothing (%d -> %d, undo %d -> %d)"
                      % (geometry, sf.GeometryCount, undo, doc.UndoCount),
                      sketch_tools._GHOST["node"] is None and sf.GeometryCount == geometry
                      and doc.UndoCount == undo)
                still = window.findChild(QtWidgets.QDockWidget, "FoamCADSketchFillet")
                if still is not None and still.isVisible():
                    still._foamcad_close()
                settle(0.3)
        leave(doc)
        FoamApp.closeDocument(doc.Name)

        # A3-07 arcs: a line-arc pick ghosts the tangent circle the stock fillet makes (line x=3, arc r 5 about
        # the origin 0..90 deg, R 1: centre (2, sqrt 32)); a pair that never meets ghosts nothing
        doc = new_doc("D7SketchFilletArc")
        sa = new_sketch(doc, "FilArc")
        line("FilArc", (3, 0), (3, 10))
        r = invoke("CAD.SKETCH.GEOMETRY.CREATE", sketch="FilArc", geometry="arc", center=[MM(0), MM(0)],
                   radius=MM(5), start_angle=Quantity(0, "deg"), end_angle=Quantity(90, "deg"))
        check("A3-07 arc: the arc is drawn", r is not None and r.succeeded)
        line("FilArc", (9, 0), (9, 10))
        edit(doc, "FilArc")
        on_arc = (5.0 * math.cos(math.radians(80)), 5.0 * math.sin(math.radians(80)))
        from Gui import sketch_tools
        for label, pick, want in (("line-arc", (("Edge1", (3.0, 8.0)), ("Edge2", on_arc)), True),
                                  ("never-meeting line-arc", (("Edge3", (9.0, 5.0)), ("Edge2", on_arc)), False)):
            FoamGui.Selection.clearSelection()
            for sub, (x, y) in pick:
                FoamGui.Selection.addSelection(doc.Name, "FilArc", sub, x, y, 0.0)
            settle(0.4)
            FoamGui.runCommand("FoamCAD_SketchFillet", 0)
            settle(0.8)
            adock = window.findChild(QtWidgets.QDockWidget, "FoamCADSketchFillet")
            if adock is None:
                check("A3-07 arc: Sketch Fillet opens on the %s pick" % label, False)
                continue
            adock._foamcad_radius.setValue(1.0)
            settle(0.3)
            node = sketch_tools._GHOST["node"]
            check("A3-07 arc: the %s pick %s" % (label, "is ghosted" if want else "ghosts nothing"),
                  (node is not None) == want)
            if want:
                count, undo = sa.GeometryCount, doc.UndoCount
                result = resolve(adock._foamcad_apply())
                settle(0.8)
                made = [g for g in sa.Geometry[count - 1:] if hasattr(g, "Center") and abs(g.Radius - 1.0) < 1e-6]
                centre = made[-1].Center if made else None
                check("A3-07 arc: the stock fillet lands on the ghosted circle (centre %s, want (2, 5.6569))"
                      % ((None if centre is None else (round(centre.x, 4), round(centre.y, 4))),),
                      result is not None and result.succeeded and centre is not None
                      and abs(centre.x - 2.0) < 1e-6 and abs(centre.y - math.sqrt(32.0)) < 1e-6)
                doc.undo()
                settle(0.3)
            still = window.findChild(QtWidgets.QDockWidget, "FoamCADSketchFillet")
            if still is not None and still.isVisible():
                still._foamcad_close()
            settle(0.3)
        leave(doc)
        FoamApp.closeDocument(doc.Name)

        # ------------------------------------------------------------------ R1-C3 New Sketch on a face
        doc = new_doc("D7SketchFace")
        cube = doc.addObject("Part::Box", "FBox")
        cube.Length, cube.Width, cube.Height = 10.0, 10.0, 30.0
        doc.recompute()
        before = {o.Name for o in doc.Objects}
        select(doc, ("FBox", "Face6"))
        undo = doc.UndoCount
        FoamGui.runCommand("FoamCAD_CreateSketch", 0)
        settle(1.0)
        new = [o for o in doc.Objects if o.Name not in before and o.TypeId == "Sketcher::SketchObject"]
        check("R1-C3: one command on a picked face makes a sketch (%s)" % [o.Name for o in new], len(new) == 1)
        if new:
            top_z = new[0].getGlobalPlacement().Base.z
            check("R1-C3: the sketch sits on the picked top face (z = %.4f)" % top_z, abs(top_z - 30.0) < 1e-6)
            check("R1-C3: the sketch is attached to the face (%r)" % (new[0].AttachmentSupport,),
                  bool(new[0].AttachmentSupport))
            check("R1-C3: the sketch is open for drawing",
                  FoamGui.getDocument(doc.Name).getInEdit() is not None)
            check("R1-C3: one undo step for the face sketch (%d -> %d)" % (undo, doc.UndoCount),
                  doc.UndoCount == undo + 1)
        leave(doc)
        FoamApp.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the check ran to the end without an exception", False)
    finally:
        close_dock()
        for name in docs:
            try:
                FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001
                pass
    print("\nD7 SKETCH GUI: %d pass, %d fail" % (passed, failed), flush=True)


main()
