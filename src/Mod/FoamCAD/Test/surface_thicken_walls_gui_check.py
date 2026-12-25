# SPDX-License-Identifier: LGPL-2.1-or-later
"""Surface > Thicken, Walls = Direction in the live GUI (plan SURFACE-THICKEN-PARITY-PLAN-20261013, T4).

Run with ``Distribution/gui_evidence.py --script Test/surface_thicken_walls_gui_check.py``; the
session record is the result, not the exit code.

From the ribbon on a real face pick: the Walls dropdown (Normal / Direction), the Wall Plane
Normal dropdown (X / Y / Z / Picked), the Pick Direction button taking the normal of a selected
planar face, the preview, and the committed feature (Walls / WallDirection properties, flush wall
faces, volume).
"""
import math
import time
import traceback

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtTest, QtWidgets
from job_wait import wait_idle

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


def feature(doc, name, shape):
    obj = doc.addObject('Part::Feature', name)
    obj.Shape = shape
    return obj


def overlay_bbox():
    from Gui import preview
    from pivy import coin
    current = preview._OVERLAY[0]
    if current is None or current[1].getNumChildren() < 2:
        return None
    node = current[1]
    region = Gui.ActiveDocument.ActiveView.getViewer().getSoRenderManager().getViewportRegion()
    action = coin.SoGetBoundingBoxAction(region)
    action.apply(node.getChild(node.getNumChildren() - 1))
    box = action.getBoundingBox()
    if box.isEmpty():
        return None
    return tuple(round(float(v), 4) for v in (*box.getMin().getValue(), *box.getMax().getValue()))


def wait_preview(previous=None, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        settle(100)
        b = overlay_bbox()
        if b is not None and b != previous:
            settle(100)
            return overlay_bbox()
    return overlay_bbox()


def open_panel(doc):
    window = Gui.getMainWindow()
    tabs = window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
    labels = [tabs.tabText(i) for i in range(tabs.count())]
    tabs.setCurrentIndex(labels.index('Surface'))
    settle()
    page = tabs.widget(labels.index('Surface'))
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, 'Plate', 'Face1')
    settle()
    page.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_FoamCAD_SurfaceThicken').click()
    settle(250)
    dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
    return dock if dock is not None and dock.isVisible() else None


def scenario(doc):
    dock = open_panel(doc)
    check(dock is not None, 'the Thicken panel opens from the ribbon on a Plate face pick')
    if dock is None:
        return
    walls = dock.findChild(QtWidgets.QComboBox, 'FoamCADThickenWalls')
    axis = dock.findChild(QtWidgets.QComboBox, 'FoamCADThickenWallDirection')
    pick = dock.findChild(QtWidgets.QPushButton, 'FoamCADThickenPickDirection')
    note = dock.findChild(QtWidgets.QLabel, 'FoamCADThickenWallDirectionLabel')
    check(None not in (walls, axis, pick, note), 'panel objectNames exist: Walls, WallDirection, PickDirection, Label')
    if None in (walls, axis, pick, note):
        return
    items = [walls.itemText(i) for i in range(walls.count())]
    check(items == ['Normal', 'Direction'] and walls.currentText() == 'Normal', 'Walls offers Normal / Direction, default Normal (%s)' % items)
    check(not axis.isVisibleTo(dock) and not pick.isVisibleTo(dock), 'Normal hides Wall Plane Normal and Pick Direction')
    walls.setCurrentText('Direction')
    settle(150)
    aitems = [axis.itemText(i) for i in range(axis.count())]
    check(axis.isVisibleTo(dock) and pick.isVisibleTo(dock), 'Direction shows Wall Plane Normal and Pick Direction (%s)' % aitems)
    dock._foamcad_fields['offset1'][0].setValue(3.0)
    dock._foamcad_fields['offset2'][0].setValue(2.0)
    settle(100)
    # Pick Direction with nothing usable selected
    Gui.Selection.clearSelection()
    pick.click()
    settle(100)
    check('Select' in note.text(), 'Pick Direction without a pick asks for one ("%s")' % note.text())
    # Pick Direction on a tilted planar face (normal (0,1,1)/sqrt2)
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, 'Ref', 'Face1')
    settle()
    before = overlay_bbox()
    pick.click()
    settle(200)
    check(axis.currentText() == 'Picked' and '0.7071' in note.text(), 'Pick Direction -> Picked, read-out "%s"' % note.text())
    box = wait_preview(before)
    check(box is not None, 'a preview is shown for the picked direction (bbox %s)' % (box,))
    # the walls cut: a flush plane at y=0 and at y=10/sqrt2 leave z-extent from the tilted cut
    dock._foamcad_apply_button.click()
    wait_idle(120.0)  # the commit runs in a worker
    settle(700)
    thk = [o for o in doc.Objects if o.Name not in ('Plate', 'Ref') and hasattr(o, 'Walls')]
    check(len(thk) == 1, 'Done commits one Thicken feature (%s)' % [o.Name for o in doc.Objects])
    if not thk:
        return
    obj = thk[0]
    d = V(0, 1, 1).normalize()
    check(obj.Walls == 'direction' and (obj.WallDirection - d).Length < 1e-4, 'Walls=%s WallDirection=%s' % (obj.Walls, tuple(obj.WallDirection)))
    s = obj.Shape
    check(s.isValid() and len(s.Solids) == 1, 'the committed shape is one valid solid')
    check(abs(s.Volume - 20 * 10 * 5.0) <= 20 * 10 * 5.0 * 1e-3, 'volume %.3f vs %.1f' % (s.Volume, 20 * 10 * 5.0))
    flush = [f for f in s.Faces if f.Surface.TypeId == 'Part::GeomPlane' and abs(f.Surface.Axis.dot(d)) > 1 - 1e-6
             and max(abs(d.dot(v.Point) - d.dot(f.Vertexes[0].Point)) for v in f.Vertexes) < 1e-6]
    check(len(flush) >= 2, 'wall faces lie in planes perpendicular to the direction (%d planar faces)' % len(flush))


def run():
    Gui.activateWorkbench('FoamCADModel')
    settle(500)
    doc = App.newDocument('ThickenWallsGui')
    settle()
    try:
        feature(doc, 'Plate', Part.makePlane(20, 10))
        tilted = Part.makePlane(10, 10, V(40, 0, 0), V(0, 1, 1))
        feature(doc, 'Ref', tilted)
        doc.recompute()
        Gui.SendMsgToActiveView('ViewFit')
        from Gui.history_observer import install
        install().reconcile(doc, 'Thicken walls GUI fixtures')
        settle()
        scenario(doc)
    except Exception:  # noqa: BLE001
        check(False, 'the GUI scenario raised:\n' + traceback.format_exc())
    finally:
        Gui.Selection.clearSelection()
        try:
            App.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
        settle()
    print('SUMMARY: %d passed, %d failed' % (passed[0], len(failed)), flush=True)
    for label in failed:
        print('  - ' + label, flush=True)


run()
