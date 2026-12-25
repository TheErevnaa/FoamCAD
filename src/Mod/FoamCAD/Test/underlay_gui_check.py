# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-42: Image Underlay and Edit Underlay in the live GUI.

Run with ``Distribution/gui_evidence.py --script Test/underlay_gui_check.py``.

The picture is a 40 x 20 px PNG written by this check; the file dialog is
answered with it. Expected values are written out, not read back from the
kernel:

1. File > Import offers Image Underlay with Edit Underlay in its menu.
2. The create panel shows plane, offset, width, height, opacity and lock;
   the outline is 40 x 20 mm centred on the origin (1 px = 1 mm); width 200
   moves it to 200 x 100 (aspect kept). Cancel: no object, no outline, no
   undo step.
3. Plane XZ at offset 30, Done: one image plane centred (0, 30, 0), 40 x 20,
   one undo step, outline gone.
4. Esc in the width field: panel closed, no object, no outline.
5. A second underlay on XY; Edit Underlay in a top view: two real clicks in
   the viewer at (-20, 0, 0) and (0, 0, 0) land on the picture's plane
   (z = 0) within half a millimetre and do not change the selection; real
   distance 100 mm, Done: ~200 x 100 mm, the first click's spot on the
   picture stays put, one undo step.
6. Opacity 20 % and Lock, Done: Transparency 80, not selectable, and in a
   view capture the picture's centre moves toward the background colour
   while the background itself is unchanged.
7. Locked: an offset change is refused in the preview and on Done, and the
   underlay does not move.
