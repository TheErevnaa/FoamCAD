# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4234 (W4c ND-W4c-2): Sew and Planar Surface, the second Enter commits.

Run with ``Distribution/gui_evidence.py --script Test/bug4234_surface_second_enter_gui_check.py``; the session record
is the result. Fixture (copied afresh): ``BUG4234_FIXTURE`` or AUDIT-8 W4c work/W4c-w4surfgui.foamcad.

Steps as the audit: arm the tool from its ribbon command, pick the input in the view's selection, Enter with the
view focused (the form opens with its preview), then Enter in the field that has the focus (Tolerance), or with the view focused. Expected:
the second Enter commits (one undo step), as in Thicken.
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p28_sr2_gui_common import Gui, check, finish, gl_viewport, note, settle  # noqa: E402

import FoamApp  # noqa: E402
from PySide6 import QtCore, QtTest, QtWidgets  # noqa: E402

FIXTURE = Path(os.environ.get("BUG4234_FIXTURE") or r"N:\FoamCAD\Plan\artifacts\plan-027-20261124\AUDIT-8\results"
               r"\W4c\work\W4c-w4surfgui.foamcad")


def wait_for(predicate, timeout_s=20.0):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return True
        settle(100)
    return predicate()


def dock():
    from Gui import options_host
    found = options_host._find()
    return found if found is not None and found.isVisible() else None


def keyboard():
    """The widget with the keyboard; while FoamCAD's window is not the active one Qt names none, and it is the one
    that has it as soon as the window is active again."""
    return QtWidgets.QApplication.focusWidget() or Gui.getMainWindow().focusWidget()


def state(doc, tag):
    from Gui import toolmode
    form = dock()
    focus = QtWidgets.QApplication.focusWidget()
    status = Gui.getMainWindow().statusBar().currentMessage()
    note("%s: undo %d %s; form %s (%s); focus %s %r; armed %s; status %r" % (
        tag, doc.UndoCount, doc.UndoNames[:2], getattr(form, "_foamcad_tool_id", None),
        getattr(form, "_foamcad_title", None), type(focus).__name__ if focus else None,
        focus.objectName() if focus else None, toolmode.armed(), status[:200]))


def run(command, picks, label, view_enter=False):
    from Gui import toolmode
    target = Path(tempfile.mkdtemp(prefix="bug4234_")) / FIXTURE.name
    shutil.copy2(FIXTURE, target)
    doc = FoamApp.openDocument(str(target))
    FoamApp.setActiveDocument(doc.Name)
    settle(1500)
    view = Gui.ActiveDocument.ActiveView
    Gui.Selection.clearSelection()
    Gui.runCommand(command)
    settle(500)
    for name, sub in picks:
        Gui.Selection.addSelection(doc.Name, name, sub)
        settle(150)
    settle(800)
    undo = doc.UndoCount
    state(doc, label + " armed + picked")
    viewport = gl_viewport(view)
    viewport.setFocus(QtCore.Qt.OtherFocusReason)
    settle(100)
    QtTest.QTest.keyClick(viewport, QtCore.Qt.Key_Return)
    wait_for(lambda: dock() is not None, 10.0)
    settle(4000)  # the preview
    state(doc, label + " after Enter 1")
    check(dock() is not None and doc.UndoCount == undo, label + ": the first Enter opens the form, nothing applied")
    if view_enter:  # the canvas clicked first: the view has the focus
        viewport.setFocus(QtCore.Qt.MouseFocusReason)
        settle(100)
    if QtWidgets.QApplication.focusWidget() is None:
        note(label + ": FoamCAD's window is not the active one")
    focus = keyboard()
    QtTest.QTest.keyClick(focus, QtCore.Qt.Key_Return)
    wait_for(lambda: doc.UndoCount > undo, 15.0)
    settle(1000)
    state(doc, label + " after Enter 2")
    ok = check(doc.UndoCount == undo + 1, label + ": the second Enter (in %s) commits one undo step (%d -> %d)"
               % (type(focus).__name__, undo, doc.UndoCount))
    if not ok:
        focus = keyboard()
        QtTest.QTest.keyClick(focus, QtCore.Qt.Key_Return)
        wait_for(lambda: doc.UndoCount > undo, 15.0)
        settle(1000)
        state(doc, label + " after Enter 3")
    toolmode.disarm("bug4234 check")
    settle(300)
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    settle(300)


try:
    run("FoamCAD_SurfaceSew", [(n, "Face1") for n in ("A_DSFb", "A_DSFf", "A_DSFk", "A_DSFl", "A_DSFr", "A_DSFt")],
        "Sew")
    run("FoamCAD_SurfacePlanar", [("A_LZ", "Edge%d" % i) for i in range(1, 5)], "Planar Surface")
    run("FoamCAD_SurfaceSew", [(n, "Face1") for n in ("A_DSFb", "A_DSFf", "A_DSFk", "A_DSFl", "A_DSFr", "A_DSFt")],
        "Sew (view focused)", view_enter=True)
except Exception as exc:  # noqa: BLE001 - the record names it
    import traceback
    traceback.print_exc()
    check(False, "the check ran to its end (%s)" % exc)
finish("bug4234_surface_second_enter_gui_check")
