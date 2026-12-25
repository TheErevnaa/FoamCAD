# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4828: the Sketch Text dialog on a text that was saved, closed and opened again.

Run with ``Distribution/gui_evidence.py --script Test/bug4828_sketch_text_reopened_gui_check.py``.

The dialog's "Text to edit" rewrites the letters: the old ones go, OK and Enter are one undo step each, one Undo
brings the old letters back, Esc changes nothing. A text of an older version (its record names no letters that can
be found again) is refused in the dialog with the reason, and nothing is drawn over it.
"""
import json
import os
import tempfile

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets
from job_wait import wait_idle

failed = []


def check(ok, label, detail=''):
    print(('[PASS] ' if ok else '[FAIL] ') + label + ('' if ok else ' -- %s' % (detail,)), flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def drawn(sketch):
    return sorted(round(c, 4) for g in sketch.Geometry for p in (g.StartPoint, g.EndPoint) for c in (p.x, p.y))


def run():
    window = Gui.getMainWindow()
    path = os.path.join(tempfile.mkdtemp(prefix='c1_text_gui_'), 'words.FCStd')

    def dialog_on(sketch, choose=0):
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(sketch.Document.Name, sketch.Name)
        settle()
        Gui.runCommand('FoamCAD_SketchText')
        settle(300)
        dialog = window.findChild(QtWidgets.QDialog, 'FoamCADSketchTextDialog')
        if dialog is not None and choose:
            dialog.findChild(QtWidgets.QComboBox, 'FoamCADSketchTextEdit').setCurrentIndex(choose)
            settle(100)
        return dialog

    def type_in(dialog, string, how):
        field = dialog.findChild(QtWidgets.QLineEdit, 'FoamCADSketchTextString')
        field.setFocus()
        field.selectAll()
        QtTest.QTest.keyClicks(field, string)
        settle(150)
        if how == 'OK':
            buttons = dialog.findChild(QtWidgets.QDialogButtonBox, 'FoamCADSketchTextButtons')
            QtTest.QTest.mouseClick(buttons.button(QtWidgets.QDialogButtonBox.Ok), QtCore.Qt.LeftButton)
        else:
            QtTest.QTest.keyClick(field, {'Enter': QtCore.Qt.Key_Return, 'Esc': QtCore.Qt.Key_Escape}[how])
        settle(200)
        wait_idle(60.0)
        settle(400)

    def status():
        label = window.findChild(QtWidgets.QLabel, 'FoamCADSketchTextStatus')
        return label.text() if label is not None else None

    doc = App.newDocument('Words')
    try:
        for name in ('Edited', 'Wanted'):
            doc.addObject('Sketcher::SketchObject', name)
        doc.recompute()
        from Gui.history_observer import install
        install().reconcile(doc, 'two empty sketches')
        type_in(dialog_on(doc.Edited), 'AB', 'OK')
        type_in(dialog_on(doc.Wanted), 'CD', 'OK')
        wanted = drawn(doc.Wanted)
        check(doc.Edited.GeometryCount and wanted, 'two texts are drawn', (doc.Edited.GeometryCount, len(wanted)))
        doc.saveAs(path)
        App.closeDocument(doc.Name)
        settle(300)
        doc = App.openDocument(path)
        settle(600)
        first = drawn(doc.Edited)
        for how in ('OK', 'Enter'):
            undo = doc.UndoCount
            type_in(dialog_on(doc.Edited, 1), 'CD', how)
            check(drawn(doc.Edited) == wanted and doc.UndoCount == undo + 1,
                  '%s: the reopened AB becomes CD, with no AB under it, in one undo step' % how,
                  (len(drawn(doc.Edited)), len(wanted), len(first), doc.UndoCount - undo, status()))
            doc.undo()
            settle(300)
            check(drawn(doc.Edited) == first, '%s: one Undo brings AB back' % how, len(drawn(doc.Edited)))
        undo = doc.UndoCount
        type_in(dialog_on(doc.Edited, 1), 'EF', 'Esc')
        check(drawn(doc.Edited) == first and doc.UndoCount == undo and status() is None, 'Esc changes nothing', status())

        records = json.loads(doc.Edited.FoamCADText)  # as an older version wrote it
        for record in records:
            record.pop('ids', None)
            record.pop('mark', None)
            record.setdefault('tags', ['00000000-0000-0000-0000-000000000000'])
        doc.Edited.FoamCADText = json.dumps(records)
        doc.recompute()
        install().reconcile(doc, 'an older record')
        settle(200)
        undo = doc.UndoCount
        dialog = dialog_on(doc.Edited, 1)
        type_in(dialog, 'CD', 'OK')
        check(drawn(doc.Edited) == first and doc.UndoCount == undo and 'older version' in (status() or ''),
              'a text of an older version is refused in the dialog, with the reason, and not drawn over',
              (len(drawn(doc.Edited)), len(first), status()))
        dialog = window.findChild(QtWidgets.QDialog, 'FoamCADSketchTextDialog')
        if dialog is not None:
            dialog.reject()
    finally:
        settle(200)
        App.closeDocument(doc.Name)
        settle()
    print('SUMMARY: %d failed' % len(failed), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
