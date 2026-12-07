# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane W, live GUI: the Circular Pattern and Scale previews draw geometry (BUG-3936, BUG-4070).

Run with ``Distribution/gui_evidence.py --script Test/p27_w_preview_group_lcs_gui_check.py``.

1. A loose box 15 x 30 x 20 at (610, 0, 10), selected, Circular Pattern from the command: the preview overlay holds
   the pattern copies (an instance whose box spans well past the seed box around its centroid axis), not only the
   axis line; Esc closes with no undo step and no overlay.
2. A datum LCS (CAD.DATUM.CREATE kind lcs) added, K01_box selected, Scale (Factor 2, Scale about Centroid): the
   preview overlay is drawn and the status does not say 'Preview failed'; Esc cancels.
3. BUG-4074: Scale with Scale about = Anchor point typed as 20, 30, 10: the preview is drawn, no float-vs-Quantity
   refusal, Enter makes K01_box_Scaled spanning -20..20 x -30..30 x -10..10 in one undo step.
"""
import time

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

from foamcad.facade.envelope import Quantity

failed = []


def mm(value):
    return Quantity(float(value), 'mm')


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)
    return ok


def settle(ms=80):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def wait_until(condition, timeout=30.0, step=100):
    end = time.monotonic() + timeout
    while True:
        settle(step)
        try:
            if condition():
                return True
        except RuntimeError:
            return False
        if time.monotonic() > end:
            return False


def tool_dock(field_name):
    for dock in Gui.getMainWindow().findChildren(QtWidgets.QDockWidget):
        try:
            if dock.isVisible() and field_name in getattr(dock, '_foamcad_fields', {}):
                return dock
        except RuntimeError:
            continue
    return None


def overlay_instances():
    """Preview geometry instances in the overlay (the first child is the pick style), or 0."""
    from Gui import preview
    entry = preview._OVERLAY[0]
    return 0 if entry is None else max(0, entry[1].getNumChildren() - 1)


def overlay_box():
    """World box of the drawn preview overlay, or None."""
    from Gui import preview
    from pivy import coin
    entry = preview._OVERLAY[0]
    if entry is None:
        return None
    view = Gui.ActiveDocument.ActiveView
    action = coin.SoGetBoundingBoxAction(view.getViewer().getSoRenderManager().getViewportRegion())
    action.apply(entry[1])
    lo, hi = action.getBoundingBox().getMin().getValue(), action.getBoundingBox().getMax().getValue()
    return lo, hi


def status_text():
    bar = Gui.getMainWindow().statusBar()
    return bar.currentMessage() if bar is not None else ''


def escape(dock):
    QtTest.QTest.keyClick(Gui.getMainWindow(), QtCore.Qt.Key_Escape)
    settle(200)
    try:
        if dock.isVisible():
            QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
            settle(200)
    except RuntimeError:
        pass


def select(doc, name):
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, name)
    settle()


def run():
    from Gui.commands import invoke
    doc = App.newDocument('P27WPreviewGui')
    invoke('CAD.PRIMITIVE.CREATE', kind='box', name='K07', length=mm(15), width=mm(30), height=mm(20),
           position=(mm(610), mm(0), mm(10)))
    check(wait_until(lambda: doc.getObject('K07') is not None, 10), 'fixture box K07 made through the facade')
    Gui.SendMsgToActiveView('ViewFit')
    settle(300)

    # 1. BUG-3936
    select(doc, 'K07')
    undo0 = doc.UndoCount
    Gui.runCommand('FoamCAD_PatternCircular')
    dock = None
    if check(wait_until(lambda: tool_dock('axis') is not None, 15), 'Circular Pattern options open'):
        dock = tool_dock('axis')
        check(wait_until(lambda: overlay_instances() > 0, 30), 'the preview overlay holds geometry (%d instance(s))'
              % overlay_instances())
        extent = overlay_box()
        # the seed spans x 610..625 (15 mm); six copies about the centroid axis (617.5, 15) span about 33 mm in x
        wide = extent is not None and (extent[1][0] - extent[0][0]) > 25.0
        check(wide, 'the drawn preview is the ring of copies, wider than the seed box (overlay box %r)' % (extent,))
        escape(dock)
        check(doc.UndoCount == undo0 and overlay_instances() == 0, 'Esc: no undo step, overlay gone')

    # 2. BUG-4070
    invoke('CAD.DATUM.CREATE', kind='lcs', position=(mm(5), mm(5), mm(5)))
    check(wait_until(lambda: any(o.TypeId == 'App::Line' for o in doc.Objects), 10), 'datum LCS with its axes added')
    invoke('CAD.PRIMITIVE.CREATE', kind='box', name='K01_box', length=mm(20), width=mm(30), height=mm(10))
    wait_until(lambda: doc.getObject('K01_box') is not None, 10)
    select(doc, 'K01_box')
    undo0 = doc.UndoCount
    Gui.runCommand('FoamCAD_Scale')
    if check(wait_until(lambda: tool_dock('factor') is not None, 15), 'Scale options open'):
        dock = tool_dock('factor')
        check(wait_until(lambda: overlay_instances() > 0, 30), 'Scale preview overlay drawn with the LCS present')
        text = status_text()
        check('Preview failed' not in text and 'NCollection' not in text, 'status is not a preview failure: %r' % text)
        escape(dock)
        check(doc.UndoCount == undo0, 'Esc: no undo step')

    # 3. BUG-4074: Scale about a typed Anchor point (20, 30, 10), Factor 2, Enter
    select(doc, 'K01_box')
    Gui.runCommand('FoamCAD_Scale')
    if check(wait_until(lambda: tool_dock('factor') is not None, 15), 'Scale options open again'):
        dock = tool_dock('factor')
        about = dock._foamcad_fields['about'][0]
        about.setCurrentIndex(about.findText('Anchor point'))
        settle(200)
        anchor = dock._foamcad_fields['anchor'][0]
        for spin, value in zip(anchor._foamcad_parts, (20.0, 30.0, 10.0)):
            spin.setValue(value)
        settle(300)
        check(wait_until(lambda: overlay_instances() > 0, 30), 'Anchor point preview drawn')
        text = status_text()
        check('Quantity' not in text and 'Not applied' not in text, 'no float-vs-Quantity refusal: %r' % text)
        undo0 = doc.UndoCount
        factor = dock._foamcad_fields['factor'][0]
        factor.setFocus()
        QtTest.QTest.keyClick(factor, QtCore.Qt.Key_Return)
        wait_until(lambda: doc.UndoCount > undo0, 20)
        made = doc.getObject('K01_box_Scaled')
        b = made.Shape.BoundBox if made is not None else None
        check(doc.UndoCount == undo0 + 1 and b is not None and abs(b.XMin + 20) < 1e-6 and abs(b.YMin + 30) < 1e-6
              and abs(b.ZMin + 10) < 1e-6 and abs(b.XMax - 20) < 1e-6,
              'Enter scales about the typed point in one undo step: box %s' % (b,))
        if tool_dock('factor') is not None:
            escape(tool_dock('factor'))
    App.closeDocument(doc.Name)
    print('p27_w_preview_group_lcs_gui_check: %d failed' % len(failed), flush=True)
    if failed:
        raise AssertionError('; '.join(failed))


run()
