# SPDX-License-Identifier: LGPL-2.1-or-later
"""Surface > Thicken of a convex box corner away from the box, in the live GUI (BUG-330).

Run with ``Distribution/gui_evidence.py --script Test/thicken_corner_gui_check.py``; the session record is the
result, not the exit code.

Three faces of a 10 mm cube that meet at one vertex are picked on the model, the Thicken panel is opened from the
ribbon, First Offset s is typed (s = 5 and 1000 mm), the preview is read from the 3D overlay and Done commits.  Judged
against the analytic corner volume V = 3 a^2 s + 3 (pi/4) s^2 a + (pi/6) s^3 (three slabs, three quarter cylinders,
one eighth sphere), the exact offset skin by point probes just inside / outside it, and one undo step.  Run on a box
whose face normals point out (s along the normal) and on one whose normals point in (Reverse Direction).
"""
import math
import time
import traceback

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtTest, QtWidgets

V = App.Vector
A = 10.0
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


def wait_until(condition, timeout=120.0, step=100):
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


def overlay_bbox():
    from Gui import preview
    from pivy import coin
    current = preview._OVERLAY[0]
    if current is None:
        return None
    node = current[1]
    if node.getNumChildren() < 2:
        return None
    region = Gui.ActiveDocument.ActiveView.getViewer().getSoRenderManager().getViewportRegion()
    action = coin.SoGetBoundingBoxAction(region)
    action.apply(node.getChild(node.getNumChildren() - 1))
    box = action.getBoundingBox()
    if box.isEmpty():
        return None
    lo, hi = box.getMin().getValue(), box.getMax().getValue()
    return tuple(float(v) for v in (*lo, *hi))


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
    settle(250)
    dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
    return dock if dock is not None and dock.isVisible() else None


def corner_volume(s):
    return 3 * A * A * s + 3 * math.pi / 4 * s * s * A + math.pi / 6 * s ** 3


def probes(s, o):
    r2, r3 = math.sqrt(2.0), math.sqrt(3.0)
    pts = [(V(-s, A / 2, A / 2), V(-1, 0, 0)), (V(A / 2, -s, A / 2), V(0, -1, 0)), (V(A / 2, A / 2, -s), V(0, 0, -1)),
            (V(-s / r2, -s / r2, A / 2), V(-1, -1, 0)), (V(-s / r2, A / 2, -s / r2), V(-1, 0, -1)),
            (V(A / 2, -s / r2, -s / r2), V(0, -1, -1)), (V(-s / r3, -s / r3, -s / r3), V(-1, -1, -1))]
    return [(p + o, d) for p, d in pts]


def scenario(doc, name, inward_normals, o):
    box = doc.getObject(name)
    faces = box.Shape.Faces
    idx = [i + 1 for i, f in enumerate(faces) if f.BoundBox.XMax < o.x + 1e-9 or f.BoundBox.YMax < o.y + 1e-9 or f.BoundBox.ZMax < o.z + 1e-9]
    picks = [(name, 'Face%d' % i) for i in idx]
    for s in (5.0, 1000.0):
        label = '%s, s = %g' % ('normals in, Reverse Direction' if inward_normals else 'normals out', s)
        dock = open_panel(doc, picks)
        check(dock is not None, '%s: the Thicken panel opens on the three corner faces' % label)
        if dock is None:
            continue
        off1 = dock._foamcad_fields['offset1'][0]
        off1.setValue(s)
        settle(100)
        if inward_normals:
            dock.findChild(QtWidgets.QPushButton, 'FoamCADThickenReverse').click()
            settle(200)
        # the preview of this corner: the overlay box spans x, y, z from -s
        ok = wait_until(lambda: (b := overlay_bbox()) is not None and abs(b[0] - o.x + s) < 0.05 + 1e-3 * s)
        b = overlay_bbox()
        check(ok and b is not None and all(abs(v - c + s) < 0.05 + 1e-3 * s for v, c in zip(b[:3], (o.x, o.y, o.z))),
              '%s: the preview reaches %g mm out on all three axes (overlay box %s)' % (label, s, None if b is None else [round(v, 3) for v in b]))
        status = dock._foamcad_status.text()
        check('fail' not in status.lower() and 'refus' not in status.lower(), '%s: the panel status shows no refusal (%r)' % (label, status[:120]))
        names0, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
        dock._foamcad_apply_button.click()
        wait_until(lambda: {o.Name for o in doc.Objects} != names0, timeout=120)
        settle(500)
        new = [o for o in doc.Objects if o.Name not in names0]
        check(len(new) == 1 and doc.UndoCount == undo0 + 1,
              '%s: Done commits one object and one undo step (%s, undo %d -> %d)' % (label, [o.Name for o in new], undo0, doc.UndoCount))
        if new:
            shape = new[0].Shape
            from foamcad.cad.volume import volume as reliable
            vol = reliable(shape)
            vol = vol[0] if isinstance(vol, tuple) else vol
            want = corner_volume(s)
            check(shape.isValid() and len(shape.Solids) == 1 and abs(vol - want) / want <= 1e-6,
                  '%s: committed solid is valid, volume %.9g vs analytic %.9g (rel %.2e)' % (label, vol, want, abs(vol - want) / want))
            e, bad = 0.005, 0
            for p, d in probes(s, o):
                d.normalize()
                bad += (not shape.Solids[0].isInside(p - d * e, 1e-9, True)) + shape.Solids[0].isInside(p + d * e, 1e-9, True)
            check(bad == 0, '%s: the far skin is at distance s from the box (7 probes, 5 um inside / outside: %d wrong)' % (label, bad))
        try:  # Done closes the panel and deletes it
            if dock.isVisible():
                dock._foamcad_close()
                settle(150)
        except RuntimeError:
            pass
        Gui.runCommand('Std_Undo')
        settle(400)
        check({o.Name for o in doc.Objects} == names0, '%s: Std_Undo removes the thicken' % label)


def run():
    Gui.activateWorkbench('FoamCADModel')
    settle(500)
    doc = App.newDocument('ThickenCornerGuiCheck')
    settle()
    try:
        for name, shape, inward in (('BoxOut', Part.makeBox(A, A, A), False),
                                    ('BoxIn', Part.makeBox(A, A, A, V(60, 0, 0)).reversed(), True)):
            obj = doc.addObject('Part::Feature', name)
            obj.Shape = shape
        doc.recompute()
        Gui.SendMsgToActiveView('ViewFit')
        from Gui.history_observer import install
        install().reconcile(doc, 'Thicken corner GUI check fixtures')
        settle()
        scenario(doc, 'BoxOut', False, V(0, 0, 0))
    except Exception:  # noqa: BLE001
        check(False, 'the GUI scenario raised:\n' + traceback.format_exc())
    try:
        scenario(doc, 'BoxIn', True, V(60, 0, 0))
    except Exception:  # noqa: BLE001
        check(False, 'the reversed-normals scenario raised:\n' + traceback.format_exc())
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
