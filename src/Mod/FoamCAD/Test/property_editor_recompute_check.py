# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P3 BUG-2209: a Data-tab property edit no longer recomputes the document on the GUI thread. Live GUI.

Run: python Distribution/gui_evidence.py --script Test/property_editor_recompute_check.py --timeout 600

Opens a copy of the real pavilion (357 objects), attaches a real scheduler with two subprocess workers, then drives the
REAL Properties editor (the Data tab's PropertyEditor widget): select Grille0, open the Length editor, type a value,
press Return. The editor's closeTransaction() calls PropertyEditor::recomputeDocument, which hands the recompute to
FoamGui.propertyEditorRecomputeHook (Gui/commands_document.py) when one is installed.
  A. hook installed: the Return key press must return quickly, the GUI heartbeat must not stall for the recompute, and a
     DOC.RECOMPUTE receipt must commit with the new Length applied and the document no longer touched.
  B. hook removed (stock behaviour): the same edit recomputes synchronously; its duration is the baseline.
Measurements go to FOAMCAD_PE_OUT (default Plan/artifacts/multicore-20261106/P3/L1/property_editor_recompute.json).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import shutil
import sys
import tempfile
import time

OUT_DEFAULT = os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-property_editor_recompute_check-property_editor_recompute.json")
PAVILION = r"N:\FoamCAD\Pavilion_Shell.FCStd"


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    # BUG-2391: the build this GUI runs from, not a fixed build/release: workers and this session import foamcad
    # from here.
    module = os.path.join(FoamApp.getHomePath(), "Mod", "FoamCAD")
    exe = os.path.join(FoamApp.getHomePath(), "bin", "FoamCADCmd.exe")
    if module not in sys.path:
        sys.path.insert(0, module)
    results, report = [], {"generated": time.strftime("%Y-%m-%d %H:%M:%S")}

    def check(label, ok, detail=""):
        results.append(bool(ok))
        print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)

    def settle(ms):
        QtTest.QTest.qWait(ms)

    def wait_for(cond, limit_s, step=20):
        end = time.time() + limit_s
        while time.time() < end and not cond():
            QtTest.QTest.qWait(step)
        return cond()

    window = FoamGui.getMainWindow()
    from Gui import commands_document
    from Gui.commands import session
    from foamcad.replica.changeset_api import FoamAppApi
    from foamcad.sched.pool_executor import PoolExecutor
    from foamcad.sched.scheduler import Scheduler
    from Host.worker_pool import WorkerPool

    check("delegation is on by default (hook installed at start-up unless FOAMCAD_PE_DELEGATE=0)",
          callable(getattr(FoamGui, "propertyEditorRecomputeHook", None)) == commands_document.property_editor_delegation_enabled())
    os.environ["FOAMCAD_PE_DELEGATE"] = "0"
    check("FOAMCAD_PE_DELEGATE=0 turns delegation off", not commands_document.property_editor_delegation_enabled())
    os.environ["FOAMCAD_PE_DELEGATE"] = "1"  # the hooked run
    check("FOAMCAD_PE_DELEGATE=1 enables delegation", commands_document.property_editor_delegation_enabled())
    FoamGui.propertyEditorRecomputeHook = commands_document.property_editor_recompute

    # ---- heartbeat: max gap between 10 ms timer ticks on the GUI thread --------------------------------------------
    beat = {"last": time.perf_counter(), "max": 0.0, "events": [], "t0": time.perf_counter()}

    def tick():
        now = time.perf_counter()
        gap = (now - beat["last"]) * 1000.0
        beat["max"] = max(beat["max"], gap)
        if gap > 250.0:  # a GUI-thread stall: when it ended (s since the window started) and how long
            beat["events"].append((round(now - beat["t0"], 2), round(gap)))
        beat["last"] = now

    timer = QtCore.QTimer()
    timer.setInterval(10)
    timer.timeout.connect(tick)
    timer.start()

    work = tempfile.mkdtemp(prefix="pe_recompute_")
    copy = os.path.join(work, "Pavilion_copy.FCStd")
    shutil.copyfile(PAVILION, copy)
    t0 = time.perf_counter()
    doc = FoamApp.openDocument(copy)
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.setActiveDocument(doc.Name)
    settle(500)
    report["open_ms"] = round((time.perf_counter() - t0) * 1000.0)
    check("the pavilion copy opened (%d objects)" % len(doc.Objects), len(doc.Objects) >= 357, report["open_ms"])

    facade = session(doc)

    class Owner(QtCore.QObject):
        call = QtCore.Signal(object)

        def __init__(self):
            super().__init__()
            self.call.connect(lambda fn: fn(), QtCore.Qt.QueuedConnection)

    owner = Owner()
    pool = WorkerPool(work, exe, module, dict(os.environ), 2, enforce_os_limits=True)
    scheduler = Scheduler(facade, PoolExecutor(FoamAppApi(FoamApp), pool), post=owner.call.emit)
    pool.start()
    ready = {"v": False}

    def poll_ready():
        ready["v"] = all(s.ready for s in pool.slots.values() if not s.disabled) and bool(pool.slots)
        return ready["v"]

    check("two workers are ready", wait_for(poll_ready, 120, 200))

    try:
        # ---- locate the Data tab editor and the Length row ---------------------------------------------------------
        probe = [w for w in window.findChildren(QtWidgets.QTreeView) if w.objectName() == "propertyEditorData"]
        chain, w = [], (probe[0] if probe else None)
        while w is not None:
            chain.append((type(w).__name__, w.objectName(), w.isVisible()))
            if isinstance(w, QtWidgets.QDockWidget):
                w.show()
                w.raise_()
            w = w.parentWidget()
        settle(500)
        print("[INFO] editor ancestors:", chain, flush=True)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Grille0")
        settle(1500)
        editors = [w for w in window.findChildren(QtWidgets.QTreeView) if w.objectName() == "propertyEditorData"]
        check("the Data tab PropertyEditor exists", len(editors) == 1)
        editor = editors[0]
        tabs = editor.parent()
        while tabs is not None and not isinstance(tabs, QtWidgets.QTabWidget):
            tabs = tabs.parent()
        if tabs is not None:
            tabs.setCurrentWidget(editor)
        settle(300)
        model = _qt_live.view_model(editor)

        def find_row(name):
            stack = [QtCore.QModelIndex()]
            while stack:
                parent = stack.pop()
                for r in range(model.rowCount(parent)):
                    idx = model.index(r, 0, parent)
                    if model.data(idx, QtCore.Qt.DisplayRole) == name:
                        return model.index(r, 1, parent)
                    stack.append(idx)
            return None

        def edit_length(value):
            """Open the Length editor, type `value` (mm), press Return. Returns (index, return_ms)."""
            idx = find_row("Length")
            if idx is None or not idx.isValid():
                return None, None
            editor.expandAll()
            editor.setCurrentIndex(idx)
            editor.activated.emit(idx)  # -> onItemActivated -> openEditor: begins the editor transaction
            settle(200)
            w = editor.indexWidget(idx)
            spin = w if w is not None and hasattr(w, "selectAll") else (w.findChild(QtWidgets.QAbstractSpinBox) if w else None)
            if spin is None:
                print("[INFO] no spin editor widget:", w, flush=True)
                return idx, None
            spin.setFocus()
            spin.selectAll()
            QtTest.QTest.keyClicks(spin, str(value) + " mm")
            t = time.perf_counter()
            QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Return)
            return idx, (time.perf_counter() - t) * 1000.0

        box = doc.getObject("Grille0")
        old_len = float(box.Length)
        def all_rows():
            out, stack = [], [QtCore.QModelIndex()]
            while stack:
                parent = stack.pop()
                for r in range(model.rowCount(parent)):
                    idx = model.index(r, 0, parent)
                    out.append(str(model.data(idx, QtCore.Qt.DisplayRole)))
                    stack.append(idx)
            return out

        found_row = find_row("Length") is not None
        check("the Length property row is found in the Data tab", found_row, "" if found_row else all_rows()[:60])
        if not found_row:
            raise RuntimeError("no Length row; rows above")

        # ---- A. hook installed --------------------------------------------------------------------------------------
        new_a = old_len + 7.0
        beat["max"] = 0.0
        beat["events"] = []
        beat["last"] = beat["t0"] = time.perf_counter()
        vol_a0 = float(box.Shape.Volume)
        t_start = time.perf_counter()
        idx, return_ms = edit_length(new_a)
        check("hook: the Return key press returned (editor driven)", return_ms is not None)
        report["A_return_ms"] = None if return_ms is None else round(return_ms, 1)
        gap_edit = beat["max"]

        def recompute_receipts():
            return [r for r in scheduler.history if r.command_id == "DOC.RECOMPUTE"]

        got = wait_for(lambda: recompute_receipts() and all(r.done for r in recompute_receipts()), 240)
        total_ms = (time.perf_counter() - t_start) * 1000.0
        rec = recompute_receipts()
        touched = [o.Name for o in doc.Objects if "Touched" in o.State]
        report["A"] = {"return_ms": report["A_return_ms"], "edit_gap_ms": round(gap_edit, 1),
                       "end_to_end_max_gap_ms": round(beat["max"], 1), "end_to_end_ms": round(total_ms),
                       "receipts": [(r.state, r.outcome, round(r.elapsed or 0, 2)) for r in rec],
                       "stalls_over_250ms_end_s_and_ms": list(beat["events"]),
                       "timings": [dict(r.timings or {}) for r in rec],
                       "length": float(box.Length), "touched": touched[:5]}
        print("[INFO] A:", json.dumps(report["A"]), flush=True)
        check("hook: a DOC.RECOMPUTE receipt was submitted and finished", bool(rec) and bool(got), report["A"]["receipts"])
        check("hook: the receipt committed", bool(rec) and str(rec[-1].outcome).lower() == "committed", rec and rec[-1].outcome)
        check("hook: the edited Length is applied (%.1f)" % float(box.Length), abs(float(box.Length) - new_a) < 1e-6)
        check("hook: the document is not touched after the scheduled recompute", not touched, touched[:5])
        check("hook: the Return press took under 500 ms", return_ms is not None and return_ms < 500.0, report["A_return_ms"])
        check("hook: the heartbeat gap during the edit stayed under 500 ms", gap_edit < 500.0, round(gap_edit, 1))
        check("hook: the edited shape's volume changed on the master", abs(float(box.Shape.Volume) - vol_a0) > 1e-6)

        # ---- B. stock behaviour: no hook ---------------------------------------------------------------------------
        FoamGui.propertyEditorRecomputeHook = None
        new_b = new_a + 3.0
        # the document is clean after A, so this is the same single-property edit as A (no touch-all)
        beat["max"] = 0.0
        beat["events"] = []
        beat["last"] = beat["t0"] = time.perf_counter()
        vol_before = float(box.Shape.Volume)
        t_b = time.perf_counter()
        idx, return_ms_b = edit_length(new_b)
        press_gap = beat["max"]
        touched_after_press = [o.Name for o in doc.Objects if "Touched" in o.State]
        explicit_s = None
        if touched_after_press:
            # the press did not recompute (or not everything): time the whole-document recompute the editor stands for
            t_rec = time.perf_counter()
            doc.recompute()
            explicit_s = time.perf_counter() - t_rec
        total_b_s = time.perf_counter() - t_b
        touched_final = [o.Name for o in doc.Objects if "Touched" in o.State]
        vol_after = float(box.Shape.Volume)
        report["B"] = {"return_ms": None if return_ms_b is None else round(return_ms_b, 1),
                       "max_gap_ms": round(beat["max"], 1), "press_gap_ms": round(press_gap, 1),
                       "touched_after_press": len(touched_after_press),
                       "explicit_recompute_s": None if explicit_s is None else round(explicit_s, 2),
                       "blocked_s": round(total_b_s, 2), "touched_final": len(touched_final),
                       "volume_before": vol_before, "volume_after": vol_after,
                       "stalls_over_250ms_end_s_and_ms": list(beat["events"]), "length": float(box.Length)}
        print("[INFO] B (stock, no hook):", json.dumps(report["B"]), flush=True)
        check("stock: with no hook the edit applies", return_ms_b is not None and abs(float(box.Length) - new_b) < 1e-6, report["B"])
        check("stock: the recompute really ran (0 touched objects afterwards)", not touched_final, touched_final[:5])
        check("stock: the edited shape changed (%.1f -> %.1f)" % (vol_before, vol_after), abs(vol_after - vol_before) > 1e-6)
        check("stock blocks the GUI for at least 30 s", total_b_s >= 30.0, report["B"]["blocked_s"])
        check("hooked worst GUI stall over the whole edit is under 200 ms",
              report["A"]["end_to_end_max_gap_ms"] < 200.0, report["A"]["end_to_end_max_gap_ms"])
    finally:
        timer.stop()
        try:
            scheduler.shutdown()
        except Exception as exc:  # noqa: BLE001
            print("[INFO] scheduler shutdown:", exc, flush=True)
        facade.scheduler = None
        FoamGui.propertyEditorRecomputeHook = commands_document.property_editor_recompute
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
        out = os.environ.get("FOAMCAD_PE_OUT", OUT_DEFAULT)
        with open(out, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=1)
        shutil.rmtree(work, ignore_errors=True)
    print("[SUMMARY] %d/%d checks passed" % (sum(results), len(results)), flush=True)


main()
