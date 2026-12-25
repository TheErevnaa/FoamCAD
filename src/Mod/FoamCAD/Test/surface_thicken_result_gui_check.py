# SPDX-License-Identifier: LGPL-2.1-or-later
"""Surface > Thicken, Result new / add / cut, in the live GUI (plan SURFACE-THICKEN-PARITY-PLAN-20261013, T5).

Run with ``Distribution/gui_evidence.py --script Test/surface_thicken_result_gui_check.py``; the session
record is the result, not the exit code.

A 40 x 40 x 20 box and a 20 x 10 plane on its top face (z = 20). From the ribbon on a real face pick:
the Result and Target body fields exist (objectNames FoamCADThickenResult / FoamCADThickenTarget), the Target
row follows Result; Add to body commits one feature (Part::MultiFuse) and one undo step with the analytic
volume; Cut from body likewise; Esc leaves nothing; a real double-click on the result in the tree re-opens
the Thicken panel on the hidden tool, Done commits one undo step and the result follows; Std_Undo removes it.

Fix round 3 adds a freeform scenario: the open 45-face airliner fuselage thickened by 1 mm and added to / cut from a
box through the tube, both from the panel; the volume the skin has inside the box is the same by Add and by Cut.
"""
import time
import traceback
from pathlib import Path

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


def visible(dock):
    try:
        return dock.isVisible()
    except RuntimeError:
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
    settle(300)
    return options_dock()


def widget(dock, name):
    return dock.findChild(QtWidgets.QWidget, name)


def set_val(dock, name, value):
    dock._foamcad_fields[name][0].setValue(value)
    settle(100)


def done(dock):
    dock._foamcad_apply_button.click()
    settle(1200)


def end_tool():
    """Leave the tool as the user's Esc does. D9 (owner, 2026-11-19): every tool stays open after Done ("Keep tool
    open" starts ticked) and an armed tool waits for the next pick, so a scenario step ends it explicitly."""
    dock = options_dock()
    if dock is not None:
        dock._foamcad_close()
        settle(300)
    from Gui import toolmode
    toolmode.disarm('check')
    settle(300)


def vol(doc, name):
    obj = doc.getObject(name)
    return obj.Shape.Volume if obj is not None else None


def near_rel(a, b, rel=1e-3):
    return a is not None and abs(a - b) <= rel * b


def tree_double_click(label):
    """A real double-click on the object's row of the stock tree (selection first, as a user's first click)."""
    for tree in Gui.getMainWindow().findChildren(QtWidgets.QTreeWidget):
        if not tree.metaObject().className().startswith('Gui::'):
            continue
        for item in tree.findItems(label, QtCore.Qt.MatchRecursive | QtCore.Qt.MatchExactly):
            tree.scrollToItem(item)
            settle()
            pos = tree.visualItemRect(item).center()
            vp = tree.viewport()
            for kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease):
                QtWidgets.QApplication.sendEvent(vp, QtGui.QMouseEvent(
                    kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)), QtCore.Qt.LeftButton,
                    QtCore.Qt.LeftButton, QtCore.Qt.NoModifier))
            settle(100)
            QtWidgets.QApplication.sendEvent(vp, QtGui.QMouseEvent(
                QtCore.QEvent.MouseButtonDblClick, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier))
            settle(800)
            return True
    return False


