# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P7-GATE: runtime half of the non-facade gate (design section 5.3), live GUI.

Run: python Distribution/gui_evidence.py --script Test/nonfacade_runtime_check.py

What it does, in one session:
  1. NF-055: times the first open of the BIM tab (``bim_adapter.ensure_bim_commands``) against the stall monitor.
  2. Records every document recompute that happens on the GUI thread, with its Python stack, through a document
     observer, and classifies each: facade (commands.invoke), native_tasks flush, history reconcile, console or macro
     (D5, exempt), or a ledger exception (a file in Test/nonfacade/code_surface.csv that recomputes). Anything else fails.
  3. Drives the real Python console (QTest key events) and a macro file, and a native-tagged stage, and checks that the
     stall monitor tags those blocks ``console``, ``macro:<file>`` and ``native:<command>`` and that the summary has
     ``by_origin`` with count, max_ms and total_ms.
  4. NF-024: edits one property of the real pavilion model (a copy) the way the Properties editor does (transaction,
     set, commit, then the whole-document recompute ``PropertyEditor::recomputeDocument`` runs when auto-update is on)
     and reports the GUI-thread cost. The editor widget itself is not driven.
  5. The 50 ms T1 rule over the facade journey is reported, and enforced only with FOAMCAD_NF_STRICT=1: until P3 routes
     facade operations to the pool they run inline on the GUI thread by design.

