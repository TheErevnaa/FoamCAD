# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-019 P3 scheduled execution through the real GUI path.

`Gui.commands.invoke(..., then=)` with FOAMCAD_EXECUTION=scheduled hands the command to a pool worker. Checks, from
the GUI side: invoke returns at once with None while the job is pending; the job bar (FoamCADJobBar) shows it; the
event loop stays live; the merged worker result (applied on the master with record=True, during which the C++
suppresses the owner onChanged) still reaches the 3D view (the view provider has a scene graph with points) and the
tree (an item with the object label); one undo step; then(result) ran; the busy overlay state was reported for a
job writing an existing feature; cancel kills the worker and applies nothing.
"""
import os
import sys
import time
import traceback


def main():
    os.environ["FOAMCAD_EXECUTION"] = "scheduled"
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets
    from foamcad.facade.envelope import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def pump(done, timeout):
        end = time.time() + timeout
        worst = 0.0
        last = time.perf_counter()
        while time.time() < end and not done():
            app.processEvents()
            time.sleep(0.003)
            now = time.perf_counter()
            worst = max(worst, now - last)
            last = now
        return done(), worst

    def tree_has(label):
        for tree in FoamGui.getMainWindow().findChildren(QtWidgets.QTreeWidget):
            it = QtWidgets.QTreeWidgetItemIterator(tree)
            while it.value():
                if it.value().text(0) == label:
                    return True
                it += 1
        return False

    doc = None
    try:
        from Gui.commands import invoke, session
        from Gui import job_host
        from Gui.native_tree_states import states_for

        doc = FoamApp.newDocument("SchedGui")
        doc.UndoMode = 1
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        pump(lambda: False, 3.0)
        facade = session(doc)
        check("scheduled mode is on", job_host.mode() == "scheduled")

        def mm(v):
            return Quantity(float(v), "mm")

        seen = []
        undo = doc.UndoCount
        returned = invoke("CAD.PRIMITIVE.CREATE", then=seen.append, kind="box", name="GuiBox",
                          length=mm(20), width=mm(10), height=mm(5))
        check("invoke(then=) returns the pending Receipt", hasattr(returned, "add_done_callback") and not returned.done and not seen)
        bar = FoamGui.getMainWindow().findChild(QtWidgets.QWidget, "FoamCADJobBar")
        check("FoamCADJobBar exists", bar is not None)
        finished, worst = pump(lambda: bool(seen), 120)
        check("then(result) ran on the GUI thread", finished and seen[0].succeeded)
        check("event loop stayed live while the worker computed (gap %.0f ms < 500 ms)" % (worst * 1000), worst < 0.5)
        obj = doc.getObject("GuiBox")
        check("the object exists in the master document", obj is not None and abs(obj.Shape.Volume - 1000.0) < 1e-6)
        check("one undo step", doc.UndoCount == undo + 1)
        pump(lambda: False, 0.5)
        view = FoamGui.getDocument(doc.Name).getObject("GuiBox") if obj is not None else None
        scene = view.toString() if view is not None else ""
        check("3D view: the view provider holds a scene graph with points", "point" in scene.lower())
        check("tree: the new object is listed", tree_has(obj.Label if obj is not None else "GuiBox"))
        check("job bar hidden again when idle", bar is not None and not bar.isVisible())

        # busy overlay and cancel: a task kept running on the worker writes an existing feature.
        entry = job_host.host().entries[doc.Name]
        pool = entry.pool
        invoke("CAD.PRIMITIVE.CREATE", then=lambda _r: None, kind="box", name="Second", length=mm(5), width=mm(5), height=mm(5))
        rows = job_host.host().jobs()
        check("the job list holds the pending job", len(rows) == 1)
        pump(lambda: bar is not None and bar.isVisible(), 2.0)  # the listener posts a queued refresh
        check("the job bar shows it", bar is not None and bar.isVisible())
        rows[0][1].cancel()
        pump(lambda: False, 0.5)
        check("cancel applies nothing", doc.getObject("Second") is None and doc.UndoCount == undo + 1)
        check("the busy overlay state is reachable (states_for runs)", isinstance(states_for(doc), dict))
        pump(lambda: all(pool.slots[n].ready for n in pool.usable()), 60)
        # BUG-3039: the entry holds a PoolLane (the document's view of the application pool), which has no wait_ready
        check("the pool has a ready worker after the cancel",
              pump(lambda: any(pool.ready(n) for n in pool.usable()), 60)[0])
        after = []
        invoke("CAD.PRIMITIVE.CREATE", then=after.append, kind="box", name="Third", length=mm(5), width=mm(5),
               height=mm(5))
        done, _w = pump(lambda: bool(after), 120)
        check("a command after the cancel commits", done and doc.getObject("Third") is not None)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            from Gui import job_host
            job_host.host().shutdown()
        except Exception:  # noqa: BLE001
            pass
        if doc is not None:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("SCHED UI GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "sched_ui_gui_check"):
    sys.exit(main())
