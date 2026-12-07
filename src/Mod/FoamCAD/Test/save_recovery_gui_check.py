# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-240, recovering an interrupted save from the GUI.

1. Opening a document whose folder holds a newer, completely written
   temporary save (``X.FCStd.<suffix>``) shows the non-modal "Interrupted
   save" prompt; "Open recovered copy" opens ``X-recovered-<stamp>.FCStd``
   and leaves ``X.FCStd`` alone.
2. A recent file that is missing, with its backup and complete temporary
   file beside it (the ET-23 state), is offered at startup through the
   recent-files scan; "Restore" puts the newer state back at ``X.FCStd`` and
   opens it.
3. The prompt is non-modal (an agent-driven window is never blocked).
4. NEW-1: both open-time hooks run from slotCreatedDocument, because Python
   observers never get slotFinishRestoreDocument: the status-bar frame warmer
   queues the opened document whole and warms its Box.

5. PLAN-015 N9-03a: every recovered document is verified by the shared geometry + metadata
   oracle (``foamcad.support.recovery_oracle``), not by file presence; "Not now" writes
   nothing and is not asked again; a Unicode/spaces path is offered and recovered; a failed
   recovery (disk full, simulated) is shown to the user, opens nothing and leaves no partial
   file. Input route: real QMessageBox button clicks; the ENOSPC is simulated.

