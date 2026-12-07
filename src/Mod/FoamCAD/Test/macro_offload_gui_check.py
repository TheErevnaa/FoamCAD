# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-1093, offloaded operations and the operation macro.

With offloading on (FOAMCAD_OFFLOAD=1), `Gui.commands.invoke` hands CAD.BOOLEAN.CUT to a worker
and returns None; the commit arrives later on the GUI thread. This check verifies, through the
real Record/Play Operations commands:

* a Cut computed in a worker while recording is kept as a macro step (it used to be dropped),
* playing that macro back on a fresh document runs the step in-process and reports success
  (an offloaded replay step used to return None, which stopped the replay at step 1).
"""
import os
import sys
import tempfile
import time
import traceback

# BUG-3038: this check drives the offload worker service, which invoke uses only in the inline execution mode;
# the default scheduled route runs a command on the GUI process's own pool (job_host.mode reads this per call)
os.environ["FOAMCAD_EXECUTION"] = "inline"


def main():
    import FoamApp
    import Part
    from PySide6 import QtWidgets

    os.environ["FOAMCAD_OFFLOAD"] = "1"
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    docs = []

    def make_doc(name):
        doc = FoamApp.newDocument(name)
        doc.UndoMode = 1
        docs.append(doc)
        doc.addObject("Part::Feature", "Base").Shape = Part.makeBox(60, 60, 20)
        doc.addObject("Part::Feature", "Tool").Shape = Part.makeCylinder(5, 40, FoamApp.Vector(30, 30, -10))
        doc.recompute()
        FoamApp.setActiveDocument(doc.Name)
        return doc

    def pump(done, timeout):
        end = time.time() + timeout
        while time.time() < end and not done():
            app.processEvents()
            time.sleep(0.01)
        return done()

    path = os.path.join(tempfile.mkdtemp(prefix="foamcad-macro-"), "offload.foamcadmacro.json")
    try:
        from Gui.commands import invoke, pending, session
        from Gui.commands_macro import MacroPlay, MacroRecord
        from Gui.offload_host import host
        from foamcad.agent import macro

        pump(lambda: False, 3.0)
        doc = make_doc("MacroOffloadRecord")
        facade = session(doc)
        record = MacroRecord()
        record.Activated()
        check("recording started", macro.recorder().recording)
        before = len(host().service_for(doc, facade).jobs())
        returned = pending(invoke("CAD.BOOLEAN.CUT", base="Base", tool="Tool", refine=True))  # BUG-2421: a Receipt
        jobs = host().service_for(doc, facade).jobs()
        job = jobs[-1] if len(jobs) > before else None
        check("the Cut went to a worker (invoke returned a pending Receipt: %r, job %s)" % (returned, job and job.job_id),
              returned and job is not None)
        finished = job is not None and pump(lambda: job.done.is_set(), 600)
        check("worker job committed (%s)" % (job and job.outcome and job.outcome.value),
              finished and job.outcome.value == "committed")
        pump(lambda: False, 0.5)  # the owner-thread finish handler
        steps = list(macro.recorder().steps)
        print("MACRO recorded steps: %s" % [s["op"] for s in steps], flush=True)
        check("the offloaded Cut was recorded as a macro step",
              [s["op"] for s in steps] == ["CAD.BOOLEAN.CUT"])
        record.Activated(path=path)
        check("recording stopped and saved", not macro.recorder().recording and os.path.isfile(path))

        doc2 = make_doc("MacroOffloadReplay")
        session(doc2)
        jobs_before = len(host().service_for(doc2, session(doc2)).jobs())
        report = MacroPlay().Activated(path=path)
        print("MACRO replay report: %s" % (report and report.message), flush=True)
        check("replay of the offloaded step succeeded in-process", report is not None and report.ok)
        check("replay produced the Cut object at once", doc2.getObject("Cut") is not None)
        check("replay did not submit a worker job",
              len(host().service_for(doc2, session(doc2)).jobs()) == jobs_before)
        pump(lambda: False, 1.0)
        check("replay was not recorded (recorder idle)", macro.recorder().steps == steps)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            from foamcad.agent import macro as _m
            if _m.recorder().recording:
                _m.recorder().stop()
        except Exception:  # noqa: BLE001
            pass
        for doc in docs:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("MACRO OFFLOAD GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "macro_offload_gui_check"):
    sys.exit(main())
