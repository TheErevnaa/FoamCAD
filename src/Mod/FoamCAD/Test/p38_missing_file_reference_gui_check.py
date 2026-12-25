# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-1-6, written by a worker: Save and the recovery copy of a window keep the path of a file that is missing.

    python Distribution/gui_evidence.py --script Test/p38_missing_file_reference_gui_check.py

The model and the reading of the result are those of p38_missing_file_reference_check.py. Here the model is open in a
window and its worker replica writes it (the save driver's history says so, else the row fails).
"""
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p38_missing_file_reference_check as model  # noqa: E402
import FoamApp  # noqa: E402
import FoamGui  # noqa: E402
from PySide6 import QtTest  # noqa: E402

TIMEOUT_S = 700


def until(cond, seconds):
    end = time.monotonic() + seconds
    while not cond() and time.monotonic() < end:
        QtTest.QTest.qWait(20)
    return bool(cond())


def by_worker(driver, doc, kind, count):
    done = [job for job in driver.history[count:] if job["document"] == doc.Name and job["kind"] == kind]
    model.check(bool(done) and done[-1]["state"] == "finished", "fixture: a worker wrote it (%s)"
                % [(job["state"], job["reason"]) for job in done])


def save(doc, folder):
    from Gui import save_driver

    driver = save_driver.driver()
    count = len(driver.history)
    FoamGui.runCommand("Std_Save")
    until(lambda: doc.Name not in driver.jobs and len(driver.history) > count, 120)
    by_worker(driver, doc, "save", count)


def checkpoint(doc, folder):
    from foamcad.release.recovery_store import RecoveryStore
    from Gui import save_driver

    driver = save_driver.driver()
    store, done = RecoveryStore(folder / "Recovery"), []

    def answer(record, error):
        done.append((record, error))
    if not driver.checkpoint(store, doc, answer):  # the first call only starts the document's worker
        until(lambda: driver.backends.get(doc.Name) is not None and driver.backends[doc.Name].usable(), 120)
        model.check(driver.checkpoint(store, doc, answer), "fixture: the recovery copy starts in a worker")
    until(lambda: done, 120)
    store.flush(30)
    by_worker(driver, doc, "checkpoint", 0)
    return Path(store.restore(done[0][0], str(folder / "back.foamcad")))


def edited(write):
    def run(doc, folder):
        FoamApp.setActiveDocument(doc.Name)
        doc.openTransaction("Width")
        doc.Other.Width = 4
        doc.recompute()
        doc.commitTransaction()
        QtTest.QTest.qWait(500)
        return write(doc, folder)
    return run


def main():
    watchdog = threading.Timer(TIMEOUT_S - 60, lambda: (print("[FAIL] WATCHDOG", flush=True), os._exit(9)))
    watchdog.daemon = True
    watchdog.start()
    root = Path(tempfile.mkdtemp(prefix="missing file "))
    for label, write in (("control, not written", lambda doc, folder: None), ("Save by a worker", edited(save)),
                         ("recovery copy by a worker", edited(checkpoint))):
        try:
            model.case(root, label, write)
        except Exception:  # noqa: BLE001 - a crash is a FAIL line
            traceback.print_exc()
            model.check(False, "%s raised" % label)
            model.close_all()
    watchdog.cancel()
    shutil.rmtree(root, ignore_errors=True)
    print("P38 MISSING FILE REFERENCE, WORKER: %s (%d failed)" % ("FAIL" if model._failures else "PASS",
                                                                 len(model._failures)), flush=True)


main()
