# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2663: a worker's replica copy (keep_warm's SlicedSnapshot) is not a save.

Run with ``Distribution/gui_evidence.py --script Test/bug2663_replica_copy_not_a_save_gui_check.py``.

Before the fix every background warm copy fired the save observers as if the user had saved: crash recovery was
retired, the document read unchanged and its source_path moved to the temporary copy. Two documents are used: one
never saved, and one saved to a user folder whose file then changes on disk (an older mtime), so the file basis is
dropped and its copies are written in slices too. For each: an edit, a recovery checkpoint holding it, a second
edit; then keep_warm copies it in at least three rounds (between rounds the replicas are forgotten, as when a
worker is replaced, so the warmer copies again). Afterwards, for each document:

1. at least three copies were written into the executor's replica-copy folder (``master.snapshot_dir``);
2. the recovery checkpoint is still offered (``RecoveryStore.pending``) and its payload holds the edit;
3. the document still reads modified (the history observer's unsaved flag and the GUI document's Modified);
4. source_path (history observer) and FileName are what they were before the copies.

Autosave is switched off for the run so no checkpoint of its own clears the unsaved flag.

BUG-2667: the first checkpoint and three more (two whole, one sliced) leave source_path on the user's file and the
document modified, the newest is offered; a stock user save (Save As) still updates source_path, marks the document
saved and retires the checkpoints. BUG-2666: a Std_Save handed to a worker, with a copy into the replica-copy folder
and a recovery checkpoint finishing while it is in flight, still finishes and writes the user's file with the edit.
"""
import os
import shutil
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    # The harness starts on the empty workbench; the product starts on FoamCADModel (its observers install there).
    FoamGui.activateWorkbench("FoamCADModel")
    from Gui import autosave, history_observer, job_host

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def wait_for(condition, seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.02)
        return bool(condition())

    class Saves:
        def __init__(self):
            self.finished = []

        def slotFinishSaveDocument(self, doc, filename=""):  # noqa: N802 - FoamCAD API
            self.finished.append((doc.Name, os.path.normcase(os.path.abspath(str(filename)))))

    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    autosave_was = params.GetBool("AutosaveEnabled", True)
    params.SetBool("AutosaveEnabled", False)
    saves = Saves()
    FoamApp.addDocumentObserver(saves)
    folder = Path(tempfile.mkdtemp(prefix="foamcad-bug2663-"))
    observer = history_observer._INSTANCE
    # the store the observer retires through (the application's)
    store = getattr(observer, "recovery_store", None) or autosave.recovery_store()
    host = job_host.host()
    docs = []
    try:
        check("the history observer is installed", observer is not None)
        host.start_pool()
        unsaved = FoamApp.newDocument("Bug2663Unsaved")
        unsaved.addObject("Part::Box", "Box")
        unsaved.recompute()
        saved = FoamApp.newDocument("Bug2663Saved")
        saved.addObject("Part::Box", "Box")
        saved.recompute()
        user_file = folder / "user model.foamcad"
        saved.saveAs(str(user_file))
        docs = [unsaved, saved]

        def executor(doc):
            entry = host.entries.get(doc.Name)
            return entry.scheduler.executor if entry is not None else None

        def holding(doc):
            ex = executor(doc)
            return [] if ex is None else [n for n in ex.pool.slots if ex._holding(n)]

        check("both documents get a scheduler and a worker copy (pool ready)",
              wait_for(lambda: all(holding(d) for d in docs), 240))

        records, baseline = {}, {}
        for doc in docs:
            doc.addObject("Part::Box", "Edit2663").Length = 7.0
            doc.recompute()
            records[doc.Name] = store.checkpoint(doc, reason="bug2663 check")
            doc.addObject("Part::Cylinder", "After2663")
            doc.recompute()
            settle(0.3)
            state = observer.state(doc)
            baseline[doc.Name] = {"changed": bool(state.get("changed")), "source_path": state.get("source_path"),
                                  "file": doc.FileName, "gui_modified": bool(FoamGui.getDocument(doc.Name).Modified)}
            print("[INFO] %s before the copies: %s" % (doc.Name, baseline[doc.Name]), flush=True)
            check("%s: the checkpoint is offered before the copies" % doc.Name,
                  any(r.created_ns == records[doc.Name].created_ns and r.document == records[doc.Name].document
                      for r in store.pending().records))
        stamp = time.time() - 600          # the user's file changes on disk: the file basis is dropped
        os.utime(user_file, (stamp, stamp))

        copy_dirs = {d.Name: os.path.normcase(os.path.abspath(executor(d).master.snapshot_dir)) for d in docs}
        for round_ in range(3):
            before = len(saves.finished)
            for doc in docs:
                ex = executor(doc)
                for name in holding(doc):   # forgotten, as when its worker is replaced: the warmer copies again
                    ex.master.replicas[name].acked_seq = None
            ok = wait_for(lambda: all(len(holding(d)) >= 2 and not executor(d).priming for d in docs), 180)
            print("[INFO] round %d: warm again %s, %d save signal(s)" % (round_ + 1, ok, len(saves.finished) - before),
                  flush=True)
        settle(1.0)

        for doc in docs:
            name = doc.Name
            copies = [f for n, f in saves.finished if n == name and os.path.dirname(f) == copy_dirs[name]]
            others = [f for n, f in saves.finished if n == name and os.path.dirname(f) != copy_dirs[name]]
            check("%s: keep_warm wrote %d replica copies (>= 3), other save signals %s"
                  % (name, len(copies), others), len(copies) >= 3)
            record = records[name]
            check("%s: the recovery checkpoint is still offered after the copies" % name,
                  any(r.created_ns == record.created_ns and r.document == record.document
                      for r in store.pending().records))
            try:
                with zipfile.ZipFile(str(store.verify(record))) as archive:
                    holds = b'name="Edit2663"' in archive.read("Document.xml")
            except Exception as exc:  # noqa: BLE001
                print("[INFO] payload read failed: %s" % exc, flush=True)
                holds = False
            check("%s: the checkpoint payload holds the edit" % name, holds)
            state = observer.state(doc)
            check("%s: the document still reads modified (unsaved flag %s, GUI Modified %s)"
                  % (name, state.get("changed"), FoamGui.getDocument(name).Modified),
                  bool(state.get("changed")) and bool(FoamGui.getDocument(name).Modified))
            check("%s: source_path is unchanged (%r)" % (name, state.get("source_path")),
                  state.get("source_path") == baseline[name]["source_path"])
            check("%s: FileName is unchanged (%r)" % (name, doc.FileName), doc.FileName == baseline[name]["file"])
        check("the saved document's FileName is still the user's file",
              os.path.normcase(saved.FileName) == os.path.normcase(str(user_file)))
        check("BUG-2667: the first checkpoint left the saved document's source_path on the user's file (%r)"
              % baseline[saved.Name]["source_path"],
              os.path.normcase(str(baseline[saved.Name]["source_path"])) == os.path.normcase(str(user_file)))

        # -- BUG-2667: several more checkpoint copies (two whole, one sliced), then a user save ---------------------
        def offered(record):
            return any(r.created_ns == record.created_ns and r.document == record.document
                       for r in store.pending().records)

        for doc in docs:
            name = doc.Name
            before = observer.state(doc).get("source_path")
            latest = [store.checkpoint(doc, reason="bug2663 check 2"), store.checkpoint(doc, reason="bug2663 check 3")]
            finished = []
            sliced, done = store.begin_sliced(doc, reason="bug2663 check 4",
                                              on_done=lambda r, e: finished.append((r, e))), None
            end = time.time() + 60
            while done not in ("done", "aborted") and time.time() < end:
                done = sliced.step(20.0)
                app.processEvents()
            store.flush(30)
            state = observer.state(doc)
            check("BUG-2667 %s: three more checkpoint copies (sliced one %s) leave source_path unchanged (%r)"
                  % (name, done, state.get("source_path")), done == "done" and state.get("source_path") == before)
            check("BUG-2667 %s: the document still reads modified after them" % name, bool(state.get("changed")))
            newest = finished[0][0] if finished and finished[0][1] is None else None
            check("BUG-2667 %s: the newest checkpoint (the sliced one) is offered" % name,
                  newest is not None and offered(newest))
            check("BUG-2667 %s: and it superseded the older ones, as before" % name,
                  not any(offered(r) for r in latest))
            target = folder / ("%s user save.foamcad" % name)
            doc.saveAs(str(target))                      # a stock user save (Save As)
            settle(0.5)
            state = observer.state(doc)
            check("BUG-2667 %s: a user save still updates source_path (%r)" % (name, state.get("source_path")),
                  os.path.normcase(str(state.get("source_path"))) == os.path.normcase(str(target)))
            check("BUG-2667 %s: and marks the document saved" % name, not state.get("changed"))
            check("BUG-2667 %s: and retires the checkpoints it holds" % name, not offered(latest[-1]))

        # -- BUG-2666: a worker save with a replica copy and a recovery checkpoint finishing mid-flight -------------
        from Gui import save_driver
        from foamcad.publish import foammesh_container
        driver = save_driver.driver()
        if driver.observer is None:
            save_driver.install()
        FoamApp.setActiveDocument(saved.Name)
        job = None
        for attempt in range(3):
            saved.addObject("Part::Box", "WorkerSave2666_%d" % attempt).Length = 3.0 + attempt
            saved.recompute()
            FoamGui.runCommand("Std_Save")
            job = driver.jobs.get(saved.Name)
            if job is not None:
                break
            wait_for(lambda: not FoamGui.getDocument(saved.Name).Modified, 60)
            settle(2.0)
        check("BUG-2666: Std_Save is handed to a worker job", job is not None)
        if job is not None:
            reached = wait_for(lambda: job.state in ("waiting", "finished", "fallback", "dropped"), 120)
            in_flight = job.state == "waiting"
            mid = []
            if in_flight:
                copy = os.path.join(executor(saved).master.snapshot_dir, "prime-check-2666.FCStd")
                saved.saveCopy(copy)                     # a keep_warm replica copy finishing meanwhile
                mid.append(("replica copy", job.state, job.superseded))
                store.checkpoint(saved, reason="bug2663 check 2666")   # and a recovery checkpoint
                mid.append(("checkpoint", job.state, job.superseded))
            print("[INFO] BUG-2666 job reached %s (%s); mid-flight %s" % (job.state, reached, mid), flush=True)
            check("BUG-2666: both copies finished while the worker save was in flight", in_flight and len(mid) == 2)
            wait_for(lambda: job.state in ("finished", "fallback", "dropped"), 300)
            check("BUG-2666: the worker save finished, not dropped or superseded (state %s, reason %r)"
                  % (job.state, job.reason), job.state == "finished" and not job.superseded)
            try:
                # a .foamcad file is a container around the zip (the encrypted hand-off format)
                with foammesh_container.open_document_zip(saved.FileName) as archive:
                    xml = archive.read("Document.xml")
                written = ('name="WorkerSave2666_%d"' % attempt).encode() in xml
            except Exception as exc:  # noqa: BLE001
                print("[INFO] saved file read failed: %s" % exc, flush=True)
                written = False
            check("BUG-2666: the user's file holds the edit the save was for", written)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        params.SetBool("AutosaveEnabled", autosave_was)
        try:
            FoamApp.removeDocumentObserver(saves)
        except Exception:  # noqa: BLE001
            pass
        for doc in docs:
            try:
                store.retire(doc, reason="bug2663 check done")   # leave nothing to offer at the next start
            except Exception:  # noqa: BLE001
                pass
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001 - already closed
                pass
        shutil.rmtree(folder, ignore_errors=True)
    print("BUG-2663 REPLICA COPY: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug2663_replica_copy_not_a_save_gui_check"):
    sys.exit(main())
