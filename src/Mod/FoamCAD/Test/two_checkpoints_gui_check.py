# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5012: two documents whose recovery checkpoints fall on the same moment (one save-copy session per program).

    python Distribution/gui_evidence.py --script Test/two_checkpoints_gui_check.py

One autosave tick starts the checkpoint of A, and a second later, while A is still being copied, the one of B. The
slices are made very short here, so that A's copy lasts for seconds as on a large model; nothing else is changed. Nobody
touches the program after the tick:

1. B is written after A, within seconds, and the checkpoint holds B's last edit;
2. nothing about it stands in the Report view or the status bar, and no retry is used up;
3. B closed while it waits: dropped, and A is written all the same;
4. an explicit Save of B while A is being copied writes B's file.
"""
import io
import os
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtWidgets

    here = Path(__file__).resolve().parent
    sys.path[:0] = [str(here), str(here.parent)]
    import q20_scale_fixture as q20
    from Gui import autosave, save_driver
    from foamcad.publish import foammesh_container

    counts = {"pass": 0, "fail": 0}

    def check(label, ok, detail=""):
        counts["pass" if ok else "fail"] += 1
        print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, "" if ok else detail), flush=True)
        return bool(ok)

    app = QtWidgets.QApplication.instance()

    def pump(until, timeout):
        start = time.perf_counter()
        while time.perf_counter() - start < timeout:
            app.processEvents()
            if until():
                return time.perf_counter() - start
            time.sleep(0.003)
        return None

    def document_xml(path):
        data = Path(path).read_bytes()
        if not data.startswith(b"PK"):
            data = foammesh_container.unseal(data)[0]
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return archive.read("Document.xml")

    FoamGui.activateWorkbench("FoamCADModel")
    window = FoamGui.getMainWindow()
    report = window.findChild(QtWidgets.QTextEdit, "Report view")
    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    was = params.GetBool("AutosaveEnabled", True)
    params.SetBool("AutosaveEnabled", True)
    slice_ms = save_driver.SLICE_MS
    driver, store, tracker = save_driver.driver(), autosave.recovery_store(), autosave._TRACKER[0]
    work = Path(tempfile.mkdtemp(prefix="twockpt"))
    edits = [0]

    def make(name, size):
        doc = FoamApp.newDocument(name)
        if size:
            q20.build_assembly(doc, size)
        doc.addObject("Part::Box", "Base")
        doc.recompute()
        doc.saveAs(str(work / (name + ".foamcad")))
        return doc

    def edit(doc):
        edits[0] += 1
        feature = doc.addObject("Part::Feature", "Edit%d" % edits[0])
        feature.Shape = Part.makeBox(1, 1, edits[0])
        doc.recompute()
        return feature.Name

    def finished(doc, since):
        return [h for h in driver.history[since:] if h["document"] == doc.Name and h["state"] == "finished"]

    def newest(doc):
        records = store.list(store._document_label(doc))
        return records[0] if records else None

    def due(*docs):
        for doc in docs:
            autosave._LAST.pop(doc.Name, None)
            tracker.mark_changed(doc)

    def idle():
        return not driver.jobs and not autosave.sliced_job_active()

    def warm(doc):
        """The worker writes this document's checkpoints (the first ones may be written in the window)."""
        since = len(driver.history)

        def look():
            if finished(doc, since):
                return True
            if idle():
                due(doc)
                autosave._start_sliced_checkpoint()
            return False
        return pump(look, 180) is not None

    def tick(a, b):
        """The timer's tick with A, then B, due; returns (B's edit, clock at the tick, history length)."""
        pump(idle, 60)
        since = len(driver.history)
        edit(a)
        last = edit(b)
        due(a, b)
        now = autosave._clock()
        autosave._LAST[a.Name] = (0.0, now - 1000.0)      # the longest unprotected goes first
        autosave._LAST[b.Name] = (0.0, now - 900.0)
        save_driver.SLICE_MS = 0.01
        autosave.checkpoint_when_idle()
        return last, time.time_ns(), since

    a = b = None
    try:
        a, b = make("TwoA", 1000), make("TwoB", 0)
        check("a worker writes both documents' checkpoints", warm(a) and warm(b), str(driver.history[-3:]))

        # -- 1 and 2: the tick
        store.flush(30)
        before = report.toPlainText()
        failures = autosave._FAILURES[0]
        texts = set()
        last, started_ns, since = tick(a, b)
        begun = time.perf_counter()
        seen = {}

        def b_recorded():
            if time.perf_counter() - begun > 1.5 and a.isSavingCopy():     # B's turn comes 1 s after the tick
                seen["met"] = True
            texts.add(str((autosave.deferred_state() or {}).get("reason")))
            if finished(a, since):
                seen.setdefault("a_done", round(time.perf_counter() - begun, 1))
            record = newest(b)
            return record is not None and record.created_ns >= started_ns and "a_done" in seen and idle()

        took = pump(b_recorded, 330)
        store.flush(30)
        print("[INFO] B recorded after %s s; %s; states %s; history %s" % (
            took and round(took, 1), seen, sorted(texts), driver.history[since:]), flush=True)
        check("B's checkpoint came up while A was being copied", seen.get("met"), str(seen))
        check("B's checkpoint is written without anybody doing anything", took is not None)
        check("it is written within 5 s after A's", took is not None and took - seen.get("a_done", 0) <= 5.0,
              "%s s, A %s" % (took, seen.get("a_done")))
        record = newest(b)
        target = store.restore(record, work / "recovered_b.foamcad") if record is not None else None
        check("the checkpoint holds B's last edit",
              target is not None and ('name="%s"' % last).encode() in document_xml(target))
        said = [line for line in report.toPlainText()[len(before):].splitlines()
                if "checkpoint" in line or "save-copy" in line]
        check("nothing about it in the Report view", not said, str(said))
        check("no failure shown in the status bar, no retry used up",
              "retry" not in texts and autosave._FAILURES[0] <= failures, "%s %s" % (texts, autosave._FAILURES))

        # -- 4: an explicit Save of B while A is copied
        pump(idle, 60)
        last, _ns, since = tick(a, a)
        check("A is being copied again", pump(a.isSavingCopy, 10) is not None)
        saved_edit = edit(b)
        FoamApp.setActiveDocument(b.Name)
        FoamGui.setActiveDocument(b.Name)
        during = a.isSavingCopy()
        FoamGui.runCommand("Std_Save")
        took = pump(lambda: not FoamGui.getDocument(b.Name).Modified and b.Name not in driver.jobs, 120)
        print("[INFO] Save of B: %s s; %s" % (took and round(took, 1), driver.history[since:]), flush=True)
        check("Save of B while A is copied writes B's file", during and took is not None
              and ('name="%s"' % saved_edit).encode() in document_xml(b.FileName), "during %s took %s" % (during, took))
        check("A's checkpoint is finished as well", pump(lambda: bool(finished(a, since)), 60) is not None,
              str(driver.history[since:]))

        # -- 3: B closed while it waits
        store.flush(30)
        last, started_ns, since = tick(a, b)
        pump(lambda: False, 2)
        if check("B waits for A again", a.isSavingCopy() and not finished(b, since), str(driver.history[since:])):
            name = b.Name
            FoamApp.closeDocument(name)
            b = None
            check("A's checkpoint is written after B was closed", pump(lambda: bool(finished(a, since)), 60) is not None,
                  str(driver.history[since:]))
            check("nothing is left of B's", pump(lambda: name not in driver.jobs, 10) is not None
                  and not [p for p in Path(store.root).rglob("*.gui")], str(driver.jobs))
    except Exception:  # noqa: BLE001
        check("the check ran to its end", False, traceback.format_exc())
    finally:
        save_driver.SLICE_MS = slice_ms
        params.SetBool("AutosaveEnabled", was)
        pump(idle, 60)
        for doc in (a, b):
            if doc is not None:
                FoamApp.closeDocument(doc.Name)
    print("TWO CHECKPOINTS GUI CHECK: %d passed, %d failed" % (counts["pass"], counts["fail"]), flush=True)
    return 1 if counts["fail"] else 0


if __name__ in ("__main__", "two_checkpoints_gui_check"):
    sys.exit(main())
