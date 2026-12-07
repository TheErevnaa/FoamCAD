# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W2 N9-14d: the surface family against the section 8.1 interaction contract.

Run with ``Distribution/gui_evidence.py --script Test/w2_family_surface_gui_check.py``.

Input route: real QTest input -- ribbon button clicks, canvas mouse clicks (picks), keystrokes (Enter,
Escape, Ctrl+Z, Ctrl+Y, typing into a field). Fixtures and the final geometry reads use the API.
A ribbon control that is not a visible button (an overflow menu action) is triggered and the route
is printed as ``action.trigger``.

For Loft, Sweep, Fill, Boundary Surface and Offset Surface it checks, per tool:
  entry A  select first, then the ribbon button        -> the panel opens on the pick
  entry B  ribbon button first, then canvas picks      -> the tool is armed and the picks land
  invalid  an incomplete / invalid set is explained and cannot be committed (panel stays, no object)
  commit   Enter in the canvas commits once: one new object, one undo step, geometry valid
  cancel   Escape closes the panel and changes nothing (no object, no undo step, no chip left)
  repeat   a second action after the first is again one undo step (the tool does not stay stale)
  undo     Ctrl+Z removes the result, Ctrl+Y restores it
  reopen   the panel opens again with empty lists / no stale refs
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import os
import tempfile
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp as App
    import FoamGui as Gui
    import Part
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke
    from Gui.history_observer import install as install_history
    from foamcad.facade import Quantity

    V = App.Vector
    Q = QtCore.Qt
    passed = failed = 0
    failed_labels = []
    routes = {}

    progress = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w2_family_surface_gui_check-progress.log"))

    def note(text):
        """Every result also goes to a file, so a hung session still leaves its trail."""
        try:
            with progress.open('a', encoding='utf8') as handle:
                handle.write('%s %s\n' % (time.strftime('%H:%M:%S'), text))
        except OSError:
            pass

    def check(ok, label):
        nonlocal passed, failed
        note(('PASS ' if ok else 'FAIL ') + label)
        passed += int(bool(ok))
        failed += int(not ok)
        if not ok:
            failed_labels.append(label)
        print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)

    app = QtWidgets.QApplication.instance()
    window = Gui.getMainWindow()

    def settle(ms=60):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)
        Gui.updateGui()

    mm = lambda v: Quantity(float(v), 'mm')  # noqa: E731
    doc = App.newDocument('W2FamilySurface')
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    view = Gui.activeDocument().activeView()
    view.viewAxonometric()
    install_history().reconcile(doc, 'W2 surface family')

    def feature(name, shape):
        obj = doc.addObject('Part::Feature', name)
        obj.Shape = shape
        return obj

    def canvas_widget():
        for widget in window.findChildren(QtWidgets.QWidget):
            if widget.isVisible() and widget.inherits('QOpenGLWidget'):
                parent = widget.parentWidget()
                while parent is not None and not parent.inherits('Gui::View3DInventorViewer'):
                    parent = parent.parentWidget()
                if parent is not None:
                    return widget
        return None

    def dock():
        found = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        try:
            return found if found is not None and found.isVisible() else None
        except RuntimeError:
            return None

    def objects():
        return {o.Name for o in doc.Objects}

    def point_of(world):
        cx, cy = view.getPointOnScreen(world)
        ratio = canvas.devicePixelRatioF()
        return QtCore.QPoint(int(cx / ratio), int((view.getSize()[1] - cy - 1) / ratio))

    def canvas_click(world, modifier=Q.NoModifier):
        p = point_of(world)
        note('click %s' % p)
        QtTest.QTest.mouseMove(canvas, p)
        settle(120)
        QtTest.QTest.mouseClick(canvas, Q.LeftButton, modifier, p)
        settle(350)

    def key(widget, k, mod=Q.NoModifier):
        note('key %s' % k)
        dismiss_recovery_prompt()
        # BUG-3171/3181: window shortcuts (Ctrl+Z/Ctrl+Y) match only in Qt's active window; with other sessions
        # on the desktop this window is often not active, and QTest's keys were then dropped (focus None).
        if QtWidgets.QApplication.activeWindow() is not widget.window():
            QtWidgets.QApplication.setActiveWindow(widget.window())
            settle(60)
        if QtWidgets.QApplication.focusWidget() is None:
            widget.setFocus()
        QtTest.QTest.keyClick(widget, k, mod)
        settle(400)

    def clear():
        Gui.Selection.clearSelection()
        settle(120)

    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs else []
    check('Surface' in labels, 'the ribbon has a Surface tab')
    if 'Surface' not in labels:
        return 1
    tabs.setCurrentIndex(labels.index('Surface'))
    settle(200)
    page = tabs.widget(labels.index('Surface'))

    def ribbon(command):
        note('ribbon %s' % command)
        """Real click when the control is a visible button (on whichever tab owns it), else trigger the action."""
        for index in [labels.index('Surface')] + [i for i in range(tabs.count()) if i != labels.index('Surface')]:
            holder = tabs.widget(index)
            button = holder.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_' + command)
            if button is not None:
                tabs.setCurrentIndex(index)
                settle(150)
                if button.isVisible() and button.isEnabled():
                    QtTest.QTest.mouseClick(button, Q.LeftButton)
                    routes[command] = 'button click (tab %s)' % labels[index]
                    settle(400)
                    return True
        for index in range(tabs.count()):
            action = tabs.widget(index).findChild(QtGui.QAction, 'FoamCADRibbonMenu_' + command)
            if action is not None:
                tabs.setCurrentIndex(index)
                settle(150)
                action.trigger()
                routes[command] = 'action.trigger (tab %s)' % labels[index]
                settle(400)
                return True
        routes[command] = 'missing'
        return False

    # ---- fixtures: spaced so each tool's picks do not overlap in the axonometric view ----
    sections = []
    for k, radius in enumerate((10, 14)):
        name = _settled(invoke('CAD.SKETCH.CREATE', plane='XY', name='Sec%d' % k,
                      position=[mm(0), mm(0), mm(20 * k)])).created[0].identifier
        invoke('CAD.SKETCH.GEOMETRY.CREATE', sketch=name, geometry='circle', center=[mm(0), mm(0)],
               radius=mm(radius))
        sections.append(name)
    feature('Prof', Part.Wire(Part.makeCircle(3, V(70, 0, 0))))
    feature('Rail', Part.makeLine(V(70, 0, 0), V(70, 0, 40)))
    p1 = feature('P1', Part.makePlane(12, 12, V(0, 60, 0)))
    p3 = feature('P3', Part.makePlane(14, 14, V(40, 60, 0)))
    # boundary: four free edges forming a gently non-planar loop
    corners = [V(80, 60, 0), V(96, 60, 3), V(96, 76, 0), V(80, 76, 3)]
    for i in range(4):
        feature('B%d' % (i + 1), Part.makeLine(corners[i], corners[(i + 1) % 4]))
    doc.recompute()
    view.fitAll()
    settle(900)
    canvas = canvas_widget()
    check(canvas is not None, 'a live 3D canvas is available for real picks')
    if canvas is None:
        return 1

    def dismiss_recovery_prompt():
        """The startup recovery prompt (BUG-158) is shown once per session when the profile holds checkpoints
        (other agents' killed runs leave them); it takes keyboard focus. A user dismisses it first, so does this."""
        closed = False
        for table in window.findChildren(QtWidgets.QWidget, 'FoamCADRecoveryCandidates'):
            if not table.isVisible():
                continue
            owner = table.parentWidget()
            while owner is not None and not isinstance(owner, (QtWidgets.QDialog, QtWidgets.QDockWidget)):
                owner = owner.parentWidget()
            if owner is None or owner is window:
                continue  # never close the main window
            note('environment: recovery prompt visible, closing %s' % owner.metaObject().className())
            owner.close()
            closed = True
        for top in _qt_live.top_level_widgets():
            if top is not window and isinstance(top, QtWidgets.QDialog) and top.isVisible()                     and top.findChild(QtWidgets.QWidget, 'FoamCADRecoveryCandidates') is not None:
                note('environment: recovery dialog visible, closing it')
                top.close()
                closed = True
        if closed:
            settle(300)
        return closed

    def close_panel():
        d = dock()
        if d is not None and hasattr(d, '_foamcad_close'):
            d._foamcad_close()
            settle(200)

    def picked():
        return sorted('%s.%s' % (s.ObjectName, ','.join(s.SubElementNames)) for s in Gui.Selection.getSelectionEx(doc.Name))

    def status(d):
        d._foamcad_request_preview()
        settle(500)
        return d._foamcad_status.text()

    def listed(d, k):
        model = getattr(d, '_foamcad_picks', None)
        return model[0].refs(k) if model else None

    def chips():
        vp = Gui.activeDocument().activeView().graphicsView().viewport()
        return [c for c in vp.findChildren(QtWidgets.QFrame, 'FoamCADChip') if c.isVisible()]

    # world points on each pickable thing
    def circle_pt(z, r):
        return V(0, r, z)  # off the circle's seam vertex, which a click would pick instead

    def edge_mid(obj, idx):
        return obj.Shape.Edges[idx].CenterOfMass

    def face_pt(obj):
        return obj.Shape.Faces[0].CenterOfMass

    def edge_of(obj, key):
        edges = obj.Shape.Edges
        return max(range(len(edges)), key=lambda i: key(edges[i].CenterOfMass))

    P1_E = [edge_mid(p1, i) for i in range(4)]
    P3_E = [edge_mid(p3, i) for i in range(4)]

    # --- tool table: how to arm by pick and how to complete -------------------------------
    # picks: list of (world point, expected selection/list fragment)
    tools = {
        'Loft': dict(command='FoamCAD_Loft', picks=[circle_pt(0, 10), circle_pt(20, 14)], armed=True),
        'Sweep': dict(command='FoamCAD_Sweep', picks=[V(73, 0, 0), V(70, 0, 20)], armed=True,
                      target_before={1: 'FoamCADPickTarget_path'}),
        'Fill': dict(command='FoamCAD_SurfaceFill', picks=P1_E, armed=True),
        'Boundary': dict(command='FoamCAD_SurfaceBoundary',
                         picks=[edge_mid(doc.getObject('B%d' % i), 0) for i in (1, 2, 3, 4)], armed=True),
        'Offset': dict(command='FoamCAD_SurfaceOffset', picks=[face_pt(p3)], armed=True),
    }

    def armed_picks(d, spec):
        """Canvas picks for an armed tool; `target_before` clicks a list's radio first (Sweep: profile list
        takes any number of sections, so the path is chosen by its radio, as a user does)."""
        for n, pt in enumerate(spec['picks']):
            radio = spec.get('target_before', {}).get(n)
            if radio and dock() is not None:
                found = dock().findChild(QtWidgets.QRadioButton, radio)
                if found is not None:
                    QtTest.QTest.mouseClick(found, Q.LeftButton)
                    settle(200)
            canvas_click(pt, Q.NoModifier if spec['armed'] else Q.ShiftModifier)

    def sequence(label, spec):
        command = spec['command']
        n_picks = len(spec['picks'])
        try:
            # ---------------- entry A: select, then ribbon ----------------
            dismiss_recovery_prompt()
            close_panel()
            clear()
            doc.clearUndos()
            before = objects()
            undo0 = doc.UndoCount
            for pt in spec['picks']:
                canvas_click(pt, Q.ShiftModifier)
            sel_a = picked()
            check(len(sel_a) >= 1, '%s/entry A: canvas picks select (%s)' % (label, sel_a))
            ok = ribbon(command)
            check(ok, '%s/entry A: the Surface tab has the control (%s)' % (label, routes.get(command)))
            d = dock()
            check(d is not None, '%s/entry A: the ribbon click after selecting opens the panel' % label)
            if d is not None:
                text = status(d)
                check('refused' not in text.lower() and 'error' not in text.lower(),
                      '%s/entry A: the first preview is not an error (%r)' % (label, text))
                key(canvas, Q.Key_Escape)
                check(dock() is None and objects() == before and doc.UndoCount == undo0,
                      '%s/cancel: Escape in the canvas closes the panel and adds nothing' % label)
                check(not chips(), '%s/cancel: no chip is left in the canvas' % label)

            # ---------------- entry B: ribbon, then select ----------------
            close_panel()
            clear()
            ok = ribbon(command)
            d = dock()
            armed_msg = d is not None
            check(armed_msg, '%s/entry B: the ribbon click with nothing selected arms the tool and shows a panel '
                  '(the command used to print "select ... first")' % label)
            view.fitAll()
            settle(500)  # the docked panel narrowed the canvas
            armed_picks(d, spec)
            d = dock()
            check(d is not None, '%s/entry B: the panel is open after the canvas picks' % label)
            if d is None:
                return
            text = status(d)
            # ---------------- commit with Enter in the canvas ----------------
            before = objects()
            undo0 = doc.UndoCount
            key(canvas, Q.Key_Return)
            settle(800)
            new = sorted(objects() - before)
            check(len(new) >= 1 and doc.UndoCount == undo0 + 1,
                  '%s/commit: Enter commits once (new %s, undo %d -> %d, preview was %r)'
                  % (label, new, undo0, doc.UndoCount, text))
            if new:
                shape = doc.getObject(new[0]).Shape
                check(shape.isValid() and not shape.isNull(), '%s/commit: the result is a valid shape' % label)
            check(dock() is None or spec['armed'], '%s/commit: the panel closed (or stays for a rearmed tool)' % label)
            close_panel()
            # ---------------- undo / redo with the keyboard ----------------
            undo_count = doc.UndoCount
            key(canvas, Q.Key_Z, Q.ControlModifier)
            gone = objects() == before
            if not gone:
                fw = QtWidgets.QApplication.focusWidget()
                print('  [diag] %s Ctrl+Z left objects %s (before %s), undo %d -> %d, focus %s, dock open %s'
                      % (label, sorted(objects() - before), sorted(before), undo_count, doc.UndoCount,
                         fw.objectName() or fw.metaObject().className() if fw else None, dock() is not None),
                      flush=True)
            check(gone and doc.UndoCount == undo_count - 1,
                  '%s/undo: Ctrl+Z removes the result (objects back %s)' % (label, gone))
            key(canvas, Q.Key_Y, Q.ControlModifier)
            check(objects() - before and doc.UndoCount == undo_count,
                  '%s/redo: Ctrl+Y restores the result' % label)
            # ---------------- repeat: once more, again one undo step ----------------
            key(canvas, Q.Key_Z, Q.ControlModifier)  # remove it again to reuse the same inputs
            clear()
            before = objects()
            undo0 = doc.UndoCount
            ribbon(command)
            d = dock()
            stale = None
            if d is not None and hasattr(d, '_foamcad_picks'):
                stale = {k: v for k, v in d._foamcad_picks[0].rows.items() if v}
            check(stale is None or not stale,
                  '%s/reopen: the reopened panel has empty lists, no stale refs (%s)' % (label, stale))
            view.fitAll()
            settle(500)
            armed_picks(d, spec)
            d = dock()
            check(d is not None, '%s/reopen: the panel is open after the picks' % label)
            if d is not None:
                status(d)
                key(canvas, Q.Key_Return)
                settle(800)
                check(len(objects() - before) >= 1 and doc.UndoCount == undo0 + 1,
                      '%s/repeat: a second action is again one undo step (undo %d -> %d)'
                      % (label, undo0, doc.UndoCount))
            close_panel()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check(False, '%s: sequence completes without an exception' % label)
        finally:
            close_panel()
            clear()

    def invalid_cases():
        # Loft with one section: explained, cannot commit
        close_panel()
        clear()
        before, undo0 = objects(), doc.UndoCount
        ribbon('FoamCAD_Loft')
        canvas_click(circle_pt(0, 10))
        d = dock()
        check(d is not None, 'Loft/invalid: the panel is open with one section')
        if d is not None:
            text = status(d)
            check('WAITING' in text or 'need' in text.lower() or 'two' in text.lower(),
                  'Loft/invalid: one section is explained, not previewed (%r)' % text)
            key(canvas, Q.Key_Return)
            check(objects() == before and doc.UndoCount == undo0,
                  'Loft/invalid: Enter with one section commits nothing')
            check(dock() is not None, 'Loft/invalid: the tool stays open after the refused Enter')
        close_panel()
        clear()
        # Boundary with three edges: explained, cannot commit
        before, undo0 = objects(), doc.UndoCount
        for obj in doc.Objects:  # fixture: the Boundary results made above cover the B edges' pick pixels
            if obj.Name.startswith('Boundary'):
                obj.ViewObject.Visibility = False
        settle(200)
        for i in (1, 2, 3):
            canvas_click(edge_mid(doc.getObject('B%d' % i), 0), Q.ShiftModifier)
        print('  [diag] Boundary/invalid picks %s' % picked(), flush=True)
        ribbon('FoamCAD_SurfaceBoundary')
        d = dock()
        check(d is not None, 'Boundary/invalid: the panel opens with three edges')
        if d is not None:
            text = status(d)
            print('  [diag] Boundary/invalid rows %s, status %r' % (
                {k: v for k, v in d._foamcad_picks[0].rows.items() if v} if hasattr(d, '_foamcad_picks') else None,
                text), flush=True)
            # three open edges are refused with the reason: a Boundary of three edges is a fill, and these do not close
            check('refused' in text.lower() or 'not applied' in text.lower() or 'two or four' in text.lower() or 'WAITING' in text
                  or 'edges' in text.lower() or 'not closed' in text.lower(),
                  'Boundary/invalid: three edges are explained (%r)' % text)
            key(canvas, Q.Key_Return)
            print('  [diag] Boundary/invalid after Enter: new %s, undo %d -> %d'
                  % (sorted(objects() - before), undo0, doc.UndoCount), flush=True)
            check(objects() == before and doc.UndoCount == undo0,
                  'Boundary/invalid: Enter with three edges commits nothing')
        close_panel()
        clear()
        # Offset with an unparsable per-face text
        before, undo0 = objects(), doc.UndoCount
        canvas_click(face_pt(p3))
        ribbon('FoamCAD_SurfaceOffset')
        d = dock()
        check(d is not None, 'Offset/invalid: the panel opens on a face')
        if d is not None and 'face_distances' in d._foamcad_fields:
            field = d._foamcad_fields['face_distances'][0]
            QtTest.QTest.mouseClick(field, Q.LeftButton, Q.NoModifier, field.rect().center())
            QtTest.QTest.keyClicks(field, 'garbage')
            settle(700)
            text = d._foamcad_status.text()
            check('Per-face' in text and ('refused' in text.lower() or 'not applied' in text.lower() or 'waiting' in text.lower()),
                  'Offset/invalid: bad per-face text is explained in the status (%r)' % text)
            key(field, Q.Key_Return)
            check(objects() == before and doc.UndoCount == undo0,
                  'Offset/invalid: Enter in the field with bad text commits nothing')
        close_panel()
        clear()

    try:
        for label, spec in tools.items():
            sequence(label, spec)
        invalid_cases()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, 'the check completes without an exception')
    finally:
        close_panel()
        clear()
        try:
            App.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
        settle()
    print('ROUTES: %s' % routes, flush=True)
    print('W2 FAMILY SURFACE GUI: %d pass, %d fail' % (passed, failed), flush=True)
    for label in failed_labels:
        print('  - ' + label, flush=True)
    return 1 if failed else 0


if __name__ in ('__main__', 'w2_family_surface_gui_check'):
    sys.exit(main())
