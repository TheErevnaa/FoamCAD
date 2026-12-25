# SPDX-License-Identifier: LGPL-2.1-or-later
"""Surface > Thicken, per-face offsets, in the live GUI (plan SURFACE-THICKEN-PARITY-PLAN-20261013, T6).

Run with ``Distribution/gui_evidence.py --script Test/surface_thicken_faces_gui_check.py``; the session
record is the result, not the exit code.

Two 10 x 10 faces side by side (one Part::Feature, 20 x 10). From the ribbon on the two real face picks:
the faces table (objectName FoamCADThickenFaces) lists both faces with First / Second columns that follow the
panel's offsets; typing 4 in the second row's First cell and Done commits one feature and one undo step with
the analytic volume 600 and the far skin of each face at its own offset; a real double-click on the result
re-opens the panel with the stored row, one more edit is one undo step; Esc leaves nothing.

Fix round 3 adds, driven the same way: a convex box corner whose three faces reach 2 / 3 / 1 mm (the analytic corner
volume, each face's far skin at its own offset), and the 45-face open airliner fuselage with three faces at their own
offsets (a freeform skin of offset B-splines: one feature, one undo step, valid single solid, the changed faces' skins
where the table put them).
"""
import json
import math
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets

V = App.Vector
failed, passed = [], [0]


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
    dock = options_dock()
    walls = dock.findChild(QtWidgets.QComboBox, 'FoamCADThickenWalls') if dock is not None else None
    if walls is not None and walls.currentText() != 'Normal':
        # BUG-3178: the panel remembers its options (2C.5); the walls scenario leaves Walls = Direction, which the
        # corner and the fuselage refuse. Each scenario starts from Walls = Normal, as a person would set it back
        walls.setCurrentText('Normal')
        settle(300)
    return dock


def widget(dock, name):
    return dock.findChild(QtWidgets.QWidget, name)


def set_val(dock, name, value):
    dock._foamcad_fields[name][0].setValue(value)
    settle(100)


def done(dock):
    dock._foamcad_apply_button.click()
    settle(300)
    from job_wait import wait_idle  # BUG-3178: the routed Thicken commits after the click; wait for it, not 1.2 s
    wait_idle()
    settle(300)


def vol(doc, name):
    obj = doc.getObject(name)
    return obj.Shape.Volume if obj is not None else None


def near_rel(a, b, rel=1e-3):
    return a is not None and abs(a - b) <= rel * b


def cell(table, row, column, text):
    table.item(row, column).setText(text)
    settle(300)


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


def thickens(doc):
    return [o for o in doc.Objects if 'FaceOffsets' in o.PropertiesList]


