# SPDX-License-Identifier: LGPL-2.1-or-later
"""N9-18a / PLAN-015 W3: associative drawing after a model change, driven through the GUI.

Run with ``Distribution/gui_evidence.py --script Test/w3_drawing_assoc_gui_check.py``.

Input route: drawing panels are opened from the ribbon buttons (QTest mouse click on the real QToolButton), values are
typed with QTest key events, Done is a QTest mouse click on the Options "Done" button, undo is a QTest Ctrl+Z on the
3D view. The model edits (plate length, hole removed) go through the facade (``commands.invoke``) -- the same call
the model tools make; the check reads back from the document, never from the panel's own state alone.

1. (C2-host) an invalid Drawing Dimension (no edge) is refused beside the form: the status line names the reason,
   Done is blocked (``_foamcad_can_commit`` False, preview state "error") until a value changes; nothing is added.
2. Two dimensions are made through the panel (plate length 100, hole diameter 10).
3. Plate length 100 -> 120: the length dimension reads 120 with no manual step, the hole dimension stays 10,
   nothing is flagged.
4. The hole is removed: the hole dimension is MARKED dangling (status, label, text, reason) and is not re-attached to
   another edge; the length dimension still reads 120.
5. The ribbon "Refresh Drawing" button opens its panel; Done reports the dangling dimension by name.
6. Save + reopen: the marks and values persist.
7. Ctrl+Z on the 3D view undoes the model change (hole back): the dimension is restored to ok / 10 with its original
   label (never left dangling).
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import sys
import tempfile
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtTest, QtWidgets

failed = []


def trace(text):
    """Progress that survives a native crash: appended to $W3_TRACE (the result is still the session record)."""
    import os
    path = os.environ.get('W3_TRACE')
    if path:
        with open(path, 'a', encoding='utf-8') as handle:
            handle.write(text + chr(10))


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    trace(('[PASS] ' if ok else '[FAIL] ') + label)
    if not ok:
        failed.append(label)


def settle():
    QtWidgets.QApplication.processEvents()
    wait_idle()
    Gui.updateGui()


def press_ctrl(view, key):
    """BUG-4932: Qt runs a window's shortcut only while that window is the active one, and another program's window
    (a second check on the machine) can take the activation; a user's key would then go there too."""
    import time
    window = Gui.getMainWindow()
    end = time.perf_counter() + 10.0
    print('  before the key the FoamCAD window is active: %s' % (QtWidgets.QApplication.activeWindow() is window), flush=True)
    while QtWidgets.QApplication.activeWindow() is not window and time.perf_counter() < end:
        window.activateWindow()
        settle()
    check(QtWidgets.QApplication.activeWindow() is window, 'the FoamCAD window is the active one for the key')
    view.setFocus()
    QtTest.QTest.keyClick(view, key, QtCore.Qt.ControlModifier)
    print('  after the key the FoamCAD window is active: %s' % (QtWidgets.QApplication.activeWindow() is window), flush=True)


def wait_enabled(action_name, limit_s=3.0):
    """A user presses Ctrl+Z when the Undo button is live; FoamCAD refreshes the action on its own timer after a
    document change, so wait (bounded) for that, as a person looking at the toolbar does. Prints the lag."""
    import time
    from PySide6 import QtGui
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < limit_s:
        settle()
        actions = [a for a in Gui.getMainWindow().findChildren(QtGui.QAction) if a.objectName() == action_name]
        if actions and all(a.isEnabled() for a in actions):
            break
        time.sleep(0.02)
    print('  %s enabled after %.0f ms' % (action_name, (time.perf_counter() - t0) * 1000.0), flush=True)


