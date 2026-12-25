# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-1-4: a save never replaces a file that somebody else wrote since this window named or opened it, unless told so.

    python Distribution/gui_evidence.py --script Test/p38_file_taken_meanwhile_gui_check.py

Windows of one project folder, not in Erevnaa.AI (none of its variables). Two windows both have a new Design_00: the
second to save gets the next free name. The same when a file of that name arrives from elsewhere. One file opened in two
windows: the second to save, by Save or by closing with Save, asks first; the answer here is Cancel, the file stays.
"""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p38_windows  # noqa: E402

TIMEOUT_S = 900
DRAW = """
import FoamApp, os
from Gui import file_tab
if %r:
    doc = FoamApp.newDocument()
    file_tab.place_in_project(doc)
else:
    doc = FoamApp.ActiveDocument or FoamApp.newDocument()
box = doc.getObject('Box') or doc.addObject('Part::Box', 'Box')
box.Length = %d
doc.recompute()
out['file'] = os.path.basename(doc.FileName)
"""
SAVE = """
import FoamApp, FoamGui, time
from PySide6 import QtCore, QtTest, QtWidgets
boxes = []
def look():
    box = QtWidgets.QApplication.activeModalWidget()
    if box is None:
        return
    boxes.append(box.text() if isinstance(box, QtWidgets.QMessageBox) else box.windowTitle())
    save = box.button(QtWidgets.QMessageBox.Save) if isinstance(box, QtWidgets.QMessageBox) else None
    if save is not None and len(boxes) == 1:   # "save the changes?" of a close; every other question: no
        save.click()
    else:
        box.reject()
timer = QtCore.QTimer()
timer.timeout.connect(look)
timer.start(200)
doc = FoamApp.ActiveDocument
out['open'] = {d.Label: d.Box.Length.Value for d in FoamApp.listDocuments().values()}
if %r:
    FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea).currentSubWindow().close()
else:
    FoamGui.runCommand('Std_Save')
QtTest.QTest.qWait(8000)
timer.stop()
out['boxes'] = boxes
from Gui import save_driver
out['writer'] = [(job['document'], job['state'], job['seq']) for job in save_driver.driver().history][-2:]
"""
OPENED = "import FoamApp\nout['open'] = any(not d.Restoring and d.Objects for d in FoamApp.listDocuments().values())"

with p38_windows.Windows("P38 FILE TAKEN MEANWHILE", TIMEOUT_S - 60) as w:
    design = w.work / "project" / "design"
    design.mkdir(parents=True)
    project = {"FOAMCAD_PROJECT_DIR": str(design)}

    def disk():
        return {p.stem: p38_windows.objects(p).get("Box") for p in sorted(design.glob("*.foamcad"))}

    def draw(tab, size, new=False):
        return w.ask(tab, DRAW % (new, size)).get("file")

    def save(tab, size, close=False):
        said = w.ask(tab, SAVE % close)
        print("[INFO] save", tab.name, said, flush=True)
        w.check(size in said.get("open", {}).values(), "fixture: the model still holds %s when it is saved" % size)
        return said.get("boxes")

    a, b = w.start("a", **project), w.start("b", **project)
    names = draw(a, 111), draw(b, 222)
    print("[INFO] the two new models are named %s and %s" % names, flush=True)
    boxes = save(a, 111)
    w.check(sorted(disk().values()) == [111] and not boxes, "control: the first save writes the file (%s, %s)"
            % (disk(), boxes))
    boxes = save(b, 222)
    w.check(sorted(disk().values()) == [111, 222], "the second window's save leaves the first one's file (%s, %s)"
            % (disk(), boxes))
    draw(a, 112)
    save(a, 112)
    w.check(sorted(disk().values()) == [112, 222], "and the first window's next save the second one's (%s)" % disk())
    before = disk()
    name = draw(b, 333, True)
    boxes = save(b, 333)
    now = disk()
    w.check(333 in now.values() and not boxes and all(now.get(k) == v for k, v in before.items()),
            "control: a model made after that has a free name, %s, and saves without a question (%s)" % (name, now))
    name = draw(a, 555, True)
    if w.check(not (design / name).exists(), "fixture: %s is free when the model gets its name" % name):
        shutil.copy(design / "Design_00.foamcad", design / name)
        arrived = disk()[Path(name).stem]
        boxes = save(a, 555)
        now = disk()
        w.check(now.get(Path(name).stem) == arrived, "a file that arrived under that name meanwhile stays (%s, %s)"
                % (now, boxes))
        w.check(555 in [size for stem, size in now.items() if stem != Path(name).stem], "and the model is saved under another name (%s)" % now)

    shared = design / "Shared.foamcad"
    shutil.copy(design / "Design_00.foamcad", shared)
    c, d = w.start("c", [shared], **project), w.start("d", [shared], **project)
    for tab in (c, d):
        w.check(tab.wait(lambda: tab.ask(OPENED).get("open"), 60), "fixture: window %s has read the file" % tab.name)

    def held():
        return p38_windows.objects(shared).get("Box")

    draw(c, 777)
    draw(d, 888)
    boxes = save(c, 777)
    w.check(held() == 777 and not boxes, "control: one file in two windows, the first save writes it (%s, %s)"
            % (held(), boxes))
    draw(c, 778)
    boxes = save(c, 778)
    w.check(held() == 778 and not boxes, "control: a second save of the same window does not ask (%s, %s)"
            % (held(), boxes))
    boxes = save(d, 888)
    w.check(bool(boxes), "the other window's save asks before it replaces what was saved meanwhile (%s)" % boxes)
    w.check(held() == 778, "answered with no, the file stays (%s)" % held())
    shutil.copy(design / "Design_01.foamcad", shared)  # a program changes it once more
    changed = held()
    draw(d, 889)
    boxes = save(d, 889, close=True)
    w.check(len(boxes or ()) > 1, "closing with Save asks too (%s)" % boxes)
    w.check(held() == changed, "answered with no, the file stays (%s)" % held())
