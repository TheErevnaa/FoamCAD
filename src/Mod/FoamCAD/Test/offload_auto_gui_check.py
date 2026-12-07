# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: the DEFAULT (no switch set) offloads a large Boolean and keeps small ones in process (BUG-368).

With neither FOAMCAD_OFFLOAD nor the OffloadModelling preference set, `Gui.offload_host.mode()` is "auto":
a Cut whose operands hold at least `offload_tasks.AUTO_MIN_FACES` faces goes to the FoamCADCmd worker (the
GUI keeps painting), a small one runs in process as before. Drives the real `Gui.commands.invoke`.
"""
import os
import sys
import time
import traceback

# BUG-3038: this check drives the offload worker service, which invoke uses only in the inline execution mode;
# the default scheduled route runs a command on the GUI process's own pool (job_host.mode reads this per call)
os.environ["FOAMCAD_EXECUTION"] = "inline"


def main():
    import FoamApp
    import Part
    from PySide6 import QtWidgets

    os.environ.pop("FOAMCAD_OFFLOAD", None)
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    docs = []

    def pump(done, timeout):
        end = time.time() + timeout
        worst = 0.0
        last = time.perf_counter()
        while time.time() < end and not done():
            app.processEvents()
            time.sleep(0.005)
            now = time.perf_counter()
            worst = max(worst, now - last)
            last = now
        return done(), worst

    def plate(name, holes):
        doc = FoamApp.newDocument(name)
        doc.UndoMode = 1
        docs.append(doc)
        doc.addObject("Part::Feature", "Base").Shape = Part.makeBox(400, 400, 20)
        tools = [Part.makeCylinder(2, 40, FoamApp.Vector(10 + 12 * i, 10 + 12 * j, -10))
                 for i in range(holes) for j in range(holes)]
        doc.addObject("Part::Feature", "Tool").Shape = Part.makeCompound(tools)
        doc.recompute()
        return doc

    try:
        from Gui import offload_host
        from Gui.commands import invoke, session
        from Gui.offload_host import host
        from foamcad.cad import offload_tasks
        check("no switch is set, so the mode is auto (got %r)" % offload_host.mode(), offload_host.mode() == "auto")
        pump(lambda: False, float(os.environ.get("FOAMCAD_OFFLOAD_WARMUP", "6")))

        small = plate("OffloadAutoSmall", 2)
        FoamApp.setActiveDocument(small.Name)
        facade = session(small)
        before = len(host().service_for(small, facade).jobs())
        invoke("CAD.BOOLEAN.CUT", base="Base", tool="Tool", refine=True)
        check("a small Cut stays in process (%d faces, threshold %d)" % (
            offload_tasks.face_count(small.getObject("Base").Shape) + offload_tasks.face_count(small.getObject("Tool").Shape),
            offload_tasks.AUTO_MIN_FACES),
              len(host().service_for(small, facade).jobs()) == before and small.getObject("Cut") is not None)

        large = plate("OffloadAutoLarge", 30)
        FoamApp.setActiveDocument(large.Name)
        facade = session(large)
        before = len(host().service_for(large, facade).jobs())
        began = time.perf_counter()
        invoke("CAD.BOOLEAN.CUT", base="Base", tool="Tool", refine=True)
        submit_s = time.perf_counter() - began
        jobs = host().service_for(large, facade).jobs()
        job = jobs[-1] if len(jobs) > before else None
        # BUG-3038: the hand-off answers with the offload job's Receipt (offload_host.submit_receipt); the check
        # reads the job, not the Receipt (a routed result is read only through then=, test_invoke_result_use)
        check("a large Cut is handed to the worker by default and returns at once (%.2f s)" % submit_s,
              job is not None and submit_s < 5.0)
        if job is not None:
            _f, early = pump(lambda: job.done.is_set(), 2.0)
            finished, worst = pump(lambda: job.done.is_set(), 1800)
            check("the job committed (%s: %s)" % (job.outcome and job.outcome.value, job.detail),
                  finished and job.outcome.value == "committed")
            print("OFFLOAD AUTO gaps: first 2 s %.3f s, while computing %.3f s" % (early, worst), flush=True)
            check("the event loop stayed responsive while it computed (gap %.0f ms < 500 ms)" % (worst * 1000),
                  worst < 0.5)
            check("the Cut exists", large.getObject("Cut") is not None)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for doc in docs:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("OFFLOAD AUTO GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "offload_auto_gui_check"):
    sys.exit(main())
