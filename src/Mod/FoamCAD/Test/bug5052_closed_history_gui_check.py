# SPDX-License-Identifier: LGPL-2.1-or-later
# gui_evidence long session: 1700 s -- BUG-5052: 60 closes of the airliner (the fault came after 1 close in 4)
"""BUG-5052, live GUI: a closed document's restored history is gone after the one collection its close makes.

A worker's late answer for the closed document waited in the event queue behind that collection and held the session.
Each cycle opens the airliner, waits for its history, hides two faces, moves a body, undoes both and closes at once,
so the workers' answers arrive while the document closes. Bar: 0 histories left. The longest GUI-thread stop of the
closes is printed. BUG5052_CLOSES sets the number of closes (60)."""
import os
import sys
import tempfile
import time
import weakref
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
from job_wait import resolve  # noqa: E402

from Gui import commands, stall_monitor  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402

CLOSES = int(os.environ.get("BUG5052_CLOSES", "60"))
ROOT = "C:/N" if os.path.isdir("C:/N/FoamCAD/Plan/artifacts") else "N:"   # C:/N: the copy on the test machines
AIRLINER = Path(os.environ.get("FOAMCAD_PLAN_ARTIFACTS") or ROOT + "/FoamCAD/Plan/artifacts") \
    / "airliner-benchmark-20260930" / "output" / "FoamCAD_Airliner_Benchmark.FCStd"
failed = []


def check(label, ok, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + (" -- " + str(detail)[:300] if detail else ""), flush=True)
    if not ok:
        failed.append(label)


def settle(ms):
    QtWidgets.QApplication.processEvents()
    QtTest.QTest.qWait(ms)


def do(command, **params):
    result = resolve(commands.invoke(command, **params))
    if result is None or not result.succeeded:
        raise RuntimeError("%s: %s" % (command, getattr(result, "message", result)))


def cycle(monitor, folder):
    """One open, edit, undo and close; ({what was still there: 0 or 1}, the longest GUI-thread stop of the close)."""
    doc = App.openDocument(str(AIRLINER))
    App.setActiveDocument(doc.Name)
    until = time.monotonic() + 60
    while commands.session_if_ready(doc) is None and time.monotonic() < until:
        settle(50)
    body = max((o for o in doc.Objects if hasattr(o, "Shape") and hasattr(o, "Placement") and not o.Shape.isNull()
                and o.Shape.Solids), key=lambda o: (o.Shape.Volume, o.Name))
    name, base = body.Name, body.Placement.Base
    do("DIRECT.MOVE.BODY", base=name, position=[Quantity(v, "mm") for v in (base.x + 1.0, base.y, base.z)])
    # the save leaves the workers with a changed document to follow, as in Test/q19_workload_gui_check.py
    do("DOC.SAVE_AS", path=str(folder / "closed.FCStd"), overwrite=True)
    do("CAD.VISIBILITY.FACES", targets=[{"object": name, "faces": [1, 2]}], visible=False)
    settle(150)
    Gui.runCommand("Std_Undo", 0)
    Gui.runCommand("Std_Undo", 0)
    facade = commands.session(App.ActiveDocument)
    watched = {"session": weakref.ref(facade), "revisions": weakref.ref(facade._graph),
               "journal": weakref.ref(facade.journal)}
    del facade, body, doc
    monitor.label = "bug5052 close"
    before = len(monitor.events)
    settle(40)
    for open_name in list(App.listDocuments()):
        App.closeDocument(open_name)
    settle(480)
    stops = [e["blocked_ms"] for e in monitor.events[before:]]
    return {what: int(ref() is not None) for what, ref in watched.items()}, max(stops, default=0.0)


def run():
    monitor = stall_monitor.active() or stall_monitor.start(100.0)
    left, stops = {"session": [], "revisions": [], "journal": []}, []
    with tempfile.TemporaryDirectory(prefix="bug5052-", ignore_cleanup_errors=True) as folder:
        for n in range(1, CLOSES + 1):
            started = time.perf_counter()
            here, stop = cycle(monitor, Path(folder))
            for what, count in here.items():
                left[what] += [n] * count
            stops.append(stop)
            print("  close %d: left %s, so far %s; longest stop %.0f ms; %.1f s, %d blocks" % (
                n, [w for w, c in here.items() if c], {w: len(c) for w, c in left.items()}, stop,
                time.perf_counter() - started, sys.getallocatedblocks()), flush=True)
    for what, closes in left.items():
        check("the closed document's %s is gone after each of %d closes" % (what, CLOSES), not closes,
              "%d left: %s" % (len(closes), closes))
    ordered = sorted(stops)
    print("  [INFO] longest GUI-thread stop of a close: median %.0f ms, maximum %.0f ms"
          % (ordered[len(ordered) // 2], ordered[-1]), flush=True)


try:
    run()
except Exception:
    import traceback
    traceback.print_exc(file=sys.stdout)
    check("the check ran to the end", False)
print("BUG-5052: %d failed" % len(failed), flush=True)