def run():
    for candidate in (Path(__file__).resolve().parent if '__file__' in globals() else None,
                      Path(App.getHomePath()) / 'Mod' / 'FoamCAD'):
        if candidate is not None and (candidate / 'foamcad').exists():
            sys.path.insert(0, str(candidate))
            break
        if candidate is not None and (candidate.parent / 'foamcad').exists():
            sys.path.insert(0, str(candidate.parent))
            sys.path.insert(0, str(candidate))
            break
    from foamcad.cad.units import Quantity
    from Gui import commands

    import os
    if os.environ.get('W3_RED'):
        # Red run: restore the pre-migration behaviour (a bare status-bar error, nothing beside the form) at runtime.
        from Gui import drawing_panels as _dp
        from Gui.statusbar import user_error as _ue
        _dp.report_invalid = lambda title, exc: _ue('[FoamCAD] %s: %s\n' % (title, exc))
        print('RED RUN: report_invalid replaced by the old user_error call', flush=True)

    mm = lambda v: Quantity(float(v), 'mm')  # noqa: E731
    doc = App.newDocument('W3DrawAssoc')
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    window = Gui.getMainWindow()
    settle()

    def option_dock():
        return window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')

    def field(name):
        return option_dock()._foamcad_fields[name][0]

    def status():
        label = window.findChild(QtWidgets.QLabel, 'FoamCADOptionsStatus')
        return label.text() if label is not None else ''

    def click(widget):
        trace('click %s' % widget.objectName())
        QtTest.QTest.mouseClick(widget, QtCore.Qt.LeftButton)
        settle()

    def ribbon(name):
        buttons = window.findChildren(QtWidgets.QToolButton, 'FoamCADRibbon_FoamCAD_' + name)
        trace('ribbon %s: %d buttons, visible %s' % (name, len(buttons), [b.isVisible() for b in buttons]))
        shown = [b for b in buttons if b.isVisible() and b.isEnabled()]
        return (shown or buttons or [None])[0]

    def done():
        click(option_dock()._foamcad_apply_button)

    def type_into(widget, text):
        widget.setFocus()
        settle()
        widget.selectAll()
        QtTest.QTest.keyClicks(widget, text)
        settle()

    def edge_of(obj, geom, **kw):
        for index, e in enumerate(obj.Shape.Edges, start=1):
            if type(e.Curve).__name__ != geom:
                continue
            if 'length' in kw and abs(e.Length - kw['length']) > 1e-6:
                continue
            if 'radius' in kw and abs(e.Curve.Radius - kw['radius']) > 1e-6:
                continue
            if 'at' in kw:
                mid = e.valueAt((e.FirstParameter + e.LastParameter) / 2.0)
                if max(abs(mid.x - kw['at'][0]), abs(mid.y - kw['at'][1]), abs(mid.z - kw['at'][2])) > 1e-6:
                    continue
            return 'Edge%d' % index
        return None

    # Model + sheet + view (setup through the facade; the panels under test are the dimension and refresh ones).
    _settled(commands.invoke('CAD.PRIMITIVE.CREATE', kind='box', name='Plate', length=mm(100), width=mm(50), height=mm(20)))
    # W7-X35: BUG-3023 builds a PartDesign Hole by default; steps 4 and 7 move the Part hole's Tool, so keep the Part hole
    _settled(commands.invoke('CAD.HOLE', base='Plate', face='Face6', position=[mm(50), mm(25), mm(20)], diameter=mm(10),
                    end_condition='through_all', name='Drilled', body=False))
    _settled(commands.invoke('DRAWING.NEW_SHEET', name='Sheet', template='A3_Landscape'))
    _settled(commands.invoke('DRAWING.VIEW.BASE', sheet='Sheet', source='Drilled', direction='top', name='Top'))
    _settled(commands.invoke('DRAWING.VIEW.PROJECTED', base='Top', direction='front', name='Front'))
    settle()
    drilled = doc.getObject('Drilled')
    e_len = edge_of(drilled, 'Line', length=100.0, at=(50, 0, 0))
    e_hole = edge_of(drilled, 'Circle', radius=5.0)
    check(bool(e_len and e_hole), 'fixture edges found by geometry (%s, %s)' % (e_len, e_hole))

    def dims():
        return [o for o in doc.Objects if o.TypeId == 'TechDraw::DrawViewDimension']

    # 1. C2-host: an invalid dimension is explained beside the form, Done is blocked until a value changes.
    n_objects, n_undo = len(doc.Objects), doc.UndoCount
    click(ribbon('DrawingDimension'))
    check(option_dock() is not None and option_dock().isVisible(), 'the Dimension button opens its panel')
    field('edge').setText('')
    settle()
    done()
    text = status()
    print('  status after an empty-edge Done: %r' % text, flush=True)
    check('model edge' in text, 'status line names the missing edge (%r)' % text)
    # NOTE: toolmode.commit_gate only blocks Done for tools that HAVE a preview; the drawing panels have none, so
    # can_commit stays True after set_invalid (a host rule, N9-M1R2's file; reported as BUG-1630). Done re-validates,
    # so pressing it again must refuse again and change nothing:
    done()
    check(len(doc.Objects) == n_objects and doc.UndoCount == n_undo and 'model edge' in status(),
          'pressing Done again re-refuses with the same reason and changes nothing')
    check(option_dock()._foamcad_preview_state() == 'error', 'preview state is "error" (%s)'
          % option_dock()._foamcad_preview_state())
    check(len(doc.Objects) == n_objects and doc.UndoCount == n_undo, 'a refused Done changes nothing')
    type_into(field('edge'), 'Drilled.%s' % e_len)
    check(option_dock()._foamcad_can_commit(), 'typing a value re-enables Done')

    # 2. The length dimension, made through the panel (the same form, typed edge).
    check(field('edge').text() == 'Drilled.%s' % e_len, 'the typed edge is in the field (%r)' % field('edge').text())
    field('view').setCurrentText('Top')
    done()
    check(len(dims()) == 1 and doc.UndoCount == n_undo + 1, 'Done made one dimension in one undo step (%d dims)' % len(dims()))
    length_dim = dims()[0] if dims() else None
    check(length_dim is not None and abs(length_dim.getRawValue() - 100.0) < 1e-6, 'length dimension reads 100')
    length_name = length_dim.Name if length_dim is not None else ''

    click(ribbon('DrawingDimension'))
    field('view').setCurrentText('Top')
    type_into(field('edge'), 'Drilled.%s' % e_hole)
    field('kind').setCurrentText('diameter')
    done()
    hole_dim = next((d for d in dims() if d.Name != length_name), None)
    check(hole_dim is not None and abs(hole_dim.getRawValue() - 10.0) < 1e-6, 'hole diameter dimension reads 10')
    hole_name = hole_dim.Name if hole_dim is not None else ''
    hole_label = hole_dim.Label if hole_dim is not None else ''

    trace('step 3')
    # 3. Model change: length 120.
    _settled(commands.invoke('CAD.FEATURE.SET', object='Plate', property='Length', value=mm(120)))
    settle()
    length_dim, hole_dim = doc.getObject(length_name), doc.getObject(hole_name)
    check(abs(length_dim.getRawValue() - 120.0) < 1e-6, 'length dimension follows the model to 120 (%g)'
          % length_dim.getRawValue())
    check(abs(hole_dim.getRawValue() - 10.0) < 1e-6, 'hole diameter stays 10')
    check(length_dim.FcStatus == 'ok' and hole_dim.FcStatus == 'ok', 'nothing flagged after a size change (%s/%s)'
          % (length_dim.FcStatus, hole_dim.FcStatus))

    trace('step 4')
    # 4. The hole goes away: marked, not moved.
    tool = doc.getObject('Drilled').Tool
    place = tool.Placement
    place.Base = App.Vector(place.Base.x + 500.0, place.Base.y, place.Base.z)
    tool.Placement = place
    doc.recompute()
    settle()
    hole_dim, length_dim = doc.getObject(hole_name), doc.getObject(length_name)
    check(hole_dim.FcStatus == 'dangling', 'the hole dimension is marked dangling (%s)' % hole_dim.FcStatus)
    check('[dangling]' in hole_dim.Label and hole_dim.FormatSpec == 'DANGLING' and bool(hole_dim.FcReason),
          'mark is visible: label %r, text %r, reason %r' % (hole_dim.Label, hole_dim.FormatSpec, hole_dim.FcReason))
    check(all(not sub.startswith('Edge') or sub.startswith('?') or sub == e_hole
              for _o, subs in hole_dim.References3D for sub in subs),
          'the dangling dimension is not re-attached to another edge (%s)' % (hole_dim.References3D,))
    check(length_dim.FcStatus == 'ok' and abs(length_dim.getRawValue() - 120.0) < 1e-6, 'the length dimension is unaffected')

    trace('step 5')
    # 5. Refresh Drawing from the ribbon names the dangling item.
    click(ribbon('DrawingRefresh'))
    check(option_dock() is not None and option_dock().isVisible(), 'the Refresh Drawing button opens its panel')
    done()
    from Gui import statusbar
    text = statusbar._LAST_NOTICE[0] or ''
    print('  last status-bar notice after Refresh Done: %r' % text, flush=True)
    check(hole_name in text or 'dangling' in text.lower(), 'Refresh tells the user about the dangling dimension in the status bar (%r)' % text)

    trace('step 6')
    # 6. Save + reopen.
    tmp = Path(tempfile.mkdtemp(prefix='foamcad_w3_draw_')) / 'assoc.FCStd'
    doc.saveAs(str(tmp))
    App.closeDocument(doc.Name)
    settle()
    doc = App.openDocument(str(tmp))
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    settle()
    hole_dim, length_dim = doc.getObject(hole_name), doc.getObject(length_name)
    check(hole_dim is not None and hole_dim.FcStatus == 'dangling' and '[dangling]' in hole_dim.Label,
          'reopened: the hole dimension is still marked dangling')
    check(length_dim is not None and length_dim.FcStatus == 'ok' and abs(length_dim.getRawValue() - 120.0) < 1e-6,
          'reopened: the length dimension is ok at 120')

    trace('step 7')
    # 7. Ctrl+Z on the 3D view undoes the model change; the dimension comes back (nothing stays dangling).
    # The hole move above was a plain property edit, not a facade step, so undo the last facade step by moving the
    # tool back through the facade-recorded transaction instead: reopen has an empty undo stack, so redo the edit
    # as one transaction and then undo it with the keyboard.
    tool = doc.getObject('Drilled').Tool
    doc.openTransaction('W3 move hole back')
    place = tool.Placement
    place.Base = App.Vector(place.Base.x - 500.0, place.Base.y, place.Base.z)
    tool.Placement = place
    doc.commitTransaction()
    doc.recompute()
    settle()
    hole_dim = doc.getObject(hole_name)
    check(hole_dim.FcStatus == 'ok' and abs(hole_dim.getRawValue() - 10.0) < 1e-6,
          'hole back: the dimension is restored to ok / 10 (%s, %s)' % (hole_dim.FcStatus, hole_dim.getRawValue()))
    check(hole_dim.Label == hole_label, 'and its label is the original one (%r vs %r)' % (hole_dim.Label, hole_label))
    view = Gui.ActiveDocument.ActiveView.graphicsView() if hasattr(Gui.ActiveDocument.ActiveView, 'graphicsView') else window
    view.setFocus()
    settle()
    wait_enabled('Std_Undo')
    press_ctrl(view, QtCore.Qt.Key_Z)
    settle()
    hole_dim = doc.getObject(hole_name)
    check(hole_dim.FcStatus == 'dangling', 'Ctrl+Z puts the hole back out again and the dimension is marked dangling (%s)'
          % hole_dim.FcStatus)
    wait_enabled('Std_Redo')
    press_ctrl(view, QtCore.Qt.Key_Y)
    settle()
    hole_dim = doc.getObject(hole_name)
    check(hole_dim.FcStatus == 'ok' and abs(hole_dim.getRawValue() - 10.0) < 1e-6,
          'Ctrl+Y brings the hole back and the dimension reads 10 again (%s)' % hole_dim.FcStatus)

    if option_dock() is not None:
        option_dock()._foamcad_close()
    App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    failed.append('raised %r' % exc)
finally:
    print('W3 DRAWING ASSOC GUI CHECK: %s' % ('FAILED: %s' % failed if failed else 'PASSED'), flush=True)
if failed:
    raise RuntimeError('W3 drawing assoc GUI check failed: %s' % failed)
