# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5022: a document closed, or FoamCAD quit, while a worker still writes its Save.

    python Distribution/gui_evidence.py --script Test/save_then_close_gui_check.py

Each case in an own FoamCAD window (two_tabs.py): a part of 30 plates with 400 holes, one edit, Std_Save, and when the
worker writes the file the document's tab or the main window is closed. The question "save the changes?" is answered as the
case says. Then: the file holds the edit that was saved, and the temporary files beside it are gone within seconds.
"""
import re
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path

from PySide6 import QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parent))
import two_tabs  # noqa: E402

TIMEOUT_S = 1800
WORK = Path(tempfile.mkdtemp(prefix="saveclose"))
counts = {"pass": 0, "fail": 0}
tabs = []

BUILD = """
import FoamApp, Part
from PySide6 import QtCore, QtTest, QtWidgets
V = FoamApp.Vector
shape = Part.makeBox(162, 162, 10)
for i in range(20):
    shape = shape.cut([Part.makeCylinder(2, 10, V(8 * i + 5, 8 * j + 5, 0)) for j in range(20)])
def build(path, length):
    doc = FoamApp.newDocument("Plate")
    for i in range(30):
        doc.addObject("Part::Feature", "Holes").Shape = shape.copy()
    doc.addObject("Part::Box", "Mark").Length = length
    doc.recompute()
    doc.saveAs(path)
    return doc
def answer():
    box = QtWidgets.QApplication.activeModalWidget()
    if isinstance(box, QtWidgets.QMessageBox):
        button = box.button(getattr(QtWidgets.QMessageBox, FoamApp.check_answer))
        FoamApp.check_boxes.append(box.text())
        (button or box.buttons()[0]).click()
FoamApp.check_build, FoamApp.check_boxes = build, []
FoamApp.check_timer = QtCore.QTimer()
FoamApp.check_timer.timeout.connect(answer)
FoamApp.check_timer.start(50)
"""

# a first Save, so that the worker holds the document; then the edit, its Save and the close in one turn of this program
CLOSE = """
import FoamApp, FoamGui, time
from pathlib import Path
from PySide6 import QtTest, QtWidgets
from Gui.save_driver import driver
path, answer, quits, state = %r, %r, %r, %r
FoamApp.check_answer = answer
FoamApp.check_boxes.clear()
doc = FoamApp.check_build(path, 1)
name, window = doc.Name, FoamGui.getMainWindow()
def until(cond, seconds):
    end = time.monotonic() + seconds
    while not cond() and time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
    return cond()
FoamGui.runCommand("Std_Save")
until(lambda: name not in driver().jobs, 200)
QtTest.QTest.qWait(500)
doc.openTransaction("Length")
doc.Mark.Length = 2
doc.recompute()
doc.commitTransaction()
FoamGui.runCommand("Std_Save")
job = driver().jobs.get(name)
until(lambda: job is None or job.state in (state, "finished", "fallback", "dropped"), 60)
Path(path).with_suffix(".state").write_text(job.state if job else "no job")
out["state"] = job.state if job else "no job"
if quits:
    window.close()
else:
    window.setActiveWindow(FoamGui.getDocument(name).mdiViewsOfType("Gui::View3DInventor")[0])
    # as the close button; Std_CloseActiveWindow does nothing while another program is in front
    window.findChild(QtWidgets.QMdiArea).currentSubWindow().close()
    until(lambda: name not in FoamApp.listDocuments(), 60)
out["open"], out["asked"], out["job"] = name in FoamApp.listDocuments(), list(FoamApp.check_boxes), job and job.state
"""


def check(label, ok):
    counts["pass" if ok else "fail"] += 1
    print("[%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    return bool(ok)


def settle():
    QtWidgets.QApplication.processEvents()
    QtTest.QTest.qWait(50)


def length(path):
    from foamcad.publish.foammesh_container import open_document_zip

    with open_document_zip(str(path)) as archive:
        text = archive.read("Document.xml").decode("utf-8")
    return [float(v) for v in re.findall(r'<Property name="Length"[^>]*>\s*<Float value="([^"]*)"', text)]


def case(tab, label, answer, quits, state="waiting"):
    folder = WORK / re.sub(r"\W+", "-", label)
    folder.mkdir()
    path = folder / "Plate.foamcad"

    def strays():
        return sorted(p.name for p in folder.iterdir() if p.name.startswith("Plate.foamcad."))

    said = tab.ask(CLOSE % (str(path), answer, quits, state), 400)
    if quits:
        check("%s: FoamCAD ends (exit code %s)" % (label, tab.wait(lambda: not tab.alive(), 120) and tab.process.poll()),
              tab.process.poll() == 0)
    seen = path.with_suffix(".state").read_text()
    start = time.monotonic()
    tab.wait(lambda: not strays(), 30)
    took = time.monotonic() - start
    left = strays()
    check("%s: closed while the save was %s, no temporary file is left after %.1f s (%s; %s)"
          % (label, seen, took, left, {k: said.get(k) for k in ("asked", "job", "error")}), seen == state and not left)
    held = length(path)
    check("%s: the file holds the edit that was saved (%s)" % (label, held), held == [2.0])


def window(name):
    tab = two_tabs.Tab(WORK, name, settle=settle)
    tabs.append(tab)
    check("window %s starts" % name, tab.ready())
    said = tab.ask(BUILD, 120)
    check("window %s is prepared %s" % (name, said), "error" not in said)
    return tab


def main():
    a = window("a")
    case(a, "document closed, answer Save", "Save", False)
    case(a, "document closed, answer Discard", "Discard", False)
    case(a, "document closed before the worker writes, answer Save", "Save", False, "sidecar")
    case(a, "document closed before the worker writes, answer Discard", "Discard", False, "sidecar")
    case(a, "FoamCAD closed, answer Save", "Save", True)
    case(window("b"), "FoamCAD closed, answer Discard", "Discard", True)
    case(window("c"), "FoamCAD closed before the worker writes, answer Discard", "Discard", True, "sidecar")


try:
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    check("the check ran to its end", False)
finally:
    running = [t.pid for t in tabs if t.close() is None]
    check("no window is left running %s" % running, not running)
    if counts["fail"]:
        for tab in tabs:
            print("--- output of", tab.name,
                  (tab.folder / "output.txt").read_text(encoding="utf-8", errors="replace")[-2500:], flush=True)
    shutil.rmtree(WORK, ignore_errors=True)
print("SAVE_THEN_CLOSE: %d pass, %d fail" % (counts["pass"], counts["fail"]), flush=True)
