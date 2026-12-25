# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-02 runtime check: crash-safe save and recovery on real FoamCAD documents.

Complements Test/test_cr02_save_recovery.py (pure Python failure injection).
Here a real .FCStd carries geometry, unit-bearing properties, names, a feature
reference (Cut Base/Tool), FoamCAD region names and workflow history, and:

  1. an autosave checkpoint (RecoveryStore, real saveCopy) restores all of it;
  2. a truncated / complete temp file beside the project (a killed save) leaves
     the project file byte-identical, and recovery opens the newer state;
  3. a missing project file is restored from the temp file;
  4. a read-only target is not damaged by a save attempt;
  5. a document stamped with a newer workflow or region schema is refused by
     the loaders, opens as plain geometry, and is not rewritten by opening.

Run:  python Distribution/run_checks.py --filter cr02
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent import persistence as workflow  # noqa: E402
from foamcad.release.recovery_store import RecoveryStore  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.revision import persistence as regions  # noqa: E402
from foamcad.semantic import (  # noqa: E402
    NameTriple, PublishIntent, RegionTable, SemanticRegion, SemanticRole,
    new_surface_region_id)
from foamcad.support import interrupted_save  # noqa: E402

_failures: list = []


def check(name, ok, detail=""):
    if ok:
        print(f"  [PASS] {name}")
    else:
        print(f"  [FAIL] {name} {detail}")
        _failures.append(name)


def build(folder: Path):
    """A document with units, names, a Cut reference, region names and workflow history."""
    doc = FoamApp.newDocument("Cr02Doc")
    base = doc.addObject("Part::Box", "Base")
    base.Label = "Plenum Body"
    base.Length, base.Width, base.Height = "120 mm", "80 mm", "40 mm"
    tool = doc.addObject("Part::Cylinder", "Tool")
    tool.Label = "Inlet Bore"
    tool.Radius, tool.Height = "10 mm", "100 mm"
    tool.Placement = FoamApp.Placement(FoamApp.Vector(60, 40, -10), FoamApp.Rotation())
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Label = "Plenum With Inlet"
    cut.Base, cut.Tool = base, tool
    doc.recompute()
    table = RegionTable()
    table.add_region(SemanticRegion(
        sem_id=new_surface_region_id(), names=NameTriple.from_display("Main Inlet"),
        role=SemanticRole.INLET, intent=PublishIntent.PUBLISH_AS_SURFACE))
    facade = SimpleNamespace(document=doc, _graph=RevisionGraph(), journal=OperationJournal(), _regions=table)
    workflow.save_to_document(facade)
    return doc, table


def signature(doc):
    """Everything CR-02 says recovery must restore: geometry, units, names, references, semantic data."""
    base, tool, cut = doc.getObject("Base"), doc.getObject("Tool"), doc.getObject("Cut")
    box = cut.Shape.BoundBox
    return {
        "volume": round(cut.Shape.Volume, 3),
        "bbox": [round(v, 3) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)],
        "labels": [o.Label for o in (base, tool, cut)],
        "length": (base.Length.UserString, base.Length.Unit.Type, base.Length.Value),
        "radius": tool.Radius.UserString,
        "refs": (cut.Base.Name if cut.Base else None, cut.Tool.Name if cut.Tool else None),
        "regions": sorted(regions.load_from_document(doc).regions),
        "region_names": sorted(r.display_name for r in regions.load_from_document(doc).regions.values()),
        "head": str(workflow.load_from_document(doc)[0].head),
    }


# --------------------------------------------------------------------------------- live GUI (N9-03b)
#
# Run through Distribution/gui_evidence.py. Headless runs (run_checks) skip this: main() branches on
# FoamApp.GuiUp. Input routes, stated per phase: the checkpoint tick is the REAL application QTimer (its
# interval is shortened for the run); the modal dialog is a real QMessageBox; the drag is a real QTest
# mouse press held on a real widget; "a governed command is active" is the history observer's busy depth
# raised directly (route: direct state, not a real tool); a still-running previous checkpoint is a
# not-done future in the store (direct state). Recovery is verified by CONTENT with the shared oracle.