The measurements are written to FOAMCAD_NF_OUT, else $P24_CHECK_EVIDENCE/nonfacade_runtime_check.json, else a temporary
folder (BUG-3221: never the dated PLAN-017 gate artifact Plan/artifacts/multicore-20261106/P7/GATE/runtime_check.json).
"""
try:  # 2D.2: a routed command's result, once it ended
    from job_wait import resolve as _settled  # the check directory is on sys.path under the evidence runner
except ImportError:  # loaded by file path from a unit test (test_nonfacade_paths)
    from Test.job_wait import resolve as _settled
import csv
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback

PAVILION = r"N:\FoamCAD\Pavilion_Shell.FCStd"
T1_MS = 50.0


def output_path(environ=os.environ) -> str:
    """Where the measurements go (BUG-3221): FOAMCAD_NF_OUT, else P24_CHECK_EVIDENCE, else a temporary folder."""
    if environ.get("FOAMCAD_NF_OUT"):
        return environ["FOAMCAD_NF_OUT"]
    folder = environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="nonfacade-")
    return os.path.join(folder, "nonfacade_runtime_check.json")


def classify_recompute(frames, ledger_files):
    """Class of one GUI-thread recompute from its stack frames [(file, function)], outermost first."""
    norm = [(f.replace("\\", "/"), fn) for f, fn in frames]
    path = [f for f, _fn in norm]
    if any(f.lower().endswith(".fcmacro") for f in path):
        return "macro"
    if any(f == "<input>" for f in path):
        return "console"
    if any(f.endswith("Gui/native_tasks.py") for f in path):
        return "native_tasks"
    if any(f.endswith("Gui/history_observer.py") for f in path):
        return "history"
    if any(f.endswith("Gui/commands.py") and fn == "invoke" for f, fn in norm) or any("/foamcad/facade/" in f for f in path):
        return "facade"
    for f in path:
        for ledger_file in ledger_files:
            if f.endswith(ledger_file):
                return "ledger:" + ledger_file
    if any(f.endswith("nonfacade_runtime_check.py") for f in path):
        return "fixture"  # a recompute this check itself calls to set up or measure; not a product path
    return "unclassified"


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    module = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if module not in sys.path:
        sys.path.insert(0, module)
    from Gui import stall_monitor
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    results = []
    report = {"generated": time.strftime("%Y-%m-%d %H:%M:%S"), "t1_ms": T1_MS}

    def check(label, ok, detail=""):
        results.append(bool(ok))
        print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    monitor = stall_monitor.active() or stall_monitor.start(100.0)
    check("the stall monitor is running", monitor is not None)
    old_threshold, old_stacks = monitor.threshold_ms, monitor.stacks
    monitor.threshold_ms = T1_MS  # the T1 rule is 50 ms; the evidence default is 100 ms

    def settle(ms):
        QtTest.QTest.qWait(ms)

    ledger_files = set()
    surface = os.path.join(module, "Test", "nonfacade", "code_surface.csv")
    with open(surface, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["kind"] == "code" and row["key"] == "recompute":
                ledger_files.add(row["path"])
    report["ledger_recompute_files"] = sorted(ledger_files)

    # ---- recompute recorder ------------------------------------------------------------------------------------
    recomputes = []
    main_ident = threading.get_ident()

    class Recorder:
        def slotRecomputedDocument(self, doc):  # noqa: N802 - kernel observer API
            if threading.get_ident() != main_ident:
                return
            frames = [(f.filename, f.name) for f in traceback.extract_stack()]
            recomputes.append({"doc": doc.Name, "class": classify_recompute(frames, ledger_files),
                               "tail": ["%s:%s" % (os.path.basename(f), n) for f, n in frames[-3:]]})

    recorder = Recorder()
    FoamApp.addDocumentObserver(recorder)

    def origin_rows(since):
        return [e for e in monitor.events[since:]]

    doc = None
    try:
        # ---- 1. NF-055: first open of the BIM tab ------------------------------------------------------------------
        from Gui import bim_adapter
        mark = len(monitor.events)
        monitor.label = "NF-055 ensure_bim_commands"
        loaded_before = bool(bim_adapter._STATE.get("loaded"))
        t0 = time.perf_counter()
        with stall_monitor.stage("input", "native:BIM tab first open", "bim_adapter.ensure_bim_commands"):
            missing = bim_adapter.ensure_bim_commands()
        wall = (time.perf_counter() - t0) * 1000.0
        settle(300)
        events = origin_rows(mark)
        # BUG-3177: since BUG-2876 the stock BIM commands load once the window is up (bim_adapter.load_soon), so the
        # tab's first open finds them loaded; the cost NF-055 tracks is then the start-up load's, which the adapter
        # records. Either way one GUI-thread load is measured, and the tab open after it must not load again.
        load_ms = bim_adapter._STATE.get("load_ms")
        report["NF-055"] = {"already_loaded": loaded_before, "wall_ms": round(wall, 1), "missing": missing,
                            "startup_load_ms": load_ms if loaded_before else None,
                            "stalls_ms": [e["blocked_ms"] for e in events], "origins": [e["origin"] for e in events]}
        if loaded_before:
            check("NF-055 measured: the BIM commands loaded at start-up in %s ms on the GUI thread; the tab's first "
                  "open then took %.0f ms" % (load_ms, wall),
                  isinstance(load_ms, (int, float)) and load_ms > 0 and not missing and wall < 100.0, report["NF-055"])
        else:
            check("NF-055 measured: first BIM tab open took %.0f ms on the GUI thread (already loaded: False)" % wall,
                  bool(bim_adapter._STATE.get("loaded")) and not missing, report["NF-055"])

        # ---- 2. facade journey: every recompute is the facade's ------------------------------------------------------
        mark = len(monitor.events)
        monitor.label = "facade journey"
        doc = FoamApp.newDocument("NonFacadeCheck")
        FoamApp.setActiveDocument(doc.Name)
        settle(300)
        before = len(recomputes)
        results = []
        for k in range(3):
            results.append(_settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="NF%d" % k, length=mm(10),
                                           width=mm(10), height=mm(10), position=(mm(20 * k), mm(0), mm(0)))))
            settle(150)
        results.append(_settled(invoke("DOC.RECOMPUTE")))
        settle(150)
        journey = recomputes[before:]
        # BUG-3206: in scheduled mode (2D.2, the default) a facade command recomputes in a worker process and the GUI
        # thread only adopts the result, so the journey may show no GUI-thread recompute at all; inline it shows the
        # facade's own. Either way every command commits and no GUI-thread recompute is unclassified.
        from Gui import job_host
        scheduled = job_host.mode() == "scheduled"
        committed = [bool(getattr(r, "succeeded", False)) for r in results]
        boxes = [doc.getObject("NF%d" % k) for k in range(3)]
        made = all(b is not None and abs(b.Shape.Volume - 1000.0) < 1e-6 for b in boxes)
        report["facade_journey"] = {"recomputes": len(journey), "classes": sorted({r["class"] for r in journey}),
                                    "mode": job_host.mode(), "committed": committed, "boxes_made": made}
        check("facade journey: %d GUI-thread recomputes (%s mode), all classified" % (len(journey), job_host.mode()),
              (journey or scheduled) and all(r["class"] != "unclassified" for r in journey), report["facade_journey"])
        check("facade journey: every command committed and the three 10 mm boxes exist", all(committed) and made,
              report["facade_journey"])
        check("facade journey: the facade's own GUI-thread recomputes are tagged facade (scheduled: in a worker)",
              any(r["class"] == "facade" for r in journey) or scheduled,
              [r["tail"] for r in journey[:2]])
        t1_events = [e for e in origin_rows(mark) if e["blocked_ms"] > T1_MS]
        report["facade_journey"]["t1_over_50ms"] = [{"ms": e["blocked_ms"], "origin": e["origin"]} for e in t1_events]
        offenders = [e for e in t1_events if e["origin"] == "unknown" or e["origin"].startswith("native:")]
        print("[INFO] T1 over the facade journey: %d blocks over %.0f ms, %d unknown/native (enforced only with "
              "FOAMCAD_NF_STRICT=1: facade ops run inline until P3)" % (len(t1_events), T1_MS, len(offenders)), flush=True)
        if os.environ.get("FOAMCAD_NF_STRICT") == "1":
            check("T1: no unknown/native block over 50 ms in the facade journey", not offenders, offenders)

        # ---- 3. console, macro, native tag --------------------------------------------------------------------------
        for d in window.findChildren(QtWidgets.QDockWidget):
            if "console" in d.objectName().lower():
                d.show()
        settle(400)
        console = next((w for w in window.findChildren(QtWidgets.QPlainTextEdit) if w.objectName() == "Python console"), None)
        check("the Python console widget exists", console is not None)
        monitor.stacks = True  # the console/macro signature comes from the stack sampler (off by default, BUG-1751)
        try:
            if console is not None:
                console.setFocus()
                mark = len(monitor.events)
                monitor.label = "console"
                before = len(recomputes)
                QtTest.QTest.keyClicks(console, "import time, FoamApp; time.sleep(0.4); FoamApp.ActiveDocument.getObject('NF0').touch(); FoamApp.ActiveDocument.recompute()")
                settle(150)  # typing runs no event loop; let the heartbeat tick so the sampled stall starts at Return
                QtTest.QTest.keyClick(console, QtCore.Qt.Key_Return)
                settle(900)
                ev = origin_rows(mark)
                check("console block tagged console", any(e["origin"] == "console" for e in ev), [(e["blocked_ms"], e["origin"]) for e in ev])
                got = [r["class"] for r in recomputes[before:]]
                check("a recompute typed in the console is classified console", "console" in got, got)
            macro = os.path.join(tempfile.gettempdir(), "nonfacade_check.FCMacro")
            with open(macro, "w", encoding="utf-8") as handle:
                handle.write("import time\nimport FoamApp\n\ndef slow():\n    time.sleep(0.4)\n    d = FoamApp.ActiveDocument\n    d.getObject('NF0').touch()\n    d.recompute()\n\nslow()\n")
            mark = len(monitor.events)
            monitor.label = "macro"
            before = len(recomputes)
            FoamGui.doCommand("exec(compile(open(r'%s').read(), r'%s', 'exec'))" % (macro, macro))
            settle(900)
            ev = origin_rows(mark)
            check("macro block tagged macro:nonfacade_check.FCMacro", any(e["origin"] == "macro:nonfacade_check.FCMacro" for e in ev),
                  [(e["blocked_ms"], e["origin"]) for e in ev])
            got = [r["class"] for r in recomputes[before:]]
            check("a recompute run from a macro is classified macro", "macro" in got, got)
        finally:
            monitor.stacks = old_stacks
        mark = len(monitor.events)
        monitor.label = "native tag"
        with stall_monitor.stage("input", "native:Std_Paste", "runtime check fixture"):
            time.sleep(0.3)
        settle(400)
        ev = origin_rows(mark)
        check("a block under an open native:<command> stage is tagged native:Std_Paste",
              any(e["origin"] == "native:Std_Paste" for e in ev), [(e["blocked_ms"], e["origin"]) for e in ev])
        mark = len(monitor.events)
        monitor.label = "untagged"
        time.sleep(0.3)
        settle(400)
        ev = origin_rows(mark)
        check("an untagged block is reported as unknown, not dropped", any(e["origin"] == "unknown" for e in ev),
              [(e["blocked_ms"], e["origin"]) for e in ev])

        # ---- 4. NF-024: a property edit on the real pavilion (copy) -------------------------------------------------
        source = os.environ.get("FOAMCAD_NF_MODEL", PAVILION)
        if os.path.isfile(source):
            tmp = tempfile.mkdtemp(prefix="nf024_")
            copy = os.path.join(tmp, "pavilion_copy.FCStd")
            shutil.copy2(source, copy)
            pav = FoamApp.openDocument(copy)
            settle(1500)
            FoamApp.setActiveDocument(pav.Name)
            candidates = [o for o in pav.Objects if o.TypeId.startswith("Part::") and
                          any(p in o.PropertiesList for p in ("Length", "Height", "Radius"))]
            target = candidates[0] if candidates else next((o for o in pav.Objects if "Placement" in o.PropertiesList), None)
            prop = next((p for p in ("Length", "Height", "Radius") if target is not None and p in target.PropertiesList), "Placement")
            pav.recompute()
            settle(300)
            samples = []
            for k in range(3):
                mark = len(monitor.events)
                monitor.label = "NF-024"
                t0 = time.perf_counter()
                with stall_monitor.stage("input", "native:PropertyEditor", "%s.%s" % (target.Name, prop)):
                    pav.openTransaction("Edit " + prop)
                    if prop == "Placement":
                        placement = target.Placement
                        placement.Base = FoamApp.Vector(placement.Base.x + 1.0, placement.Base.y, placement.Base.z)
                        target.Placement = placement
                    else:
                        value = getattr(target, prop)
                        delta = 1.0 if k % 2 == 0 else -1.0
                        setattr(target, prop, (value.Value if hasattr(value, "Value") else value) + delta)
                    t_set = (time.perf_counter() - t0) * 1000.0
                    pav.commitTransaction()
                    pav.recompute()
                wall = (time.perf_counter() - t0) * 1000.0
                settle(300)
                samples.append({"set_ms": round(t_set, 1), "set_and_recompute_ms": round(wall, 1),
                                "stalls_ms": [e["blocked_ms"] for e in origin_rows(mark)]})
            report["NF-024"] = {"objects": len(pav.Objects), "edited": "%s.%s" % (target.Name, prop), "samples": samples,
                                "note": "emulated editor call sequence; PropertyEditor::recomputeDocument recomputes the whole "
                                        "document only when auto-update is on"}
            check("NF-024 measured: edit+recompute of %s.%s on %d objects took %s ms" %
                  (target.Name, prop, len(pav.Objects), [s["set_and_recompute_ms"] for s in samples]), True)
            FoamApp.closeDocument(pav.Name)
            shutil.rmtree(tmp, ignore_errors=True)
        else:
            check("the pavilion model exists for NF-024 (%s)" % source, False)

        # ---- 5. summary -----------------------------------------------------------------------------------------------
        summary = monitor.summary()
        report["by_origin"] = summary.get("by_origin")
        report["recompute_classes"] = {}
        for r in recomputes:
            report["recompute_classes"][r["class"]] = report["recompute_classes"].get(r["class"], 0) + 1
        print("STALL SUMMARY by_origin: %s" % json.dumps(summary.get("by_origin")), flush=True)
        check("the stall summary has by_origin with count, max_ms and total_ms",
              bool(summary.get("by_origin")) and all({"count", "max_ms", "total_ms"} <= set(v) for v in summary["by_origin"].values()),
              summary.get("by_origin"))
        check("console and macro blocks are present in by_origin (exempt under D5, never dropped)",
              "console" in summary["by_origin"] and any(k.startswith("macro:") for k in summary["by_origin"]))
        unclassified = [r for r in recomputes if r["class"] == "unclassified"]
        check("no GUI-thread recompute was unclassified (%d recorded: %s)" % (len(recomputes), report["recompute_classes"]),
              not unclassified, [r["tail"] for r in unclassified[:3]])
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the runtime check completed without exception", False)
    finally:
        monitor.threshold_ms, monitor.stacks = old_threshold, old_stacks
        try:
            FoamApp.removeDocumentObserver(recorder)
        except Exception:  # noqa: BLE001
            pass
        if doc is not None:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
        out = output_path()
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "w", encoding="utf-8") as handle:
                json.dump(report, handle, indent=1)
            print("wrote", out, flush=True)
        except OSError as exc:
            print("could not write", out, exc, flush=True)
    assert all(results), "non-facade runtime check failed"


if __name__ in ("__main__", "nonfacade_runtime_check"):
    main()
