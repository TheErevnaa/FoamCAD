# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: offloaded CAD.BOOLEAN.CUT through the real GUI path.

`Gui.commands.invoke` hands the Cut to a supervised FoamCADCmd worker; this check
drives it with the Qt event loop running and verifies, from the GUI side:

* the event loop stays responsive while the worker computes (max loop gap),
* the commit installs the worker's shape as ONE undo step, matching the in-process cut,
* Cancel (the stock QProgressDialog button) finishes in < 2 s, applies nothing, leaves no process,
* a killed worker leaves the previous revision,
* an edit while computing rejects the result.

FOAMCAD_OFFLOAD_FIXTURE=<dir>/<name> picks <name>.base.brep/.tool.brep (a long cut such
as sweep_ring_perf shows the stall difference); default is a generated many-hole plate.
FOAMCAD_OFFLOAD_CANCEL_AFTER (default 1.0 s) is how long the cancel scenario waits.
"""
import os
import signal
import subprocess
import sys
import time
import traceback

# BUG-3038: this check drives the offload worker service, which invoke uses only in the inline execution mode;
# the default scheduled route runs a command on the GUI process's own pool (job_host.mode reads this per call)
os.environ["FOAMCAD_EXECUTION"] = "inline"


def main():
    import FoamApp
    import Part
    from PySide6 import QtCore, QtWidgets

    os.environ["FOAMCAD_OFFLOAD"] = "1"
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    fixture = os.environ.get("FOAMCAD_OFFLOAD_FIXTURE", "")
    cancel_after = float(os.environ.get("FOAMCAD_OFFLOAD_CANCEL_AFTER", "1.0"))
    docs = []

    def make_doc(name):
        doc = FoamApp.newDocument(name)
        doc.UndoMode = 1
        docs.append(doc)
        if fixture:
            for obj, suffix in (("Base", "base"), ("Tool", "tool")):
                shape = Part.Shape()
                shape.read("%s.%s.brep" % (fixture, suffix))
                doc.addObject("Part::Feature", obj).Shape = shape
        else:
            doc.addObject("Part::Feature", "Base").Shape = Part.makeBox(400, 400, 20)
            tools = [Part.makeCylinder(2, 40, FoamApp.Vector(10 + 12 * i, 10 + 12 * j, -10))
                     for i in range(30) for j in range(30)]
            doc.addObject("Part::Feature", "Tool").Shape = Part.makeCompound(tools)
        doc.recompute()
        return doc

    def pump(done, timeout):
        """Run the event loop until done(); returns (finished, worst gap before the last turn, last turn).

        The last turn is the one in which a job's commit ran, so it is reported apart from the
        gaps that show whether the GUI stayed live while the worker computed."""
        end = time.time() + timeout
        worst = last_gap = 0.0
        last = time.perf_counter()
        while time.time() < end and not done():
            app.processEvents()
            time.sleep(0.005)
            now = time.perf_counter()
            worst = max(worst, last_gap)
            last_gap = now - last
            last = now
        return done(), worst, last_gap

    def start(doc):
        from Gui.commands import invoke, pending, session
        from Gui.offload_host import host
        facade = session(doc)
        FoamApp.setActiveDocument(doc.Name)
        before = len(host().service_for(doc, facade).jobs())
        returned = pending(invoke("CAD.BOOLEAN.CUT", base="Base", tool="Tool", refine=True))  # BUG-2421: a Receipt
        jobs = host().service_for(doc, facade).jobs()
        job = jobs[-1] if len(jobs) > before else None
        # invoke() reconciles native changes first, so the revision the job is based on is the baseline
        return facade, (job.base_revision if job else str(facade.head)), returned, job

    try:
        from Gui.offload_host import host
        pump(lambda: False, float(os.environ.get("FOAMCAD_OFFLOAD_WARMUP", "6")))  # first-use imports/timers settle
        # -- commit ---------------------------------------------------------------
        doc = make_doc("OffloadGuiCommit")
        undo = doc.UndoCount
        began = time.perf_counter()
        facade, head, returned, job = start(doc)
        submit_s = time.perf_counter() - began
        check("invoke hands the Cut to a worker and returns at once (%.2f s)" % submit_s,
              returned and job is not None and submit_s < 5.0)  # returned: invoke gave a pending Receipt
        _f, start_gap, _l = pump(lambda: job.done.is_set(), 2.0)  # dialog creation and first-use imports
        finished, worst, commit_turn = pump(lambda: job.done.is_set(), 1800)
        print("OFFLOAD GUI-thread commit turn %.3f s (load+install+reconcile)" % commit_turn, flush=True)
        check("job finished (%s: %s)" % (job.outcome and job.outcome.value, job.detail), finished
              and job.outcome.value == "committed")
        print("OFFLOAD commit timings %s" % job.to_dict()["timings"], flush=True)
        print("OFFLOAD max event-loop gap in the first 2 s after submit %.3f s" % start_gap, flush=True)
        print("OFFLOAD max event-loop gap while computing (after those 2 s) %.3f s" % worst, flush=True)
        check("event loop stayed responsive while the worker computed (gap %.0f ms < 500 ms)" % (worst * 1000),
              worst < 0.5)
        check("the commit turn on the GUI thread is under 2 s (%.0f ms)" % (commit_turn * 1000), commit_turn < 2.0)
        cut = doc.getObject("Cut")
        check("Cut object exists and is up to date", cut is not None and "Invalid" not in cut.State)
        check("one undo step", doc.UndoCount == undo + 1)
        if cut is not None and not fixture:
            reference = doc.getObject("Base").Shape.cut(doc.getObject("Tool").Shape)
            check("volume matches the in-process cut (%.3f vs %.3f)" % (cut.Shape.Volume, reference.Volume),
                  abs(cut.Shape.Volume - reference.Volume) <= 1e-6 * max(1.0, reference.Volume))
            check("face count matches the in-process cut (%d vs %d)" % (len(cut.Shape.Faces), len(reference.Faces)),
                  len(cut.Shape.Faces) == len(reference.Faces))
        # display: the view provider tessellates the new shape when the loop next paints
        _done, display_gap, _last = pump(lambda: False, 4.0)
        print("OFFLOAD max event-loop gap in the 4 s after commit (display) %.3f s" % display_gap, flush=True)
        check("installing/displaying the result does not block the GUI for seconds (%.0f ms)" % (display_gap * 1000),
              display_gap < 1.0)
        started = time.perf_counter()
        doc.undo()
        check("undo removes the Cut in one step", doc.getObject("Cut") is None)
        print("OFFLOAD undo %.3f s" % (time.perf_counter() - started), flush=True)

        # -- cancel through the dialog button ----------------------------------------
        doc = make_doc("OffloadGuiCancel")
        facade, head, returned, job = start(doc)
        pump(lambda: False, cancel_after)
        pid = host().launcher.pids.get(job.job_id)
        dialog = host()._dialogs.get(job.job_id)
        check("progress dialog with Cancel is shown", dialog is not None and dialog.isVisible())
        began = time.perf_counter()
        buttons = dialog.findChildren(QtWidgets.QPushButton) if dialog is not None else []
        if buttons:
            buttons[0].click()
        finished, _gap, _last = pump(lambda: job.done.is_set(), 30)
        latency = time.perf_counter() - began
        done_outcome = job.outcome.value if job.outcome else None
        print("OFFLOAD cancel latency %.3f s (outcome %s)" % (latency, done_outcome), flush=True)
        if done_outcome == "cancelled":
            check("cancel finished in < 2 s (%.2f s)" % latency, latency < 2.0)
            check("nothing applied after cancel", doc.getObject("Cut") is None and str(facade.head) == head)
            pump(lambda: False, 0.3)
            alive = subprocess.run(["tasklist", "/FI", "PID eq %s" % pid, "/NH"], capture_output=True,
                                   text=True).stdout if pid else ""
            check("no orphan worker process", str(pid) not in alive)
            check("progress dialog is gone", job.job_id not in host()._dialogs)
        else:
            print("OFFLOAD NOTE job finished (%s) before Cancel; use a longer fixture" % done_outcome, flush=True)
            check("cancel scenario reached a running job", False)

        # -- worker killed ---------------------------------------------------------------
        doc = make_doc("OffloadGuiCrash")
        from Gui.commands import session as _session
        host().service_for(doc, _session(doc)).max_attempts = 1  # no retry: show the crash itself
        facade, head, returned, job = start(doc)
        pump(lambda: False, cancel_after)
        pid = host().launcher.pids.get(job.job_id)
        if pid:
            os.kill(pid, signal.SIGTERM)  # TerminateProcess; taskkill itself takes seconds in a GUI session
        finished, _gap, _last = pump(lambda: job.done.is_set(), 60)
        outcome = job.outcome.value if job.outcome else None
        print("OFFLOAD crash outcome %s: %s" % (outcome, job.detail), flush=True)
        if outcome == "crashed":
            check("killed worker: previous revision kept, nothing applied",
                  doc.getObject("Cut") is None and str(facade.head) == head)
        else:
            check("killed worker detected (outcome %s)" % outcome, False)

        # -- worker killed once, then retried automatically -------------------------------
        doc = make_doc("OffloadGuiRetry")
        facade, head, returned, job = start(doc)
        pump(lambda: False, cancel_after)
        pid = host().launcher.pids.get(job.job_id)
        if pid:
            os.kill(pid, signal.SIGTERM)  # TerminateProcess; taskkill itself takes seconds in a GUI session
        finished, _gap, _last = pump(lambda: job.done.is_set(), 1800)
        check("killed worker is retried once and the Cut commits (%s, attempts %d)" % (
            job.outcome and job.outcome.value, job.attempts),
            finished and job.outcome.value == "committed" and job.attempts == 2)

        # -- stale: the model changed while computing --------------------------------------
        doc = make_doc("OffloadGuiStale")
        facade, head, returned, job = start(doc)
        pump(lambda: False, min(cancel_after, 0.5))
        from Gui.commands import invoke
        FoamApp.setActiveDocument(doc.Name)
        # the offloaded Cut is still running, so this other edit runs in-process (it is not a Cut)
        invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Other")
        finished, _gap, _last = pump(lambda: job.done.is_set(), 1800)
        outcome = job.outcome.value if job.outcome else None
        check("edit while computing rejects the result (%s)" % outcome, outcome == "stale_revision")
        check("stale result not applied", doc.getObject("Cut") is None)
        # -- queue: a second Cut waits its turn and runs against the document as it then is ----------
        doc = make_doc("OffloadGuiQueue")
        for obj, shape in (("Base2", Part.makeBox(60, 60, 20, FoamApp.Vector(500, 0, 0))),
                           ("Tool2", Part.makeCylinder(5, 40, FoamApp.Vector(530, 30, -10)))):
            doc.addObject("Part::Feature", obj).Shape = shape
        doc.recompute()
        undo = doc.UndoCount
        facade, head, returned, first = start(doc)
        FoamApp.setActiveDocument(doc.Name)
        from Gui.commands import invoke
        invoke("CAD.BOOLEAN.CUT", base="Base2", tool="Tool2", name="CutQueued", refine=True)
        service = host().service_for(doc, facade)
        second = service.jobs()[-1]
        check("second Cut is queued behind the first (%s)" % second.state.value,
              second is not first and second.state.value == "queued")
        finished, _gap, _last = pump(lambda: first.done.is_set() and second.done.is_set(), 1800)
        check("both jobs committed in order (%s, %s)" % (first.outcome and first.outcome.value,
                                                         second.outcome and second.outcome.value),
              finished and first.outcome.value == "committed" and second.outcome.value == "committed")
        check("two undo steps for two Cuts", doc.UndoCount == undo + 2)
        check("queued Cut produced its object", doc.getObject("CutQueued") is not None)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for doc in docs:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("OFFLOAD CUT GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "offload_cut_gui_check"):
    sys.exit(main())