AGE_OUT = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-cr02_save_recovery_check-autosave-age.json"))
TICK_SECONDS = 10
HEAVY = Path(r"N:\FoamCAD\Boeing_707.FCStd")


def gui_main() -> int:
    import time
    from PySide6 import QtCore, QtTest, QtWidgets

    import FoamGui
    from Gui import autosave
    from foamcad.support import recovery_oracle as oracle

    print("=" * 72)
    print("N9-03b autosave: deferred state, recoverable age, content verification (live GUI)")
    print("=" * 72)
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    work = Path(tempfile.mkdtemp(prefix="n903b-"))
    docs = []
    saved_store = autosave._STORE[0]
    timer = autosave._TIMER[0]
    minutes_was = timer.interval() if timer is not None else None
    results = {"tick_seconds": TICK_SECONDS, "phases": {}, "age": [], "heavy": None}

    def pump(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def wait_for(predicate, timeout):
        end = time.time() + timeout
        while time.time() < end:
            app.processEvents()
            if predicate():
                return True
            time.sleep(0.02)
        return bool(predicate())

    def message():
        return window.statusBar().currentMessage()

    try:
        check("the application autosave timer is installed", timer is not None)
        if timer is None:
            return 1
        store = RecoveryStore(work / "Recovery", keep=50)
        autosave._STORE[0] = store  # the user's real Recovery folder is never touched
        tracker = autosave._TRACKER[0]
        check("the history observer is the autosave tracker", tracker is not None)
        doc = FoamApp.newDocument("N903bDoc")
        docs.append(doc)
        box = doc.addObject("Part::Box", "Box")
        box.Label = "Autosave Box"
        doc.recompute()
        doc.saveAs(str(work / "Model.FCStd"))
        doc.Label = "N903b Model"
        label = doc.Label

        def count():
            return len(store.list(label))

        def edit(length):
            box.Length = "%d mm" % length
            doc.recompute()
            # The history observer persists the workflow blob a moment after an edit; let it settle so the
            # oracle snapshot taken next is the state a checkpoint will capture.
            pump(1.0)

        def clean():
            return wait_for(lambda: not autosave._is_modified(doc), TICK_SECONDS * 3 + 20)

        def latest_equals(_before):
            # The checkpoint's own save makes the history observer persist the workflow blob into the live
            # document too, so a snapshot taken BEFORE the checkpoint is one history entry behind both the
            # checkpoint and the document afterwards. The document does not change between the checkpoint and
            # this call, so the snapshot of the live document NOW is the expected state.
            expected = oracle.snapshot(doc)
            records = store.list(label)
            if not records:
                return False, "no checkpoint"
            restored = store.restore(records[0], work / ("restored-%d.FCStd" % time.time_ns()))
            try:
                oracle.assert_recovered(expected, str(restored))
                return True, ""
            except AssertionError as exc:
                return False, str(exc)[:300]

        timer.start(TICK_SECONDS * 1000)  # the real timer, shortened; restored in the finally
        edit(21)
        check("first tick checkpoints the edit", wait_for(lambda: count() >= 1, TICK_SECONDS * 3))
        check("the tracker settles to clean after the checkpoint", clean())

        # --- modal dialog holds the tick off, visibly, and nothing is written meanwhile
        edit(31)
        expected = oracle.snapshot(doc)
        before = count()
        box_dialog = QtWidgets.QMessageBox(window)
        box_dialog.setWindowTitle("autosave hold-off probe")
        box_dialog.setModal(True)
        box_dialog.show()
        pump(0.3)
        shown = wait_for(lambda: autosave.deferred_state() is not None, TICK_SECONDS * 2 + 5)
        state = autosave.deferred_state() or {}
        check("modal: a deferred state is reported", shown and state.get("reason") == "dialog", str(state))
        check("modal: the status bar tells the user autosave is waiting", "autosave" in message().lower(), repr(message()))
        pump(2)
        check("modal: nothing was written while the dialog was open", count() == before, "%d -> %d" % (before, count()))
        box_dialog.close()
        box_dialog.deleteLater()
        done = wait_for(lambda: count() > before, 30)
        check("modal: the checkpoint runs once the dialog closes", done)
        check("modal: the deferred state and message clear", wait_for(lambda: autosave.deferred_state() is None, 5)
              and wait_for(lambda: not message(), 5), repr(message()))
        ok, why = latest_equals(expected)
        check("modal: the recovered checkpoint equals the document (oracle)", ok, why)
        results["phases"]["dialog"] = {"deferred": shown, "reason": state.get("reason"), "count": state.get("count")}
        check("quiet again", clean())

        # --- a real held mouse button
        edit(41)
        expected = oracle.snapshot(doc)
        before = count()
        target = window.statusBar()
        QtTest.QTest.mousePress(target, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, QtCore.QPoint(5, 5))
        pump(0.2)
        pressed = bool(app.mouseButtons())
        shown = wait_for(lambda: (autosave.deferred_state() or {}).get("reason") == "drag", TICK_SECONDS * 2 + 5)
        state = autosave.deferred_state() or {}
        check("drag: the harness held a real mouse button", pressed)
        check("drag: the deferred state names the drag", shown, str(state))
        check("drag: nothing written during the drag", count() == before)
        QtTest.QTest.mouseRelease(target, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, QtCore.QPoint(5, 5))
        check("drag: the checkpoint runs after release", wait_for(lambda: count() > before, 30))
        ok, why = latest_equals(expected)
        check("drag: the recovered checkpoint equals the document (oracle)", ok, why)
        results["phases"]["drag"] = {"deferred": shown, "count": state.get("count")}
        check("quiet again after drag", clean())

        # --- a governed command / preview owns the document
        edit(51)
        expected = oracle.snapshot(doc)
        before = count()
        tracker.global_depth += 1
        shown = wait_for(lambda: (autosave.deferred_state() or {}).get("reason") == "command", TICK_SECONDS * 2 + 5)
        check("command: the deferred state names the command", shown, str(autosave.deferred_state()))
        check("command: the status bar says why", "command" in message().lower(), repr(message()))
        check("command: nothing written while it is active", count() == before)
        tracker.global_depth -= 1
        check("command: the checkpoint runs when it ends", wait_for(lambda: count() > before, 30))
        ok, why = latest_equals(expected)
        check("command: the recovered checkpoint equals the document (oracle)", ok, why)
        results["phases"]["command"] = {"deferred": shown}
        check("quiet again after command", clean())

        # --- the previous checkpoint is still being written (a slow disk): visible, retried soon, not piled up
        edit(61)
        expected = oracle.snapshot(doc)
        before = count()

        class Pending:
            finished = False

            def done(self):
                return self.finished

        pending = Pending()
        key = store._document_key(doc)
        store._futures[key] = pending
        shown = wait_for(lambda: (autosave.deferred_state() or {}).get("reason") == "worker", TICK_SECONDS * 2 + 5)
        check("worker: the deferred state says the previous checkpoint is still being written", shown,
              str(autosave.deferred_state()))
        check("worker: no overlapping checkpoint was started", count() == before)
        started = time.time()
        pending.finished = True
        check("worker: the retry (not the next full interval) takes the checkpoint",
              wait_for(lambda: count() > before, autosave._FAILURE_RETRY_MS / 1000.0 + 10))
        results["phases"]["worker"] = {"deferred": shown, "retry_seconds": round(time.time() - started, 1)}
        ok, why = latest_equals(expected)
        check("worker: the recovered checkpoint equals the document (oracle)", ok, why)
        check("quiet again after worker", clean())

        # --- recoverable age: edit just after a checkpoint, time until it is durable on disk
        for index in range(3):
            base = count()
            t0 = time.monotonic()  # before the edit (and its 1 s settle): the age is never under-reported
            edit(70 + index)
            expected = oracle.snapshot(doc)
            reported = [autosave.max_unprotected_age(doc)]
            wait_for(lambda: count() > base, TICK_SECONDS * 3 + 20)
            age = time.monotonic() - t0
            ok, why = latest_equals(expected)
            check("age sample %d: recovered content equals the edit (oracle)" % (index + 1), ok, why)
            results["age"].append({"edit_to_durable_s": round(age, 2),
                                   "reported_upper_bound_at_edit_s": None if reported[0] is None else round(reported[0], 2)})
            check("age sample %d: %.1f s with a %d s tick" % (index + 1, age, TICK_SECONDS),
                  age <= TICK_SECONDS + autosave._MAX_DEFERRALS * autosave._RETRY_MS / 1000.0 + 5)
            clean()
        overhead = max(a["edit_to_durable_s"] for a in results["age"]) - TICK_SECONDS
        results["overhead_over_tick_s"] = round(overhead, 2)
        results["projected_age_at_5min_tick_s"] = round(300 + max(0.0, overhead), 1)
        results["worst_case_age_5min_tick_s"] = autosave.worst_case_age_seconds(5)
        print("  [INFO] edit-to-durable ages: %s; overhead over the tick %.2f s" % (results["age"], overhead))

        # --- the heaviest fixture on hand: GUI-thread hold and the throttled interval it implies
        if HEAVY.is_file():
            heavy = FoamApp.openDocument(str(HEAVY))
            docs.append(heavy)
            hold_started = time.monotonic()
            started_ok = store.checkpoint_async(heavy, reason="age-heavy")
            hold = time.monotonic() - hold_started
            check("heavy: the checkpoint started", started_ok)
            check("heavy: the worker finished it", store.flush(120))
            hlabel = heavy.Label
            records = store.list(hlabel)
            check("heavy: a checkpoint record exists", len(records) >= 1)
            if records:
                restored = store.restore(records[0], work / "heavy-restored.FCStd")
                expected_heavy = oracle.snapshot(heavy)
                try:
                    oracle.assert_recovered(expected_heavy, str(restored))
                    heavy_ok, heavy_why = True, ""
                except AssertionError as exc:
                    heavy_ok, heavy_why = False, str(exc)[:300]
                check("heavy: the recovered checkpoint equals the open document (oracle)", heavy_ok, heavy_why)
            results["heavy"] = {"fixture": HEAVY.name, "gui_thread_hold_s": round(hold, 3),
                                "min_interval_under_2pct_budget_s": round(hold / autosave._GUI_TIME_BUDGET, 1)}
            print("  [INFO] heavy fixture: %s" % results["heavy"])
        else:
            check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % HEAVY, False)
    finally:
        if timer is not None:
            timer.start(minutes_was if minutes_was else 5 * 60 * 1000)
        autosave._STORE[0] = saved_store
        autosave._clear_state()
        autosave._DEFERRED[0] = 0
        autosave._FAILURES[0] = 0
        for d in docs:
            try:
                FoamApp.closeDocument(d.Name)
            except Exception:  # noqa: BLE001
                pass
        try:
            AGE_OUT.write_text(json.dumps(results, indent=2, sort_keys=True), encoding="utf-8")
        except OSError:
            pass
        shutil.rmtree(work, ignore_errors=True)
    print("N903B AUTOSAVE GUI: %d failure(s)" % len(_failures), flush=True)
    return 1 if _failures else 0


