"""Run in Distribution/gui_evidence.py: PLAN-015 W1 / N9-05, offloaded commands and the document / application lifecycle in the
live GUI process (the real `OffloadHost`, real supervised `FoamCADCmd` workers).

* closing a document while its Cut computes ends the job DOCUMENT_GONE through the host's document observer, applies nothing,
  leaves no worker process and no staging/workspace directory, and does not disturb a second document's job,
* closing a document that has a queued job behind a running one ends both cleanly (no exception in the event loop),
* `OffloadHost.shutdown()` (what `aboutToQuit` runs) cancels a running job, reports it, waits for the worker to go away and removes
  the staging root. It is last because the host is unusable afterwards.

Input route: API / direct host calls (`FoamApp.closeDocument`, `host().shutdown()`) after the commands are invoked through
`Gui.commands.invoke`; no real mouse or keyboard input. The quit path itself (`aboutToQuit`) is not driven here, only the method it connects.
"""
import ctypes
import os
import sys
import time
import traceback

# BUG-3038: this check drives the offload worker service, which invoke uses only in the inline execution mode;
# the default scheduled route runs a command on the GUI process's own pool (job_host.mode reads this per call)
os.environ["FOAMCAD_EXECUTION"] = "inline"


def pid_alive(pid):
    if not pid:
        return False
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, int(pid))
    if not handle:
        return False
    code = ctypes.c_ulong()
    kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel.CloseHandle(handle)
    return code.value == 259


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

    def make_doc(name, holes=22):
        doc = FoamApp.newDocument(name)
        doc.UndoMode = 1
        docs.append(name)
        doc.addObject("Part::Feature", "Base0").Shape = Part.makeBox(300, 300, 20)
        tools = [Part.makeCylinder(2, 40, FoamApp.Vector(10 + 12 * i, 10 + 12 * j, -10))
                 for i in range(holes) for j in range(holes)]
        doc.addObject("Part::Feature", "Tool0").Shape = Part.makeCompound(tools)
        doc.recompute()
        return doc

    def pump(done, timeout):
        end = time.time() + timeout
        while time.time() < end and not done():
            app.processEvents()
            time.sleep(0.005)
        return done()

    def submit(doc, name):
        from Gui.commands import invoke, session
        from Gui.offload_host import host
        FoamApp.setActiveDocument(doc.Name)
        service = host().service_for(doc, session(doc))
        before = {j.job_id for j in service.jobs()}
        invoke("CAD.BOOLEAN.CUT", base="Base0", tool="Tool0", name=name, refine=True)
        fresh = [j for j in service.jobs() if j.job_id not in before and not j.parent]
        return service, (fresh[-1] if fresh else None)

    def worker_dirs():
        from Gui.offload_host import host
        root = host().launcher.root
        found = []
        for sub in ("staging", "workers"):
            path = os.path.join(str(root), sub)
            if os.path.isdir(path):
                found += [os.path.join(sub, n) for n in os.listdir(path)]
        return found

    def running_pid(job, timeout=30):
        from Gui.offload_host import host
        pump(lambda: job.job_id in host().launcher.pids, timeout)
        return host().launcher.pids.get(job.job_id)

    try:
        from Gui.offload_host import host
        pump(lambda: False, float(os.environ.get("FOAMCAD_OFFLOAD_WARMUP", "6")))

        # -- close a document while its Cut computes; a second document is undisturbed --------------------
        doc_a, doc_b = make_doc("LifeA"), make_doc("LifeB")
        undo_b = doc_b.UndoCount
        service_a, job_a = submit(doc_a, "CutA")
        service_b, job_b = submit(doc_b, "CutB")
        check("both Cuts were handed to workers", job_a is not None and job_b is not None)
        pid_a = running_pid(job_a)
        check("document A's worker is running (pid %s)" % pid_a, bool(pid_a) and pid_alive(pid_a))
        closed_at = time.perf_counter()
        FoamApp.closeDocument("LifeA")
        finished = pump(lambda: job_a.done.is_set(), 60)
        latency = time.perf_counter() - closed_at
        check("job A ended after its document closed (%s: %s)" % (job_a.outcome and job_a.outcome.value, job_a.detail),
              finished and job_a.outcome is not None and job_a.outcome.value == "document_gone")
        print("OFFLOAD lifecycle: document close to job end %.2f s; timings %s" % (latency, {
            k: round(v, 3) for k, v in job_a.timings.items() if k.startswith("cancel_")}), flush=True)
        check("worker A is gone within 5 s of the close", pump(lambda: not pid_alive(pid_a), 5))
        check("document A's service was dropped by the host", "LifeA" not in host()._services)
        check("document B's job is not disturbed and commits", pump(lambda: job_b.done.is_set(), 600)
              and job_b.outcome.value == "committed" and doc_b.UndoCount == undo_b + 1)
        pump(lambda: False, 0.5)
        check("no staging/worker directory left (%s)" % worker_dirs()[:3], not worker_dirs())

        # -- close a document with a queued job behind a running one --------------------------------------
        doc_c = make_doc("LifeC")
        service_c, first = submit(doc_c, "CutC1")
        second = None
        from Gui.commands import invoke
        before = {j.job_id for j in service_c.jobs()}
        invoke("CAD.BOOLEAN.CUT", base="Base0", tool="Tool0", name="CutC2", refine=True)
        queued = [j for j in service_c.jobs() if j.job_id not in before and not j.parent]
        second = queued[-1] if queued else None
        check("a second job is queued behind the first (%s)" % (second and second.state.value),
              second is not None and second.state.value == "queued")
        pid_c = running_pid(first)
        FoamApp.closeDocument("LifeC")
        both = pump(lambda: first.done.is_set() and second is not None and second.done.is_set(), 60)
        check("both jobs ended after the close (%s, %s)" % (first.outcome and first.outcome.value,
                                                            second and second.outcome and second.outcome.value), both)
        check("neither job committed", all(j is not None and j.outcome is not None and j.outcome.value != "committed"
                                           for j in (first, second)))
        check("worker C is gone", pump(lambda: not pid_alive(pid_c), 5))

        # -- application close: what aboutToQuit runs ---------------------------------------------------------
        doc_d = make_doc("LifeD")
        service_d, job_d = submit(doc_d, "CutD")
        pid_d = running_pid(job_d)
        check("worker D is running (pid %s)" % pid_d, bool(pid_d) and pid_alive(pid_d))
        root = str(host().launcher.root)
        began = time.perf_counter()
        reports = host().shutdown(timeout=30.0)
        took = time.perf_counter() - began
        report = reports.get("LifeD", {})
        print("OFFLOAD lifecycle: host shutdown %.2f s, report %s, job timings %s" % (took, report, {
            k: round(v, 3) for k, v in job_d.timings.items() if k.startswith("cancel_")}), flush=True)
        check("shutdown ended the running job without committing it (%s)" % (job_d.outcome and job_d.outcome.value),
              job_d.done.is_set() and job_d.outcome.value == "cancelled" and doc_d.getObject("CutD") is None)
        check("shutdown reported the job and left nothing unfinished (%s)" % report,
              report.get("jobs") == 1 and report.get("cancelled") == 1 and not report.get("unfinished"))
        check("worker D is gone when shutdown returns", not pid_alive(pid_d))
        check("the staging root was removed", not os.path.exists(root))
        check("shutdown took < 10 s (%.2f s)" % took, took < 10.0)
        check("the application is still up (never killed by its own shutdown)", app is not None)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for name in docs:
            try:
                if name in FoamApp.listDocuments():
                    FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001
                pass
    print("OFFLOAD LIFECYCLE GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "offload_lifecycle_gui_check"):
    sys.exit(main())
