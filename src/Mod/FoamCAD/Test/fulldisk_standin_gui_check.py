# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-574 / BUG-4519: Save from the GUI onto a full disk, with a stand-in for the disk.

    python Distribution/gui_evidence.py --script Test/fulldisk_standin_gui_check.py

``b574_fulldisk_gui_check.py`` needs a throw-away volume that is really full. This check needs none: it makes the two
writes of a Save fail the way a full disk makes them fail, and drives Std_Save for the rest:

* the save worker: its answer is replaced by the OSError a full disk gives it, with a partial archive left at the
  temporary name;
* the stock save the program falls back to: the C runtime's errno is set to ENOSPC while the document is being
  written, which is where Base::Writer reads a full disk (as the gtest bug4519AShortWriteLeavesNoTemporaryFile does).

NOT shown here, only by the check with the volume: that Windows reports a full disk that way, the free space, and the
write of the encrypted .foamcad container, which comes after the archive is complete in memory (writeSealedArchive).
"""
import ctypes
import errno
import hashlib
import io
import os
import sys
import tempfile
import time
import traceback
import types
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _qt_live  # noqa: E402 - BUG-4533

ATTEMPT_S = 300.0                # a save that has not ended (box shown, no job in flight) by then is a hang
FULL = [False]                   # the stand-in disk is full
HITS = [0]                       # how often a write met it


def proxy_state():
    """The state of an object's proxy: asked for while the document is written; leaves ENOSPC while the disk is "full"."""
    if FULL[0]:
        HITS[0] += 1
        ctypes.cdll.ucrtbase._set_errno(errno.ENOSPC)
    return None


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtWidgets

    FoamGui.activateWorkbench("FoamCADModel")   # the product's observers (save driver) install there
    from Gui import save_driver
    from foamcad.publish import foammesh_container

    stock_reply = save_driver.WorkerSave._reply
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
        return bool(condition)

    app = QtWidgets.QApplication.instance()
    folder = Path(tempfile.mkdtemp(prefix="fulldisk-"))
    target = folder / "Model.foamcad"

    def strays():
        return sorted(p.name for p in folder.iterdir() if p.name.startswith(target.name + "."))

    boxes = []

    def message_boxes():
        return [w for w in _qt_live.top_level_widgets() if isinstance(w, QtWidgets.QMessageBox) and w.isVisible()]

    def close_boxes():   # the user reads the box and dismisses it: No to "save under another name?", else OK
        for w in message_boxes():
            boxes.append(" ".join((w.windowTitle(), w.text(), w.informativeText())))
            print("[INFO] box %r" % boxes[-1][:400], flush=True)
            button = w.button(QtWidgets.QMessageBox.No) or w.button(QtWidgets.QMessageBox.Ok)
            if button is not None:
                button.click()
            else:
                w.reject()
    closer = QtCore.QTimer()
    closer.setInterval(200)
    closer.timeout.connect(close_boxes)
    closer.start()

    def wait_for(condition, seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            if condition():
                return True
            time.sleep(0.02)
        return bool(condition())

    params = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD")
    autosave_was = params.GetBool("AutosaveEnabled", True)
    params.SetBool("AutosaveEnabled", False)   # no checkpoint of its own during the run
    doc = None
    try:
        driver = save_driver.driver()
        if driver.observer is None:
            save_driver.install()
        doc = FoamApp.newDocument("FullDisk")
        doc.addObject("App::FeaturePython", "Disk").Proxy = types.SimpleNamespace(dumps=proxy_state)
        doc.addObject("Part::Box", "Box").Length = 23.0   # its shape is a file of its own in the archive
        doc.recompute()
        doc.saveAs(str(target))
        name, gdoc = doc.Name, FoamGui.getDocument(doc.Name)
        FoamApp.setActiveDocument(name)
        FoamGui.setActiveDocument(name)

        def save_ended(seen_boxes=None):
            return driver.jobs.get(name) is None and (
                not gdoc.Modified if seen_boxes is None else len(boxes) > seen_boxes)

        # with room on the disk first: the worker is up and writes this document
        box = doc.addObject("Part::Box", "First")
        doc.recompute()
        FoamGui.runCommand("Std_Save")
        ok = wait_for(save_ended, ATTEMPT_S)
        backend = driver.backends.get(name)
        check("with room, Save is written by the worker (%s)" % (driver.history[-1] if driver.history else None),
              ok and backend is not None and driver.history and driver.history[-1]["state"] == "finished")
        if not check("the worker is ready for the next save",
                     wait_for(lambda: backend is not None and backend.usable(), 180)):
            return 1
        good = sha(target)

        def full_disk_reply(job, _reply):
            Path(job.tmp).write_bytes(b"PK\x03\x04partial")
            FULL[0] = True
            stock_reply(job, OSError(errno.ENOSPC, os.strerror(errno.ENOSPC)))
        save_driver.WorkerSave._reply = full_disk_reply

        box.Length = 17.0
        doc.recompute()
        for attempt in (1, 2):
            seen, hits, jobs = len(boxes), HITS[0], len(driver.history)
            FULL[0] = False      # up to the worker's answer: the copy sent to the worker is not a write to the disk
            FoamGui.runCommand("Std_Save")
            ended = wait_for(lambda: save_ended(seen), ATTEMPT_S)
            wait_for(lambda: False, 1.0)
            history = driver.history[-1] if len(driver.history) > jobs else {}
            print("[INFO] attempt %d: worker job %s; stand-in met %d times" % (attempt, history, HITS[0] - hits),
                  flush=True)
            check("attempt %d: the worker met the full disk and the save fell back" % attempt,
                  history.get("state") == "fallback" and "No space left" in str(history.get("reason")))
            check("attempt %d: the stock save met it too" % attempt, HITS[0] > hits)
            check("attempt %d: the save ended with an error box (no hang)" % attempt, ended)
            shown = " ".join(boxes[seen:])
            check("attempt %d: the box names the full disk (%r)" % (attempt, shown[:200]),
                  "No space left on device" in shown)
            check("attempt %d: one box, closed by the check" % attempt,
                  len(boxes) == seen + 1 and not message_boxes())
            check("attempt %d: the file is the last good save, byte for byte" % attempt, sha(target) == good)
            check("attempt %d: no temporary file left (%s)" % (attempt, strays()), not strays())
            check("attempt %d: the document still reads modified" % attempt, bool(gdoc.Modified))

        # the disk freed, a partial temporary of an older build beside the file: a Save succeeds and sweeps it
        FULL[0] = False
        save_driver.WorkerSave._reply = stock_reply
        (folder / "Model.foamcad.0123abcd").write_bytes(b"PK\x03\x04partial")
        seen = len(boxes)
        FoamGui.runCommand("Std_Save")
        saved = wait_for(save_ended, ATTEMPT_S)
        wait_for(lambda: False, 1.0)
        check("with space again, Save succeeds without a box", saved and len(boxes) == seen)
        with zipfile.ZipFile(io.BytesIO(foammesh_container.unseal(target.read_bytes())[0])) as archive:
            xml = archive.read("Document.xml")
        check("the saved file holds the edit", b'name="First"' in xml and b'<Float value="17.0' in xml)
        check("the successful save removed the planted partial temporary (%s)" % strays(), not strays())
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        FULL[0] = False
        save_driver.WorkerSave._reply = stock_reply
        closer.stop()
        params.SetBool("AutosaveEnabled", autosave_was)
        if doc is not None:
            FoamApp.closeDocument(doc.Name)
    print("FULL DISK STAND-IN GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "fulldisk_standin_gui_check"):
    sys.exit(main())