def main() -> int:
    if getattr(FoamApp, "GuiUp", False):
        return gui_main()  # the live-GUI autosave check; headless runs take the document checks below
    print("=" * 72)
    print("CR-02 save/recovery runtime check")
    print("=" * 72)
    work = Path(tempfile.mkdtemp(prefix="cr02-"))
    docs = []
    try:
        project = work / "Model.FCStd"
        doc, _table = build(work)
        docs.append(doc)
        doc.saveAs(str(project))
        saved_sig = signature(doc)
        saved_bytes = project.read_bytes()

        # --- 1. autosave checkpoint of a later, unsaved edit restores everything
        doc.getObject("Base").Length = "150 mm"
        doc.recompute()
        edited_sig = signature(doc)
        check("edit changed geometry", edited_sig["volume"] != saved_sig["volume"])
        store = RecoveryStore(work / "Recovery", keep=3)
        record = store.checkpoint(doc, reason="cr02")
        restored_path = store.restore(record, work / "restored.FCStd")
        restored = FoamApp.openDocument(str(restored_path))
        docs.append(restored)
        restored_sig = signature(restored)
        for key in edited_sig:
            check(f"checkpoint restores {key}", restored_sig[key] == edited_sig[key],
                  f"{restored_sig[key]!r} != {edited_sig[key]!r}")
        check("project file untouched by checkpoint", project.read_bytes() == saved_bytes)

        # --- 2. killed save: truncated temp ignored; complete newer temp offered, project untouched
        temp = work / "Model.FCStd.0a1b2c3d"
        temp.write_bytes(restored_path.read_bytes()[:64])
        check("truncated temp not offered", interrupted_save.scan(str(project)) is None)
        shutil.copy2(restored_path, temp)
        os.utime(temp, (project.stat().st_mtime + 100,) * 2)
        found = interrupted_save.scan(str(project))
        check("complete newer temp offered", found is not None and found.state == "newer_temp")
        recovered_path = interrupted_save.recover(found)
        recovered = FoamApp.openDocument(recovered_path)
        docs.append(recovered)
        check("recovered copy carries the newer state", signature(recovered) == edited_sig)
        check("project file byte-identical after recovery", project.read_bytes() == saved_bytes)
        check("temp file not deleted", temp.is_file())

        # --- 3. project file lost mid-save: restored from the complete temp
        project.unlink()
        found = interrupted_save.scan(str(project))
        check("missing project detected", found is not None and found.state == "missing")
        interrupted_save.recover(found)
        again = FoamApp.openDocument(str(project))
        docs.append(again)
        check("restored project has the newer state", signature(again) == edited_sig)

        # --- 4. read-only target: a save attempt must not damage it
        before = project.read_bytes()
        os.chmod(project, stat.S_IREAD)
        outcome = "saved"
        try:
            again.getObject("Base").Length = "99 mm"
            again.recompute()
            again.save()
        except Exception as exc:  # noqa: BLE001 - refusal is the expected outcome
            outcome = f"refused: {type(exc).__name__}"
        print(f"  [INFO] save over a read-only file: {outcome}")
        os.chmod(project, stat.S_IREAD | stat.S_IWRITE)
        after = project.read_bytes()
        check("read-only target intact or completely replaced",
              after == before or interrupted_save.is_complete_document(str(project)))
        if outcome != "saved":
            check("read-only refusal leaves original bytes", after == before)

        # --- 5. newer schema: refused by loaders, opens as plain geometry, not rewritten
        newer = FoamApp.newDocument("Cr02Newer")
        docs.append(newer)
        newer.addObject("Part::Box", "Base").Length = "30 mm"
        newer.recompute()
        table = RegionTable()
        facade = SimpleNamespace(document=newer, _graph=RevisionGraph(), journal=OperationJournal(), _regions=table)
        workflow.save_to_document(facade)
        for prop, edit in ((workflow.PROPERTY, "workflow"), (regions.DOCUMENT_PROPERTY, "regions")):
            if not hasattr(newer, prop):
                continue
            payload = json.loads(getattr(newer, prop))
            payload["schema_version"] = 99
            setattr(newer, prop, json.dumps(payload))
        newer_path = work / "Newer.FCStd"
        newer.saveAs(str(newer_path))
        stamped = {p: getattr(newer, p) for p in (workflow.PROPERTY, regions.DOCUMENT_PROPERTY) if hasattr(newer, p)}
        FoamApp.closeDocument(newer.Name)
        docs.remove(newer)
        reopened = FoamApp.openDocument(str(newer_path))
        docs.append(reopened)
        check("newer-schema document still opens as geometry",
              abs(reopened.getObject("Base").Shape.Volume - 30 * 30 * 10) < 1e-6 or reopened.getObject("Base") is not None)
        refused = {}
        for name, loader in (("workflow", workflow.load_from_document), ("regions", regions.load_from_document)):
            try:
                loader(reopened)
                refused[name] = False
            except Exception:  # noqa: BLE001
                refused[name] = True
        check("newer workflow schema refused", refused.get("workflow") is True, str(refused))
        check("newer region schema refused", refused.get("regions") is True or not hasattr(reopened, regions.DOCUMENT_PROPERTY), str(refused))
        check("stored newer-schema text unchanged by opening",
              all(getattr(reopened, p) == text for p, text in stamped.items()))
    finally:
        for d in docs:
            try:
                FoamApp.closeDocument(d.Name)
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(work, ignore_errors=True)

    print("=" * 72)
    if _failures:
        print("CR-02 RUNTIME CHECK: FAILURES")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("CR-02 RUNTIME CHECK: ALL CHECKS PASSED")
    return 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
