# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parity-completion A1 in the live GUI: sketch chamfer dock, sketch text, DXF export, the new Sketch-tab
entries, the 3-point rectangle launchers, and the UX-1 click budgets.

Run with ``Distribution/gui_evidence.py --script Test/sketch_dxf_a1_gui_check.py``.

Click budget convention (UX-1): one count per mouse click on a ribbon button, menu entry, panel button, tick
box, list row, or point in the 3D view, and one per typed value together with the Enter that commits it. Opening
a ribbon menu and choosing its entry is two. Choosing a file in the system file dialog is one (a double-click);
the dialog itself is replaced by the recorded choice because a native dialog cannot be driven from here.

  sketch -> extrude : New Sketch, Done, Rectangle, corner, corner, Extrude Region, type distance+Enter   (7, budget 10)
  DXF   -> extrude  : open menu, Import DXF..., choose file, tick Extrude, type distance+Enter            (5, budget 6)
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

failed = []
passed = [0]
RECORD = {}
MM = None


def check(ok, label, detail=''):
    passed[0] += int(bool(ok))
    print(('[PASS] ' if ok else '[FAIL] ') + label + ((' -- ' + str(detail)) if detail else ''), flush=True)
    if not ok:
        failed.append(label)


def settle(ms=500):
    QtTest.QTest.qWait(ms)
    Gui.updateGui()


def window():
    return Gui.getMainWindow()


def ribbon_button(command):
    return window().findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + command)


def menu_actions(command):
    return [a for a in window().findChildren(QtGui.QAction) if a.objectName().endswith(command)]


def show_tab(name):
    tabs = window().findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    for i in range(tabs.count()):
        if tabs.tabText(i) == name:
            tabs.setCurrentIndex(i)
    settle(300)


def viewport():
    mdi = window().findChild(QtWidgets.QMdiArea)
    sub = mdi.currentSubWindow() if mdi is not None else None
    gv = sub.findChild(QtWidgets.QGraphicsView) if sub is not None else None
    return gv.viewport() if gv is not None else None


def to_qt(view, vp, world):
    x, y = view.getPointOnScreen(float(world[0]), float(world[1]), float(world[2]))
    return QtCore.QPoint(round(x / vp.devicePixelRatioF()), round(vp.height() - (y + 1) / vp.devicePixelRatioF()))


def send(vp, kind, pos, buttons=QtCore.Qt.NoButton):
    ev = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                           (QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton),
                           buttons, QtCore.Qt.NoModifier)
    QtWidgets.QApplication.sendEvent(vp, ev)


def view_click(world):
    """A real press and release at a sketch-plane point in the 3D view (the pointer moves there first)."""
    view, vp = Gui.ActiveDocument.ActiveView, viewport()
    pos = to_qt(view, vp, world)
    send(vp, QtCore.QEvent.MouseMove, pos)
    settle(150)
    send(vp, QtCore.QEvent.MouseButtonPress, pos, QtCore.Qt.LeftButton)
    settle(80)
    send(vp, QtCore.QEvent.MouseButtonRelease, pos, QtCore.Qt.NoButton)
    settle(250)


def solids(doc):
    return [o for o in doc.Objects if hasattr(o, 'Shape') and not o.Shape.isNull() and o.Shape.Solids
            and o.TypeId != 'App::Part']


def lines(sk):
    return [(round(g.StartPoint.x, 6), round(g.StartPoint.y, 6), round(g.EndPoint.x, 6), round(g.EndPoint.y, 6))
            for g in sk.Geometry if hasattr(g, 'StartPoint')]


def leave_tools():
    QtTest.QTest.keyClick(window(), QtCore.Qt.Key_Escape)
    settle(200)


def _trace_scene_errors():
    """Evidence: the scene effects' view update logs only the exception text; print where it was raised."""
    try:
        import traceback  # noqa: PLC0415

        from Gui.scene_fx import rig  # noqa: PLC0415

        stock = rig._console

        def console(kind, text):
            if 'view update failed' in text:
                print('  [INFO] scene error trace:' + traceback.format_exc().replace('\n', ' | '), flush=True)
            return stock(kind, text)

        rig._console = console
    except Exception as exc:  # noqa: BLE001 - evidence only
        print('  [INFO] scene error trace not installed (%s)' % exc, flush=True)


