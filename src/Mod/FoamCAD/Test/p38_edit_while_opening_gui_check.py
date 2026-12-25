# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-26-3: while a file is still being opened (in time slices), nothing the user does replaces it by the part read so far,
and an edit is refused instead of being overwritten by the reading.

    python Distribution/gui_evidence.py --script Test/p38_edit_while_opening_gui_check.py
"""
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp as App  # noqa: E402
import FoamGui as Gui  # noqa: E402
from PySide6 import QtCore, QtTest, QtWidgets  # noqa: E402

import p38_windows  # noqa: E402
import _qt_live  # noqa: E402

COUNT = 600
dog = threading.Timer(420, lambda: (print("[FAIL] WATCHDOG", flush=True), os._exit(9)))
dog.daemon = True
dog.start()
work = Path(tempfile.mkdtemp(prefix="p38 opening "))
failed = []


def check(ok, label):
    print("[%s] %s" % ("PASS" if ok else "FAIL", label), flush=True)
    if not ok:
        failed.append(label)


def answer():
    box = QtWidgets.QApplication.activeModalWidget()
    if box is not None:
        said.append(box.text() if isinstance(box, QtWidgets.QMessageBox) else box.windowTitle())
        save = box.button(QtWidgets.QMessageBox.Save) if isinstance(box, QtWidgets.QMessageBox) else None
        save.click() if save is not None else box.reject()


said = []
timer = QtCore.QTimer()
timer.timeout.connect(answer)
timer.start(200)
seed = App.newDocument("Seed")
for i in range(COUNT):
    box = seed.addObject("Part::Box", "Box" if not i else "Box%03d" % i)
    box.Length = 112 if not i else 5
seed.recompute()
master = work / "master.foamcad"
seed.saveAs(str(master))
App.closeDocument(seed.Name)


def during(name, act, at=0.3):
    """Open a copy; run *act* once while it is still being read; (path, what act gave, document or None)."""
    path = work / (name + ".foamcad")
    shutil.copy(master, path)
    said.clear()
    before = set(App.listDocuments())
    Gui.open(str(path))
    gave = None
    for _ in range(20000):
        doc = next((d for n, d in App.listDocuments().items() if n not in before), None)
        if doc is not None and gave is None:
            if doc.Restoring and doc.getObject("Box") is not None and doc.restoreProgress() >= at:
                stage = doc.restoreStage(), round(doc.restoreProgress(), 2), len(doc.Objects)
                gave = (act(doc), stage)
            elif not doc.Restoring and doc.Objects:
                break
        if gave is not None and (doc is None or not doc.Restoring):
            break
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.AllEvents, 1)
    QtTest.QTest.qWait(6000)
    doc = next((d for n, d in App.listDocuments().items() if n not in before), None)
    print("[INFO] %s: %s, questions %s" % (name, gave, said), flush=True)
    check(gave is not None, "fixture: %s ran while the file was being read" % name)
    return path, gave, doc


def whole(path):
    """What the file holds; a copy is read, since the file itself is open here and would give that document."""
    try:
        copy = path.with_name("read back " + path.name)
        shutil.copy(path, copy)
        held = p38_windows.objects(copy)
    except Exception as exc:  # noqa: BLE001 - a broken file is the fault looked for
        return "%s: %s" % (type(exc).__name__, exc)
    return len(held), held.get("Box")


try:
    path, _, doc = during("saved", lambda d: Gui.runCommand("Std_Save"))
    check(whole(path) == (COUNT, 112), "Save while the file is being read leaves it whole (%s)" % (whole(path),))
    if doc is not None:
        App.closeDocument(doc.Name)

    def panel(d):
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(d.Name, "Box")
        QtTest.QTest.qWait(300)
        out = []
        for view in Gui.getMainWindow().findChildren(QtWidgets.QTreeView):
            model = _qt_live.view_model(view)
            if view.metaObject().className() != "Gui::PropertyEditor::PropertyEditor" or model is None:
                continue
            stack = [QtCore.QModelIndex()]
            while stack:
                parent = stack.pop()
                for row in range(model.rowCount(parent)):
                    index = model.index(row, 0, parent)
                    if index.data() == "Length" and d.Restoring:
                        cell = model.index(row, 1, parent)
                        done = model.setData(cell, "888 mm", QtCore.Qt.EditRole)
                        out.append((view.objectName(), view.isEnabled(), done, bool(model.flags(cell) & QtCore.Qt.ItemIsEditable), d.Restoring, d.Box.Length.Value))
                    stack.append(index)
        return out
    path, gave, doc = during("panel", panel)
    print("[INFO] length after opening %s, change number %s" % (doc and doc.Box.Length.Value, doc and doc.ChangeSeq), flush=True)
    edits = [e for e in (gave or [[]])[0] if e[4] and e[5] == 888]
    check(not edits or doc.Box.Length.Value == 888, "a value typed into the properties while the file is read is kept or refused (%s)" % (edits,))
    if doc is not None:
        App.closeDocument(doc.Name)

    def close(d):
        Gui.getDocument(d.Name).Modified = True
        Gui.getMainWindow().findChild(QtWidgets.QMdiArea).currentSubWindow().close()
    path, _, doc = during("closed", close)
    check(whole(path) == (COUNT, 112), "closing with Save while the file is being read leaves it whole (%s)" % (whole(path),))
    if doc is not None:
        App.closeDocument(doc.Name)
    path, _, doc = during("next", lambda d: None)
    check(doc is not None and len(doc.Objects) == COUNT and not said,
          "F-26-4: after a file was closed while it was being read, the next file opens (%s)" % said)
finally:
    timer.stop()
    shutil.rmtree(work, ignore_errors=True)
    print("P38 EDIT WHILE OPENING: %d fail" % len(failed), flush=True)