"""
import os
import struct
import tempfile
import zlib

import FoamApp as App
import FoamGui as Gui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from Gui import underlay

V = App.Vector
failed = []


def check(ok, label):
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if not ok:
        failed.append(label)


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def write_png(path, width, height):
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    raw = b''.join(b'\x00' + b'\x20\x40\x80' * width for _ in range(height))
    with open(path, 'wb') as handle:
        handle.write(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
                     + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))
    return path


def viewport():
    mdi = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    sub = mdi.currentSubWindow()
    return sub.findChild(QtWidgets.QGraphicsView).viewport()


def to_qt(view, vp, world):
    """FoamCAD projects with a GL (bottom-left) origin; Qt wants top-left."""
    x, y = view.getPointOnScreen(float(world[0]), float(world[1]), float(world[2]))
    return QtCore.QPoint(round(x / vp.devicePixelRatioF()),
                         round(vp.height() - (y + 1) / vp.devicePixelRatioF()))


def click(vp, pos):
    def send(kind, button, buttons):
        QtWidgets.QApplication.sendEvent(vp, QtGui.QMouseEvent(
            kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)), button, buttons,
            QtCore.Qt.NoModifier))
    send(QtCore.QEvent.MouseMove, QtCore.Qt.NoButton, QtCore.Qt.NoButton)
    QtTest.QTest.qWait(35)
    send(QtCore.QEvent.MouseButtonPress, QtCore.Qt.LeftButton, QtCore.Qt.LeftButton)
    QtTest.QTest.qWait(35)
    send(QtCore.QEvent.MouseButtonRelease, QtCore.Qt.LeftButton, QtCore.Qt.NoButton)
    settle()


def near(a, b, tol=1e-7):
    return (V(*a) - V(*b)).Length <= tol


def pixels(view, work, name, points):
    """The rendered colour (r, g, b) at world `points`, from a view capture; None off-image."""
    vp = viewport()
    ratio = vp.devicePixelRatioF()
    width, height = round(vp.width() * ratio), round(vp.height() * ratio)
    path = os.path.join(work, name)
    view.saveImage(path, width, height, 'Current')
    image = QtGui.QImage(path)
    out = []
    for point in points:
        x, y = view.getPointOnScreen(point)
        row = image.height() - 1 - y
        if 0 <= x < image.width() and 0 <= row < image.height():
            colour = image.pixelColor(x, row)
            out.append((colour.red(), colour.green(), colour.blue()))
        else:
            out.append(None)
            print('  capture %s: %dx%d (asked %dx%d), point %s -> (%s, %s)'
                  % (name, image.width(), image.height(), width, height, point, x, row), flush=True)
    return tuple(out)


def size(obj):
    return obj.XSize.getValueAs('mm').Value, obj.YSize.getValueAs('mm').Value


def run():
    work = tempfile.mkdtemp(prefix='foamcad_underlay_gui_')
    picture = write_png(os.path.join(work, 'blueprint.png'), 40, 20)
    original = QtWidgets.QFileDialog.getOpenFileName
    # BUG-4915: the test machines set FOAMCAD_MCP_INPUT=1, with which FoamCAD opens Qt's own file dialog and never
    # calls the static QFileDialog function replaced below (as BUG-4901). It is read at each dialog.
    os.environ.pop("FOAMCAD_MCP_INPUT", None)
    QtWidgets.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (picture, 'Images'))
    doc = App.newDocument('UnderlayGui')
    window = Gui.getMainWindow()
    view = Gui.ActiveDocument.ActiveView
    settle()

    def images():
        return [o.Name for o in doc.Objects if o.TypeId == underlay.TYPE]

    def open_panel(command):
        Gui.runCommand(command)
        settle()
        return window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')

    def set_length(dock, name, value):
        spin, units = dock._foamcad_fields[name]
        units.setCurrentText('mm')
        spin.setValue(value)
        dock._foamcad_preview()
        settle()

    def outline():
        return underlay.active(doc.Name)

    try:
        # 1. Ribbon.
        check(window.findChild(QtGui.QAction, 'FoamCADRibbonMenu_FoamCAD_EditUnderlay') is not None,
              'Image Underlay menu offers Edit Underlay')
        check('FoamCAD_ReferenceImage' in Gui.listCommands(), 'Image Underlay command is registered')

        # 2. Create panel, preview, Cancel.
        undo = doc.UndoCount
        dock = open_panel('FoamCAD_ReferenceImage')
        fields = set(getattr(dock, '_foamcad_fields', {}))
        # W7-X35: a Name field was added since (AFU T075); the six options must still be there
        check({'plane', 'offset', 'width', 'height', 'opacity', 'lock'} <= fields,
              'create panel: plane, offset, width, height, opacity, lock (%s)' % sorted(fields))
        if dock is not None:
            expected = [(-20, -10, 0), (20, -10, 0), (20, 10, 0), (-20, 10, 0), (-20, -10, 0)]
            points = outline()
            check(points is not None and all(near(p, q) for p, q in zip(points, expected)),
                  'outline 40 x 20 mm centred on the origin (%s)' % points)
            check(images() == [], 'preview makes no object')
            set_length(dock, 'width', 200.0)
            points = outline()
            check(points is not None and near(points[2], (100, 50, 0)),
                  'width 200 keeps the aspect: corner (100, 50, 0) (%s; %r)'
                  % (points and points[2], dock._foamcad_status.text()))
            dock._foamcad_close()
            settle()
            check(outline() is None and images() == [] and doc.UndoCount == undo,
                  'Cancel: no outline, no object, no undo step')

        # 3. Plane XZ at 30, Done.
        dock = open_panel('FoamCAD_ReferenceImage')
        if dock is not None:
            dock._foamcad_fields['plane'][0].setCurrentText('XZ')
            set_length(dock, 'offset', 30.0)
            points = outline()
            check(points is not None and near(points[0], (-20, 30, -10)) and near(points[2], (20, 30, 10)),
                  'XZ outline at y = 30 (%s)' % points)
            dock._foamcad_apply_button.click()
            settle()
            made = images()
            obj = doc.getObject(made[0]) if made else None
            check(obj is not None and len(made) == 1 and near(obj.Placement.Base, (0, 30, 0))
                  and size(obj) == (40.0, 20.0) and obj.UnderlayPlane == 'XZ',
                  'Done: one XZ underlay at (0, 30, 0), 40 x 20 (%s)' % ((obj and (obj.Placement, size(obj))),))
            check(doc.UndoCount == undo + 1, 'Done is one undo step (%d -> %d)' % (undo, doc.UndoCount))
            check(outline() is None, 'Done removes the outline')
            check(obj is not None and os.path.basename(obj.ImageFile) == 'blueprint.png',
                  'the picture is the chosen file')

        # 4. Esc.
        before = images()
        dock = open_panel('FoamCAD_ReferenceImage')
        if dock is not None:
            spin = dock._foamcad_fields['width'][0]
            spin.setFocus()
            settle()
            QtTest.QTest.keyClick(spin, QtCore.Qt.Key_Escape)
            settle()
            open_dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
            check(open_dock is None or not open_dock.isVisible(), 'Esc closes the panel')
            check(outline() is None and images() == before, 'Esc: no outline, no object')

        # 5. XY underlay, two-point scale with real viewer clicks.
        dock = open_panel('FoamCAD_ReferenceImage')
        dock._foamcad_apply_button.click()
        settle()
        plan = doc.getObject([n for n in images() if n not in before][0])
        Gui.SendMsgToActiveView('ViewFit')
        view.viewTop()
        view.setCameraType('Orthographic')
        view.fitAll()
        settle(200)
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, plan.Name)
        undo = doc.UndoCount
        dock = open_panel('FoamCAD_EditUnderlay')
        fields = set(getattr(dock, '_foamcad_fields', {}))
        check('distance' in fields and 'opacity' in fields and 'lock' in fields,
              'edit panel adds the real distance (%s)' % sorted(fields))
        if dock is not None:
            vp = viewport()
            for world in ((-20, 0, 0), (0, 0, 0)):
                click(vp, to_qt(view, vp, world))
            picks = list(getattr(dock, '_foamcad_underlay_picks', []))
            check(len(picks) == 2 and all(abs(p[2]) < 1e-6 for p in picks)
                  and near(picks[0], (-20, 0, 0), 0.5) and near(picks[1], (0, 0, 0), 0.5),
                  'two clicks land on the picture plane near (-20, 0, 0) and (0, 0, 0) (%s)' % picks)
            selection = [o.Name for o in Gui.Selection.getSelection()]
            check(selection == [plan.Name], 'the scale clicks do not change the selection (%s)' % selection)
            set_length(dock, 'distance', 100.0)
            status = dock._foamcad_status.text()
            check('Picked 2 of 2' in status, 'the panel reports both picks (%r)' % status)
            if len(picks) == 2:
                factor = 100.0 / underlay.distance(*picks)
                # The picture spot under the first click, in picture coordinates.
                spot = plan.Placement.inverse().multVec(V(*picks[0]))
                dock._foamcad_apply_button.click()
                settle()
                w, h = size(plan)
                check(abs(w - 40 * factor) < 1e-6 and abs(h - 20 * factor) < 1e-6 and abs(w - 200) < 5,
                      'scaled by 100 / pick distance: %.4f x %.4f (factor %.4f)' % (w, h, factor))
                kept = plan.Placement.multVec(spot * factor)
                check(near(kept, picks[0], 1e-6),
                      'the first click stays on the same spot of the picture (%s vs %s)' % (kept, picks[0]))
                check(doc.UndoCount == undo + 1, 'scale is one undo step (%d -> %d)' % (undo, doc.UndoCount))

        # 6. Opacity and lock.
        Gui.Selection.clearSelection()
        view.fitAll()  # the scale grew the picture past the earlier fit
        settle(200)
        centre = V(plan.Placement.Base)
        empty = centre + V(0, -75, 0)  # below the picture's lower edge (y = -50)
        before = pixels(view, work, 'opacity50.png', (centre, empty))
        Gui.Selection.addSelection(doc.Name, plan.Name)
        dock = open_panel('FoamCAD_EditUnderlay')
        if dock is not None:
            dock._foamcad_fields['opacity'][0].setValue(20)
            dock._foamcad_fields['lock'][0].setChecked(True)
            dock._foamcad_preview()
            settle()
            dock._foamcad_apply_button.click()
            settle()
            vo = plan.ViewObject
            check(plan.UnderlayOpacity == 0.2 and vo.Transparency == 80,
                  'opacity 20 %%: Transparency 80 (%s, %s)' % (plan.UnderlayOpacity, vo.Transparency))
            check(plan.UnderlayLocked and vo.Selectable is False, 'Lock: locked and not selectable')
            Gui.Selection.clearSelection()
            settle(200)
            after = pixels(view, work, 'opacity20.png', (centre, empty))
            gap = lambda c: sum(abs(a - b) for a, b in zip(c[0], c[1]))  # noqa: E731
            check(None not in before + after and gap(after) < gap(before) and before[1] == after[1],
                  'the picture fades toward the background on screen: centre %s -> %s, '
                  'background %s -> %s' % (before[0], after[0], before[1], after[1]))

        # 7. Locked refuses a move.
        base = V(plan.Placement.Base)
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, plan.Name)
        undo = doc.UndoCount
        dock = open_panel('FoamCAD_EditUnderlay')
        if dock is not None:
            set_length(dock, 'offset', 12.0)
            status = dock._foamcad_status.text()
            check('Locked' in status, 'preview refuses the offset while locked (%r)' % status)
            dock._foamcad_apply_button.click()
            settle()
            check(near(plan.Placement.Base, base) and doc.UndoCount == undo,
                  'Done refuses too: not moved, no undo step (%s)' % plan.Placement.Base)
            open_dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
            if open_dock is not None and open_dock.isVisible():
                open_dock._foamcad_close()
                settle()
            check(outline() is None, 'closing the panel removes the outline')
    finally:
        QtWidgets.QFileDialog.getOpenFileName = original
        App.closeDocument(doc.Name)


try:
    run()
except Exception as exc:
    failed.append('raised %r' % exc)
    raise
finally:
    print('UNDERLAY GUI CHECK: %s' % ('FAILED: %s' % failed if failed else 'PASSED'), flush=True)
if failed:
    raise RuntimeError('underlay GUI check failed: %s' % failed)
