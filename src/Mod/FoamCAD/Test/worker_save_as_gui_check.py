# SPDX-License-Identifier: LGPL-2.1-or-later
r"""BUG-1483 live GUI check (Distribution/gui_evidence.py): Save As written by the worker replica.

Works on a COPY of N:\FoamCAD\Pavilion_Shell.FCStd in a temp folder. Std_Save once (starts the worker and waits for it, BUG-4468), then
Std_SaveAs with the file dialog answered by `save_driver.choose_save_as_path`: the job must be a worker job (not a
fallback), the new file must re-open with a canon equal to the live document, FileName and Label must follow the new
name, the document must be clean, and the file saved first must be unchanged by the Save As.

BUG-4480: a modal dialog (the stock "Saving document failed" box of an inline save that failed) is closed by a timer
and FAILs the check at once; R29 item 6 waited behind one until the 870 s watchdog.
"""
import os
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

SRC = Path(__file__).resolve().parents[5] / "Pavilion_Shell.FCStd"  # beside the tree the check runs from


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtWidgets

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))
    import changeset_canon as cc
    from Gui import save_driver

    passed = failed = 0

    def check(label, ok):
        nonlocal passed, failed
        passed += int(bool(ok))
        failed += int(not ok)
        print("[%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
        return bool(ok)

    app = QtWidgets.QApplication.instance()
    modals = []

    def close_modal():   # BUG-4480: runs inside a modal's own event loop too, where `pump` never gets control back
        box = QtWidgets.QApplication.activeModalWidget()
        if box is None:
            return
        text = box.text() if hasattr(box, "text") else ""
        modals.append("%s: %s" % (box.windowTitle(), text))
        print("   a modal dialog appeared and was closed: %s" % modals[-1], flush=True)
        box.reject()

    guard = QtCore.QTimer()
    guard.setInterval(500)
    guard.timeout.connect(close_modal)
    guard.start()

    def pump(until, timeout, what):
        end = time.time() + timeout
        while time.time() < end:
            app.processEvents()
            if until():
                return True
            if modals:
                print("   gave up waiting for %s: a modal dialog appeared" % what, flush=True)
                return False
            time.sleep(0.005)
        print("   timeout waiting for %s" % what, flush=True)
        return False

    if not SRC.exists():
        check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % SRC, False)
        return 1
    work = Path(tempfile.mkdtemp(prefix="wsas"))
    first, second = work / "Pav_First.foamcad", work / "Pav_Second.foamcad"
    shutil.copy2(SRC, first)
    doc = FoamApp.openDocument(str(first))
    gdoc = FoamGui.getDocument(doc.Name)
    FoamApp.setActiveDocument(doc.Name)
    driver = save_driver.driver()

    def edit(tag):
        o = doc.addObject("Part::Feature", tag)
        o.Shape = Part.makeBox(5, 5, 5)
        doc.recompute()

    edit("A1")
    FoamGui.runCommand("Std_Save")
    pump(lambda: not gdoc.Modified, 300, "first save")
    # BUG-2253: the first save may be a pool-slot job; Save As refuses (stock modal dialog) while one is in flight
    pump(lambda: doc.Name not in driver.jobs, 120, "first save job")
    backend = driver.backends.get(doc.Name)
    if not check("worker backend created", backend is not None) or not pump(backend.usable, 180, "worker ready"):
        return 1
    probe_path = work / "Pav_Probe.foamcad"   # opening `first` again returns the open document; closing it closed doc
    shutil.copy2(first, probe_path)
    probe = FoamApp.openDocument(str(probe_path))
    first_names = {o.Name for o in probe.Objects}
    FoamApp.closeDocument(probe.Name)
    FoamApp.setActiveDocument(doc.Name)

    edit("A2")
    save_driver.choose_save_as_path = lambda document: str(second)
    n_hist = len(driver.history)
    print("   Save As: job in flight %s, backend usable %s" % (doc.Name in driver.jobs, backend.usable()), flush=True)
    FoamGui.runCommand("Std_SaveAs")
    job = driver.jobs.get(doc.Name)
    check("Save As handed to a worker job", job is not None)
    if job is not None:
        pump(lambda: job.state in ("finished", "fallback", "dropped"), 600, "worker Save As")
        check("worker Save As finished (not a fallback: %s)" % job.reason, job.state == "finished")
    pump(lambda: not gdoc.Modified, 60, "clean")
    check("FileName follows the new path", os.path.normcase(os.path.realpath(doc.FileName)) ==
          os.path.normcase(os.path.realpath(str(second))))
    check("Label is the new file's name", doc.Label == "Pav_Second")
    check("document is clean", not gdoc.Modified)
    check("history recorded the job", len(driver.history) > n_hist)
    shutil.copy2(second, work / "Pav_Probe2.foamcad")   # `second` is the open document's own file now
    reopened = FoamApp.openDocument(str(work / "Pav_Probe2.foamcad"))
    check("new file holds A1 and A2", {"A1", "A2"} <= {o.Name for o in reopened.Objects})
    check("new file re-opens with canon == live document", not cc.diff(cc.canon(doc), cc.canon(reopened), 6))
    FoamApp.closeDocument(reopened.Name)
    again = FoamApp.openDocument(str(first))
    check("the first file did not receive A2", "A2" not in {o.Name for o in again.Objects}
          and {o.Name for o in again.Objects} == first_names)
    FoamApp.closeDocument(again.Name)
    guard.stop()
    check("no modal dialog appeared (a failed save's error box)%s" % (": " + "; ".join(modals) if modals else ""),
          not modals)
    print("worker save as: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "worker_save_as_gui_check"):
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
