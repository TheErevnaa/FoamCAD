# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-26-3: a file is never a mixture of what two windows wrote.

    python Distribution/gui_evidence.py --script Test/p38_two_writers_gui_check.py

The worker that writes a save starts from the document's file and adds what changed since it was opened. One file with
two objects, open in two windows: each window changes one of them. Whatever is answered, the file holds the model of one
window. The same for the recovery copy, and for a Save As over an existing file of another content.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp as App  # noqa: E402

import p38_windows  # noqa: E402

TIMEOUT_S = 600
SET = "import FoamApp\ndoc = FoamApp.ActiveDocument\ndoc.%s.Length = %d\ndoc.recompute()\nout['seq'] = doc.ChangeSeq\n"
SAVE = """
import FoamApp, FoamGui
from PySide6 import QtCore, QtTest, QtWidgets
from Gui import save_driver
boxes = []
def look():
    box = QtWidgets.QApplication.activeModalWidget()
    if isinstance(box, QtWidgets.QMessageBox):
        boxes.append(box.text())
        pressed = [b for b in box.buttons() if b.text().replace('&', '') == %r]
        (pressed or [box.button(QtWidgets.QMessageBox.Yes) or box.buttons()[0]])[0].click()
    elif box is not None:
        box.reject()
timer = QtCore.QTimer()
timer.timeout.connect(look)
timer.start(200)
doc = FoamApp.ActiveDocument
target, asked_name = %r, %r
save_driver.choose_save_as_path = lambda d: target or asked_name
if target:
    FoamGui.runCommand('Std_SaveAs')
else:
    FoamGui.runCommand('Std_Save')
QtTest.QTest.qWait(8000)
timer.stop()
out['boxes'] = boxes
out['model'] = {o.Name: round(o.Length.Value) for o in doc.Objects}
out['writer'] = [(j['state'], j['reason'], j['seq']) for j in save_driver.driver().history][-2:]
"""
COPY = """
import FoamApp
from pathlib import Path
from PySide6 import QtTest
from Gui import save_driver
from foamcad.release.recovery_store import RecoveryStore
doc = FoamApp.ActiveDocument
store = RecoveryStore(Path(%r))
done = []
out['started'] = save_driver.driver().checkpoint(store, doc, lambda *a: done.append(1))
for _ in range(200):
    if doc.Name not in save_driver.driver().jobs:
        break
    QtTest.QTest.qWait(100)
out['writer'] = [(j['kind'], j['state'], j['reason'], j['seq']) for j in save_driver.driver().history][-1:]
"""


def save(tab, target="", press="Overwrite", asked_name=""):
    """Save or Save As in *tab*; the question about a file changed meanwhile is answered with *press*."""
    return w.ask(tab, SAVE % (press, str(target), str(asked_name)))


def make(path, **sizes):
    doc = App.newDocument("Seed")
    for name, size in sizes.items():
        doc.addObject("Part::Box", name).Length = size
    doc.recompute()
    doc.saveAs(str(path))
    App.closeDocument(doc.Name)


OPENED = "import FoamApp\nout['open'] = any(not d.Restoring and d.Objects for d in FoamApp.listDocuments().values())"
with p38_windows.Windows("P38 TWO WRITERS", TIMEOUT_S - 60) as w:
    def start(name, path):
        tab = w.start(name, [path])
        w.check(tab.wait(lambda: tab.ask(OPENED).get("open"), 60), "fixture: window %s has read the file" % name)
        return tab

    shared = w.work / "Shared.foamcad"
    make(shared, First=10, Second=20)
    c, d, e = start("c", shared), start("d", shared), start("e", shared)
    w.ask(c, SET % ("First", 777))
    said = save(c)
    w.check(p38_windows.objects(shared) == {"First": 777, "Second": 20}, "control: the first window's save (%s, %s)"
            % (p38_windows.objects(shared), said))
    w.check([row[0] for row in said["writer"]] == ["finished"], "control: the worker wrote it, not the window (%s)" % said["writer"])
    w.ask(d, SET % ("Second", 888))
    folder = w.work / "copies"
    said = w.ask(d, COPY % str(folder))
    copies = [p38_windows.objects(p) for p in folder.rglob("*.foamcad")]
    w.check(copies and all(x == {"First": 10, "Second": 888} for x in copies),
            "a recovery copy holds the model of its window (%s, %s)" % (copies, said))
    aside = w.work / "Aside.foamcad"
    said = save(d, press="Save As...", asked_name=aside)
    w.check(said.get("boxes") and p38_windows.objects(shared) == {"First": 777, "Second": 20},
            "answered with Save As, the changed file stays (%s, %s)" % (p38_windows.objects(shared), said))
    w.check(aside.exists() and p38_windows.objects(aside) == said.get("model"),
            "and the other file holds the window's model (%s)" % (aside.exists() and p38_windows.objects(aside)))
    f = start("f", shared)
    w.ask(c, SET % ("First", 778))
    save(c)
    w.ask(f, SET % ("Second", 889))
    said = save(f)
    w.check(said.get("boxes"), "the second window's save asks (%s)" % said)
    w.check(p38_windows.objects(shared) == said.get("model"), "the second window's save, answered with Overwrite, holds that "
            "window's model, no mixture (%s, %s)" % (p38_windows.objects(shared), said))
    other = w.work / "Other.foamcad"
    make(other, First=1, Second=2, Third=3)
    w.ask(e, SET % ("Second", 999))
    said = save(e, other)
    w.check(p38_windows.objects(other) == said.get("model"), "Save As over a file of another content holds the "
            "window's model (%s, %s)" % (p38_windows.objects(other), said))
