# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P7-NAT: native-command broker and open router, live GUI (design P7/DES/DESIGN.md sections 2 and 6).

Run: python Distribution/gui_evidence.py --script Test/native_tasks_gui_check.py --timeout 900 --skip-build-check --json <out>

For each default family the brokered run is compared with the stock run on a twin document:
  * Part_Cut (family part): same volume and face count, one more undo step in both;
  * Std_Delete / Std_Copy + Std_Paste (family edit);
  * Sketcher_LeaveSketch on a dimension edited while in edit (family sketch): the dependent extrusion follows;
  * Std_Refresh -> DOC.RECOMPUTE; Hold Rebuild is left alone;
  * a synthetic drop of a STEP file on the main window becomes DOC.IMPORT.STEP (facade revision advances).
It also records the GUI-thread stall events that fall inside each brokered flush (the 50 ms T1 rule is reported).
Measurements go to FOAMCAD_NT_OUT (default: Plan/artifacts/multicore-20261106/P7/W4NAT/native_tasks_gui.json).
"""
import json
import os
import sys
import tempfile
import time
import traceback

OUT_DEFAULT = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-native_tasks_gui_check-native_tasks_gui.json")
T1_MS = 50.0


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    module = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for path in (module, os.path.join(module, "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    from Gui import native_tasks, stall_monitor
    from job_wait import resolve, wait_idle

    results = []
    report = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "t1_ms": T1_MS, "flush_stalls": {}}

    def check(label, ok, detail=""):
        results.append(bool(ok))
        print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)

    monitor = stall_monitor.active() or stall_monitor.start(100.0)
    old_threshold = monitor.threshold_ms
    monitor.threshold_ms = T1_MS

    def settle(ms=200):
        QtTest.QTest.qWait(ms)

    def drain():
        """Pump until the broker's flush timer fired and the pool is idle."""
        end = time.time() + 120
        while time.time() < end:
            settle(60)
            if not native_tasks._pending and wait_idle(30.0):
                return True
        return False

    def box(doc, name, length, x=0.0):
        obj = doc.addObject("Part::Box", name)
        obj.Length, obj.Width, obj.Height = length, 10.0, 10.0
        obj.Placement.Base = FoamApp.Vector(x, 0, 0)
        doc.recompute()
        return obj

    def select(*objs):
        FoamGui.Selection.clearSelection()
        for obj in objs:
            FoamGui.Selection.addSelection(obj)

    def shape_key(obj):
        return round(obj.Shape.Volume, 6), len(obj.Shape.Faces)

    docs = []
    try:
        for tag in ("broker", "stock"):
            doc = FoamApp.newDocument("NT_" + tag)
            docs.append(doc)
        broker_doc, stock_doc = docs
        settle(400)

        # ---- family part: Part_Cut, brokered against stock ---------------------------------------------------------
        keys = {}
        for tag, doc, run in (("broker", broker_doc, native_tasks.run_command), ("stock", stock_doc, FoamGui.runCommand)):
            FoamApp.setActiveDocument(doc.Name)
            a, b = box(doc, "A", 40.0), box(doc, "B", 20.0, 10.0)
            undo_before = doc.UndoCount
            mark = len(monitor.events)
            select(a, b)
            run("Part_Cut")
            if tag == "broker" and "part" not in native_tasks.INLINE_FAMILIES:
                check("Part_Cut ran with the document frozen", doc.RecomputesFrozen, doc.RecomputesFrozen)
                check("the broker has one pending flush", list(native_tasks._pending) == [doc.Name])
            check("%s: drain" % tag, drain())
            cut = doc.getObject("Cut")
            check("%s: the Cut exists" % tag, cut is not None)
            check("%s: the document is unfrozen again" % tag, not doc.RecomputesFrozen)
            check("%s: nothing left touched" % tag, not [o.Name for o in doc.Objects if "Touched" in o.State],
                  [o.Name for o in doc.Objects if "Touched" in o.State])
            if cut is not None:
                keys[tag] = shape_key(cut)
            report["flush_stalls"]["Part_Cut/" + tag] = [round(e["blocked_ms"], 1) for e in monitor.events[mark:]]
            keys[tag + "_undo"] = doc.UndoCount - undo_before
        check("brokered Part_Cut == stock Part_Cut (volume, faces) %s" % (keys.get("broker"),),
              keys.get("broker") == keys.get("stock") and keys.get("broker") is not None, keys)
        check("one undo step either way", keys["broker_undo"] == keys["stock_undo"], (keys["broker_undo"], keys["stock_undo"]))
        report["Part_Cut"] = keys

        # ---- family edit: Std_Delete, Std_Copy + Std_Paste ----------------------------------------------------------
        FoamApp.setActiveDocument(broker_doc.Name)
        lone = box(broker_doc, "Lone", 5.0, 100.0)
        count = len(broker_doc.Objects)
        select(lone)
        native_tasks.run_command("Std_Copy")
        native_tasks.run_command("Std_Paste")
        check("Std_Paste (edit family) drained", drain())
        check("Std_Paste added an object", len(broker_doc.Objects) == count + 1, (count, len(broker_doc.Objects)))
        select(lone)
        native_tasks.run_command("Std_Delete")
        check("Std_Delete (edit family) drained", drain())
        check("Std_Delete removed the object", broker_doc.getObject("Lone") is None)
        check("no document is left frozen", not broker_doc.RecomputesFrozen)

        # ---- BUG-2260: undo counts of the edit family, brokered against stock -------------------------------------
        undo_counts = {}
        for tag, doc, run in (("broker", broker_doc, native_tasks.run_command), ("stock", stock_doc, FoamGui.runCommand)):
            FoamApp.setActiveDocument(doc.Name)
            item = box(doc, "UndoItem", 5.0, 300.0)
            select(item)
            run("Std_Copy")
            before = doc.UndoCount
            run("Std_Paste")
            drain()
            undo_counts[tag + "_paste"] = doc.UndoCount - before
            select(item)
            before = doc.UndoCount
            run("Std_Delete")
            drain()
            undo_counts[tag + "_delete"] = doc.UndoCount - before
        check("Std_Paste: one undo step either way", undo_counts["broker_paste"] == undo_counts["stock_paste"], undo_counts)
        check("Std_Delete: one undo step either way", undo_counts["broker_delete"] == undo_counts["stock_delete"], undo_counts)
        report["undo_counts"] = undo_counts

        # ---- Hold Rebuild is the user's: the broker must not take it ------------------------------------------------
        broker_doc.RecomputesFrozen = True
        pending_before = dict(native_tasks._pending)
        select(broker_doc.getObject("A"), broker_doc.getObject("B"))
        native_tasks.run_command("Part_Fuse")
        settle(500)
        check("Hold Rebuild untouched by a brokered command", broker_doc.RecomputesFrozen and native_tasks._pending == pending_before)
        broker_doc.RecomputesFrozen = False
        broker_doc.recompute()  # fixture: leave a clean document

        # ---- Std_Refresh = DOC.RECOMPUTE -------------------------------------------------------------------------
        # W7-X35: Refresh rebuilds the ACTIVE document; the undo-count loop above left the stock document active, so
        # the broker document's box stayed Touched (probe W7/X35/live/probe_refresh: the active document rebuilds).
        FoamApp.setActiveDocument(broker_doc.Name)
        settle(200)
        target = broker_doc.getObject("A")
        target.Length = 41.0
        check("a property write leaves the box touched", "Touched" in target.State)
        receipt = native_tasks.run_command("Std_Refresh")
        resolve(receipt)
        wait_idle(60.0)
        check("Std_Refresh rebuilt it through the facade", "Touched" not in target.State and abs(target.Shape.Volume - 4100.0) < 1e-6,
              (target.State, target.Shape.Volume))

        # ---- family sketch: Sketcher_LeaveSketch ----------------------------------------------------------------
        import Sketcher
        FoamApp.setActiveDocument(broker_doc.Name)
        sketch = broker_doc.addObject("Sketcher::SketchObject", "NTSketch")
        pts = [FoamApp.Vector(0, 0, 0), FoamApp.Vector(10, 0, 0), FoamApp.Vector(10, 10, 0), FoamApp.Vector(0, 10, 0)]
        for i in range(4):
            sketch.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
        for i in range(4):
            sketch.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
        sketch.addConstraint(Sketcher.Constraint("Horizontal", 0))
        sketch.addConstraint(Sketcher.Constraint("Horizontal", 2))
        sketch.addConstraint(Sketcher.Constraint("Vertical", 1))
        sketch.addConstraint(Sketcher.Constraint("Vertical", 3))
        width = sketch.addConstraint(Sketcher.Constraint("DistanceX", 0, 1, 0, 2, 10.0))
        sketch.addConstraint(Sketcher.Constraint("DistanceY", 1, 1, 1, 2, 10.0))
        sketch.addConstraint(Sketcher.Constraint("Coincident", 0, 1, -1, 1))
        sketch.renameConstraint(width, "W")
        extrusion = broker_doc.addObject("Part::Extrusion", "NTExtrude")
        extrusion.Base, extrusion.DirMode, extrusion.LengthFwd, extrusion.Solid = sketch, "Normal", 10.0, True
        broker_doc.recompute()
        base_volume = extrusion.Shape.Volume
        check("sketch fixture solid is 10 x 10 x 10", abs(base_volume - 1000.0) < 1e-6, base_volume)
        FoamGui.ActiveDocument.setEdit(sketch.Name)
        settle(300)
        sketch.setDatum("W", 30.0)
        mark = len(monitor.events)
        leave_undo_before = broker_doc.UndoCount
        native_tasks.run_command("Sketcher_LeaveSketch")
        check("Leave Sketch (sketch family) drained", drain())
        # BUG-2260: the sketch family's undo count was not measured; the deferred recompute adds none
        report.setdefault("undo_counts", {})["broker_leave_sketch"] = broker_doc.UndoCount - leave_undo_before
        check("Leave Sketch: at most one undo step", broker_doc.UndoCount - leave_undo_before <= 1,
              broker_doc.UndoCount - leave_undo_before)
        check("the sketch is out of edit mode", FoamGui.ActiveDocument.getInEdit() is None)
        check("the extrusion followed the dimension (30 x 10 x 10)", abs(extrusion.Shape.Volume - 3000.0) < 1e-6,
              extrusion.Shape.Volume)
        report["flush_stalls"]["Sketcher_LeaveSketch"] = [round(e["blocked_ms"], 1) for e in monitor.events[mark:]]

        # ---- open router: a synthetic drop of a STEP file --------------------------------------------------------
        from Gui import open_router
        from Gui.commands import session
        step = os.path.join(tempfile.mkdtemp(prefix="nt_drop_"), "dropped.step")
        Part.makeBox(7, 8, 9).exportStep(step)
        check("the router would consume the STEP drop", open_router.consumes([step]))
        flt = open_router.install_open_router()
        check("the drop filter is installed on the main window", flt is not None)
        FoamApp.setActiveDocument(broker_doc.Name)
        head_before = session(broker_doc).head
        window = FoamGui.getMainWindow()
        mime = QtCore.QMimeData()
        mime.setUrls([QtCore.QUrl.fromLocalFile(step)])
        # Qt delivers a Drop only to a widget that accepted the DragEnter before it, as a real drag does.
        enter = QtGui.QDragEnterEvent(QtCore.QPoint(50, 50), QtCore.Qt.CopyAction, mime, QtCore.Qt.LeftButton,
                                      QtCore.Qt.NoModifier)
        QtWidgets.QApplication.sendEvent(window, enter)
        event = QtGui.QDropEvent(QtCore.QPointF(50, 50), QtCore.Qt.CopyAction, mime, QtCore.Qt.LeftButton,
                                 QtCore.Qt.NoModifier)
        event.setAccepted(False)
        QtWidgets.QApplication.sendEvent(window, event)
        check("the filter took the drop", event.isAccepted())
        end = time.time() + 120
        while time.time() < end and session(broker_doc).head == head_before:
            settle(100)
        wait_idle(60.0)
        check("the drop became a facade revision (DOC.IMPORT.STEP)", session(broker_doc).head != head_before,
              (head_before, session(broker_doc).head))
        check("the imported solid has the box volume", any(abs(getattr(getattr(o, "Shape", None), "Volume", 0) - 504.0) < 1e-6
                                                         for o in broker_doc.Objects), [o.Name for o in broker_doc.Objects])
        native_drop = open_router.consumes([os.path.join(os.path.dirname(step), "x.FCStd")])
        check("a native-only drop is left to the stock handler", not native_drop)

        worst = max([ms for v in report["flush_stalls"].values() for ms in v] or [0.0])
        report["worst_flush_stall_ms"] = worst
        print("GUI turns over %g ms during the brokered flushes: %s (worst %.1f ms)" % (T1_MS, report["flush_stalls"], worst),
              flush=True)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the check completed without exception", False)
    finally:
        monitor.threshold_ms = old_threshold
        native_tasks._pending.clear()
        for doc in docs:
            try:
                doc.RecomputesFrozen = False
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
        out = os.environ.get("FOAMCAD_NT_OUT", OUT_DEFAULT)
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "w", encoding="utf-8") as handle:
                json.dump(report, handle, indent=1)
            print("wrote", out, flush=True)
        except OSError as exc:
            print("could not write", out, exc, flush=True)
    assert all(results), "native tasks GUI check failed"


if __name__ in ("__main__", "native_tasks_gui_check"):
    main()
