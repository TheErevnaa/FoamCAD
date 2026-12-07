# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2529 live check: an autosave tick while the airliner is still opening waits quietly.

Run: python Distribution/gui_evidence.py --script Test/bug2529_open_checkpoint_gui_check.py

Opening the airliner pumps events while it is read, so the recovery timer could fire mid-open and print
"recovery checkpoint failed for airliner: ... is still opening" to stderr on every open (SOAK b5-b7). A timer
here calls the autosave slot every 50 ms during the open; the check counts the ticks that landed mid-open and
the "still opening" lines printed (test_autosave covers the checkpoint that follows once the open has finished).
"""
import os
import shutil
import tempfile
import time
from pathlib import Path

AIRLINER = os.environ.get("SOAK_AIRLINER") or str(
    Path(os.environ.get("FOAMCAD_PLAN_ARTIFACTS", r"N:\FoamCAD\Plan\artifacts"))
    / "airliner-benchmark-20260930" / "output" / "FoamCAD_Airliner_Benchmark.FCStd")


def main():
    import FoamApp as App
    from PySide6 import QtCore, QtWidgets
    from Gui import autosave

    results = []

    def check(label, ok, detail=""):
        print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)
        results.append(ok)

    printed = []
    folder = tempfile.mkdtemp(prefix="foamcad-bug2529-")
    copy = os.path.join(folder, "airliner.FCStd")
    shutil.copyfile(AIRLINER, copy)
    mid_open = []

    def tick():
        docs = App.listDocuments().values()
        if any(getattr(d, "Restoring", False) for d in docs):
            mid_open.append(autosave.checkpoint_when_idle())

    original = autosave.FoamApp.Console  # the slot prints through it: count its error lines, still printing them
    autosave.FoamApp.Console = type("Console", (), {
        "PrintError": staticmethod(lambda text: (printed.append(text), original.PrintError(text))),
        "PrintWarning": staticmethod(original.PrintWarning),
        "PrintLog": staticmethod(original.PrintLog),
        "PrintMessage": staticmethod(original.PrintMessage),
    })
    timer = QtCore.QTimer()
    timer.setInterval(50)
    timer.timeout.connect(tick)
    timer.start()
    doc = None
    try:
        doc = App.openDocument(copy)
        app = QtWidgets.QApplication.instance()
        end = time.perf_counter() + 2.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.01)
    finally:
        timer.stop()
        autosave.FoamApp.Console = original
    still = [t for t in printed if "still opening" in t]
    check("autosave ticks landed while the airliner was opening", len(mid_open) > 0, "%d ticks" % len(mid_open))
    check("no 'still opening' error printed", not still, "%d lines: %r" % (len(still), still[:1]))
    if doc is not None:
        App.closeDocument(doc.Name)
    shutil.rmtree(folder, ignore_errors=True)
    assert all(results), "BUG-2529 check failed"


if __name__ in ("__main__", "bug2529_open_checkpoint_gui_check"):
    main()
