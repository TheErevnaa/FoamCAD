# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q04 (PM-1/2/3) in the live GUI: the feature tree shows rollback, suppression and error states.

Run with ``Distribution/gui_evidence.py --script Test/q04_rollback_gui_check.py``.

Fixture: a 40 x 30 x 20 mm plate (sketch -> pad), a 6 mm hole, and a 4 mm fillet on the four corner edges.

1. The five history commands are registered, are in the Model Workflow menu, and the native tree's context menu
   offers them (the workbench manipulator).
2. "Roll back to here" on the hole (FoamCAD_RollbackTo, the selection): ONE undo step; the Feature Browser draws the
   rollback bar row after the hole and the fillet reads ROLLED BACK with a stock icon and a tooltip.
3. Roll forward (FoamCAD_RollForward): ONE undo step; the bar row is gone and the fillet is computed again.
4. A too-big fillet radius (CAD.FEATURE.EDIT): the Feature Browser shows ERROR for the fillet with its icon and a
   tooltip naming the located reason and the upstream edit; the status line counts the failure.
5. Fix Feature (FoamCAD_FixFeature): the dialog offers the radius; entering 4 mm repairs it in ONE undo step and the
   tree is green with the closed-form volume.
6. Suppress Feature on the sketch parent: ONE undo step; the Pad, Hole and Fillet read SUPPRESSED; Unsuppress
   restores them in ONE undo step.
7. The Feature Browser's own right-click menu lists the state-dependent actions.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
from job_wait import wait_idle  # noqa: E402
import math
import sys
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtWidgets

failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle():
    QtWidgets.QApplication.processEvents()
    wait_idle()
    Gui.updateGui()


W, H, T, HOLE_D, FILLET_R = 40.0, 30.0, 20.0, 6.0, 4.0
V_HOLE = W * H * T - math.pi * (HOLE_D / 2) ** 2 * T
V_FILLET = V_HOLE - 4 * (1 - math.pi / 4) * FILLET_R ** 2 * T


def close(a, b, rel=1e-5):
    return abs(a - b) <= rel * max(1.0, abs(b))


