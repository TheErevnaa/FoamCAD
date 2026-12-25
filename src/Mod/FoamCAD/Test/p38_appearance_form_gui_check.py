# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-10-12 / F-10-13 (Distribution/gui_evidence.py): the Appearance form is open once at most, leaves no preview
behind, and OK after one of its bodies was deleted colours the others."""
import faulthandler
import os
import sys
import tempfile
import time

import FoamApp
import FoamGui
from PySide6 import QtGui, QtWidgets

WATCHDOG = open(os.path.join(tempfile.gettempdir(), "p38_appearance_form_gui_check.watchdog.txt"), "w")  # noqa: SIM115
faulthandler.dump_traceback_later(150, exit=True, file=WATCHDOG)  # ends this FoamCAD only
FAILED = []


def wait(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.005)


def check(label, ok, detail=""):
    if not ok:
        FAILED.append(label)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


def forms():
    return [d for d in FoamGui.getMainWindow().findChildren(QtWidgets.QDialog, "FoamCADAppearanceDialog") if d.isVisible()]


def shown(obj):
    return tuple(round(c, 2) for c in tuple(obj.ViewObject.ShapeColor)[:3])


def open_form(doc, *names):
    FoamGui.Selection.clearSelection()
    for name in names:
        FoamGui.Selection.addSelection(doc.Name, name)
    wait(0.5)
    FoamGui.runCommand("FoamCAD_Appearance")
    wait(1)
    return forms()[-1]


def paint(form, colour):
    form._foamcad_color[0] = QtGui.QColor(colour)
    form._foamcad_refresh()
    wait(0.4)


def main():
    FoamGui.activateWorkbench("FoamCADModel")
    doc = FoamApp.newDocument("Form38")
    doc.UndoMode = 1
    for name, x in (("A", 0), ("B", 20)):
        doc.addObject("Part::Box", name).Placement.Base = FoamApp.Vector(x, 0, 0)
    doc.recompute()
    wait(1)
    a, b = doc.A, doc.B
    before = shown(a)
    form = open_form(doc, "A")
    paint(form, "#ff0000")
    form.reject()
    wait(0.5)
    check("control: one form cancelled puts the colour back", shown(a) == before, shown(a))
    paint(open_form(doc, "A"), "#ff0000")
    open_form(doc, "A")
    check("a second start leaves one form open", len(forms()) == 1, len(forms()))
    while forms():
        forms()[0].reject()
        wait(0.5)
    check("every form cancelled: the colour is back", shown(a) == before, "%s want %s" % (shown(a), before))
    a.ViewObject.ShapeColor = before
    form = open_form(doc, "A", "B")
    paint(form, "#00ff00")
    doc.openTransaction("delete")
    doc.removeObject("A")
    doc.commitTransaction()
    wait(0.5)
    form.accept()
    wait(2)
    check("OK after A was deleted under the form colours B", shown(b) == (0.0, 1.0, 0.0), shown(b))
    FoamApp.closeDocument(doc.Name)
    faulthandler.cancel_dump_traceback_later()
    print("P38 APPEARANCE FORM: %d failed" % len(FAILED), flush=True)
    return 1 if FAILED else 0


sys.exit(main())