def scenario(doc):
    top = ('Plate', 'Face1')
    # ---- the fields
    dock = open_panel(doc, [top])
    check(dock is not None, 'the Thicken panel opens from the ribbon on a face pick')
    if dock is None:
        return
    result, target = widget(dock, 'FoamCADThickenResult'), widget(dock, 'FoamCADThickenTarget')
    check(result is not None and target is not None, 'objectNames FoamCADThickenResult / FoamCADThickenTarget exist')
    choices = [result.itemText(i) for i in range(result.count())]
    check(choices == ['New solid', 'Add to body', 'Cut from body'], 'Result choices %s' % (choices,))
    check(result.currentText() == 'New solid' and not target.isVisible(), 'default New solid, Target row hidden')
    targets = [target.itemText(i) for i in range(target.count())]
    check(targets == ['Box'], 'Target lists the visible solids except the picked object: %s' % (targets,))
    result.setCurrentText('Add to body')
    settle(100)
    check(target.isVisible(), 'Add to body shows the Target row')
    # ---- Esc leaves nothing
    names0 = sorted(o.Name for o in doc.Objects)
    undo0 = doc.UndoCount
    QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
    settle(300)
    if visible(dock):
        QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
        settle(300)
    check(not visible(dock) and sorted(o.Name for o in doc.Objects) == names0 and doc.UndoCount == undo0,
          'Esc leaves no object and no undo step')
    # ---- Add to body
    dock = open_panel(doc, [top])
    widget(dock, 'FoamCADThickenResult').setCurrentText('Add to body')
    settle(100)
    set_val(dock, 'offset1', 2.0)
    done(dock)
    added = [o for o in doc.Objects if o.TypeId == 'Part::MultiFuse']
    check(len(added) == 1 and doc.UndoCount == undo0 + 1, 'Add commits one Part::MultiFuse and one undo step (%d -> %d)'
          % (undo0, doc.UndoCount))
    if not added:
        return
    thk = added[0]
    check(near_rel(thk.Shape.Volume, BOX + PLATE * 2.0), 'Add volume %.4f vs %.4f' % (thk.Shape.Volume, BOX + PLATE * 2.0))
    tool = [o for o in doc.Objects if o.Name.endswith('_Thicken')]
    check(len(tool) == 1 and not tool[0].Visibility and thk.Visibility and not doc.getObject('Box').Visibility,
          'the tool and the Box are hidden, the result is visible')
    # ---- double-click the result in the tree: the Thicken panel on the hidden tool
    undo1 = doc.UndoCount
    check(tree_double_click(thk.Label), 'found the result row in the stock tree')
    dock = options_dock()
    check(dock is not None and widget(dock, 'FoamCADThickenOffset1') is not None,
          'double-click on the result opens the Thicken panel')
    if dock is not None:
        check(widget(dock, 'FoamCADThickenResult') is not None and widget(dock, 'FoamCADThickenTarget') is not None
              and widget(dock, 'FoamCADThickenResult').currentText() == 'Add to body',
              'the edit panel shows the stored Result and Target (changing them is surface_thicken_reedit_gui_check)')
        check(abs(dock._foamcad_fields['offset1'][0].value() - 2.0) < 1e-6, 'the panel shows the stored First Offset 2')
        set_val(dock, 'offset1', 4.0)
        done(dock)
        kept = options_dock()
        print('[INFO] edit Done: a tool open after it: %s (%s); result visible while it is: %s'
              % (kept is not None, kept.windowTitle() if kept is not None else None, thk.Visibility), flush=True)
        end_tool()  # D9 keeps the edit open after Done; the result shows again once it is closed
        check(doc.UndoCount == undo1 + 1 and near_rel(thk.Shape.Volume, BOX + PLATE * 4.0)
              and thk.Visibility and not tool[0].Visibility,
              'edit Done: one undo step (%d -> %d), result volume %.4f vs %.4f; once the tool is closed the result is visible, the tool hidden'
              % (undo1, doc.UndoCount, thk.Shape.Volume, BOX + PLATE * 4.0))
    # ---- Std_Undo removes the Add (the edit, then the creation)
    Gui.runCommand('Std_Undo')
    settle(300)
    Gui.runCommand('Std_Undo')
    settle(300)
    check(sorted(o.Name for o in doc.Objects) == names0, 'two Std_Undo steps return to the fixture: %s'
          % sorted(set(o.Name for o in doc.Objects) ^ set(names0)))
    # ---- Cut from body
    dock = open_panel(doc, [top])
    widget(dock, 'FoamCADThickenResult').setCurrentText('Cut from body')
    settle(100)
    set_val(dock, 'offset1', 0.0)
    set_val(dock, 'offset2', 3.0)
    undo2 = doc.UndoCount
    done(dock)
    cuts = [o for o in doc.Objects if o.TypeId == 'Part::Cut']
    check(len(cuts) == 1 and doc.UndoCount == undo2 + 1, 'Cut commits one Part::Cut and one undo step')
    if cuts:
        check(near_rel(cuts[0].Shape.Volume, BOX - PLATE * 3.0), 'Cut volume %.4f vs %.4f'
              % (cuts[0].Shape.Volume, BOX - PLATE * 3.0))
        Gui.runCommand('Std_Undo')
        settle(300)
        check(sorted(o.Name for o in doc.Objects) == names0, 'Std_Undo removes the Cut and its tool')
    # ---- Cut with no overlap is refused, nothing is left
    doc.getObject('Plate').Placement = App.Placement(V(0, 0, 30), App.Rotation())
    doc.recompute()
    dock = open_panel(doc, [top])
    widget(dock, 'FoamCADThickenResult').setCurrentText('Cut from body')
    settle(100)
    undo3 = doc.UndoCount
    done(dock)
    check(doc.UndoCount == undo3 and sorted(o.Name for o in doc.Objects) == names0,
          'Cut that overlaps nothing leaves no object and no undo step')
    dock = options_dock()
    if dock is not None:
        QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
        settle(300)


