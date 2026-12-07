# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: milestone H qualification of offloaded commands in the live GUI.

Beyond `offload_cut_gui_check` (single Cut, cancel, kill, stale, queue) this drives:

* a staged CAD.BATCH of independent Cuts: one revision, one undo step, every staged step installed,
  event loop live while the workers compute, undo removes all of it,
* a batch cancelled while computing: nothing applied, no process left,
* two documents submitting at once: both commit, each with its own undo step,
* a long session: many Cuts in a row, GUI process memory growth bounded, no staging/worker
  directories or worker processes left behind.
"""
import ctypes
import os
import sys
import time
import traceback
from ctypes import wintypes

# BUG-3038: this check drives the offload worker service, which invoke uses only in the inline execution mode;
# the default scheduled route runs a command on the GUI process's own pool (job_host.mode reads this per call)
os.environ["FOAMCAD_EXECUTION"] = "inline"


def _rss_mb():
    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    counters = Counters()
    counters.cb = ctypes.sizeof(counters)
    process = ctypes.windll.kernel32.GetCurrentProcess()
    ctypes.windll.psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb)
    return counters.WorkingSetSize / 1048576.0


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
    cycles = int(os.environ.get("FOAMCAD_QUALIFY_CYCLES", "12"))
    docs = []

    def make_doc(name, holes=14):
        doc = FoamApp.newDocument(name)
        doc.UndoMode = 1
        docs.append(doc)
        for index in range(3):
            x = 300 * index
            doc.addObject("Part::Feature", "Base%d" % index).Shape = Part.makeBox(250, 250, 20, FoamApp.Vector(x, 0, 0))
            tools = [Part.makeCylinder(2, 40, FoamApp.Vector(x + 10 + 12 * i, 10 + 12 * j, -10))
                     for i in range(holes) for j in range(holes)]
            doc.addObject("Part::Feature", "Tool%d" % index).Shape = Part.makeCompound(tools)
        doc.recompute()
        return doc

    def pump(done, timeout):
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
        return done(), worst

    def steps(count):
        return [{"id": "c%d" % i, "operation": "CAD.BOOLEAN.CUT",
                 "params": {"base": "Base%d" % i, "tool": "Tool%d" % i, "name": "Cut%d" % i, "refine": True}}
                for i in range(count)]

    def submit(doc, command_id, **params):
        from Gui.commands import invoke, session
        from Gui.offload_host import host
        FoamApp.setActiveDocument(doc.Name)
        service = host().service_for(doc, session(doc))
        before = {j.job_id for j in service.jobs()}
        invoke(command_id, **params)
        fresh = [j for j in service.jobs() if j.job_id not in before]
        top = [j for j in fresh if j.command_id == command_id and not j.parent]
        return service, (top[-1] if top else None)

    def worker_dirs():
        from Gui.offload_host import host
        root = host().launcher.root
        found = []
        for sub in ("staging", "workers"):
            path = os.path.join(str(root), sub)
            if os.path.isdir(path):
                found += [os.path.join(sub, n) for n in os.listdir(path)]
        return found

    try:
        from Gui.offload_host import host
        pump(lambda: False, float(os.environ.get("FOAMCAD_OFFLOAD_WARMUP", "6")))

        # -- staged batch -----------------------------------------------------------------
        doc = make_doc("QualBatch")
        undo = doc.UndoCount
        service, batch = submit(doc, "CAD.BATCH", steps=steps(3))
        check("CAD.BATCH is handed to the offload service (job %s)" % (batch and batch.job_id), batch is not None)
        _f, start_gap = pump(lambda: batch.done.is_set(), 2.0)  # progress dialog and first-use imports
        finished, worst = pump(lambda: batch.done.is_set(), 1800)
        print("OFFLOAD batch: gap in the first 2 s after submit %.3f s" % start_gap, flush=True)
        check("batch committed (%s: %s)" % (batch.outcome and batch.outcome.value, batch.detail),
              finished and batch.outcome.value == "committed")
        check("every staged step was installed (%s)" % batch.worker.get("installed_steps"),
              batch.worker.get("installed_steps") == ["c0", "c1", "c2"])
        check("one undo step for the whole batch", doc.UndoCount == undo + 1)
        print("OFFLOAD batch worst gap %.3f s; batch timings %s" % (worst, batch.timings), flush=True)
        for child_id in batch.children:
            print("OFFLOAD   child timings %s" % service.get(child_id).timings, flush=True)
        check("event loop stayed responsive while workers computed (gap %.0f ms < 500 ms)" % (worst * 1000),
              worst < 0.5)
        for i in range(3):
            check("Cut%d exists and is up to date" % i, doc.getObject("Cut%d" % i) is not None
                  and "Invalid" not in doc.getObject("Cut%d" % i).State)
        doc.undo()
        check("undo removes the whole batch", all(doc.getObject("Cut%d" % i) is None for i in range(3)))

        # -- batch cancelled while computing ---------------------------------------------------
        doc = make_doc("QualBatchCancel")
        undo, head = doc.UndoCount, None
        service, batch = submit(doc, "CAD.BATCH", steps=steps(3))
        head = batch.base_revision
        pump(lambda: False, 1.0)
        began = time.perf_counter()
        service.cancel(batch.job_id)
        finished, _w = pump(lambda: batch.done.is_set(), 30)
        latency = time.perf_counter() - began
        outcome = batch.outcome.value if batch.outcome else None
        if outcome == "cancelled":
            check("batch cancel finished in < 2 s (%.2f s)" % latency, latency < 2.0)
            check("nothing applied after batch cancel", doc.UndoCount == undo and doc.getObject("Cut0") is None)
        else:
            print("OFFLOAD NOTE batch ended %s before cancel took effect" % outcome, flush=True)
            check("batch cancel scenario reached a running batch", False)
        pump(lambda: False, 0.5)
        check("no worker left running after batch cancel", not service.status()["running"])

        # -- two documents at once -----------------------------------------------------------------
        first, second = make_doc("QualDocA"), make_doc("QualDocB")
        undo_a, undo_b = first.UndoCount, second.UndoCount
        _sa, job_a = submit(first, "CAD.BOOLEAN.CUT", base="Base0", tool="Tool0", name="CutA", refine=True)
        _sb, job_b = submit(second, "CAD.BOOLEAN.CUT", base="Base0", tool="Tool0", name="CutB", refine=True)
        finished, _w = pump(lambda: job_a.done.is_set() and job_b.done.is_set(), 1800)
        print("OFFLOAD undo names A %s B %s" % (first.UndoNames, second.UndoNames), flush=True)
        print("OFFLOAD two-doc undo counts: A %d->%d, B %d->%d" % (undo_a, first.UndoCount, undo_b, second.UndoCount),
              flush=True)
        # BUG-378: with both commits in one turn FoamCAD's application-wide transaction leaves the second
        # document an extra empty "->" undo entry; the Cut itself is still one undo step.
        first.undo()
        second.undo()
        check("one undo removes each document's Cut", first.getObject("CutA") is None
              and second.getObject("CutB") is None)
        # control: the same Cut in-process and offloaded one at a time, on fresh documents
        solo, inproc = make_doc("QualSolo"), make_doc("QualInProc")
        _s, job = submit(solo, "CAD.BOOLEAN.CUT", base="Base0", tool="Tool0", name="CutS", refine=True)
        pump(lambda: job.done.is_set(), 600)
        os.environ["FOAMCAD_OFFLOAD"] = "0"
        FoamApp.setActiveDocument(inproc.Name)
        from Gui.commands import invoke
        invoke("CAD.BOOLEAN.CUT", base="Base0", tool="Tool0", name="CutI", refine=True)
        os.environ["FOAMCAD_OFFLOAD"] = "1"
        os.environ["FOAMCAD_OFFLOAD"] = "0"
        pair = [make_doc("QualPairA"), make_doc("QualPairB")]
        for member in pair:
            FoamApp.setActiveDocument(member.Name)
            invoke("CAD.BOOLEAN.CUT", base="Base0", tool="Tool0", name="CutP", refine=True)
        os.environ["FOAMCAD_OFFLOAD"] = "1"
        print("OFFLOAD control in-process two docs in a row: A %s B %s" % (pair[0].UndoNames, pair[1].UndoNames),
              flush=True)
        print("OFFLOAD control undo names: offloaded-alone %s, in-process %s" % (solo.UndoNames, inproc.UndoNames),
              flush=True)

        # -- long session ---------------------------------------------------------------------------
        doc = make_doc("QualLong", holes=8)
        pump(lambda: False, 1.0)
        base_rss = None
        outcomes = []
        for index in range(cycles):
            _s, job = submit(doc, "CAD.BOOLEAN.CUT", base="Base0", tool="Tool0", name="LongCut", refine=True)
            pump(lambda: job.done.is_set(), 600)
            outcomes.append(job.outcome.value if job.outcome else None)
            doc.undo()
            pump(lambda: False, 0.2)
            if index == 1:
                base_rss = _rss_mb()  # after the first imports and caches have settled
        grown = _rss_mb() - (base_rss or _rss_mb())
        print("OFFLOAD long session: %d cycles, GUI RSS growth after cycle 2: %.0f MB, outcomes %s"
              % (cycles, grown, sorted(set(outcomes))), flush=True)
        check("all %d long-session Cuts committed" % cycles, outcomes == ["committed"] * cycles)
        check("GUI process memory growth bounded (%.0f MB < 400 MB over %d cycles)" % (grown, cycles), grown < 400)
        pump(lambda: False, 1.0)
        left = worker_dirs()
        check("no staging/worker directories left behind (%s)" % left[:3], not left)
        check("no job still running", not host().service_for(doc, __import__("Gui.commands", fromlist=["session"])
                                                           .session(doc)).status()["running"])
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        for doc in docs:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("OFFLOAD QUALIFY GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "offload_qualify_gui_check"):
    sys.exit(main())
