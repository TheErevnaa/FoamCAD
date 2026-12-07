# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4071 live check: a click on the empty right part of a Section dock check row toggles it.

Run with ``Distribution/gui_evidence.py --script Test/bug4071_section_flip_row_gui_check.py``.

Box fixture, ``FoamCAD_SectionPanel``; for "Flip which side is kept", "Fill the cut face (cap)" and "Clip the view at
the section plane" a real left click (press and release) lands near the right end of the row, well clear of the
indicator and the text, and the check must change; a second click there changes it back.
"""
import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def run():
    doc = App.newDocument('Bug4071')
    box = doc.addObject('Part::Box', 'Box')
    box.Length = box.Width = box.Height = 20
    doc.recompute()
    Gui.SendMsgToActiveView('ViewFit')
    settle(300)
    Gui.runCommand('FoamCAD_SectionPanel', 0)
    settle(600)
    window = Gui.getMainWindow()
    dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADSectionEdit')
    if not check(dock is not None and dock.isVisible(), 'the Section dock is open'):
        return
    for attr in ('_foamcad_flip', '_foamcad_cap', '_foamcad_enabled'):
        row = getattr(dock, attr, None)
        if not check(row is not None, '%s exists' % attr):
            continue
        text_end = row.iconSize().width() + 30 + row.fontMetrics().horizontalAdvance(row.text())  # indicator + text
        point = QtCore.QPoint(row.width() - 8, row.height() // 2)
        clear = point.x() > text_end + 10
        before = row.isChecked()
        QtTest.QTest.mouseClick(row, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, point)
        settle(200)
        first = row.isChecked()
        QtTest.QTest.mouseClick(row, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, point)
        settle(200)
        check(clear and first != before and row.isChecked() == before,
              'BUG-4071 %r: a click at x=%d (text ends at %d, row %d wide) toggles it and a second one back'
              % (row.text(), point.x(), text_end, row.width()))
    dock._foamcad_enabled.setChecked(False)
    settle(200)
    dock.hide()
    App.closeDocument(doc.Name)
    settle(200)


try:
    run()
except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line
    import traceback
    traceback.print_exc()
    check(False, 'check raised %s' % exc)
print('BUG4071 SECTION ROW GUI: %s' % ('FAIL (%d)' % len(failed) if failed else 'PASS'), flush=True)