def body_scenario(doc):
    """T5 (d): a PartDesign::Body is listed as a Target; Add commits one Part::MultiFuse, one undo step."""
    import Sketcher
    doc.getObject('Plate').Placement = App.Placement()  # the no-overlap case above moved it
    box = doc.getObject('Box')
    box.Visibility = False
    body = doc.addObject('PartDesign::Body', 'Body')
    sketch = body.newObject('Sketcher::SketchObject', 'Sketch')
    sketch.AttachmentSupport = (body.Origin.OriginFeatures[3], [''])
    sketch.MapMode = 'FlatFace'
    pts = [V(0, 0, 0), V(40, 0, 0), V(40, 40, 0), V(0, 40, 0)]
    for i in range(4):
        sketch.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
    for i in range(4):
        sketch.addConstraint(Sketcher.Constraint('Coincident', i, 2, (i + 1) % 4, 1))
    pad = body.newObject('PartDesign::Pad', 'Pad')
    pad.Profile = sketch
    pad.Length = 20
    doc.recompute()
    body.Visibility = True
    settle(300)
    names0 = sorted(o.Name for o in doc.Objects)
    undo0 = doc.UndoCount
    dock = open_panel(doc, [('Plate', 'Face1')])
    check(dock is not None, 'body: the Thicken panel opens')
    if dock is None:
        return
    result, target = widget(dock, 'FoamCADThickenResult'), widget(dock, 'FoamCADThickenTarget')
    targets = [target.itemText(i) for i in range(target.count())]
    check(any('Body' in t for t in targets), 'body: Target lists the PartDesign Body: %s' % (targets,))
    result.setCurrentText('Add to body')
    settle(100)
    target.setCurrentText([t for t in targets if 'Body' in t][0])
    set_val(dock, 'offset1', 2.0)
    done(dock)
    added = [o for o in doc.Objects if o.TypeId == 'Part::MultiFuse']
    check(len(added) == 1 and doc.UndoCount == undo0 + 1,
          'body: Add commits one Part::MultiFuse and one undo step (%d -> %d)' % (undo0, doc.UndoCount))
    if added:
        check(near_rel(added[0].Shape.Volume, BOX + PLATE * 2.0) and added[0].Shape.isValid(),
              'body: Add volume %.4f vs %.4f' % (added[0].Shape.Volume, BOX + PLATE * 2.0))
        Gui.runCommand('Std_Undo')
        settle(300)
    check(sorted(o.Name for o in doc.Objects) == names0, 'body: undo returns to the fixture')


def wait_for(predicate, seconds=240):
    """Pump the event loop until predicate() is true; the 45-face skin takes about 15 s to build."""
    waited = 0
    while waited < seconds * 1000:
        if predicate():
            return True
        settle(500)
        waited += 500
    return predicate()


def airliner_faces():
    """The open fuselage of the airliner benchmark (the tube without its planar tail cap), or None when absent."""
    here = Path(__file__).resolve()
    rel = Path('Plan') / 'artifacts' / 'airliner-benchmark-20260930' / 'output' / 'FoamCAD_Airliner_Benchmark.FCStd'
    path = next((root / rel for root in list(here.parents) + [Path('N:/FoamCAD')] if (root / rel).is_file()), None)
    if path is None:
        return None
    import shutil
    import tempfile
    tmp = Path(tempfile.mkdtemp(prefix='thk_gui_'))
    src = App.openDocument(str(shutil.copy(path, tmp / path.name)))
    try:
        fus = src.getObject('Fuselage').Shape.copy()
    finally:
        App.closeDocument(src.Name)
    cap = next(i for i, f in enumerate(fus.Faces) if f.Surface.TypeId == 'Part::GeomPlane' and f.normalAt(0, 0).x < -0.999)
    return [f for i, f in enumerate(fus.Faces) if i != cap]


