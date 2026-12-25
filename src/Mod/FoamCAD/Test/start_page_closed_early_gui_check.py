# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-4966: a start page closed within two seconds of opening it does not end FoamCAD.

Two seconds after it opens the page binds itself to the list of recent files; a page closed before that was used after
its end. A page left open still follows the list.
Run: Distribution/gui_evidence.py --script Test/start_page_closed_early_gui_check.py
"""
import tempfile
from pathlib import Path

import _qt_live
import FoamApp
import FoamGui
from Gui.save_driver import add_recent_file
from PySide6 import QtTest, QtWidgets

TIMEOUT_S = 180
failed = []
wait = QtTest.QTest.qWait


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)
    if not ok:
        failed.append(label)


def pages():
    return FoamGui.getMainWindow().findChildren(QtWidgets.QWidget, "StartView")


def close_pages():
    for page in pages():
        window = page
        while window is not None and not isinstance(window, QtWidgets.QMdiSubWindow):
            window = window.parentWidget()
        (window or page).close()
    wait(500)


def cards():
    """The files the open page shows, over its lists."""
    out = []
    for view in pages()[0].findChildren(QtWidgets.QListView):
        model = _qt_live.view_model(view)
        out += [str(model.index(row, 0).data(role)) for row in range(model.rowCount()) for role in range(256, 266)]
    return out


wait(3000)
close_pages()
for delay in (0, 300, 900):
    FoamGui.runCommand("Start_Start", 0)
    wait(delay)
    check(len(pages()) == 1, "4966: the start page opens")
    close_pages()
    wait(2600)
    check(not pages(), "4966: closed %.1f s after opening, FoamCAD goes on" % (delay / 1000))

path = Path(tempfile.mkdtemp(prefix="startpage")) / "Seen by the page.foamcad"
doc = FoamApp.newDocument("Seen", hidden=True)
doc.saveAs(str(path))
FoamApp.closeDocument(doc.Name)
FoamGui.runCommand("Start_Start", 0)
wait(3000)
area = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea)
check(not any(path.name in card for card in cards()), "the file is not on the page yet")
add_recent_file(str(path))
wait(2000)
# Not in front, the page only notes the change and reads the list when it is activated (BUG-3157); a FoamCAD window that
# is not the active one of the desktop has no active page, so the activation is told here.
area.subWindowActivated.emit(next(w for w in area.subWindowList() if w.isAncestorOf(pages()[0])))
wait(500)
check(any(path.name in card for card in cards()), "4966: a page left open shows a file added to the recent ones")
close_pages()
print("START PAGE: %s" % ("FAIL (%d)" % len(failed) if failed else "PASS"), flush=True)