def scenario(doc):
    picks = [('Strip', 'Face1'), ('Strip', 'Face2')]
    dock = open_panel(doc, picks)
    check(dock is not None, 'the Thicken panel opens from the ribbon on two face picks')
    if dock is None:
        return
    table = widget(dock, 'FoamCADThickenFaces')
    check(table is not None, 'objectName FoamCADThickenFaces exists')
    if table is None:
        return
    heads = [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())]
    check(table.rowCount() == 2 and heads == ['Face', 'First (mm)', 'Second (mm)'], 'table 2 rows, columns %s' % (heads,))
    check([table.item(i, 0).text() for i in range(2)] == ['Strip.Face1', 'Strip.Face2'], 'rows are the picked faces')
    names0 = sorted(o.Name for o in doc.Objects)
    undo0 = doc.UndoCount
    set_val(dock, 'offset1', 2.0)
    check([table.item(i, 1).text() for i in range(2)] == ['2', '2'], 'rows follow First Offset 2')
    # ---- Esc leaves nothing
    cell(table, 1, 1, '4')
    QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
    settle(300)
    if visible(dock):
        QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
        settle(300)
    check(not visible(dock) and sorted(o.Name for o in doc.Objects) == names0 and doc.UndoCount == undo0,
          'Esc leaves no object and no undo step')
    # ---- 2 mm / 4 mm
    dock = open_panel(doc, picks)
    table = widget(dock, 'FoamCADThickenFaces')
    set_val(dock, 'offset1', 2.0)
    cell(table, 1, 1, '4')
    check(table.item(0, 1).text() == '2' and table.item(1, 1).text() == '4', 'row 2 holds 4, row 1 still follows 2')
    done(dock)
    made = thickens(doc)
    check(len(made) == 1 and doc.UndoCount == undo0 + 1, 'Done commits one feature and one undo step (%d -> %d)'
          % (undo0, doc.UndoCount))
    if not made:
        return
    thk = made[0]
    check(json.loads(thk.FaceOffsets) == {'Strip.Face2': [4.0, 0.0]}, 'FaceOffsets %s' % thk.FaceOffsets)
    check(near_rel(thk.Shape.Volume, 600.0), 'volume %.4f vs 600' % thk.Shape.Volume)
    s = thk.Shape
    skin = (s.isInside(V(5, 5, 1.99), 1e-6, True), not s.isInside(V(5, 5, 2.05), 1e-6, True),
            s.isInside(V(15, 5, 3.99), 1e-6, True), not s.isInside(V(15, 5, 4.05), 1e-6, True))
    check(all(skin), 'far skin per face: 2 mm over face 1, 4 mm over face 2 %s' % (skin,))
    # ---- re-edit: the table shows the stored row; one more edit is one undo step
    undo1 = doc.UndoCount
    Gui.ActiveDocument.setEdit(thk.Name, 0)   # what the tree's double-click does (BUG-294)
    settle(700)
    dock = options_dock()
    table = widget(dock, 'FoamCADThickenFaces') if dock is not None else None
    check(table is not None and table.item(1, 1).text() == '4' and table.item(0, 1).text() == '2',
          'the re-edit panel shows the stored per-face offsets')
    if table is not None:
        cell(table, 0, 1, '3')
        done(dock)
        check(doc.UndoCount == undo1 + 1 and json.loads(thk.FaceOffsets) == {'Strip.Face1': [3.0, 0.0],
              'Strip.Face2': [4.0, 0.0]} and near_rel(thk.Shape.Volume, 700.0),
              're-edit: one undo step (%d -> %d), FaceOffsets %s, volume %.4f vs 700'
              % (undo1, doc.UndoCount, thk.FaceOffsets, thk.Shape.Volume))
    Gui.runCommand('Std_Undo')
    settle(300)
    Gui.runCommand('Std_Undo')
    settle(300)
    check(sorted(o.Name for o in doc.Objects) == names0, 'two Std_Undo steps return to the fixture')


def walls_scenario(doc):
    """T6 (c): Walls = Direction with a per-face override is accepted in the panel and commits one undo step."""
    picks = [('Strip', 'Face1'), ('Strip', 'Face2')]
    names0 = sorted(o.Name for o in doc.Objects)
    undo0 = doc.UndoCount
    dock = open_panel(doc, picks)
    check(dock is not None, 'walls: the Thicken panel opens on two face picks')
    if dock is None:
        return
    table = widget(dock, 'FoamCADThickenFaces')
    walls = dock.findChild(QtWidgets.QComboBox, 'FoamCADThickenWalls')
    axis = dock.findChild(QtWidgets.QComboBox, 'FoamCADThickenWallDirection')
    check(table is not None and walls is not None and axis is not None, 'walls: table, Walls and Wall Plane Normal exist')
    if table is None or walls is None or axis is None:
        return
    set_val(dock, 'offset1', 2.0)
    walls.setCurrentText('Direction')
    axis.setCurrentText('Y')
    settle(200)
    cell(table, 1, 1, '4')
    done(dock)
    made = [o for o in thickens(doc) if getattr(o, 'Walls', '') == 'direction']
    check(len(made) == 1 and doc.UndoCount == undo0 + 1,
          'walls: Direction plus a face override commits one feature, one undo step (%d -> %d)' % (undo0, doc.UndoCount))
    if made:
        thk = made[0]
        check(json.loads(thk.FaceOffsets) == {'Strip.Face2': [4.0, 0.0]}, 'walls: FaceOffsets %s' % thk.FaceOffsets)
        check(near_rel(thk.Shape.Volume, 600.0) and thk.Shape.isValid(),
              'walls: volume %.4f vs 600, valid %s' % (thk.Shape.Volume, thk.Shape.isValid()))
        Gui.runCommand('Std_Undo')
        settle(300)
    check(sorted(o.Name for o in doc.Objects) == names0, 'walls: undo returns to the fixture')