def freeform_scenario(doc, faces):
    """T5 (e): the thickened airliner skin (offset B-splines) added to / cut from a box through the tube, from the panel."""
    from foamcad.cad import surface_utils as su
    from foamcad.cad.thicken_robust import reliable_volume
    for o in doc.Objects:
        o.Visibility = False
    skin = doc.addObject('Part::Feature', 'Skin')
    skin.Shape = Part.Compound(faces)
    bb = skin.Shape.BoundBox
    cap = Part.makeBox(bb.XLength * 0.2, bb.YLength + 40, bb.ZLength * 0.5 + 30,
                       V(bb.XMin + bb.XLength * 0.4, bb.YMin - 20, bb.ZMin + bb.ZLength * 0.5))
    tgt = doc.addObject('Part::Feature', 'Tgt')
    tgt.Shape = cap
    doc.recompute()
    skin.Visibility = tgt.Visibility = True
    settle(300)
    names0 = sorted(o.Name for o in doc.Objects)
    undo0 = doc.UndoCount
    picks = [('Skin', 'Face%d' % (i + 1)) for i in range(len(faces))]
    volumes = {}
    for label, kind, typ in (('Add to body', 'add', 'Part::MultiFuse'), ('Cut from body', 'cut', 'Part::Cut')):
        dock = open_panel(doc, picks)
        check(dock is not None, 'freeform %s: the Thicken panel opens on the 45 fuselage faces' % kind)
        if dock is None:
            return
        result, target = widget(dock, 'FoamCADThickenResult'), widget(dock, 'FoamCADThickenTarget')
        result.setCurrentText(label)
        settle(100)
        targets = [target.itemText(i) for i in range(target.count())]
        check(any('Tgt' in t for t in targets), 'freeform %s: Target lists the box: %s' % (kind, targets))
        target.setCurrentText([t for t in targets if 'Tgt' in t][0])
        set_val(dock, 'offset1', 1.0)
        set_val(dock, 'offset2', 0.0)
        done(dock)
        ok = wait_for(lambda: len([o for o in doc.Objects if o.TypeId == typ]) == 1)
        check(ok and doc.UndoCount == undo0 + 1, 'freeform %s: one %s and one undo step (%d -> %d)'
              % (kind, typ, undo0, doc.UndoCount))
        if ok:
            shape = [o for o in doc.Objects if o.TypeId == typ][0].Shape
            check(shape.isValid() and len(shape.Solids) >= 1, 'freeform %s: valid result (solids %d)' % (kind, len(shape.Solids)))
            volumes[kind] = reliable_volume(shape)[0]   # Shape.Volume is 0.3 % off on offset B-splines (BUG-312)
        Gui.runCommand('Std_Undo')
        settle(500)
        check(sorted(o.Name for o in doc.Objects) == names0, 'freeform %s: undo returns to the fixture' % kind)
    if len(volumes) == 2:
        uniform, _ = su.thicken(faces, 1.0, 0.0, 0.01, False)
        inside_add = cap.Volume + reliable_volume(uniform)[0] - volumes['add']
        inside_cut = cap.Volume - volumes['cut']
        check(inside_cut > 0 and abs(inside_add - inside_cut) <= 5e-3 * inside_cut,
              'freeform: the skin inside the box by Add %.3f and by Cut %.3f agree within 0.5 %%' % (inside_add, inside_cut))


def run():
    Gui.activateWorkbench('FoamCADModel')
    settle(500)
    fuselage = airliner_faces()
    check(fuselage is not None, 'the airliner benchmark model is there for the freeform scenario (BUG-4452)')
    doc = App.newDocument('ThickenResultGui')
    settle()
    try:
        box = doc.addObject('Part::Box', 'Box')
        box.Length, box.Width, box.Height = 40, 40, 20
        plate = doc.addObject('Part::Feature', 'Plate')
        plate.Shape = Part.makePlane(20, 10, V(10, 10, 20), V(0, 0, 1))
        doc.recompute()
        Gui.SendMsgToActiveView('ViewFit')
        from Gui.history_observer import install
        install().reconcile(doc, 'Thicken result GUI fixtures')
        settle()
        scenario(doc)
        body_scenario(doc)
        if fuselage is not None:
            freeform_scenario(doc, fuselage)
        else:
            check(False, 'freeform: the airliner benchmark model is missing')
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