def run():
    _trace_scene_errors()
    global MM
    from Gui import draw_session, options_host
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    MM = lambda v: Quantity(v, 'mm')  # noqa: E731
    tmp = Path(tempfile.mkdtemp(prefix='a1_gui_'))

    def line(name, a, b):
        return invoke('CAD.SKETCH.GEOMETRY.CREATE', sketch=name, geometry='line', start=[MM(a[0]), MM(a[1])],
                      end=[MM(b[0]), MM(b[1])])

    def edit(doc, name):
        Gui.Selection.clearSelection()
        draw_session.begin(doc, name)
        settle(600)

    # ------------------------------------------------------------------ 1. ribbon entries
    doc = App.newDocument('A1Gui')
    settle(400)
    show_tab('Sketch')
    expected_commands = ('Sketcher_Translate', 'Sketcher_Rotate', 'Sketcher_Scale', 'Sketcher_RectangularArray',
                         'Sketcher_CreateRectangle_Center', 'Sketcher_CreateOblong', 'FoamCAD_SketchRectangle3',
                         'FoamCAD_SketchRectangle3Center', 'FoamCAD_SketchChamfer', 'FoamCAD_SketchText',
                         'FoamCAD_ExportDxf')
    for command in expected_commands:
        present = ribbon_button(command) is not None or len(menu_actions(command)) >= 1
        check(present, 'the Sketch tab carries %s' % command)
    for command in ('FoamCAD_SketchRectangle3', 'FoamCAD_SketchRectangle3Center', 'FoamCAD_SketchChamfer',
                    'FoamCAD_SketchText', 'FoamCAD_ExportDxf'):
        check(command in Gui.listCommands(), '%s is a registered command' % command)
    move = ribbon_button('Sketcher_Translate')
    # BUG-3165: the menu is what ribbon_spec gives Move (PLAN-021 A3-14 added the two sketch patterns to
    # Rotate, Scale and Array); a fixed three-item list went stale.
    from Gui import ribbon_spec
    spec_menu = next(b.menu for _t, _g, b in ribbon_spec.iter_buttons() if b.action == 'Sketcher_Translate')
    wanted_menu = sorted(b.label for b in spec_menu)
    check(move is not None and move.menu() is not None
          and {'Array', 'Rotate', 'Scale'} <= set(wanted_menu)
          and sorted(a.text().replace('&', '') for a in move.menu().actions()) == wanted_menu,
          'Move owns the Rotate, Scale and Array menu (and the sketch patterns, as ribbon_spec lists them)', [a.text() for a in move.menu().actions()] if move and move.menu() else None)
    modify_icons = [ribbon_button(c) for c in ('Sketcher_Translate', 'FoamCAD_SketchText')]
    check(all(b is not None and not b.icon().isNull() for b in modify_icons), 'Move and Text show their stock icons')
    window().grab().save(str(tmp / 'sketch-tab.png'))
    RECORD['ribbon_screenshot'] = str(tmp / 'sketch-tab.png')

    # ------------------------------------------------------------------ 2. chamfer dock (BUG-510)
    _settled(invoke('CAD.SKETCH.CREATE', name='CH', plane='XY'))
    line('CH', (0, 0), (20, 0))
    line('CH', (20, 0), (20, 20))
    invoke('CAD.SKETCH.CONSTRAINT.ADD', sketch='CH', constraint='coincident', geometry=0, point=2,
           other_geometry=1, other_point=1)
    sk = doc.getObject('CH')
    edit(doc, 'CH')
    check(Gui.ActiveDocument.getInEdit() is not None, 'the sketch is open for drawing')
    check(ribbon_button('FoamCAD_SketchChamfer') is None, 'chamfer entry is in a menu')
    action = menu_actions('FoamCAD_SketchChamfer')[0]
    check(action.isEnabled(), 'Sketch Chamfer is enabled while a sketch is in edit')
    action.trigger()
    settle(500)
    dock = window().findChild(QtWidgets.QDockWidget, 'FoamCADSketchChamfer')
    check(dock is not None and dock.isVisible(), 'the Sketch Chamfer dock opens')
    if dock is not None:
        distance, distance2, equal = dock._foamcad_distance, dock._foamcad_distance2, dock._foamcad_equal
        check(equal.isChecked() and not distance2.isEnabled(), 'Distance 2 is off while "Equal distances" is ticked')
        equal.setChecked(False)
        check(distance2.isEnabled(), 'unticking Equal distances enables Distance 2')
        distance.setValue(3.0)
        distance2.setValue(5.0)
        check('Pick' in dock._foamcad_targets.text(), 'with nothing picked the dock asks for a corner or two lines',
              dock._foamcad_targets.text())
        undo = doc.UndoCount
        dock._foamcad_apply()
        wait_idle()
        settle(200)
        check(doc.UndoCount == undo and sk.GeometryCount == 2, 'Enter with nothing picked changes nothing',
              dock._foamcad_status.text())
        # pick the corner vertex
        corner = None
        for i in range(1, 8):
            try:
                g, p = sk.getGeoVertexIndex(i - 1)
            except Exception:
                break
            if g == 0 and p == 2:
                corner = i
        Gui.Selection.addSelection(doc.Name, 'CH', 'Vertex%d' % (corner or 2))
        settle(400)
        check('corner' in dock._foamcad_targets.text(), 'a picked corner is named in the dock',
              dock._foamcad_targets.text())
        undo = doc.UndoCount
        options_host.launched(True)  # OD-1: as the double click on the button starts it, for one corner after another
        QtTest.QTest.keyClick(distance, QtCore.Qt.Key_Return)
        settle(500)
        ends = lines(sk)
        cut = [e for e in ends if abs(math.hypot(e[2] - e[0], e[3] - e[1]) - math.sqrt(34)) < 1e-6]
        check(len(sk.Geometry) == 3 and len(cut) == 1 and doc.UndoCount == undo + 1,
              'Enter commits one undo step: lines cut 3 and 5 mm from the corner, chamfer sqrt(34) long',
              '%s undo %d -> %d' % (ends, undo, doc.UndoCount))
        # PLAN-021 A3-07, OD-1 (owner 2026-12-19): started by a double click the dock stays for the next corner; started
        # by a single click it makes one chamfer (checked below)
        kept = window().findChild(QtWidgets.QDockWidget, 'FoamCADSketchChamfer')
        check(kept is not None and kept.isVisible(), 'the dock stays open after Enter for the next corner')
        if kept is not None:
            kept._foamcad_close()
            settle(200)
        options_host.launched(False)
        doc.undo()
        settle(200)
        check(sk.GeometryCount == 2, 'one undo restores the corner', sk.GeometryCount)
        # two picked lines, equal distances, Done button
        Gui.Selection.clearSelection()
        action.trigger()
        settle(400)
        dock = window().findChild(QtWidgets.QDockWidget, 'FoamCADSketchChamfer')
        dock._foamcad_distance.setValue(4.0)
        check(dock._foamcad_distance2.value() == 4.0, 'with Equal distances ticked Distance 2 follows Distance')
        Gui.Selection.addSelection(doc.Name, 'CH', 'Edge1')
        Gui.Selection.addSelection(doc.Name, 'CH', 'Edge2')
        settle(400)
        check('2 lines' in dock._foamcad_targets.text(), 'two picked lines are named', dock._foamcad_targets.text())
        undo = doc.UndoCount
        dock.findChildren(QtWidgets.QPushButton)[0].click()
        settle(400)
        cut = [e for e in lines(sk) if abs(math.hypot(e[2] - e[0], e[3] - e[1]) - 4 * math.sqrt(2)) < 1e-6]
        check(len(cut) == 1 and doc.UndoCount == undo + 1, 'Done chamfers 4 x 4 in one undo step',
              '%s undo %d -> %d' % (lines(sk), undo, doc.UndoCount))
        doc.undo()
        settle(200)
        # Esc cancels, a typed minus is refused with the range
        action.trigger()
        settle(400)
        dock = window().findChild(QtWidgets.QDockWidget, 'FoamCADSketchChamfer')
        undo = doc.UndoCount
        dock._foamcad_distance.setFocus()
        # BUG-4921: the box takes the minus sign ("20 - 4"), so a negative length is refused on Enter
        QtTest.QTest.keyClicks(dock._foamcad_distance, '-4')
        QtTest.QTest.keyClick(dock._foamcad_distance, QtCore.Qt.Key_Return)
        settle(300)
        said = dock._foamcad_status.text()
        check(('positive' in said or '0.0001' in said) and doc.UndoCount == undo,
              'a typed negative length is refused with the allowed range', said)
        QtTest.QTest.keyClick(window(), QtCore.Qt.Key_Escape)
        settle(300)
        check(window().findChild(QtWidgets.QDockWidget, 'FoamCADSketchChamfer') is None and doc.UndoCount == undo
              and sk.GeometryCount == 2, 'Esc closes the dock and changes nothing')
        # a distance longer than the line is refused with a message, nothing changes
        action.trigger()
        settle(400)
        dock = window().findChild(QtWidgets.QDockWidget, 'FoamCADSketchChamfer')
        dock._foamcad_distance.setValue(50.0)
        Gui.Selection.addSelection(doc.Name, 'CH', 'Edge1')
        Gui.Selection.addSelection(doc.Name, 'CH', 'Edge2')
        settle(300)
        undo = doc.UndoCount
        dock._foamcad_apply()
        wait_idle()
        settle(300)
        check(doc.UndoCount == undo and sk.GeometryCount == 2 and any(w in dock._foamcad_status.text().lower() for w in ('refused', 'not applied')),
              'a distance longer than the lines is refused with the reason',
              dock._foamcad_status.text()[:140])
        dock._foamcad_close()
        settle(200)

    # ------------------------------------------------------------------ 3. sketch text
    action = menu_actions('FoamCAD_SketchText')
    button = ribbon_button('FoamCAD_SketchText')
    _settled(invoke('CAD.SKETCH.CREATE', name='TX', plane='XY'))
    tx = doc.getObject('TX')
    edit(doc, 'TX')
    (button or action[0]).click() if button is not None else action[0].trigger()
    settle(500)
    dialog = window().findChild(QtWidgets.QDialog, 'FoamCADSketchTextDialog')
    check(dialog is not None and dialog.isVisible(), 'the Sketch Text dialog opens')
    if dialog is not None:
        names = ('FoamCADSketchTextString', 'FoamCADSketchTextHeight', 'FoamCADSketchTextFont',
                 'FoamCADSketchTextX', 'FoamCADSketchTextY', 'FoamCADSketchTextTracking', 'FoamCADSketchTextAngle')
        found = [dialog.findChild(QtWidgets.QWidget, n) for n in names]
        check(all(w is not None for w in found), 'text, height, font, position, spacing and angle are all visible',
              [n for n, w in zip(names, found) if w is None])
        buttons = dialog.findChild(QtWidgets.QDialogButtonBox, 'FoamCADSketchTextButtons')
        status = dialog.findChild(QtWidgets.QLabel, 'FoamCADSketchTextStatus')
        undo = doc.UndoCount
        buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        _idle()
        settle(300)
        check(tx.GeometryCount == 0 and 'Type the text' in status.text() and doc.UndoCount == undo,
              'OK with no text is refused and changes nothing', status.text())
        found[0].setText('FOAM')
        found[1].setValue(10.0)
        found[3].setValue(5.0)
        found[4].setValue(5.0)
        buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        _idle()
        settle(600)
        ys = [v for g in tx.Geometry for v in (g.StartPoint.y, g.EndPoint.y)]
        check(tx.GeometryCount > 20 and doc.UndoCount == undo + 1 and abs(min(ys) - 5) < 1.0
              and 8.5 <= max(ys) - min(ys) <= 11.5,
              'OK adds the letters of FOAM, 10 mm tall at y = 5, as ONE undo step',
              '%d geometries, y %.2f..%.2f, undo %d -> %d' % (tx.GeometryCount, min(ys), max(ys), undo, doc.UndoCount))
        check(window().findChild(QtWidgets.QDialog, 'FoamCADSketchTextDialog') is None, 'the dialog closes on OK')
        doc.undo()
        settle(200)
        check(tx.GeometryCount == 0, 'one undo removes the whole text', tx.GeometryCount)
        (button or action[0]).click() if button is not None else action[0].trigger()
        settle(400)
        dialog = window().findChild(QtWidgets.QDialog, 'FoamCADSketchTextDialog')
        dialog.findChild(QtWidgets.QLineEdit, 'FoamCADSketchTextString').setText('X')
        undo = doc.UndoCount
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
        settle(300)
        check(window().findChild(QtWidgets.QDialog, 'FoamCADSketchTextDialog') is None and doc.UndoCount == undo
              and tx.GeometryCount == 0, 'Esc cancels the text dialog and changes nothing')
        # the letters are real profiles: extrude an O
        _settled(invoke('CAD.SKETCH.TEXT', sketch='TX', text='O', height=MM(10)))
        r = _settled(invoke('DIRECT.PULL.SKETCH_REGION', base='TX', distance=MM(2)))
        check(r is not None and r.succeeded and solids(doc) and solids(doc)[-1].Shape.Volume > 0,
              'a letter O extrudes as a ring (closed profile with a hole)',
              (r.message[:140] if r is not None else None))

    # ------------------------------------------------------------------ 4. DXF export dialog
    Gui.ActiveDocument.resetEdit()
    settle(400)
    _settled(invoke('CAD.SKETCH.CREATE', name='EX', plane='XY'))
    for a, b in (((0, 0), (40, 0)), ((40, 0), (40, 20)), ((40, 20), (0, 20)), ((0, 20), (0, 0))):
        line('EX', a, b)
    invoke('CAD.SKETCH.GEOMETRY.CREATE', sketch='EX', geometry='circle', center=[MM(20), MM(10)], radius=MM(5))
    wait_idle(60.0)  # the routed lines and circle are in before the selection
    ex = doc.getObject('EX')
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, 'EX')
    export_action = menu_actions('FoamCAD_ExportDxf')[0]
    deadline = time.monotonic() + 5.0  # enable states follow a selection on the command timer, not at once
    while not export_action.isEnabled() and time.monotonic() < deadline:
        settle(100)
    check(export_action.isEnabled(), 'Export DXF is enabled with a sketch selected',
          '%d actions, enabled %s' % (len(menu_actions('FoamCAD_ExportDxf')),
                                      [a.isEnabled() for a in menu_actions('FoamCAD_ExportDxf')]))
    export_action.trigger()
    settle(500)
    dialog = window().findChild(QtWidgets.QDialog, 'FoamCADExportDxfDialog')
    check(dialog is not None and dialog.isVisible(), 'the Export DXF dialog opens')
    if dialog is not None:
        w = lambda cls, n: dialog.findChild(cls, n)  # noqa: E731
        path = w(QtWidgets.QLineEdit, 'FoamCADExportDxfFile')
        units, construction = w(QtWidgets.QComboBox, 'FoamCADExportDxfUnits'), w(QtWidgets.QComboBox, 'FoamCADExportDxfConstruction')
        version, tolerance = w(QtWidgets.QComboBox, 'FoamCADExportDxfVersion'), w(QtWidgets.QDoubleSpinBox, 'FoamCADExportDxfTolerance')
        overwrite = w(QtWidgets.QCheckBox, 'FoamCADExportDxfOverwrite')
        status = w(QtWidgets.QLabel, 'FoamCADExportDxfStatus')
        buttons = w(QtWidgets.QDialogButtonBox, 'FoamCADExportDxfButtons')
        check(all(x is not None for x in (path, units, construction, version, tolerance, overwrite)),
              'file, units, construction, release, tolerance and overwrite are all visible')
        target = tmp / 'plate.dxf'
        buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        _idle()
        settle(200)
        check('Choose the file' in status.text() and not target.exists(), 'OK without a file says so', status.text())
        path.setText(str(target))
        buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        _idle()
        settle(500)
        text = target.read_text(errors='replace') if target.exists() else ''
        check(target.exists() and text.splitlines().count('LINE') == 4 and text.splitlines().count('CIRCLE') == 1,
              'OK writes a DXF with 4 LINE and 1 CIRCLE', 'exists=%s' % target.exists())
        check(window().findChild(QtWidgets.QDialog, 'FoamCADExportDxfDialog') is None, 'the dialog closes after OK')
        undo = doc.UndoCount
        export_action.trigger()
        settle(400)
        dialog = window().findChild(QtWidgets.QDialog, 'FoamCADExportDxfDialog')
        dialog.findChild(QtWidgets.QLineEdit, 'FoamCADExportDxfFile').setText(str(target))
        dialog.findChild(QtWidgets.QDialogButtonBox, 'FoamCADExportDxfButtons').button(QtWidgets.QDialogButtonBox.Ok).click()
        settle(400)
        status = dialog.findChild(QtWidgets.QLabel, 'FoamCADExportDxfStatus')
        check('overwrite' in status.text(), 'an existing file is refused until Replace is ticked', status.text()[:140])
        dialog.findChild(QtWidgets.QComboBox, 'FoamCADExportDxfUnits').setCurrentText('in')
        dialog.findChild(QtWidgets.QCheckBox, 'FoamCADExportDxfOverwrite').setChecked(True)
        dialog.findChild(QtWidgets.QDialogButtonBox, 'FoamCADExportDxfButtons').button(QtWidgets.QDialogButtonBox.Ok).click()
        settle(500)
        check('1.574803' in target.read_text(errors='replace'), 'Replace + inches rewrites the file in inches')
        check(doc.UndoCount == undo, 'an export changes nothing in the document (no undo step)')
        export_action.trigger()
        settle(300)
        dialog = window().findChild(QtWidgets.QDialog, 'FoamCADExportDxfDialog')
        QtTest.QTest.keyClick(dialog, QtCore.Qt.Key_Escape)
        settle(300)
        check(window().findChild(QtWidgets.QDialog, 'FoamCADExportDxfDialog') is None, 'Esc closes the export dialog')

    # ------------------------------------------------------------------ 5. the 3-point rectangle launchers
    _settled(invoke('CAD.SKETCH.CREATE', name='RC', plane='XY'))
    edit(doc, 'RC')
    for command, index in (('FoamCAD_SketchRectangle3', 2), ('FoamCAD_SketchRectangle3Center', 3)):
        target_action = menu_actions(command)[0]
        check(target_action.isEnabled(), '%s is enabled in a sketch' % command)
        target_action.trigger()
        settle(900)
        boxes = [b for b in window().findChildren(QtWidgets.QComboBox)
                 if b.isVisible() and b.objectName() == 'comboBox1' and b.count() == 4]
        check(any(b.currentIndex() == index for b in boxes), '%s starts the rectangle tool in method %d' % (command, index),
              [(b.currentIndex(), [b.itemText(i) for i in range(b.count())]) for b in boxes])
        leave_tools()
    leave_tools()
    Gui.ActiveDocument.resetEdit()
    settle(500)

    # ------------------------------------------------------------------ 6. UX-1 click budgets
    budgets = {}

    # sketch -> extrude
    doc2 = App.newDocument('A1Budget')
    settle(500)
    show_tab('Sketch')
    steps = []

    def act(label, fn, count=1):
        fn()
        steps.append((label, count))
        # W7-X32 (BUG-3510): Done and Enter commit through the scheduler ("Working in the background..."), so a
        # fixed 400 ms read the panel before the sketch or the solid existed whenever the job queue was busy
        wait_idle(60.0)
        settle(400)

    new_sketch = ribbon_button('FoamCAD_CreateSketch')
    check(new_sketch is not None, 'the New Sketch button exists')
    act('click New Sketch', lambda: new_sketch.click())
    dock = options_host._find()
    check(dock is not None, 'New Sketch opens its panel')
    act('click Done', lambda: dock._foamcad_apply_button.click())
    sketch = next((o for o in doc2.Objects if o.TypeId.startswith('Sketcher::')), None)
    check(sketch is not None and Gui.ActiveDocument.getInEdit() is not None, 'Done makes a sketch and opens it for drawing')
    rectangle = ribbon_button('Sketcher_CreateRectangle')
    check(rectangle is not None, 'the Rectangle button exists')
    act('click Rectangle', lambda: rectangle.click())
    act('click first corner', lambda: view_click((-15.0, -10.0, 0.0)))
    act('click second corner', lambda: view_click((25.0, 10.0, 0.0)))
    leave_tools()
    got = lines(sketch) if sketch is not None else []
    check(len(got) == 4, 'two corner clicks draw a rectangle of 4 lines', got)
    xs = [v for e in got for v in (e[0], e[2])]
    ys = [v for e in got for v in (e[1], e[3])]
    area = (max(xs) - min(xs)) * (max(ys) - min(ys)) if got else 0
    extrude_button = ribbon_button('FoamCAD_SketchExtrudeRegion')
    check(extrude_button is not None and extrude_button.isEnabled(), 'Extrude Region is enabled in the sketch')
    act('click Extrude Region', lambda: extrude_button.click())
    end = time.monotonic() + 20.0  # the region is found on the committed sketch before Pull opens on it
    while time.monotonic() < end and 'distance' not in getattr(options_host._find(), '_foamcad_fields', {}):
        settle(100)
    dock = options_host._find()
    check(dock is not None and 'distance' in getattr(dock, '_foamcad_fields', {}), 'Extrude Region opens Pull with a distance')

    def type_distance():
        spin = dock._foamcad_fields['distance'][0]
        spin.setFocus()
        spin.selectAll()
        QtTest.QTest.keyClicks(spin, '12')
        QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Return)

    undo = doc2.UndoCount
    act('type 12 and Enter', type_distance)
    made = solids(doc2)
    check(len(made) == 1 and abs(made[0].Shape.Volume - area * 12) < 1e-3 * max(1.0, area * 12),
          'a solid of rectangle area x 12 mm', '%s vs %.3f' % ([o.Shape.Volume for o in made], area * 12))
    check(doc2.UndoCount == undo + 1, 'Enter commits the extrusion as one undo step', '%d -> %d' % (undo, doc2.UndoCount))
    total = sum(c for _l, c in steps)
    budgets['sketch_to_extrude'] = {'count': total, 'budget': 10, 'steps': [l for l, _c in steps]}
    check(total <= 10, 'sketch -> extrude takes %d actions (budget 10)' % total, [l for l, _c in steps])
    App.closeDocument(doc2.Name)
    settle(400)

    # DXF -> extrude
    import dxf_corpus as C
    from Gui import dxf_import_dialog
    files = C.write_all(Path(tempfile.mkdtemp(prefix='a1_dxf_')))
    doc3 = App.newDocument('A1BudgetDxf')
    settle(500)
    show_tab('Sketch')
    steps = []
    import_action = menu_actions('FoamCAD_ImportDxf')
    check(len(import_action) >= 1, 'Import DXF... is in the menus')
    original = dxf_import_dialog.choose_file
    dxf_import_dialog.choose_file = lambda parent=None: files['plate_hole']
    try:
        # opening the menu and choosing its entry are two actions; the file dialog's choice is one
        act('open the New Sketch menu', lambda: None)
        act('choose Import DXF...', lambda: import_action[0].trigger())
        steps.append(('choose the file in the dialog', 1))
    finally:
        dxf_import_dialog.choose_file = original
    dock = options_host._find()
    check(dock is not None and 'extrude' in dock._foamcad_fields, 'Import DXF opens its panel with the file read')
    act('tick Extrude closed regions', lambda: dock._foamcad_fields['extrude'][0].click())
    undo = doc3.UndoCount

    def type_dxf_distance():
        spin = dock._foamcad_fields['distance'][0]
        spin.setFocus()
        spin.selectAll()
        QtTest.QTest.keyClicks(spin, '10')
        QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Return)

    act('type 10 and Enter', type_dxf_distance)
    made = solids(doc3)
    expected = (6000 - math.pi * 100) * 10
    check(len(made) == 1 and abs(made[0].Shape.Volume - expected) < 1e-3 * expected,
          'a solid of (6000 - pi*100) * 10', [o.Shape.Volume for o in made])
    check(doc3.UndoCount == undo + 1, 'Enter commits the import and extrusion as one undo step',
          '%d -> %d' % (undo, doc3.UndoCount))
    total = sum(c for _l, c in steps)
    budgets['dxf_to_extrude'] = {'count': total, 'budget': 6, 'steps': [l for l, _c in steps]}
    check(total <= 6, 'DXF -> extrude takes %d actions (budget 6)' % total, [l for l, _c in steps])
    App.closeDocument(doc3.Name)
    App.closeDocument(doc.Name)

    RECORD['budgets'] = budgets
    RECORD['failed'] = failed
    out = Path(os.environ.get('FOAMCAD_A1_RECORD', str(tmp / 'a1-gui-record.json')))
    out.write_text(json.dumps(RECORD, indent=2), encoding='utf-8')
    print('BUDGETS: %s' % json.dumps(budgets), flush=True)
    print('A1 GUI: %d passed, %d failures (record %s)' % (passed[0], len(failed), out), flush=True)
    if failed:
        raise RuntimeError('; '.join(failed))


run()