def corner_scenario(doc):
    """T6 (a): a convex corner whose faces reach 2 / 3 / 1 mm is built from the table (it was refused)."""
    picks = [('Corner', 'Face1'), ('Corner', 'Face2'), ('Corner', 'Face3')]
    names0 = sorted(o.Name for o in doc.Objects)
    undo0 = doc.UndoCount
    dock = open_panel(doc, picks)
    check(dock is not None, 'corner: the Thicken panel opens on three face picks')
    if dock is None:
        return
    table = widget(dock, 'FoamCADThickenFaces')
    check(table is not None and table.rowCount() == 3, 'corner: the table has 3 rows')
    if table is None or table.rowCount() != 3:
        return
    set_val(dock, 'offset1', 2.0)
    cell(table, 1, 1, '3')
    cell(table, 2, 1, '1')
    check([table.item(i, 1).text() for i in range(3)] == ['2', '3', '1'], 'corner: rows hold 2 / 3 / 1')
    done(dock)
    made = thickens(doc)
    check(len(made) == 1 and doc.UndoCount == undo0 + 1, 'corner: Done commits one feature and one undo step (%d -> %d)'
          % (undo0, doc.UndoCount))
    if made:
        thk = made[0]
        b = (2.0, 3.0, 1.0)
        want = 400.0 * sum(b) + 20.0 * math.pi / 4.0 * sum(x * x for x in b) + math.pi / 18.0 * sum(x ** 3 for x in b)
        check(thk.Shape.isValid() and len(thk.Shape.Solids) == 1 and near_rel(thk.Shape.Volume, want, 1e-4),
              'corner: one valid solid, volume %.4f vs analytic %.4f' % (thk.Shape.Volume, want))
        probes = []
        for k, f in enumerate(doc.getObject('Corner').Shape.Faces):
            c = f.CenterOfMass
            n = f.normalAt(*f.Surface.parameter(c))
            probes += [thk.Shape.isInside(c + n * (b[k] - 0.05), 1e-6, True),
                       not thk.Shape.isInside(c + n * (b[k] + 0.05), 1e-6, True)]
        check(all(probes), "corner: each face's far skin sits at its own offset %s" % (probes,))
        Gui.runCommand('Std_Undo')
        settle(300)
    check(sorted(o.Name for o in doc.Objects) == names0, 'corner: undo returns to the fixture')