Run without FOAMCAD_DISABLE_SAVE_RECOVERY_PROMPT (FOAMCAD_DISABLE_RECOVERY_PROMPT=1
is fine and keeps the profile's checkpoint dialog out).
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import save_recovery, statusbar
    from foamcad.support import recovery_oracle as oracle

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def prompt():
        boxes = [w for w in _qt_live.top_level_widgets() + [c for t in _qt_live.top_level_widgets()
                 for c in t.findChildren(QtWidgets.QMessageBox)]
                 if isinstance(w, QtWidgets.QMessageBox) and w.objectName() == "FoamCADSaveRecovery"
                 and w.isVisible()]
        return boxes[0] if boxes else None

    def click(box, text):
        button = next(b for b in box.buttons() if b.text() == text)
        button.click()
        settle(1.5)

    def make(path, length):
        doc = FoamApp.newDocument("SaveRecovery")
        box = doc.addObject("Part::Box", "Box")
        box.Length = length
        doc.recompute()
        doc.saveAs(str(path))
        FoamApp.closeDocument(doc.Name)

    def age(path, seconds):
        stamp = time.time() - seconds
        os.utime(path, (stamp, stamp))

    folder = Path(tempfile.mkdtemp(prefix="foamcad-bug240-"))
    group = FoamApp.ParamGet("User parameter:BaseApp/Preferences/RecentFiles")
    saved_mru = (group.GetInt("RecentFiles", 4), group.GetString("MRU0", ""))
    try:
        check("the save-recovery observer was installed at startup", save_recovery._OBSERVER[0] is not None)
        # 1. newer complete temp beside an existing document, found on open
        target = folder / "part.FCStd"
        make(folder / "newer.FCStd", 33.0)
        expected_newer = oracle.snapshot_file(str(folder / "newer.FCStd"))
        make(target, 10.0)
        expected_older = oracle.snapshot_file(str(target))
        temp = Path(str(target) + ".1a2b3c4d")
        shutil.copy2(folder / "newer.FCStd", temp)
        os.remove(folder / "newer.FCStd")
        age(target, 120)
        os.utime(temp, None)
        warmer = statusbar._FRAME_WARMER[0]
        queued = []
        if warmer is not None:
            real_queue_document = warmer.queue_document
            warmer.queue_document = lambda d: (queued.append(d.Name), real_queue_document(d))
        doc = FoamApp.openDocument(str(target))
        settle(1.5)
        if warmer is not None:
            del warmer.queue_document
        check("the frame warmer is installed", warmer is not None)
        check("the frame warmer queued the opened document whole (%s)" % queued, doc.Name in queued)
        check("the opened Box's face frames are warm",
              (doc.Name, "Box") in statusbar._SELF_HIDING)
        box = prompt()
        check("opening a document with a newer interrupted save shows the prompt", box is not None)
        check("the prompt is non-modal", box is not None and not box.isModal())
        if box is not None:
            click(box, "Open recovered copy")
        recovered = [p for p in folder.iterdir() if p.name.startswith("part-recovered-")]
        check("Open recovered copy writes part-recovered-*.FCStd (%s)" % [p.name for p in recovered],
              len(recovered) == 1)
        opened = [d for d in FoamApp.listDocuments().values()
                  if recovered and os.path.normcase(d.FileName) == os.path.normcase(str(recovered[0]))]
        check("the recovered copy is opened with the newer state",
              bool(opened) and abs(opened[0].getObject("Box").Length.Value - 33.0) < 1e-9)
        check("part.FCStd is left unchanged",
              abs(doc.getObject("Box").Length.Value - 10.0) < 1e-9 and target.exists())
        check("oracle: the recovered copy equals the newer state (geometry + metadata)",
              bool(opened) and oracle.compare(expected_newer, oracle.snapshot(opened[0])) == [],
              )
        check("oracle: part.FCStd still equals the older state", oracle.compare(expected_older, oracle.snapshot(doc)) == [])
        for d in list(FoamApp.listDocuments().values()):
            FoamApp.closeDocument(d.Name)

        # 2. the ET-23 state for a recent file: no X.FCStd, backup + complete UUID temp
        lost = folder / "lost.FCStd"
        make(lost, 20.0)
        os.replace(lost, folder / "lost.20261008-101010.FCBak")
        make(folder / "lost-new.FCStd", 44.0)
        expected_lost = oracle.snapshot_file(str(folder / "lost-new.FCStd"))
        os.replace(folder / "lost-new.FCStd", str(lost) + ".0f8fad5b-d9cb-469f-a165-70867728950e")
        group.SetInt("RecentFiles", max(saved_mru[0], 1))
        group.SetString("MRU0", str(lost))
        save_recovery.check_recent_files()
        settle(0.5)
        box = prompt()
        check("a missing recent file with an interrupted save is offered", box is not None)
        if box is not None:
            click(box, "Restore")
        check("Restore puts lost.FCStd back", lost.exists())
        restored = [d for d in FoamApp.listDocuments().values()
                    if os.path.normcase(d.FileName) == os.path.normcase(str(lost))]
        check("the restored document is opened with the newer state",
              bool(restored) and abs(restored[0].getObject("Box").Length.Value - 44.0) < 1e-9)
        check("the backup is kept", (folder / "lost.20261008-101010.FCBak").exists())
        check("oracle: the restored document equals the newer state (geometry + metadata)",
              bool(restored) and oracle.compare(expected_lost, oracle.snapshot(restored[0])) == [])
        for d in list(FoamApp.listDocuments().values()):
            FoamApp.closeDocument(d.Name)

        # 3. "Not now": nothing is written, the document is not changed, and it is not asked again this session
        quiet = folder / "quiet.FCStd"
        make(quiet, 15.0)
        expected_quiet = oracle.snapshot_file(str(quiet))
        make(folder / "quiet-new.FCStd", 55.0)
        age(quiet, 120)
        shutil.copy2(folder / "quiet-new.FCStd", str(quiet) + ".2b3c4d5e")
        os.remove(folder / "quiet-new.FCStd")
        os.utime(str(quiet) + ".2b3c4d5e", None)
        before_names = sorted(p.name for p in folder.iterdir())
        qdoc = FoamApp.openDocument(str(quiet))
        settle(1.5)
        box = prompt()
        check("Not now: the prompt is shown", box is not None)
        if box is not None:
            click(box, "Not now")
        check("Not now: no recovered copy or other file was written",
              sorted(p.name for p in folder.iterdir()) == before_names)
        check("Not now: the document is unchanged (oracle)", oracle.compare(expected_quiet, oracle.snapshot(qdoc)) == [])
        FoamApp.closeDocument(qdoc.Name)
        qdoc = FoamApp.openDocument(str(quiet))
        settle(1.0)
        check("Not now: the same interrupted save is not offered again this session", prompt() is None)
        FoamApp.closeDocument(qdoc.Name)

        # 4. Unicode and spaces in the path
        uni_dir = folder / "sp ace üñï 日本"
        uni_dir.mkdir()
        uni = uni_dir / "mödel ñame ファイル.FCStd"
        make(uni_dir / "n.FCStd", 66.0)
        expected_uni = oracle.snapshot_file(str(uni_dir / "n.FCStd"))
        make(uni, 12.0)
        age(uni, 120)
        shutil.copy2(uni_dir / "n.FCStd", str(uni) + ".3c4d5e6f")
        os.remove(uni_dir / "n.FCStd")
        os.utime(str(uni) + ".3c4d5e6f", None)
        udoc = FoamApp.openDocument(str(uni))
        settle(1.5)
        box = prompt()
        check("unicode path: the interrupted save is offered", box is not None)
        if box is not None:
            click(box, "Open recovered copy")
        uni_rec = [p for p in uni_dir.iterdir() if "-recovered-" in p.name]
        uni_open = [d for d in FoamApp.listDocuments().values()
                    if uni_rec and os.path.normcase(d.FileName) == os.path.normcase(str(uni_rec[0]))]
        check("unicode path: the recovered copy opens and equals the newer state (oracle)",
              bool(uni_open) and oracle.compare(expected_uni, oracle.snapshot(uni_open[0])) == [])
        for d in list(FoamApp.listDocuments().values()):
            FoamApp.closeDocument(d.Name)

        # 5. a failed recovery (disk full, simulated ENOSPC) is shown, opens nothing, leaves no partial file
        import errno
        import shutil as _shutil
        from unittest import mock

        full = folder / "full.FCStd"
        make(full, 18.0)
        expected_full = oracle.snapshot_file(str(full))
        make(folder / "full-new.FCStd", 77.0)
        age(full, 120)
        shutil.copy2(folder / "full-new.FCStd", str(full) + ".4d5e6f70")
        os.remove(folder / "full-new.FCStd")
        os.utime(str(full) + ".4d5e6f70", None)
        shown = []
        fdoc = FoamApp.openDocument(str(full))
        settle(1.5)
        box = prompt()
        check("disk full: the prompt is shown", box is not None)
        with mock.patch.object(QtWidgets.QMessageBox, "critical", lambda *a, **k: shown.append(a[2] if len(a) > 2 else "")),                 mock.patch.object(_shutil, "copy2", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            if box is not None:
                click(box, "Open recovered copy")
        check("disk full: the failure is shown to the user (not a silent success): %s" % shown, len(shown) == 1)
        check("disk full: no recovered copy and no .partial file written",
              not [p.name for p in folder.iterdir() if "full-recovered" in p.name or p.name.endswith(".partial")])
        check("disk full: the document and the complete temporary save are intact",
              oracle.compare(expected_full, oracle.snapshot(fdoc)) == [] and Path(str(full) + ".4d5e6f70").exists())
        FoamApp.closeDocument(fdoc.Name)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        group.SetInt("RecentFiles", saved_mru[0])
        group.SetString("MRU0", saved_mru[1])
        for d in list(FoamApp.listDocuments().values()):
            try:
                FoamApp.closeDocument(d.Name)
            except Exception:  # noqa: BLE001 - already closed
                pass
        shutil.rmtree(folder, ignore_errors=True)
    print("SAVE RECOVERY GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "save_recovery_gui_check"):
    sys.exit(main())
