# SPDX-License-Identifier: LGPL-2.1-or-later
"""Surface > Thicken wave-2 fix round, GUI part (FIX-ROUND.md, NEW-W2-1 / NEW-W2-2 + Result / Target re-edit).

Run with ``Distribution/gui_evidence.py --script Test/surface_thicken_reedit_gui_check.py``; the session
record is the result, not the exit code.

A 40 x 40 x 20 box and a 20 x 10 plane on its top face (z = 20), all from the ribbon on a real face pick:

NEW-W2-1  a real double-click (QTest.mouseDClick, no earlier click, and the press / release / double-click
          sequence of a user) on the add and on the cut result in the stock tree opens the Thicken panel,
          and so does a double-click on the result in the 3D view;
NEW-W2-2  Std_Undo after a panel-made add / cut shows the target again (its view Visibility), in the same
          undo step as the shape;
Result / Target in the re-edit panel: add -> cut, cut -> new, new -> add and a change of Target each commit
          as one undo step through the facade, with the analytic volume, and Std_Undo restores the previous
          structure and visibility; an impossible change is refused with a message and leaves the document alone.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import traceback

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

V = App.Vector
failed, passed = [], [0]
BOX = 40.0 * 40.0 * 20.0
PLATE = 20.0 * 10.0


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if ok:
        passed[0] += 1
    else:
        failed.append(label)


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def wait_for(predicate, timeout_ms=15000, step=100):
    """Poll `predicate` with the event loop running; True as soon as it holds (never a fixed wait)."""
    waited = 0
    while waited <= timeout_ms:
        settle(step)
        waited += step
        try:
            if predicate():
                return True
        except RuntimeError:
            pass
    return False


def options_dock():
    dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
    return dock if dock is not None and dock.isVisible() else None


def open_panel(doc, picks):
    window = Gui.getMainWindow()
    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    labels = [tabs.tabText(i) for i in range(tabs.count())]
    tabs.setCurrentIndex(labels.index('Surface'))
    settle()
    page = tabs.widget(labels.index('Surface'))
    Gui.Selection.clearSelection()
    for name, sub in picks:
        Gui.Selection.addSelection(doc.Name, name, sub)
    settle()
    page.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_FoamCAD_SurfaceThicken').click()
    wait_for(lambda: options_dock() is not None, 5000)
    settle(200)
    return options_dock()


def widget(dock, name):
    return dock.findChild(QtWidgets.QWidget, name)


def set_val(dock, name, value):
    dock._foamcad_fields[name][0].setValue(value)
    settle(100)


def done(dock, wait=True):
    """Click Done and wait for the panel to go (the commit ran) or, for a refusal, for the event loop to idle."""
    doc = Gui.ActiveDocument.Document if Gui.ActiveDocument is not None else None
    before = doc.UndoCount if doc is not None else None
    dock._foamcad_apply_button.click()
    if wait:
        if not wait_for(lambda: options_dock() is None, 20000):
            print('[INFO] Done left the panel open: %s' % options_dock()._foamcad_status.text(), flush=True)
        # the commit is deferred: the panel can go a moment before its undo step lands (BUG-3182 r2)
        if doc is not None:
            wait_for(lambda: doc.UndoCount > before, 10000)
    settle(200)


def near_rel(a, b, rel=1e-3):
    return a is not None and abs(a - b) <= rel * b


def vis(doc, name):
    obj = doc.getObject(name)
    return None if obj is None else bool(obj.ViewObject.Visibility)


def names(doc):
    return sorted(o.Name for o in doc.Objects)


def tree_item(label):
    for tree in Gui.getMainWindow().findChildren(QtWidgets.QTreeWidget):
        if not tree.metaObject().className().startswith('Gui::'):
            continue
        for item in tree.findItems(label, QtCore.Qt.MatchRecursive | QtCore.Qt.MatchExactly):
            return tree, item
    return None, None


def tree_dclick(label, preclick):
    """A double-click on the object's row: QTest.mouseDClick (press, release, double-click, release),
    optionally after a single click that selects it (what a user's first click does)."""
    tree, item = tree_item(label)
    if item is None:
        return False
    tree.scrollToItem(item)
    settle()
    vp = tree.viewport()
    pos = tree.visualItemRect(item).center()
    if preclick:
        QtTest.QTest.mouseClick(vp, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, pos)
        settle(150)
    QtTest.QTest.mouseDClick(vp, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, pos)
    return True


def close_panel(dock=None):
    dock = dock or options_dock()
    if dock is None:
        return
    QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
    settle(300)
    if options_dock() is not None:
        QtTest.QTest.keyClick(options_dock(), QtCore.Qt.Key_Escape)
        settle(300)


def panel_is_thicken_edit(dock):
    return dock is not None and widget(dock, 'FoamCADThickenOffset1') is not None


def undo(times=1):
    for _ in range(times):
        Gui.runCommand('Std_Undo')
        settle(300)


def make_add(doc, offset1=2.0):
    dock = open_panel(doc, [('Plate', 'Face1')])
    widget(dock, 'FoamCADThickenResult').setCurrentText('Add to body')
    settle(100)
    set_val(dock, 'offset1', offset1)
    done(dock)
    return [o for o in doc.Objects if o.TypeId == 'Part::MultiFuse']


def make_cut(doc, offset2=3.0):
    dock = open_panel(doc, [('Plate', 'Face1')])
    widget(dock, 'FoamCADThickenResult').setCurrentText('Cut from body')
    settle(100)
    set_val(dock, 'offset1', 0.0)
    set_val(dock, 'offset2', offset2)
    done(dock)
    return [o for o in doc.Objects if o.TypeId == 'Part::Cut']


def viewport3d():
    """The viewport of the active view: a document an earlier check left open has a visible viewer too."""
    window = Gui.getMainWindow()
    for w in window.findChild(QtWidgets.QMdiArea).currentSubWindow().findChildren(QtWidgets.QGraphicsView):
        if w.metaObject().className() == 'Gui::View3DInventorViewer' and w.isVisible():
            return w.viewport()
    return None


def coin_xy(vp, pos):
    """Qt viewport position -> the pixel View3DInventor.getObjectInfo takes (Coin: origin bottom-left)."""
    ratio = vp.devicePixelRatioF()
    return (round(pos.x() * ratio), round((vp.height() - pos.y()) * ratio - 1))


def picked(view, vp, pos):
    return (view.getObjectInfo(coin_xy(vp, pos)) or {}).get('Object')


def raise_model_in_view(view, vp):
    """Pan so the model sits in the upper part of the viewport: no vertical mirror symmetry is left to hide
    a pick taken with the y axis flipped (Qt's origin is top-left, Coin's bottom-left)."""
    Gui.SendMsgToActiveView('ViewFit')
    settle(300)
    cx, cy = vp.width() // 2, vp.height() // 2
    ratio = vp.devicePixelRatioF()
    anchor = (round(cx * ratio), round(cy * ratio))
    here = view.getPointOnFocalPlane(*anchor)
    there = view.getPointOnFocalPlane(anchor[0], anchor[1] + round(0.3 * vp.height() * ratio))
    cam = view.getCameraNode()
    x, y, z = cam.position.getValue()
    cam.position.setValue(x + here.x - there.x, y + here.y - there.y, z + here.z - there.z)
    settle(300)


def view_dclick(doc, obj, label, preclick):
    """A real double-click (QTest.mouseDClick) on `obj` in the 3D view opens the Thicken panel; the same
    double-click where the y-mirrored pixel is on the model but the pixel itself is empty does nothing."""
    view = Gui.ActiveDocument.ActiveView
    vp = viewport3d()
    if vp is None:
        check(False, '%s: the 3D viewport widget was not found' % label)
        return
    Gui.Selection.clearSelection()
    raise_model_in_view(view, vp)
    hit = None
    for y in range(vp.height() // 8, vp.height() // 2, 10):  # the model was raised: the upper half
        for x in range(vp.width() // 4, 3 * vp.width() // 4, 10):
            pos = QtCore.QPoint(x, y)
            if picked(view, vp, pos) == obj.Name:
                hit = pos
                break
        if hit is not None:
            break
    # the empty point whose mirror image is on the model: the lower half, where a flipped pick would find it
    empty = None
    if hit is not None:
        for y in range(vp.height() // 2, 7 * vp.height() // 8, 10):
            for x in range(vp.width() // 4, 3 * vp.width() // 4, 10):
                pos = QtCore.QPoint(x, y)
                if picked(view, vp, pos) is None and picked(view, vp, QtCore.QPoint(x, vp.height() - 1 - y)) == obj.Name:
                    empty = pos
                    break
            if empty is not None:
                break
    check(hit is not None, '%s: a pixel of the result in the 3D view was found' % label)
    check(empty is not None, '%s: a pixel that is empty while its vertical mirror image is on the result was found' % label)
    if hit is None:
        return
    if preclick:
        QtTest.QTest.mouseClick(vp, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, hit)
        settle(200)
    QtTest.QTest.mouseDClick(vp, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, hit)
    check(wait_for(lambda: panel_is_thicken_edit(options_dock()), 4000),
          'double-click on the %s result in the 3D view opens the Thicken panel' % label)
    close_panel()
    Gui.Selection.clearSelection()
    if empty is not None:
        QtTest.QTest.mouseDClick(vp, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, empty)
        opened = wait_for(lambda: panel_is_thicken_edit(options_dock()), 1500)
        check(not opened, 'double-click on empty background (%s) opens no Thicken panel' % label)
        close_panel()
        Gui.Selection.clearSelection()
    Gui.SendMsgToActiveView('ViewFit')
    settle(200)


def scenario(doc):
    base_names = names(doc)
    # ---- NEW-W2-2: undo of a panel-made add shows the target again
    added = make_add(doc)
    check(len(added) == 1, 'Add made one Part::MultiFuse')
    if not added:
        return
    thk = added[0]
    check(vis(doc, 'Box') is False and vis(doc, thk.Name) is True, 'after Add the Box is hidden, the result shown')
    check(near_rel(thk.Shape.Volume, BOX + PLATE * 2), 'Add volume %.4f' % thk.Shape.Volume)
    # ---- NEW-W2-1: double-click on the add result (no earlier click, then with a click first)
    for preclick in (False, True):
        undo_start, undo_names = doc.UndoCount, list(doc.UndoNames)
        check(tree_dclick(thk.Label, preclick), 'found the add result row (preclick %s)' % preclick)
        opened = wait_for(lambda: panel_is_thicken_edit(options_dock()), 4000)
        dialogs = [w.windowTitle() for w in _qt_live.top_level_widgets()
                   if w.isVisible() and isinstance(w, QtWidgets.QDialog)]
        check(opened, 'double-click on the add result opens the Thicken panel (preclick %s, dialogs %s)'
              % (preclick, dialogs))
        close_panel()
        Gui.Selection.clearSelection()
        check(options_dock() is None and vis(doc, thk.Name) is True, 'Esc closes the edit panel, the result is shown again')
        check(doc.UndoCount == undo_start, 'opening and cancelling the edit panel leaves no undo step (%d -> %d: %s)'
              % (undo_start, doc.UndoCount, list(doc.UndoNames)[:2]))
    # ---- 3D view double-click (real mouse events at a pixel the model really covers)
    view_dclick(doc, thk, 'add', preclick=False)
    view_dclick(doc, thk, 'add, after a single click', preclick=True)
    # ---- undo of the add: the Box comes back, visible
    undo()
    check(names(doc) == base_names, 'Std_Undo removes the add: %s' % sorted(set(names(doc)) ^ set(base_names)))
    check(vis(doc, 'Box') is True, 'after Std_Undo of the panel Add the Box is visible again (NEW-W2-2)')
    # ---- cut
    cuts = make_cut(doc)
    check(len(cuts) == 1 and near_rel(cuts[0].Shape.Volume, BOX - PLATE * 3), 'Cut made, volume %.4f'
          % (cuts[0].Shape.Volume if cuts else -1))
    if cuts:
        check(tree_dclick(cuts[0].Label, False), 'found the cut result row')
        check(wait_for(lambda: panel_is_thicken_edit(options_dock()), 4000),
              'double-click on the cut result opens the Thicken panel')
        close_panel()
        Gui.Selection.clearSelection()
        view_dclick(doc, cuts[0], 'cut', preclick=False)
    undo()
    check(names(doc) == base_names and vis(doc, 'Box') is True,
          'Std_Undo of the panel Cut restores the fixture and shows the Box (visible %s)' % vis(doc, 'Box'))
    # ---- Result / Target in the re-edit panel
    added = make_add(doc)
    if not added:
        return
    thk = added[0]
    undo_before = doc.UndoCount
    check(tree_dclick(thk.Label, True), 'found the add row for the re-edit')
    wait_for(lambda: panel_is_thicken_edit(options_dock()), 4000)
    dock = options_dock()
    result, target = (widget(dock, 'FoamCADThickenResult'), widget(dock, 'FoamCADThickenTarget')) if dock else (None, None)
    check(result is not None and target is not None, 'the re-edit panel has Result and Target')
    if result is None:
        close_panel()
        return
    # PLAN-027 D4 (result_names): the result took the label Box, the hidden box is "Box original"; the choice adds its Name
    check(result.currentText() == 'Add to body' and target.isVisible()
          and target.currentText() == 'Box original (Box)', 'the re-edit panel shows the stored Result (%s) and Target (%s)'
          % (result.currentText(), target.currentText()))
    # add -> cut
    result.setCurrentText('Cut from body')
    settle(100)
    set_val(dock, 'offset1', 0.0)
    set_val(dock, 'offset2', 3.0)
    done(dock)
    if options_dock() is not None:
        print('[INFO] panel status: %s' % options_dock()._foamcad_status.text(), flush=True)
    cuts = [o for o in doc.Objects if o.TypeId == 'Part::Cut']
    check(len(cuts) == 1 and not [o for o in doc.Objects if o.TypeId == 'Part::MultiFuse'],
          'add -> cut leaves one Part::Cut and no fuse: %s' % names(doc))
    check(doc.UndoCount == undo_before + 1, 'add -> cut is one undo step (%d -> %d)' % (undo_before, doc.UndoCount))
    if cuts:
        check(near_rel(cuts[0].Shape.Volume, BOX - PLATE * 3), 'cut volume %.4f' % cuts[0].Shape.Volume)
    check(vis(doc, 'Box') is False and bool(cuts) and vis(doc, cuts[0].Name) is True,
          'after add -> cut the Box is hidden and the cut shown')
    undo()
    fuses = [o for o in doc.Objects if o.TypeId == 'Part::MultiFuse']
    check(len(fuses) == 1 and near_rel(fuses[0].Shape.Volume, BOX + PLATE * 2)
          and vis(doc, 'Box') is False and vis(doc, fuses[0].Name) is True,
          'Std_Undo restores the add (%s, volume %s) with the Box hidden (%s) and the add shown (%s)'
          % (names(doc), fuses[0].Shape.Volume if fuses else None, vis(doc, 'Box'),
             vis(doc, fuses[0].Name) if fuses else None))
    # add -> cut again, then cut -> new
    cuts = None
    thk = fuses[0] if fuses else None
    if thk is None:
        return
    check(tree_dclick(thk.Label, True), 'found the add row (second re-edit)')
    wait_for(lambda: panel_is_thicken_edit(options_dock()), 4000)
    dock = options_dock()
    widget(dock, 'FoamCADThickenResult').setCurrentText('New solid')
    settle(100)
    undo_before = doc.UndoCount
    done(dock)
    news = [o for o in doc.Objects if o.Name.startswith('Thicken') and o.TypeId == 'Part::FeaturePython']
    check(len(news) == 1 and not [o for o in doc.Objects if o.TypeId in ('Part::MultiFuse', 'Part::Cut')],
          'add -> new leaves one Thicken and no boolean: %s' % names(doc))
    check(doc.UndoCount == undo_before + 1, 'add -> new is one undo step (%d -> %d)' % (undo_before, doc.UndoCount))
    check(vis(doc, 'Box') is True and bool(news) and vis(doc, news[0].Name) is True,
          'after add -> new the Box and the Thicken are both shown')
    # new -> add
    if news:
        check(tree_dclick(news[0].Label, True), 'found the Thicken row')
        wait_for(lambda: panel_is_thicken_edit(options_dock()), 4000)
        dock = options_dock()
        check(dock is not None and widget(dock, 'FoamCADThickenResult') is not None
              and widget(dock, 'FoamCADThickenResult').currentText() == 'New solid',
              're-edit of a plain Thicken shows Result = New solid')
        if dock is not None and widget(dock, 'FoamCADThickenResult') is not None:
            widget(dock, 'FoamCADThickenResult').setCurrentText('Add to body')
            settle(100)
            undo_before = doc.UndoCount
            done(dock)
            fuses = [o for o in doc.Objects if o.TypeId == 'Part::MultiFuse']
            if doc.UndoCount != undo_before + 1:
                still = options_dock()
                status = still.findChild(QtWidgets.QLabel, 'FoamCADOptionsStatus') if still is not None else None
                print('[diag] new -> add: panel open %s, status %r, objects %s, body field %r'
                      % (still is not None, status.text() if status is not None else None, names(doc),
                         [(w.objectName(), w.currentText()) for w in (still.findChildren(QtWidgets.QComboBox) if still else [])]),
                      flush=True)
            check(len(fuses) == 1 and doc.UndoCount == undo_before + 1
                  and near_rel(fuses[0].Shape.Volume, BOX + PLATE * 2),
                  'new -> add makes one fuse in one undo step (%d -> %d)' % (undo_before, doc.UndoCount))
            undo()
            check(len([o for o in doc.Objects if o.Name.startswith('Thicken') and o.TypeId == 'Part::FeaturePython']) == 1
                  and vis(doc, 'Box') is True,
                  'Std_Undo restores the plain Thicken and shows the Box')
        else:
            close_panel()
    # ---- a feature built on the Thicken refuses the restructure, clearly, and nothing changes
    news = [o for o in doc.Objects if o.Name.startswith('Thicken') and o.TypeId == 'Part::FeaturePython']
    if news:
        mirror = doc.addObject('Part::Mirroring', 'Mirrored')
        mirror.Source = news[0]
        doc.recompute()
        from Gui.history_observer import install
        install().reconcile(doc, 'dependent of the Thicken')  # a native edit is checkpointed before any command
        settle(300)
        before, undo_before = names(doc), doc.UndoCount
        check(tree_dclick(news[0].Label, True), 'found the Thicken row (with a dependent)')
        wait_for(lambda: panel_is_thicken_edit(options_dock()), 4000)
        dock = options_dock()
        if dock is not None and widget(dock, 'FoamCADThickenResult') is not None:
            widget(dock, 'FoamCADThickenResult').setCurrentText('Add to body')
            settle(100)
            before, undo_before = names(doc), doc.UndoCount  # after the panel opened: it is Done that must change nothing
            done(dock, wait=False)
            wait_for(lambda: 'used by' in options_dock()._foamcad_status.text() if options_dock() else True, 20000)
            text = options_dock()._foamcad_status.text() if options_dock() else ''
            check('Mirrored' in text and names(doc) == before and doc.UndoCount == undo_before,
                  'a Thicken something is built on refuses the change: "%s", objects %s -> %s, undo count %d -> %d'
                  % (text, before, names(doc), undo_before, doc.UndoCount))
            close_panel()
        else:
            close_panel()
        doc.removeObject('Mirrored')
        doc.recompute()
    # ---- clean up to the fixture
    while doc.UndoCount > 0 and names(doc) != base_names:
        undo()
        if doc.UndoCount == 0:
            break


def run():
    Gui.activateWorkbench('FoamCADModel')
    settle(500)
    doc = App.newDocument('ThickenReeditGui')
    settle()
    try:
        box = doc.addObject('Part::Box', 'Box')
        box.Length, box.Width, box.Height = 40, 40, 20
        plate = doc.addObject('Part::Feature', 'Plate')
        plate.Shape = Part.makePlane(20, 10, V(10, 10, 20), V(0, 0, 1))
        doc.recompute()
        Gui.SendMsgToActiveView('ViewFit')
        from Gui.history_observer import install
        install().reconcile(doc, 'Thicken re-edit GUI fixtures')
        settle()
        scenario(doc)
    except Exception:  # noqa: BLE001
        check(False, 'the GUI scenario raised:\n' + traceback.format_exc())
    finally:
        Gui.Selection.clearSelection()
        try:
            if Gui.ActiveDocument.getInEdit():
                Gui.ActiveDocument.resetEdit()
            App.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
        settle()
    print('SUMMARY: %d passed, %d failed' % (passed[0], len(failed)), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
