# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: GUI-thread cost of an offloaded Cut, stage by stage.

FOAMCAD_OFFLOAD_FIXTURE=<dir>/<name> (default: the pavilion) names <name>.base.brep/.tool.brep.
Two Cuts run in a row; the second one's base is the first one's installed result, so its snapshot
must come from the operand cache (the worker's BREP) instead of being serialised again.
Prints one `COST` line per stage; asserts the phases stay under FOAMCAD_COST_BUDGET_S (default 0.35).
"""
from job_wait import wait_idle  # noqa: E402
import os
import sys
import time
import traceback
from pathlib import Path

# BUG-3038: this check drives the offload worker service, which invoke uses only in the inline execution mode;
# the default scheduled route runs a command on the GUI process's own pool (job_host.mode reads this per call)
os.environ["FOAMCAD_EXECUTION"] = "inline"


def main():
    import FoamApp
    import Part
    from PySide6 import QtWidgets

    os.environ["FOAMCAD_OFFLOAD"] = "1"
    budget = float(os.environ.get("FOAMCAD_COST_BUDGET_S", "0.35"))
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    fixture = os.environ.get("FOAMCAD_OFFLOAD_FIXTURE",  # beside the tree the check runs from
                             str(Path(__file__).resolve().parents[5] / "scratch" / "responsive_fixtures" / "pavilion"))

    def pump(done, timeout):
        """Returns (finished, worst loop gap before the last turn, the last turn)."""
        end = time.time() + timeout
        worst = last_gap = 0.0
        last = time.perf_counter()
        while time.time() < end and not done():
            app.processEvents()
            time.sleep(0.003)
            now = time.perf_counter()
            worst = max(worst, last_gap)
            last_gap = now - last
            last = now
        return done(), worst, last_gap

    docs = []
    try:
        from Gui.commands import invoke, session
        from Gui.offload_host import host
        pump(lambda: False, float(os.environ.get("FOAMCAD_OFFLOAD_WARMUP", "6")))
        doc = FoamApp.newDocument("OffloadCost")
        docs.append(doc)
        doc.UndoMode = 1
        for obj, suffix in (("Base", "base"), ("Tool", "tool")):
            shape = Part.Shape()
            shape.read("%s.%s.brep" % (fixture, suffix))
            doc.addObject("Part::Feature", obj).Shape = shape
        box = doc.getObject("Base").Shape.BoundBox
        doc.addObject("Part::Feature", "Tool2").Shape = Part.makeCylinder(
            box.XLength / 37.3, box.ZLength * 3,
            FoamApp.Vector(box.XMin + box.XLength * 0.4137, box.YMin + box.YLength * 0.5719, box.ZMin - box.ZLength))
        doc.recompute()
        FoamApp.setActiveDocument(doc.Name)
        pump(lambda: False, 3)  # the operands' own display settles first
        facade = session(doc)
        keep = os.environ.get("FOAMCAD_COST_KEEP")
        if keep:  # debugging: keep a copy of every snapshot written
            import shutil
            from foamcad.cad import offload_tasks
            original = offload_tasks.write_snapshot

            def keeping(document, task, directory):
                seconds = original(document, task, directory)
                shutil.copytree(directory, os.path.join(keep, os.path.basename(directory)), dirs_exist_ok=True)
                return seconds
            offload_tasks.write_snapshot = keeping

        # The commit turn is the owner-thread callback that installs the result (OffloadHost._on_owner). The event
        # loop spin it ran in can also hold other timers: the 30 ms deferred show (reported below) and the worker
        # copies' keep-warm turn (job_host._warm, every 250 ms), whose change-set export of the new shapes is the
        # replica's cost, not the commit's (W6-C3: 0.29 s of a 0.5-0.6 s spin on the pavilion).
        owner_calls = []
        plain_owner = host()._on_owner

        def timed_owner(doc_name, fn):
            started = time.perf_counter()
            try:
                plain_owner(doc_name, fn)
            finally:
                owner_calls.append(time.perf_counter() - started)
        host()._on_owner = timed_owner

        def run(label, **params):
            before = len(host().service_for(doc, facade).jobs())
            del owner_calls[:]
            shown_start = len(host().shown)
            invoke("CAD.BOOLEAN.CUT", refine=True, **params)
            job = host().service_for(doc, facade).jobs()[-1]
            check("%s: a job was started" % label, len(host().service_for(doc, facade).jobs()) > before)
            pump(lambda: job.done.is_set(), 2.0)
            finished, worst, turn = pump(lambda: job.done.is_set(), 1800)
            check("%s: job committed (%s: %s)" % (label, job.outcome and job.outcome.value, job.detail),
                  finished and job.outcome.value == "committed")
            # the 30 ms show timer can fire inside the same event-loop spin that finished the job; that turn is
            # the deferred display (reported separately below), not the commit
            shown_in_turn = sum(sec for _n, sec in host().shown[shown_start:])
            spin = turn
            turn = owner_calls[-1] if owner_calls else max(0.0, turn - shown_in_turn)
            print("COST %s commit spin %.3f s, owner callback %.3f s, show in spin %.3f s" % (
                label, spin, turn, shown_in_turn), flush=True)
            t = job.timings
            if job.outcome is not None and job.outcome.value != "committed":
                print("COST %s job detail %r worker %r" % (label, job.detail, job.worker), flush=True)
            snap = t.get("snapshot_s", 0.0)
            load = t.get("load_s", 0.0)
            print("COST %s snapshot %.3f (serialise %.3f) load %.3f (verify %.3f parse %.3f) assign %.3f "
                  "commit %.3f commit-turn %.3f" % (
                      label, snap, t.get("snapshot_serialise_s", 0.0), load, t.get("pre_verify_s", 0.0),
                      t.get("pre_deserialise_s", 0.0), t.get("pre_assign_s", 0.0), t.get("commit_s", 0.0), turn),
                  flush=True)
            if job.result is not None:  # the facade's own stage timings for the commit
                print("COST %s stages %r" % (label, {k: round(v, 3) for k, v in job.result.timings.items()}), flush=True)
            shown_before = shown_start
            _done, gap, _last = pump(lambda: False, 4.0)
            print("COST %s display: deferred show %.3f s, worst loop gap in the 4 s after commit %.3f s" % (
                label, host().shown[-1][1] if len(host().shown) > shown_before else -1.0, gap), flush=True)
            return job, snap, load, turn, gap, shown_before, spin

        job1, snap1, load1, turn1, gap1, sb1, spin1 = run("cut1", base="Base", tool="Tool")
        cut1 = doc.getObject("Cut")
        from foamcad.cad import offload_result  # noqa: PLC0415
        print("COST hook %s shown %s" % (offload_result.display_hook, host().shown), flush=True)
        check("cut1: result visible after the deferred show", cut1 is not None and cut1.Visibility)
        check("cut1: the show was deferred to a later turn", len(host().shown) > sb1)
        check("cut1: assign %.0f ms < 100 ms" % (job1.timings.get("pre_assign_s", 9) * 1000),
              job1.timings.get("pre_assign_s", 9) < 0.1)
        check("cut1: snapshot %.0f ms < %.0f ms" % (snap1 * 1000, budget * 1000), snap1 < budget)
        check("cut1: load %.0f ms < %.0f ms" % (load1 * 1000, budget * 1000), load1 < budget)
        # the stock view provider tessellates a shape in one piece when it is shown (about 0.5 s on the
        # pavilion regardless of the deviation); it is split from the commit turn, not made smaller
        check("cut1: display loop gap %.0f ms < 1000 ms" % (gap1 * 1000), gap1 < 1.0)
        check("cut1: commit turn %.0f ms < %.0f ms" % (turn1 * 1000, budget * 1000), turn1 < budget)
        check("cut1: the whole spin that committed %.0f ms < 1000 ms" % (spin1 * 1000), spin1 < 1.0)
        check("cut1: undo count", doc.UndoCount >= 1)

        # -- a second Boolean on the first one's result: its base must come from the operand cache --
        plate = FoamApp.newDocument("OffloadCostPlate")
        docs.append(plate)
        plate.UndoMode = 1
        plate.addObject("Part::Feature", "Base").Shape = Part.makeBox(400, 400, 20)
        plate.addObject("Part::Feature", "Tool").Shape = Part.makeCompound(
            [Part.makeCylinder(2, 40, FoamApp.Vector(10 + 12 * i, 10 + 12 * j, -10))
             for i in range(15) for j in range(15)])
        plate.addObject("Part::Feature", "Tool2").Shape = Part.makeCylinder(
            3, 40, FoamApp.Vector(300.5, 300.5, -10))
        plate.recompute()
        FoamApp.setActiveDocument(plate.name if hasattr(plate, "name") else plate.Name)
        doc = plate
        facade = session(doc)
        job_a, *_ = run("plateA", base="Base", tool="Tool")
        job_b, snap_b, load_b, turn_b, gap_b, sb_b, _spin_b = run("plateB", base="Cut", tool="Tool2")
        check("plateB: base came from the operand cache (serialise %.0f ms, plateA's was %.0f ms)" % (
            job_b.timings.get("snapshot_serialise_s", 9) * 1000,
            job_a.timings.get("snapshot_serialise_s", 9) * 1000),
            job_b.timings.get("snapshot_serialise_s", 9) < job_a.timings.get("snapshot_serialise_s", 9))
        cut_b = doc.getObject("Cut001")
        check("plateB: result exists and is visible", cut_b is not None and cut_b.Visibility)
        wait_idle()
        doc.undo()
        check("plateB: undo removes the second Cut", doc.getObject("Cut001") is None)
        doc.redo()
        pump(lambda: False, 1.0)
        wait_idle()
        redone = doc.getObject("Cut001")
        check("plateB: redo restores a visible Cut", redone is not None and redone.Visibility)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        try:
            from Gui.offload_host import host as _host
            _host().__dict__.pop("_on_owner", None)  # the class method again
        except Exception:  # noqa: BLE001
            pass
        for doc in docs:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("OFFLOAD COST GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "offload_cost_gui_check"):
    sys.exit(main())