def run():
    for candidate in (Path(__file__).resolve().parent if '__file__' in globals() else None,
                      Path(App.getHomePath()) / 'Mod' / 'FoamCAD'):
        if candidate is not None and (candidate / 'foamcad').exists():
            sys.path.insert(0, str(candidate))
            break
    from foamcad.cad import history
    from foamcad.facade import Quantity
    from Gui import commands, commands_history, panel

    doc = App.newDocument('Q04Gui')
    App.setActiveDocument(doc.Name)
    Gui.setActiveDocument(doc.Name)
    window = Gui.getMainWindow()
    settle()

    def mm(v):
        return Quantity(float(v), 'mm')

    def ok(result):
        return result is not None and result.succeeded

    def select(name):
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, name)
        settle()

    def obj(name):
        return doc.getObject(name)

    def volume(name):
        shape = obj(name).Shape
        return 0.0 if shape.isNull() else shape.Volume

    def corner_edges(shape):
        out = []
        for i, e in enumerate(shape.Edges, 1):
            bb = e.BoundBox
            if (abs(bb.XLength) < 1e-6 and abs(bb.YLength) < 1e-6 and abs(bb.ZLength - T) < 1e-6
                    and abs(abs(bb.XMin) - W / 2) < 1e-6 and abs(abs(bb.YMin) - H / 2) < 1e-6):
                out.append(i)
        return out

    def browser():
        Gui.runCommand('FoamCAD_FeatureBrowser')
        settle()
        dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADFeatureBrowser')
        panel._refresh_features(dock)
        settle()
        return dock

    def rows(dock):
        tree = dock._foamcad_tree
        found = {}
        for i in range(tree.topLevelItemCount()):
            item = tree.topLevelItem(i)
            found[item.data(0, QtCore.Qt.UserRole) or item.text(0)] = item
        return tree, found

    seen = {}

    def responder(deadline=[0]):
        """Answer whichever modal QInputDialog is open: the parameter list first, then the value box."""
        dialog = QtWidgets.QApplication.activeModalWidget()
        if dialog is not None:
            spin = dialog.findChild(QtWidgets.QDoubleSpinBox)
            combo = dialog.findChild(QtWidgets.QComboBox)
            if spin is not None:
                seen['value_dialog'] = True
                spin.setValue(FILLET_R)
                dialog.accept()
            elif combo is not None:
                seen['items'] = [combo.itemText(i) for i in range(combo.count())]
                radius = next((i for i, text in enumerate(seen['items']) if text.startswith('Radius')), None)
                if radius is None:
                    seen['missing_radius'] = True
                    dialog.reject()
                else:
                    # The first entry now opens the options panel; the repair
                    # oracle requires the explicit Radius parameter dialog.
                    combo.setCurrentIndex(radius)
                    dialog.accept()
        if not seen.get('stop'):
            QtCore.QTimer.singleShot(60, responder)

    # 1. Registration.
    names = ('FoamCAD_RollbackTo', 'FoamCAD_RollForward', 'FoamCAD_SuppressFeature', 'FoamCAD_UnsuppressFeature',
             'FoamCAD_FixFeature')
    registered = Gui.listCommands()
    check(all(registered.count(n) == 1 for n in names), 'the five history commands are registered')
    from Gui import ribbon_spec
    in_spec = {b.action for _t, _g, b in ribbon_spec.iter_buttons()}
    check(all(n in in_spec for n in names), 'the commands are in the ribbon Model Workflow menu (spec)')
    entries = [e['insert'] for e in commands_history._HistoryTreeMenu().modifyContextMenu('Tree')]
    check(entries == list(commands_history._ENTRIES) and set(names) <= set(entries)
          and commands_history._TREE_MENU[0] is not None,
          "the native tree's right-click menu offers them (%s)" % entries)

    # Fixture.
    sk = _settled(commands.invoke('CAD.SKETCH.CONSTRAIN', name='PlateSk', width=mm(W), height=mm(H), plane='XY'))
    check(ok(sk), 'plate sketch')
    # BUG-3314: the Part history chain, as q04_rollback_check does since BUG-3023 made CAD.PAD default to a Body
    check(ok(_settled(commands.invoke('CAD.PAD', profile=sk.created[0].identifier, length=mm(T), name='Pad',
                                      body=False))), 'pad')
    check(ok(_settled(commands.invoke('CAD.HOLE', base='Pad', diameter=mm(HOLE_D), position=(mm(0), mm(0), mm(0)), name='Hole'))) and close(volume('Hole'), V_HOLE),
          'hole volume %.6f = %.6f' % (volume('Hole'), V_HOLE))
    edges = corner_edges(obj('Hole').Shape)
    check(ok(_settled(commands.invoke('CAD.FILLET', base='Hole', edges=edges, radius=mm(FILLET_R), name='Fillet')))
          and close(volume('Fillet'), V_FILLET), 'fillet volume %.6f = %.6f' % (volume('Fillet'), V_FILLET))
    settle()
    dock = browser()
    tree, found = rows(dock)
    check({'Pad', 'Hole', 'Fillet'} <= set(found) and found['Fillet'].text(5) == 'ok',
          'the Feature Browser lists the features, the fillet ok (%s)' % (found['Fillet'].text(5) if 'Fillet' in found else None))

    # 2. Roll back to the hole.
    select('Hole')
    undo = doc.UndoCount
    Gui.runCommand('FoamCAD_RollbackTo')
    settle()
    check(doc.UndoCount == undo + 1, 'Roll back to here is ONE undo step (%d -> %d)' % (undo, doc.UndoCount))
    check(history.bar(doc) == {'root': 'Hole', 'position': 'after'}, 'the bar sits after the hole')
    dock = browser()
    tree, found = rows(dock)
    texts = [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())]
    bar_at = next((i for i, t in enumerate(texts) if t.startswith('ROLLBACK BAR')), None)
    check(bar_at is not None and texts[bar_at - 1] == 'Hole' and texts[bar_at + 1] == 'Fillet',
          'the rollback bar row sits between the hole and the fillet (%s)' % texts)
    fillet = found['Fillet']
    check(fillet.text(5).startswith('ROLLED BACK') and not fillet.icon(0).isNull()
          and 'rollback bar' in fillet.toolTip(0), 'the fillet reads %r with an icon and a tooltip' % fillet.text(5))
    check(volume('Fillet') == 0.0 and close(volume('Hole'), V_HOLE), 'the fillet is not computed; the hole body is the model')

    # 3. Roll forward.
    undo = doc.UndoCount
    Gui.runCommand('FoamCAD_RollForward')
    settle()
    check(doc.UndoCount == undo + 1 and history.bar(doc) is None, 'Roll forward is ONE undo step and clears the bar')
    dock = browser()
    tree, found = rows(dock)
    check(not any(tree.topLevelItem(i).text(0).startswith('ROLLBACK BAR') for i in range(tree.topLevelItemCount())),
          'the bar row is gone')
    check(close(volume('Fillet'), V_FILLET) and found['Fillet'].text(5) == 'ok', 'the fillet is computed again')

    # 4. A too-big radius.
    r = _settled(commands.invoke('CAD.FEATURE.EDIT', object='Fillet', property='Radius', value=mm(16)))
    check(ok(r), 'the edit is committed as an error state')
    dock = browser()
    tree, found = rows(dock)
    fillet = found['Fillet']
    tip = fillet.toolTip(0)
    check(fillet.text(5).startswith('ERROR') and not fillet.icon(0).isNull(),
          'the fillet reads %r with an error icon' % fillet.text(5))
    check('Reason:' in tip and 'Caused by: Fillet.Radius' in tip and 'radius 16' in tip,
          'the tooltip names the located reason and the upstream edit (%r)' % tip.replace('\n', ' | '))
    check('1 failed' in dock._foamcad_status.text(), 'the status line counts it (%s)' % dock._foamcad_status.text())
    check(volume('Fillet') == 0.0 and close(volume('Hole'), V_HOLE), 'the hole body is intact; the fillet has no shape')

    # 5. Fix Feature: the dialog, radius 4.
    select('Fillet')
    undo = doc.UndoCount
    QtCore.QTimer.singleShot(60, responder)
    Gui.runCommand('FoamCAD_FixFeature')
    settle()
    seen['stop'] = True
    check(any(i.startswith('Radius') for i in seen.get('items', [])),
          'Fix offers the failing parameter (%s)' % seen.get('items'))
    check(doc.UndoCount == undo + 1, 'the repair is ONE undo step (%d -> %d)' % (undo, doc.UndoCount))
    check(history.state_of(obj('Fillet'))['kind'] == 'ok' and close(volume('Fillet'), V_FILLET),
          'radius 4 repairs it: %.6f = %.6f' % (volume('Fillet'), V_FILLET))
    dock = browser()
    tree, found = rows(dock)
    check(found['Fillet'].text(5) == 'ok' and 'failed' in dock._foamcad_status.text()
          and '0 failed' in dock._foamcad_status.text(), 'the tree is green again (%s)' % dock._foamcad_status.text())

    # 6. Suppress / unsuppress with dependents.
    select('PlateSk')
    undo = doc.UndoCount
    Gui.runCommand('FoamCAD_SuppressFeature')
    settle()
    check(doc.UndoCount == undo + 1, 'Suppress Feature is ONE undo step (%d -> %d)' % (undo, doc.UndoCount))
    dock = browser()
    tree, found = rows(dock)
    check(all(found[n].text(5).startswith('SUPPRESSED') for n in ('Pad', 'Hole', 'Fillet')),
          'the Pad, Hole and Fillet read SUPPRESSED (%s)' % [found[n].text(5) for n in ('Pad', 'Hole', 'Fillet')])
    check(not found['Pad'].icon(0).isNull() and 'suppressed' in found['Hole'].toolTip(0), 'suppressed rows have an icon and a tooltip')
    select('PlateSk')
    undo = doc.UndoCount
    Gui.runCommand('FoamCAD_UnsuppressFeature')
    settle()
    check(doc.UndoCount == undo + 1 and close(volume('Fillet'), V_FILLET),
          'Unsuppress is ONE undo step and rebuilds the chain (%.6f)' % volume('Fillet'))

    # 7. The browser's own menu: the actions follow the state.
    from Gui import tree_state
    model = commands.session(doc).feature_tree()
    check(tree_state.actions_for(model.get('Fillet'), model.bar) == ['rollback', 'suppress'],
          'the browser menu for a green feature: %s' % tree_state.actions_for(model.get('Fillet'), model.bar))

    App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    failed.append('raised %r' % exc)
finally:
    print('Q04 GUI CHECK: %s' % ('FAILED: %s' % failed if failed else 'PASSED'), flush=True)
if failed:
    raise RuntimeError('q04 GUI check failed: %s' % failed)
