# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 W3-SAVE live GUI check, part 2 (part 1: worker_save_gui_check.py): inline mode and the worker checkpoint.

    python Distribution/gui_evidence.py --script Test/worker_save_checkpoint_gui_check.py --timeout 900

Split off part 1, which had outgrown its session: two changeset_canon.canon calls on the Pavilion document here
(~95 s each alone), four there. The parts share nothing and may run side by side.

Works on a COPY of N:\\FoamCAD\\Pavilion_Shell.FCStd in a temp directory (the original is never opened or written).

1. FOAMCAD_EXECUTION=inline: Std_Save runs no worker job and still saves.
2. Autosave: a worker-written checkpoint is recorded, restores, and re-opens with an equal canon.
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
    from PySide6 import QtWidgets

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))
    import changeset_canon as cc
    from Gui import save_driver
    from foamcad.release.recovery_store import RecoveryStore

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
        return bool(condition)

    app = QtWidgets.QApplication.instance()

    def pump(until, timeout=600.0, what=""):
        print("   waiting for %s" % what, flush=True)
        start = time.time()
        while time.time() < start + timeout:
            app.processEvents()
            if until():
                print("   ... %s after %.1f s" % (what, time.time() - start), flush=True)
                return True
            time.sleep(0.005)
        print("   timeout waiting for %s" % what, flush=True)
        return False

    if not SRC.exists():
        check("the model file is there: %s is missing, nothing was measured (BUG-4452)" % SRC, False)
        return
    work = Path(tempfile.mkdtemp(prefix="wsckpt"))
    copy_a = work / "Pav_A.foamcad"
    shutil.copy2(SRC, copy_a)
    doc = FoamApp.openDocument(str(copy_a))
    gdoc = FoamGui.getDocument(doc.Name)
    driver = save_driver.driver()
    check("save driver installed", driver.observer is not None)

    def edit(tag):
        o = doc.addObject("Part::Feature", tag)
        o.Shape = Part.makeBox(5, 5, 5)
        doc.recompute()

    # a first save, so the worker that writes the checkpoint below is running and holds the document
    edit("W1")
    FoamGui.runCommand("Std_Save")
    pump(lambda: not gdoc.Modified and doc.Name not in driver.jobs, 300, "first save")
    backend = driver.backends.get(doc.Name)
    if not check("worker ready", pump(lambda: backend is not None and backend.usable(), 180, "worker ready")):
        return

    # -- 1. inline mode ----------------------------------------------------------------------------------------------
    keep = os.environ.get("FOAMCAD_EXECUTION")
    os.environ["FOAMCAD_EXECUTION"] = "inline"
    try:
        edit("W4")
        n_hist = len(driver.history)
        mtime = copy_a.stat().st_mtime_ns
        FoamGui.runCommand("Std_Save")
        pump(lambda: not gdoc.Modified, 120, "inline save")
        check("FOAMCAD_EXECUTION=inline: no worker job, file saved",
              doc.Name not in driver.jobs and len(driver.history) == n_hist and copy_a.stat().st_mtime_ns != mtime
              and not gdoc.Modified)
    finally:
        if keep is None:
            os.environ.pop("FOAMCAD_EXECUTION", None)
        else:
            os.environ["FOAMCAD_EXECUTION"] = keep

    # -- 2. autosave round trip ---------------------------------------------------------------------------------------
    store = RecoveryStore(work / "recovery")
    edit("W5")
    done = []
    started = driver.checkpoint(store, doc, lambda record, error: done.append((record, error)))
    check("worker checkpoint started", started)
    if started:
        pump(lambda: done, 600, "checkpoint record")
        store.flush(30)
        record, error = done[0] if done else (None, "no callback")
        check("checkpoint recorded (%s)" % error, record is not None and error is None)
        if record is not None:
            out = store.restore(record, work / "recovered.foamcad")
            recovered = FoamApp.openDocument(str(out))
            ca, cb = cc.canon(recovered), cc.canon(doc)
            if ca != cb:
                print("   canon diff: %s" % "; ".join(map(str, cc.diff(cb, ca, 6))), flush=True)
            check("recovered checkpoint canon == live document (no property differences)", not cc.diff(cb, ca, 6))
            FoamApp.closeDocument(recovered.Name)

    print("== W3-SAVE GUI check, part 2: %d passed, %d failed" % (passed, failed), flush=True)


try:
    main()
except Exception:
    print("[FAIL] exception:\n" + traceback.format_exc(), flush=True)