def freeform_scenario(doc, faces):
    """Freeform skin: the open airliner fuselage (45 faces of B-splines) with three faces at their own offsets."""
    names0 = sorted(o.Name for o in doc.Objects)
    undo0 = doc.UndoCount
    skin = doc.getObject('Skin')
    picks = [('Skin', 'Face%d' % (i + 1)) for i in range(len(faces))]
    dock = open_panel(doc, picks)
    check(dock is not None, 'freeform: the Thicken panel opens on the 45 fuselage faces')
    if dock is None:
        return
    table = widget(dock, 'FoamCADThickenFaces')
    rows = table.rowCount() if table is not None else None
    check(rows == 45, 'freeform: the table lists 45 faces (%s)' % (rows,))
    if rows != 45:
        return
    set_val(dock, 'offset1', 1.0)
    cell(table, 0, 1, '2')
    cell(table, 21, 1, '0.5')
    cell(table, 21, 2, '0.5')
    cell(table, 44, 1, '1.5')
    cell(table, 44, 2, '0.5')
    done(dock)
    ok = wait_for(lambda: len(thickens(doc)) == 1)
    check(ok and doc.UndoCount == undo0 + 1, 'freeform: Done commits one feature and one undo step (%d -> %d)'
          % (undo0, doc.UndoCount))
    if ok:
        thk = thickens(doc)[0]
        offsets = json.loads(thk.FaceOffsets)
        check(offsets == {'Skin.Face1': [2.0, 0.0], 'Skin.Face22': [0.5, 0.5], 'Skin.Face45': [1.5, 0.5]},
              'freeform: FaceOffsets %s' % (offsets,))
        shape = thk.Shape
        check(shape.isValid() and len(shape.Solids) == 1,
              'freeform: one valid solid (valid %s, solids %d)' % (shape.isValid(), len(shape.Solids)))
        from foamcad.cad import surface_utils as su
        from foamcad.cad.thicken_robust import reliable_volume
        uniform, _ = su.thicken(faces, 1.0, 0.0, 0.01, False)
        ratio = reliable_volume(shape)[0] / reliable_volume(uniform)[0]
        check(ratio > 1.05, 'freeform: three faces reach further than the default, volume x%.4f of the uniform skin' % ratio)
        probes = []
        for k, a, b in ((0, 1.7, 2.3), (21, 0.3, 0.7), (44, 1.2, 1.8)):  # inside at a, outside at b, along the normal
            f = skin.Shape.Faces[k]
            u, v = f.Surface.parameter(f.CenterOfMass)
            p, n = f.valueAt(u, v), f.normalAt(u, v)
            probes += [('face %d +%.1f in' % (k + 1, a), shape.isInside(p + n * a, 1e-6, True)),
                       ('face %d +%.1f out' % (k + 1, b), not shape.isInside(p + n * b, 1e-6, True))]
        check(all(x for _, x in probes), "freeform: the changed faces' skins sit where the table put them %s" % (probes,))
        Gui.runCommand('Std_Undo')
        settle(500)
    check(sorted(o.Name for o in doc.Objects) == names0, 'freeform: undo returns to the fixture')


def run():
    Gui.activateWorkbench('FoamCADModel')
    settle(500)
    fuselage = airliner_faces()
    check(fuselage is not None, 'the airliner benchmark model is there for the freeform scenario (BUG-4452)')
    doc = App.newDocument('ThickenFacesGui')
    settle()
    try:
        shell = Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(20, 0, 0)]).extrude(V(0, 10, 0))
        faces = sorted(shell.Faces, key=lambda f: f.CenterOfMass.x)
        strip = doc.addObject('Part::Feature', 'Strip')
        strip.Shape = Part.Compound([f if f.normalAt(*f.Surface.parameter(f.CenterOfMass)).z > 0 else f.reversed()
                                     for f in faces])
        corner = doc.addObject('Part::Feature', 'Corner')
        out = []
        for f in [f for f in Part.makeBox(20, 20, 20).Faces
                  if f.BoundBox.XMin == 0.0 and f.BoundBox.YMin == 0.0 and f.BoundBox.ZMin == 0.0]:
            n = f.normalAt(*f.Surface.parameter(f.CenterOfMass))   # normals out of the cube, ordered x, y, z
            out.append(f if n.dot(f.CenterOfMass - V(10, 10, 10)) > 0 else f.reversed())
        corner.Shape = Part.Compound(sorted(out, key=lambda f: max(range(3), key=lambda i: abs(
            f.normalAt(*f.Surface.parameter(f.CenterOfMass))[i]))))
        if fuselage is not None:
            doc.addObject('Part::Feature', 'Skin').Shape = Part.Compound(fuselage)
        doc.recompute()
        Gui.SendMsgToActiveView('ViewFit')
        from Gui.history_observer import install
        install().reconcile(doc, 'Thicken faces GUI fixtures')
        settle()
        scenario(doc)
        walls_scenario(doc)
        corner_scenario(doc)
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
