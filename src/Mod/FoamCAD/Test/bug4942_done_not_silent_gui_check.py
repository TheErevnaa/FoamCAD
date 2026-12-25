# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4942: Done never ends without a feature and without a word (Surface > Thicken, Result: Cut from body).

Run with ``Distribution/gui_evidence.py --script Test/bug4942_done_not_silent_gui_check.py``; the session record is
the result, not the exit code. Done is clicked at the moments that could lose it: while the preview is being
calculated, after the model changed under the panel, after another face was picked, and from another document. Each
time the cut is made as one undo step, or a warning (not only the panel's own line) says that it was not.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import traceback
from contextlib import contextmanager

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

failed, passed, warned = [], [0], []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if ok:
        passed[0] += 1
    else:
        failed.append(label)


def wait_for(predicate, timeout_ms=15000):
    waited = 0
    while waited <= timeout_ms:
        QtTest.QTest.qWait(100)
        waited += 100
        if predicate():
            return True
    return False


def options_dock():
    dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
    return dock if dock is not None and dock.isVisible() else None


def cuts(doc):
    return [o for o in doc.Objects if o.TypeId == 'Part::Cut']


def open_cut(doc):
    del warned[:]
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, 'Plate', 'Face1')
    Gui.runCommand('FoamCAD_SurfaceThicken')
    wait_for(lambda: options_dock() is not None, 5000)
    dock = options_dock()
    dock.findChild(QtWidgets.QWidget, 'FoamCADThickenResult').setCurrentText('Cut from body')
    dock._foamcad_fields['offset1'][0].setValue(0.0)
    dock._foamcad_fields['offset2'][0].setValue(3.0)
    QtTest.QTest.qWait(1500)  # the preview has come in: the one thing each case changes is its own
    return dock


def made(doc, label, before):
    ok = wait_for(lambda: len(cuts(doc)) == 1 and options_dock() is None)
    dock = options_dock()
    check(ok, '%s: the Cut is made and the panel closes%s' % (
        label, '' if dock is None else ' (panel: %s)' % dock._foamcad_status.text()))
    if cuts(doc):
        QtTest.QTest.qWait(500)
        check(abs(cuts(doc)[0].Shape.Volume - (32000.0 - 600.0)) < 1.0, '%s: volume %.2f' % (
            label, cuts(doc)[0].Shape.Volume))
        check(doc.UndoCount == before + 1, '%s: one undo step (%d, was %d)' % (label, doc.UndoCount, before))
        Gui.runCommand('Std_Undo')
        QtTest.QTest.qWait(500)
        check(not cuts(doc), '%s: one Undo takes it back' % label)


def refused(doc, label):
    QtTest.QTest.qWait(1500)
    dock = options_dock()
    print('[INFO] %s: panel: %s' % (label, dock._foamcad_status.text() if dock is not None else 'closed'), flush=True)
    check(not cuts(doc), '%s: nothing is cut' % label)
    check(bool(warned), '%s: a warning says so: %s' % (label, warned))


def leave():
    for _ in range(3):
        if options_dock() is None:
            return
        QtTest.QTest.keyClick(options_dock(), QtCore.Qt.Key_Escape)
        QtTest.QTest.qWait(400)


def scenario(doc):
    from Gui import preview_jobs

    # Done while the preview is being calculated (its own callback handles events)
    dock = open_cut(doc)
    before, real, clicks = doc.UndoCount, preview_jobs.asynchronous, []

    @contextmanager
    def clicked_meanwhile(*args, **kwargs):
        if not clicks:
            clicks.append(1)
            dock._foamcad_apply_button.click()
        with real(*args, **kwargs):
            yield
    preview_jobs.asynchronous = clicked_meanwhile
    try:
        dock._foamcad_preview()
    finally:
        preview_jobs.asynchronous = real
    check(bool(clicks), 'Done was clicked while the preview was calculated')
    made(doc, 'Done during the preview', before)
    leave()

    # the model changes under the open panel, then Done
    dock = open_cut(doc)
    doc.getObject('Other').Placement = App.Placement(App.Vector(200, 0, 0), App.Rotation())
    before = doc.UndoCount
    dock._foamcad_apply_button.click()
    made(doc, 'model changed before Done', before)
    leave()

    # another face is selected in the view, then Done
    dock = open_cut(doc)
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, 'Other', 'Face1')
    if options_dock() is not None:
        options_dock()._foamcad_apply_button.click()
    refused(doc, 'another face picked before Done')
    leave()

    # another document is active, then Done
    dock = open_cut(doc)
    other = App.newDocument('Bug4942Other')
    try:
        if options_dock() is not None:
            options_dock()._foamcad_apply_button.click()
            refused(doc, 'Done from another document')
        else:
            check(True, 'the panel closes when another document is opened')
        leave()
    finally:
        App.closeDocument(other.Name)


def run():
    from Gui import options_host
    real = options_host.user_warning

    def listen(text):
        warned.append(text.strip())
        real(text)
    options_host.user_warning = listen
    doc = App.newDocument('Bug4942')
    doc.UndoMode = 1
    try:
        doc.addObject('Part::Box', 'Box')
        doc.Box.Length, doc.Box.Width, doc.Box.Height = 40, 40, 20
        doc.addObject('Part::Feature', 'Plate').Shape = Part.makePlane(20, 10, App.Vector(10, 10, 20),
                                                                      App.Vector(0, 0, 1))
        doc.addObject('Part::Feature', 'Other').Shape = Part.makeBox(5, 5, 5, App.Vector(100, 0, 0))
        doc.recompute()
        Gui.SendMsgToActiveView('ViewFit')
        from Gui.history_observer import install
        install().reconcile(doc, 'BUG-4942 fixture')
        QtTest.QTest.qWait(300)
        scenario(doc)
    except Exception:  # noqa: BLE001
        check(False, 'the GUI scenario raised:\n' + traceback.format_exc())
    finally:
        options_host.user_warning = real
        leave()
        Gui.Selection.clearSelection()
        App.closeDocument(doc.Name)
        QtTest.QTest.qWait(200)
    print('SUMMARY: %d passed, %d failed' % (passed[0], len(failed)), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
