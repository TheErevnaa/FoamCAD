# SPDX-License-Identifier: LGPL-2.1-or-later
"""Surface > Thicken in the live GUI (plan SURFACE-THICKEN-PARITY-PLAN-20261013, T7 + T1 + T2).

Run with ``Distribution/gui_evidence.py --script Test/surface_thicken_gui_check.py``; the
session record is the result, not the exit code.

Everything starts from the ribbon on real face picks (flat plate, curved cylinder patch,
mixed-orientation strip) and is judged on what is on screen or in the document:

T7  the Thicken button has the stock Part_Thickness icon and the tooltip "Thick Surface";
    searching "pad" finds it.
T1  the direction arrow is in the 3D view; the Reverse Direction button and a real mouse click
    on the arrow both flip the preview (preview bounding box, i.e. the side of the centroid);
    Symmetric has no direction; the mixed-orientation strip previews on the first face's side
    and the panel says how many faces were flipped.
T2  the CATIA panel: First Offset, Second Offset, a preset (One side / Symmetric / Custom) and
    Reverse Direction, no legacy Thickness / Side fields; typed offsets and presets preview the
    slab [-Second, +First]; two drag handles (one per skin) driven by real mouse events, typed
    pills with Tab between skins; BUG-297 a click on a handle or the arrow reaches the face
    behind it; the arrow keeps its screen size on zoom; BUG-296 an MCP thicken while the panel
    is open is refused with a typed code and leaves the document and the panel alone; BUG-294
    double-click (setEdit) re-opens a committed Thicken in the same panel and Done / Esc act
    on that one feature.
Plus the standing rules: Esc leaves no object, no undo step and no arrow, Enter and Done commit
one undo step with a solid that passes the native oracles, Std_Undo removes it.
"""
import gc
import importlib.util
import os
import sys
import threading
import time
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

HERE = Path(__file__).resolve().parent
V = App.Vector
failed, passed = [], [0]


MODE = ['']  # label prefix of the pass that is running (the background-child pass names itself)


def check(ok, label):
    label = MODE[0] + label
    print(('[PASS] ' if ok else '[FAIL] ') + label, flush=True)
    if ok:
        passed[0] += 1
    else:
        failed.append(label)


def info(label):
    print('[INFO] ' + label, flush=True)


def _fixtures():
    """The native test module's fixtures and oracles, imported without disturbing sys.path."""
    saved = list(sys.path)
    try:
        spec = importlib.util.spec_from_file_location('thicken_native_fixtures', HERE / 'test_surface_thicken_native.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path[:] = saved


N = _fixtures()


def settle(ms=60):
    QtWidgets.QApplication.processEvents()
    Gui.updateGui()
    QtTest.QTest.qWait(ms)


def feature(doc, name, shape):
    obj = doc.addObject('Part::Feature', name)
    obj.Shape = shape
    return obj


# ------------------------------------------------------------------ panel and preview helpers


class Ribbon:
    def __init__(self, doc):
        self.doc = doc
        self.window = Gui.getMainWindow()
        tabs = self.window.findChild(QtWidgets.QTabWidget, 'FoamCADRibbonTabs')
        labels = [tabs.tabText(i) for i in range(tabs.count())] if tabs else []
        self.ok = 'Surface' in labels
        if self.ok:
            tabs.setCurrentIndex(labels.index('Surface'))
            settle()
            self.page = tabs.widget(labels.index('Surface'))

    def tool_button(self):
        return self.page.findChild(QtWidgets.QToolButton, 'FoamCADRibbon_FoamCAD_SurfaceThicken')

    def open(self, picks, double=False):
        # C-3: a committed Thicken remembers its values for the next one (OptionField remember); every scenario
        # here starts from the defaults it asserts, so forget them first
        from Gui import options_host
        options_host.save_options('SurfaceThicken', {})
        Gui.Selection.clearSelection()
        for name, sub in picks:
            Gui.Selection.addSelection(self.doc.Name, name, sub)
        settle()
        button = self.tool_button()
        if button is not None and double:
            # OD-1 (owner 2026-12-19): a double click keeps the tool open after each Done. A person's double click
            # presses first; Qt 6's QTest.mouseDClick sends the DblClick event alone (as regions_list_gui_check).
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
            settle(100)
            QtTest.QTest.mouseDClick(button, QtCore.Qt.LeftButton)
        elif button is not None:
            button.click()  # OD-1: a single click closes the tool after Done / Enter
        else:
            action = self.page.findChild(QtGui.QAction, 'FoamCADRibbonMenu_FoamCAD_SurfaceThicken')
            if action is None:
                return None
            action.trigger()
        settle(250)
        dock = self.window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
        return dock if dock is not None and dock.isVisible() else None


def visible(dock):
    try:
        return dock is not None and dock.isVisible()
    except RuntimeError:
        return False


def close_dock(dock):
    try:
        dock._foamcad_close()
    except Exception:  # noqa: BLE001
        pass
    settle(150)


def tool_dock():
    """The tool panel on screen now, or None. D9 keeps a tool open after its commit, on a new form, so the dock
    a scenario held before the commit may be gone while the tool is open again."""
    dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
    return dock if visible(dock) and not getattr(dock, '_foamcad_context_summary', False) else None


def kept_armed():
    """D9 C14 (BUG-3955/4108): Thicken kept open goes back to targeting after its commit (REARM_AFTER_COMMIT_TOOLS),
    armed for the next pick, never on the result it consumed. The armed command, or None."""
    from Gui import toolmode
    mode = toolmode.armed()
    return getattr(mode, 'command', None) if mode is not None else None


def end_tool():
    """Leave the tool as the user's Esc does: close whatever form is open and end an armed tool (D9 C14 keeps a
    committed tool armed for the next pick), so the next step starts from Select."""
    dock = Gui.getMainWindow().findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
    if visible(dock):
        close_dock(dock)
    from Gui import toolmode
    toolmode.disarm('check')
    wait_until(lambda: find_arrow() is None, timeout=5.0)


def field(dock, name):
    entry = dock._foamcad_fields.get(name)
    return entry[0] if entry else None


def reverse_button(dock):
    return dock.findChild(QtWidgets.QPushButton, 'FoamCADThickenReverse')


def flipped_label(dock):
    return dock.findChild(QtWidgets.QLabel, 'FoamCADThickenFlipped')


def find_arrow():
    for obj in gc.get_objects():
        if type(obj).__name__ == 'ThickenDirectionArrow' and not getattr(obj, 'closed', True):
            return obj
    return None


def overlay():
    from Gui import preview
    return preview._OVERLAY[0]


def overlay_bbox():
    """Bounding box of the new solid in the preview overlay, or None.

    The overlay draws the staged document: one instance per object, in document order, so the
    object the tool just created is the last instance. (Matching instances against the source
    objects' boxes fails when an inward offset has the same box as its source.)
    """
    current = overlay()
    if current is None:
        return None
    from pivy import coin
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
    return tuple(round(float(v), 4) for v in (*lo, *hi))


_TRACES = [[]]


def focus_field(spin, edit, half_typed=None):
    """Give the spin box the keyboard before keys are sent to it, as the user's hand does.

    Another application's window can take the active window between two keystrokes (the machine
    is shared; r3-gui ts10: a FocusOut with reason ActiveWindowFocusReason). A spin box that loses
    focus reformats its half-typed "3" to "3.0000", and the next ".5" is then rejected: that is Qt
    behaviour, not the tool. Re-activate the window and, when the text was reformatted, retype it."""
    Gui.getMainWindow().activateWindow()
    spin.setFocus()
    wait_until(lambda: edit.hasFocus(), timeout=10.0, step=50)
    if half_typed is not None and edit.text() != half_typed:
        info('focus_field: the half-typed text was reformatted to %r; typing %r again' % (edit.text(), half_typed))
        edit.selectAll()
        QtTest.QTest.keyClicks(edit, half_typed)


def _preview_pending(dock):
    """A preview request queued or in flight in the lane, or the tool still saying it is calculating."""
    try:
        from Gui import preview as _preview
        lane = _preview._LANES.get(App.ActiveDocument.Name)
        if lane is not None and (lane.state.queued is not None or lane.state.inflight is not None):
            return True
        return dock._foamcad_status.text().startswith('RUNNING')
    except RuntimeError:  # the panel closed
        return False


def wait_preview(dock, previous=None, timeout=90.0):
    """Wait for a preview box different from `previous`; returns (bbox, status text)."""
    end = time.monotonic() + timeout
    start = time.monotonic()
    trace = _TRACES[-1] = []  # what the overlay did while waiting, for a failure to explain itself
    while time.monotonic() < end:
        settle(100)
        b = overlay_bbox()
        trace.append((round(time.monotonic() - start, 2), b, dock._foamcad_status.text()))
        if b is not None and b != previous:
            # C-3: the preview lane shows an older value's result while a newer one is queued (LaneState.result),
            # so the first changed box can be a step behind: wait until nothing is pending and the box holds still
            while time.monotonic() < end and _preview_pending(dock):
                settle(100)
            settle(300)
            while time.monotonic() < end and _preview_pending(dock):
                settle(100)
            trace.append((round(time.monotonic() - start, 2), overlay_bbox(), 'returned'))
            return overlay_bbox(), dock._foamcad_status.text()
    try:  # a preview that never lands explains itself in the record
        from Gui import preview_jobs
        info('wait_preview timed out: overlay=%s status=%r busy=%s diagnostics=%s'
             % (overlay_bbox(), dock._foamcad_status.text(), preview_jobs.busy(), preview_jobs.diagnostics()))
        from Gui import preview as _preview  # G-THICKEN-FULL: the status says RUNNING from the preview lane
        info('wait_preview timed out: lane telemetry (last 4) %s' % (_preview.lane_telemetry(App.ActiveDocument.Name)[-4:],))
    except Exception as exc:  # noqa: BLE001
        info('wait_preview timed out (diagnostics unavailable: %s)' % (exc,))
    return overlay_bbox(), dock._foamcad_status.text()


def wait_until(condition, timeout=60.0, step=100):
    """Poll `condition` with the event loop running until it holds; True when it did.

    The timeout is only a bound for a hang: what the check waits for is the event, so a slow machine
    (this suite runs beside other work) lengthens the wait and never changes the verdict."""
    end = time.monotonic() + timeout
    while True:
        settle(step)
        try:
            if condition():
                return True
        except RuntimeError:  # a widget closed under the poll
            return False
        if time.monotonic() > end:
            return False


def _camera_still(view, settle_ms=150):
    """True when the camera orientation and position did not move over a short wait."""
    def state():
        cam = view.getCameraNode()
        return (tuple(cam.position.getValue().getValue()), tuple(cam.orientation.getValue().getValue()))
    before = state()
    settle(settle_ms)
    return state() == before


def isometric_view(view):
    """W7-X32 (BUG-3509): the T2 plate seen isometric, fitted and at rest. ``viewIsometric()`` animates and a
    ``ViewFit`` straight after it stops the camera where it stands, so the new document stayed in its Top view: both
    skin handles then point at the eye, lie on one pixel, and a drag along them cannot move (2.000 -> 2.000).
    Request the view (up to three times: one made in the turn of the first recompute can be dropped), wait for
    the isometric direction and a still camera, fit, and wait until still again. True when it is isometric."""
    def iso():
        d = view.getViewDirection()
        return all(abs(abs(c) - 0.57735) < 0.01 for c in (d.x, d.y, d.z))

    ok = False
    for _ in range(3):
        view.viewIsometric()
        ok = wait_until(lambda: iso() and _camera_still(view), timeout=3.0)
        if ok:
            break
    view.fitAll()
    wait_until(lambda: _camera_still(view), timeout=4.0)
    return iso()


def close_to(a, b, tol=1e-3):
    return a is not None and abs(a - b) <= tol


def set_choice(widget, text):
    widget.setCurrentText(text)
    settle(50)


# ---- real mouse events on the 3D viewport (pattern of Test/live_pointer_drag_check.py)


def viewport():
    mdi = Gui.getMainWindow().findChild(QtWidgets.QMdiArea)
    sub = mdi.currentSubWindow()
    if sub is None:
        return None, None
    gv = sub.findChild(QtWidgets.QGraphicsView)
    return (gv, gv.viewport()) if gv is not None else (None, None)


def to_qt(view, vp, world):
    x, y = view.getPointOnScreen(float(world[0]), float(world[1]), float(world[2]))
    return QtCore.QPoint(round(x / vp.devicePixelRatioF()), round(vp.height() - (y + 1) / vp.devicePixelRatioF()))


def send(vp, kind, pos, buttons):
    ev = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                           (QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton),
                           buttons, QtCore.Qt.NoModifier)
    QtWidgets.QApplication.sendEvent(vp, ev)


def reverse_box(dock):
    return dock._foamcad_fields['reverse'][0]


def preset_combo(dock):
    return dock._foamcad_fields['preset'][0]


def val(dock, name):
    return float(dock._foamcad_fields[name][0].value())


def set_val(dock, name, value):
    dock._foamcad_fields[name][0].setValue(value)
    settle(100)


def near(a, b, tol=1e-3):
    return a is not None and abs(a - b) < tol


def zis(b, lo, hi, tol=1e-3):
    return b is not None and near(b[2], lo, tol) and near(b[5], hi, tol)


def press(vp, pos):
    send(vp, QtCore.QEvent.MouseMove, pos, QtCore.Qt.NoButton)
    QtTest.QTest.qWait(40)
    send(vp, QtCore.QEvent.MouseButtonPress, pos, QtCore.Qt.LeftButton)
    QtTest.QTest.qWait(40)


def release(vp, pos):
    send(vp, QtCore.QEvent.MouseButtonRelease, pos, QtCore.Qt.NoButton)
    settle(250)


def selection():
    return [(s.ObjectName, tuple(s.SubElementNames)) for s in Gui.Selection.getSelectionEx()]


def screen_len(view, vp, a, b):
    pa, pb = to_qt(view, vp, a), to_qt(view, vp, b)
    return ((pa.x() - pb.x()) ** 2 + (pa.y() - pb.y()) ** 2) ** 0.5


#: Where one press takes a skin handle: on its head, this far from the drawn arrow's start to its tip, where ui_state
#: sends an agent too (manipulator.LINEAR_GRABS). The shaft is covered by bug5063_handle_shaft_half_typed_gui_check.
GRAB_FACTOR = 0.65


def _ray_hits(view, vp, pos, limit=4):
    """What a Coin ray pick at ``pos`` meets, nearest first (for a miss's diagnostic)."""
    try:
        from pivy import coin
        viewer = view.getViewer()
        manager = viewer.getSoRenderManager()
        action = coin.SoRayPickAction(manager.getViewportRegion())
        ratio = vp.devicePixelRatioF()
        action.setPoint(coin.SbVec2s(round(pos.x() * ratio), round((vp.height() - pos.y()) * ratio - 1)))
        action.setPickAll(True)
        action.apply(manager.getSceneGraph())
        points = action.getPickedPointList()
        hits = []
        for i in range(min(limit, points.getLength())):
            path = points[i].getPath()
            hits.append('z=%.2f %s' % (points[i].getPoint()[2], path.getTail().getTypeId().getName().getString()))
        return hits
    except Exception as exc:  # noqa: BLE001 - a diagnostic only
        return ['ray pick failed: %r' % (exc,)]


def grab_handle(h, vp, view):
    """One press on the handle's head once the camera stands still; returns (pos, world) or None.

    BUG-2608: a handle is picked over the model (SHAPE_ON_TOP), so the first press takes it. No retries: a press
    that misses lands on the model as a click and changes the selection, so a miss is reported, not hidden."""
    wait_until(lambda: _camera_still(view), timeout=5.0)
    centre, tip = h.arrow_points()
    w = centre + (tip - centre) * GRAB_FACTOR
    pos = to_qt(view, vp, (w.x, w.y, w.z))
    press(vp, pos)
    if h.moving:
        return pos, w
    info('grab missed %s at %s: ray hits %s' % (getattr(h, 'name', '?'), (pos.x(), pos.y()), _ray_hits(view, vp, pos)))
    release(vp, pos)
    return None


def drag_handle(h, vp, view, delta):
    grabbed = grab_handle(h, vp, view)
    if grabbed is None:
        return False
    pos, w = grabbed
    target = w + h.direction * delta
    end = to_qt(view, vp, (target.x, target.y, target.z))
    seen = []
    for k in range(1, 9):
        step = QtCore.QPoint(round(pos.x() + (end.x() - pos.x()) * k / 8), round(pos.y() + (end.y() - pos.y()) * k / 8))
        send(vp, QtCore.QEvent.MouseMove, step, QtCore.Qt.LeftButton)
        QtTest.QTest.qWait(30)
        try:
            seen.append((bool(h.moving), round(float(h.dock._foamcad_fields[h.name][0].value()), 3)))
        except Exception as exc:  # noqa: BLE001 - diagnostics only
            seen.append(repr(exc)[:60])
    release(vp, end)
    info('drag %s from %s to %s: (moving, value) per step %s' % (getattr(h, 'name', '?'), (pos.x(), pos.y()),
                                                                (end.x(), end.y()), seen))
    return True


def click_arrow(dock):
    """Press and release on the arrow in the 3D view until Reverse changes; True when it did."""
    arrow = find_arrow()
    if arrow is None:
        return False
    view = Gui.ActiveDocument.ActiveView
    _gv, vp = viewport()
    if vp is None:
        return False
    before = reverse_box(dock).isChecked()
    for factor in (1.5, 1.0, 2.0, 0.6, 2.4, 0.3):
        world = arrow.position + arrow.normal * ((-1 if arrow.side == 'Reverse' else 1) * arrow.scale * factor)
        pos = to_qt(view, vp, (world.x, world.y, world.z))
        press(vp, pos)
        release(vp, pos)
        if reverse_box(dock).isChecked() != before:
            return True
        # G-THICKEN-FULL (b9): no flip; say where the click went, so the record names the cause
        try:
            picked = view.getObjectInfo((pos.x(), vp.height() - pos.y()))
        except Exception as exc:  # noqa: BLE001 - diagnostics only
            picked = repr(exc)
        info('click_arrow factor %s: no flip at %s (arrow at %s side %s scale %.3f, vp %dx%d); picked %s; '
             'selection %s; panel visible %s' % (factor, (pos.x(), pos.y()), tuple(round(c, 3) for c in arrow.position),
                                                  arrow.side, arrow.scale, vp.width(), vp.height(),
                                                  picked, selection(), visible(dock)))
    return False


# ------------------------------------------------------------------ the scenario


def rank_pad():
    from Gui.command_search import catalog, rank
    return [e.action for e in rank('pad', catalog())[:3]]


def committed_oracles(label, solid_shape, fx, picks_doc, picks, spec):
    """Native oracles on a committed solid; `picks` are (object, 'FaceN') in pick order, `spec` is
    (offset1, offset2, reverse). The oracles work in the first face's own normal, so reverse swaps."""
    faces = [picks_doc.getObject(n).Shape.getElement(s) for n, s in picks]
    if fx.name.startswith('strip'):
        faces = N.unified(faces)
    o1, o2 = (spec[1], spec[0]) if spec[2] else (spec[0], spec[1])
    ok = (solid_shape.isValid() and len(solid_shape.Solids) == 1
          and all(s.isClosed() for s in solid_shape.Solids[0].Shells))
    expected = fx.expected(o1, o2)
    rel = N.FLAT_REL if fx.flat else N.CURVED_REL
    vol_ok = abs(solid_shape.Volume - expected) / expected <= rel
    worst, excess, checked = N.far_skin(solid_shape.Solids[0], faces, o1, o2, N.TOL) if ok else (1e9, 1e9, 0)
    bad, tested = N.side_probes(solid_shape.Solids[0], faces, o1, o2) if ok else ([1], 0)
    check(ok and vol_ok and worst <= N.TOL and excess <= N.TOL and checked > 0 and not bad and tested > 0,
          '%s: committed solid is valid, volume %.5g vs %.5g, far skin %.3g mm, side probes %d (%d bad)'
          % (label, solid_shape.Volume, expected, worst, tested, len(bad)))


def scenario(doc):
    ribbon = Ribbon(doc)
    check(ribbon.ok, 'the ribbon has a Surface tab')
    if not ribbon.ok:
        return
    z = lambda b: (b[2], b[5]) if b else None  # noqa: E731

    # ---- T7: icon, tooltip, search -------------------------------------------------------
    button = ribbon.tool_button()
    check(button is not None, 'T7: the Thicken button is on the Surface tab')
    if button is not None:
        from Gui.icon_map import icon_path
        from Gui.ribbon_spec import iter_buttons
        spec = [b for _t, _g, b in iter_buttons() if b.action == 'FoamCAD_SurfaceThicken'][0]
        check(icon_path(spec.icon).replace('\\', '/').endswith('Part_Thickness.svg') and not button.icon().isNull(),
              'T7: the button uses the stock Part_Thickness.svg icon (key %r -> %s)' % (spec.icon, icon_path(spec.icon)))
        want = QtGui.QIcon(icon_path(spec.icon)).pixmap(24, 24).toImage()
        check(button.icon().pixmap(24, 24).toImage() == want, 'T7: the painted button icon is that SVG')
        # PLAN-034 D16 a: the hover tip is the purpose line and points to F1; the F1 box keeps the command's text
        check('thickness' in button.toolTip() and 'F1' in button.toolTip(),
              'T7: the tooltip says what Thicken does and points to F1 (%r)' % button.toolTip()[-120:])
        from Gui import command_help
        box = command_help.show_help('FoamCAD_SurfaceThicken', Gui.getMainWindow())
        f1 = box.text() if box is not None else ''
        if box is not None:
            box.close()
        check('Thick Surface' in f1, 'T7: the F1 text says "Thick Surface" (%r)' % f1[:160])
    top = rank_pad()
    check('FoamCAD_SurfaceThicken' in top, 'T7: searching "pad" finds Thicken in the first three (%s)' % top)

    # ---- T1 / T2 panel on the flat plate -------------------------------------------------
    dock = ribbon.open([('Plate', 'Face1')])
    check(dock is not None, 'Thicken panel opens from the ribbon on Plate.Face1')
    if dock is None:
        return
    off1, off2, preset, tol = field(dock, 'offset1'), field(dock, 'offset2'), preset_combo(dock), field(dock, 'tolerance')
    rev = reverse_button(dock)
    keys = set(dock._foamcad_fields)
    check({'offset1', 'offset2', 'preset', 'reverse', 'tolerance'} <= keys and not ({'side', 'thickness'} & keys),
          'T2: panel fields are preset, offset1, offset2, reverse, tolerance and no legacy Side / Thickness (%s)' % sorted(keys))
    names_ok = all(dock.findChild(QtWidgets.QWidget, n) is not None for n in
                   ('FoamCADThickenOffset1', 'FoamCADThickenOffset2', 'FoamCADThickenPreset',
                    'FoamCADThickenReverse', 'FoamCADThickenFlipped'))
    check(names_ok, 'T2: the panel widgets keep their objectNames')
    check(off1.value() == 1.0 and off2.value() == 0.0 and preset.currentText() == 'One side' and abs(tol.value() - 0.01) < 1e-12,
          'defaults: First Offset 1, Second Offset 0, preset One side, tolerance 0.01')
    check([preset.itemText(i) for i in range(preset.count())][:2] == ['One side', 'Symmetric'], 'presets offer One side and Symmetric')
    check(rev is not None and rev.text() == 'Reverse Direction' and rev.isVisible() and rev.isEnabled(),
          'a Reverse Direction button is in the panel and enabled for One side')
    arrow = find_arrow()
    check(arrow is not None and arrow.side == 'Normal', 'a direction arrow is in the 3D view for Normal')
    label = flipped_label(dock)
    # the label also carries the preview's 'Preview took ... budget' line once the first preview lands (BUG-4723)
    check(label is not None and 'flipped' not in label.text(),
          'a consistently oriented pick shows no "faces flipped" line (%r)' % (label.text() if label is not None else None,))

    normal_box, st = wait_preview(dock)
    check(zis(normal_box, 0, 1), 'One side previews z 0..1 (%s)' % (z(normal_box),))

    rev.click()
    settle(200)
    box, st = wait_preview(dock, normal_box)
    check(reverse_box(dock).isChecked() and zis(box, -1, 0),
          'Reverse Direction button: the preview mirrors to z -1..0 (%s)' % (z(box),))
    check(find_arrow().side == 'Reverse', 'the arrow follows to Reverse')
    rev.click()
    settle(200)
    box, st = wait_preview(dock, box)
    check(not reverse_box(dock).isChecked() and zis(box, 0, 1), 'Reverse Direction again: back to z 0..1 (%s)' % (z(box),))

    flipped = click_arrow(dock)
    box, st = wait_preview(dock, normal_box)
    check(flipped and reverse_box(dock).isChecked() and zis(box, -1, 0),
          'a mouse click on the arrow flips to z -1..0 (%s)' % (z(box),))
    check(find_arrow() is not None and find_arrow().side == 'Reverse', 'the arrow is redrawn on the new side')
    info('after the arrow click: selection %s' % (selection(),))
    flipped = click_arrow(dock)
    box, st = wait_preview(dock, box)
    check(flipped and not reverse_box(dock).isChecked() and zis(box, 0, 1), 'a second click flips back, z 0..1 (%s)' % (z(box),))

    # typed offsets and presets
    set_val(dock, 'offset2', 0.5)
    b1, st = wait_preview(dock, box)
    check(zis(b1, -0.5, 1) and preset.currentText() == 'Custom',
          'Second Offset 0.5 typed: z -0.5..1 and the preset shows Custom (%s, %s)' % (z(b1), preset.currentText()))
    set_choice(preset, 'Symmetric')
    b2, st = wait_preview(dock, b1)
    check(near(val(dock, 'offset1'), 0.75) and near(val(dock, 'offset2'), 0.75) and zis(b2, -0.75, 0.75),
          'preset Symmetric splits the 1.5 total as 0.75 / 0.75: z -0.75..0.75 (%s)' % (z(b2),))
    check(not rev.isEnabled(), 'Symmetric has no direction: the Reverse Direction button is disabled')
    set_choice(preset, 'One side')
    b3, st = wait_preview(dock, b2)
    check(near(val(dock, 'offset1'), 1.5) and near(val(dock, 'offset2'), 0) and zis(b3, 0, 1.5) and rev.isEnabled(),
          'preset One side puts it all on the First Offset: z 0..1.5, button enabled again (%s)' % (z(b3),))
    set_val(dock, 'offset1', 2.0)
    set_val(dock, 'offset2', 1.0)
    b4, st = wait_preview(dock, b3)
    check(zis(b4, -1, 2), 'First 2, Second 1: z -1..2 (%s)' % (z(b4),))
    set_val(dock, 'offset1', -0.5)
    set_val(dock, 'offset2', 1.0)
    b5, st = wait_preview(dock, b4)
    check(zis(b5, -1, -0.5, 1e-2), 'a negative First Offset is a detached slab: z -1..-0.5 (%s)' % (z(b5),))
    set_val(dock, 'offset1', 1.0)
    set_val(dock, 'offset2', 0.0)
    box, st = wait_preview(dock, b5)

    # typed First Offset, per keystroke
    edit = off1.lineEdit() if hasattr(off1, 'lineEdit') else off1
    focus_field(off1, edit)
    edit.selectAll()
    QtTest.QTest.keyClicks(edit, '3')
    b1, st = wait_preview(dock, box)
    check(b1 is not None and close_to(b1[5], 3), 'typing 3 updates the preview to z 0..3 (%s)' % (z(b1),))
    trace3 = list(_TRACES[-1])
    focus_field(off1, edit, half_typed='3')
    QtTest.QTest.keyClicks(edit, '.5')
    typed = (edit.text(), off1.value() if hasattr(off1, 'value') else None)
    b2, st = wait_preview(dock, b1)
    check(b2 is not None and close_to(b2[5], 3.5), 'typing .5 updates the preview to z 0..3.5 (%s)' % (z(b2),))
    if not (b2 is not None and close_to(b2[5], 3.5)):
        info('typing .5 diagnostics: b1=%s text/value after keys=%s text/value now=%s' % (
            b1, typed, (edit.text(), off1.value() if hasattr(off1, 'value') else None)))
        info('typing .5 trace of the "3" wait: %s' % (trace3,))
        info('typing .5 trace of the ".5" wait: %s' % (_TRACES[-1],))

    # Esc leaves nothing
    names0, undo0 = sorted(o.Name for o in doc.Objects), doc.UndoCount
    QtTest.QTest.keyClick(Gui.getMainWindow(), QtCore.Qt.Key_Escape)
    settle(300)
    if visible(dock):
        QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
        settle(300)
    check(not visible(dock) and overlay() is None and sorted(o.Name for o in doc.Objects) == names0 and doc.UndoCount == undo0,
          'Esc closes the panel, clears the preview, adds no object and no undo step (undo %d -> %d)' % (undo0, doc.UndoCount))
    check(find_arrow() is None, 'Esc removes the direction arrow from the 3D view')
    if visible(dock):
        close_dock(dock)

    # ---- curved: the arrow and button flip the radial side ----------------------------------
    # A 60 degree arc from 20 to 80 degrees (R 10, outward normal): xmax is (R+t) cos20 for the
    # outward solid and R cos20 for the inward one, so the two sides are told apart.
    import math
    cos20 = math.cos(math.radians(20))
    dock = ribbon.open([('CylArc', 'Face1')])
    check(dock is not None, 'Thicken opens on the curved cylinder arc')
    if dock is not None:
        box, st = wait_preview(dock)
        check(box is not None and close_to(box[3], 11 * cos20, 1e-2),
              'convex cylinder, One side: the preview grows outward (xmax %.3f, want %.3f)' % (box[3] if box else -1, 11 * cos20))
        reverse_button(dock).click()
        settle(200)
        box2, st = wait_preview(dock, box)
        # inward, the solid lies between R-t and R: its outer face is the source, so xmax is R cos20
        check(reverse_box(dock).isChecked() and box2 is not None and close_to(box2[3], 10 * cos20, 1e-2),
              'Reverse Direction: the preview goes inward (xmax %.3f, want %.3f)' % (box2[3] if box2 else -1, 10 * cos20))
        flipped = click_arrow(dock)
        box3, st = wait_preview(dock, box2)
        check(flipped and not reverse_box(dock).isChecked() and box3 is not None and close_to(box3[3], 11 * cos20, 1e-2),
              'arrow click: back outward (xmax %.3f)' % (box3[3] if box3 else -1))
        close_dock(dock)

    # ---- mixed-orientation strip -------------------------------------------------------------
    strip = [('Strip', 'Face%d' % i) for i in range(1, 5)]
    dock = ribbon.open(strip)
    check(dock is not None, 'Thicken opens on the 4-face mixed-orientation strip')
    if dock is not None:
        box, st = wait_preview(dock)
        label = flipped_label(dock)
        check(zis(box, 0, 1), 'strip, One side: one preview on the first face side, z 0..1 (%s; %s)' % (z(box), st[:80]))
        # the panel line follows the preview result, which arrives after the preview is drawn
        wait_until(lambda: label is not None and bool(label.text()))
        text = label.text() if label is not None else ''
        check(label is not None and label.isVisible() and text.startswith('2 faces flipped'),
              'the panel says how many faces were flipped (%r)' % text)
        reverse_button(dock).click()
        settle(200)
        box2, st = wait_preview(dock, box)
        check(zis(box2, -1, 0), 'strip, Reverse Direction: z -1..0 (%s)' % (z(box2),))
        flipped = click_arrow(dock)
        box3, st = wait_preview(dock, box2)
        check(flipped and box3 is not None and close_to(box3[5], 1), 'strip, arrow click: back to z 0..1 (%s)' % (z(box3),))
        set_choice(preset_combo(dock), 'Symmetric')
        box4, st = wait_preview(dock, box3)
        check(zis(box4, -.5, .5), 'strip, Symmetric: z -0.5..0.5 (%s)' % (z(box4),))
        close_dock(dock)
    # picking a reversed face first makes its (downward) normal the reference
    dock = ribbon.open([('Strip', 'Face2'), ('Strip', 'Face1'), ('Strip', 'Face3'), ('Strip', 'Face4')])
    if dock is not None:
        box, st = wait_preview(dock)
        check(zis(box, -1, 0), 'strip with the reversed Face2 picked first: One side goes down, z -1..0 (%s)' % (z(box),))
        close_dock(dock)
    else:
        check(False, 'Thicken opens on the strip with Face2 picked first')

    # ---- commits: Enter and Done, one undo step each, native oracles ---------------------------
    # (label, picks, (offset1, offset2, reverse) or ('Symmetric', total), fixture, Enter?, double click?)
    # OD-1 (owner 2026-12-19, replaces D9's kept tool): a tool started by a single click closes after Done / Enter;
    # one started by a double click stays open, armed for the next pick. Both are covered for Done and Enter.
    cases = (
        ('flat plate, 2 / 1 reversed, Done', [('Plate', 'Face1')], (2.0, 1.0, True), N.fx_plane(), False, False),
        ('curved cylinder patch, Symmetric preset of 2, Enter', [('CylP', 'Face1')], ('Symmetric', 2.0), N.fx_cylinder(False), True, True),
        ('curved cylinder patch, 1.5 / 0.5, Done', [('CylP', 'Face1')], (1.5, 0.5, False), N.fx_cylinder(False), False, True),
        ('mixed strip, One side, Enter', strip, (1.0, 0.0, False), N.fx_strip_mixed(), True, False),
        ('mixed strip, Reverse via the button, Done', strip, (1.0, 0.0, True), N.fx_strip_mixed(), False, False),
    )
    for label_, picks, how, fx, use_enter, double in cases:
        dock = ribbon.open(picks, double=double)
        if dock is None:
            check(False, '%s: the panel opens' % label_)
            continue
        # D5 (owner, 2026-11-24): Enter on untouched defaults asks once; the second Enter applies them
        untouched = (how[0] != 'Symmetric' and not how[2] and near(val(dock, 'offset1'), how[0])
                     and near(val(dock, 'offset2'), how[1]))
        if how[0] == 'Symmetric':
            set_val(dock, 'offset1', how[1])
            set_choice(preset_combo(dock), 'Symmetric')
            spec = (how[1] / 2, how[1] / 2, False)
        else:
            set_val(dock, 'offset1', how[0])
            set_val(dock, 'offset2', how[1])
            spec = how
            if how[2]:
                reverse_button(dock).click()
                settle(200)
        wait_preview(dock)
        names0, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
        keep = dock._foamcad_keep_open()
        if use_enter:
            field(dock, 'offset1').setFocus()
            QtTest.QTest.keyClick(field(dock, 'offset1'), QtCore.Qt.Key_Return)
            if untouched:
                settle(400)
                check(doc.UndoCount == undo0 and visible(dock),
                      '%s: D5: the first Enter on the untouched defaults commits nothing (undo %d -> %d)'
                      % (label_, undo0, doc.UndoCount))
                QtTest.QTest.keyClick(field(dock, 'offset1'), QtCore.Qt.Key_Return)
        else:
            dock._foamcad_apply_button.click()
        # the commit is routed (a background receipt on the child): wait for it, then for the tool to settle
        wait_until(lambda: doc.UndoCount != undo0, timeout=60.0)
        settle(800)
        new = [o for o in doc.Objects if o.Name not in names0]
        check(len(new) == 1 and doc.UndoCount == undo0 + 1,
              '%s: commits exactly one object and one undo step (%s, undo %d -> %d)'
              % (label_, [o.Name for o in new], undo0, doc.UndoCount))
        # OD-1: a double-clicked tool starts with "Keep tool open" ticked and stays open after its commit, armed for
        # the next pick (D9 C14, BUG-3955/4108); a single-clicked one starts unticked and closes
        kept = kept_armed()
        if double:
            check(keep and 'Thicken' in str(kept or ''),
                  '%s: OD-1 double click: Keep tool open is ticked (%s) and Thicken is armed for the next pick after '
                  'the commit (%s)' % (label_, keep, kept))
        else:
            check(not keep and kept is None and tool_dock() is None and find_arrow() is None,
                  '%s: OD-1 single click: Keep tool open is unticked (%s) and the commit closes the tool (armed %s, '
                  'panel %s, arrow %s)' % (label_, keep, kept, tool_dock() is not None, find_arrow() is not None))
        undo1, names1 = doc.UndoCount, {o.Name for o in doc.Objects}
        end_tool()
        check(tool_dock() is None and find_arrow() is None and doc.UndoCount == undo1
              and {o.Name for o in doc.Objects} == names1,
              '%s: closing the kept tool adds nothing and removes the arrow (undo %d -> %d)'
              % (label_, undo1, doc.UndoCount))
        if new:
            committed_oracles(label_, new[0].Shape, fx, doc, picks, spec)
            o = new[0]
            check(hasattr(o, 'Offset1') and near(o.Offset1.Value, spec[0], 1e-9) and near(o.Offset2.Value, spec[1], 1e-9)
                  and bool(o.Reverse) == bool(spec[2]),
                  '%s: the feature stores Offset1 %.3g / Offset2 %.3g / Reverse %s' % (label_, spec[0], spec[1], spec[2]))
        if visible(dock):
            close_dock(dock)

    # ---- Std_Undo removes exactly the last commit
    names0 = {o.Name for o in doc.Objects}
    Gui.runCommand('Std_Undo')
    settle(400)
    gone = names0 - {o.Name for o in doc.Objects}
    check(len(gone) == 1, 'Std_Undo removes exactly the last thicken (%s)' % sorted(gone))


def scenario_t2(doc):
    """Handles, pick-through, zoom, MCP-while-open and re-edit, on one big plate (so a handle or the
    arrow always stands over a face)."""
    window = Gui.getMainWindow()
    view = Gui.ActiveDocument.ActiveView
    ribbon = Ribbon(doc)
    _gv, vp = viewport()
    z = lambda b: (b[2], b[5]) if b else None  # noqa: E731
    if not ribbon.ok or vp is None:
        check(False, 'T2: the ribbon and the 3D viewport are available')
        return
    iso = isometric_view(view)
    d = view.getViewDirection()
    check(iso, 'T2: the plate is seen isometric, so the skin handles are not end-on (view direction %s)'
          % ((round(d.x, 3), round(d.y, 3), round(d.z, 3)),))

    def open_tool():
        dock = ribbon.open([('Big', 'Face1')])
        return dock

    dock = open_tool()
    check(dock is not None and visible(dock), 'T2: Thicken opens on Big.Face1')
    if dock is None:
        return
    # a known start: the tool remembers Reverse from its last use (2C.5), and the T2 pass before the background
    # child commits reversed, so the background child opened reversed and every oracle below saw swapped skins
    reverse_box(dock).setChecked(False)
    set_val(dock, 'offset1', 2.0)
    set_val(dock, 'offset2', 1.0)
    wait_preview(dock)

    # ------------------------------------------------- BUG-2619: a click on the plate hidden under the preview
    # A1-06 keeps a body under the preview pickable. A plain click on the face that is already selected keeps
    # that face (stock FreeCAD went up to the whole body, which a face tool cannot use).
    wait_until(lambda: _camera_still(view), timeout=5.0)
    away = to_qt(view, vp, (20.0, -20.0, 0.0))  # on Big.Face1, far from the handles and the arrow
    before_click = selection()
    press(vp, away)
    release(vp, away)
    after_click = selection()
    check(before_click == [('Big', ('Face1',))] and after_click == [('Big', ('Face1',))] and visible(dock),
          'BUG-2619: a click on the selected face under the preview keeps (Big, Face1) (before %s, after %s)'
          % (before_click, after_click))
    if after_click != [('Big', ('Face1',))]:  # put the tool's target back so the rows below test their own step
        Gui.Selection.clearSelection()
        Gui.Selection.addSelection(doc.Name, 'Big', 'Face1')
        settle(300)
    names0, undo0 = sorted(o.Name for o in doc.Objects), doc.UndoCount

    # ------------------------------------------------- two drag handles, real mouse events
    h1 = dock._foamcad_handle
    h2 = h1.companions[0] if h1 is not None and h1.companions else None
    check(h1 is not None and h2 is not None and len(h1.companions) == 1, 'two skin handles: the main one and one companion')
    check(h1.name == 'offset1' and h2 is not None and h2.name == 'offset2', 'the handles drag offset1 and offset2')
    check(h2 is not None and (h1.direction + h2.direction).Length < 1e-6, 'the skin handles point opposite ways')
    before = (val(dock, 'offset1'), val(dock, 'offset2'))
    ok1 = drag_handle(h1, vp, view, 1.0)
    after1 = val(dock, 'offset1')
    check(ok1 and abs(after1 - (before[0] + 1.0)) < 0.35, 'drag the First Offset handle +1 mm: %.3f -> %.3f' % (before[0], after1))
    h1 = dock._foamcad_handle
    ok2 = drag_handle(h1.companions[0], vp, view, 1.0)
    after2 = val(dock, 'offset2')
    check(ok2 and abs(after2 - (before[1] + 1.0)) < 0.35, 'drag the Second Offset handle +1 mm: %.3f -> %.3f' % (before[1], after2))
    # BUG-2589: each drag step redraws the arrow; the redraw runs after Coin's traversal, once per burst
    arrow = find_arrow()
    wait_until(lambda: arrow is not None and not getattr(arrow, '_redraw_pending', False), timeout=5.0)
    want = ('Symmetric' if preset_combo(dock).currentText() == 'Symmetric'
            else 'Reverse' if reverse_box(dock).isChecked() else 'Normal')
    check(arrow is not None and arrow.side == want and getattr(arrow, 'drawn_side', None) == want
          and not getattr(arrow, '_redraw_pending', False),
          'BUG-2589: after both handle drags are released the arrow is drawn on the panel side (want %s, side %s, '
          'drawn %s)' % (want, getattr(arrow, 'side', None), getattr(arrow, 'drawn_side', None)))
    # the overlay of an earlier value stays until the new one lands (D-02), so wait for the one that
    # matches the dragged offsets rather than taking whichever is on screen first
    def follows_drag():
        b = overlay_bbox()
        return b is not None and near(b[2], -after2, 1e-2) and near(b[5], val(dock, 'offset1'), 1e-2)
    wait_until(follows_drag)
    b7, _ = wait_preview(dock)
    check(b7 is not None and near(b7[2], -after2, 1e-2) and near(b7[5], val(dock, 'offset1'), 1e-2),
          'the preview follows the dragged offsets (z %s)' % (z(b7),))
    # typed in place: the pill of the handle last dragged; Tab switches skin
    h1 = dock._foamcad_handle
    pill = h1.pill
    pill.show()
    pill.line_edit.setFocus()
    pill.line_edit.setText('3')
    typed_name = h1.name
    # A1-04: Tab takes the typed text and moves the pill to the other skin; A1-03: Enter would commit and close
    QtTest.QTest.keyClick(pill.line_edit, QtCore.Qt.Key_Tab)
    settle(300)
    check(near(val(dock, typed_name), 3.0), 'typing 3 in the pill sets %s (%.3f)' % (typed_name, val(dock, typed_name)))
    other = dock._foamcad_handle.name
    pill = dock._foamcad_handle.pill
    pill.line_edit.setText('0.5')
    QtTest.QTest.keyClick(pill.line_edit, QtCore.Qt.Key_Tab)
    settle(300)
    check(other != typed_name and near(val(dock, other), 0.5) and visible(dock),
          'Tab moves the pill to the other skin (%s) and typing 0.5 sets it (%.3f); the panel stays open'
          % (other, val(dock, other)))
    set_val(dock, 'offset1', 2.0)
    set_val(dock, 'offset2', 1.0)
    wait_preview(dock)

    # a handle drag does not select (and keeps the target). W7-X32 (BUG-3509): the target stays selected here; a
    # cleared selection is an empty click (D9 uniform response), which commits the typed 2 / 1 like Pull does.
    sel_before = selection()
    undo_before = doc.UndoCount
    did = drag_handle(dock._foamcad_handle, vp, view, 0.5)
    settle(300)
    sel_drag = selection()
    check(did and sel_drag == sel_before == [('Big', ('Face1',))] and visible(dock) and doc.UndoCount == undo_before,
          'a handle drag does not pick anything behind it, commits nothing and keeps the panel (selection %s -> %s, '
          'undo %d -> %d)' % (sel_before, sel_drag, undo_before, doc.UndoCount))
    set_val(dock, 'offset1', 2.0)
    set_val(dock, 'offset2', 1.0)

    # ------------------------------------------- BUG-297 pick-through
    # While a preview is shown the whole document is hidden under it, so nothing can be picked;
    # with a refused preview (both offsets 0) the model is visible and the handles and the arrow
    # stand over Big.Face1.
    set_val(dock, 'offset1', 0.0)
    set_val(dock, 'offset2', 0.0)
    wait_until(lambda: overlay() is None)  # a refusal may come back from the preview child
    check(overlay() is None, 'no preview shown at offsets 0 (refused): the model is visible')
    # the handle by the field it drags: the main one follows the field last edited (here the Second Offset, whose
    # handle points into the plate and cannot be pressed from above)
    wait_until(lambda: bool(dock._foamcad_handle.companions), timeout=10.0)
    first = next((h for h in (dock._foamcad_handle, *dock._foamcad_handle.companions) if h.name == 'offset1'), None)
    Gui.Selection.clearSelection()
    settle()
    grabbed = grab_handle(first, vp, view) if first is not None else None
    if grabbed is not None:
        pos, _w = grabbed
        ratio = vp.devicePixelRatioF()
        infos = view.getObjectsInfo((round(pos.x() * ratio), round((vp.height() - pos.y()) * ratio - 1))) or []
        release(vp, pos)
        sel = selection()
        if not infos:
            c = to_qt(view, vp, (0, 0, 0))
            info('diag: handle pos %s, plate centre %s, vp %sx%s, ratio %s, Big visible %s, centre infos %s' % (
                (pos.x(), pos.y()), (c.x(), c.y()), vp.width(), vp.height(), ratio, doc.getObject('Big').ViewObject.Visibility,
                [i.get('Object') for i in (view.getObjectsInfo((round(c.x() * ratio), round((vp.height() - c.y()) * ratio - 1))) or [])]))
        check(sel == [('Big', ('Face1',))] and 'Big' in [i.get('Object') for i in infos],
              'BUG-297: a click (no drag) on the First Offset handle selects the face behind it: behind=%s selection=%s'
              % ([i.get('Object') for i in infos], sel))
        check(visible(dock), 'the panel is still open after the handle click')
    else:
        check(False, 'BUG-297: could not press the First Offset handle')
    # the second skin's handle points down through the plate: look from below, where the solid does not
    # hide it; 0.004 mm is under the tolerance, so the preview stays refused
    reverse_box(dock).setChecked(False)  # a press near the arrow may have flipped it; the handle points down only unreversed
    set_val(dock, 'offset2', 0.004)
    wait_until(lambda: overlay() is None and dock._foamcad_handle.companions)  # refused preview gone, handles built
    # from below at a slant: straight from below the handle points at the eye, and an end-on handle is a dot
    # that takes no press (W7-X35)
    view.setViewDirection((1, -1, 2))
    # wait for the camera to look from below (the move may be animated) and stand still before projecting
    wait_until(lambda: view.getCameraOrientation().multVec(App.Vector(0, 0, -1)).z > 0.75 and
               _camera_still(view))
    Gui.Selection.clearSelection()
    settle()
    # BUG-2608: one press, no retries; the handle is picked over the plate and over the arrow
    reverse_box(dock).setChecked(False)
    main = dock._foamcad_handle
    # the main handle follows the field last edited, and the other skin's handle is then the companion: take
    # the handle by the field it drags, not by position
    wait_until(lambda: bool(main.companions), timeout=10.0)
    second = next((h for h in (main, *main.companions) if h.name == 'offset2'), None)
    grabbed = grab_handle(second, vp, view) if second is not None else None
    if grabbed is not None:
        pos, _w = grabbed
        release(vp, pos)
        settle(300)
        sel = selection()
        check(len(sel) == 1 and sel[0][0] == 'Big' and len(sel[0][1]) == 1,
              'BUG-297: the same for the Second Offset handle, seen from below (selection=%s)' % (sel,))
    else:
        check(False, 'BUG-297: could not press the Second Offset handle')
    view.viewIsometric()
    # looking down again from the isometric corner, and standing still, before anything is projected
    wait_until(lambda: view.getCameraOrientation().multVec(App.Vector(0, 0, -1)).z < -0.5 and _camera_still(view))
    reverse_box(dock).setChecked(False)
    wait_until(lambda: find_arrow() is not None and find_arrow().side == 'Normal')  # the arrow follows Reverse
    Gui.Selection.clearSelection()
    settle()
    arrow = find_arrow()
    flips = [0]
    original = arrow.on_flip

    def counted(*args):
        flips[0] += 1
        return original(*args)

    arrow.on_flip = counted
    Gui.Selection.clearSelection()
    settle()
    w3 = arrow.position + arrow.normal * (arrow.scale * 1.5)
    pos = to_qt(view, vp, (w3.x, w3.y, w3.z))
    press(vp, pos)
    release(vp, pos)
    sel = selection()
    check(flips[0] == 1 and sel == [('Big', ('Face1',))],
          'BUG-297: a click on the arrow flips once and selects the face behind it (flips=%d selection=%s)' % (flips[0], sel))
    arrow.on_flip = original
    reverse_box(dock).setChecked(False)
    # nothing selectable behind the click point: no pass-through, selection untouched
    from Gui import manipulator as mp
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, 'Big', 'Face1')
    settle()
    mp._POINTER['pos'] = QtCore.QPoint(2, 2)
    ratio = vp.devicePixelRatioF()
    empty = not (view.getObjectsInfo((round(2 * ratio), round((vp.height() - 2) * ratio - 1))) or [])
    before_sel = selection()
    res = mp.pass_click_through(view)
    check(empty and res is False and selection() == before_sel,
          'BUG-297: nothing behind the click point -> no pass-through, selection untouched (%s)' % (selection(),))
    set_val(dock, 'offset1', 2.0)
    set_val(dock, 'offset2', 1.0)
    wait_preview(dock)

    pill = dock._foamcad_handle.pill
    w = pill.widget
    p0 = w.pos()
    w.move(p0.x() + 80, p0.y() + 60)
    pill._remember_offset()
    pill.update_position(pill._anchor)
    settle(100)
    check(w.pos() != p0, 'the pill can be moved out of the way and stays there')

    # ------------------------------------------------------ zoom rescale
    arrow = find_arrow()
    cam = view.getCameraNode()
    length0 = screen_len(view, vp, arrow.position, arrow.position + arrow.normal * arrow.scale * 2)
    scale0 = arrow.scale
    if hasattr(cam, 'height'):
        cam.height.setValue(cam.height.getValue() * 0.4)
    else:
        focal = App.Vector(*cam.position.getValue()) + view.getViewDirection() * float(cam.focalDistance.getValue())
        eye = App.Vector(*cam.position.getValue())
        cam.position.setValue(*(focal + (eye - focal) * 0.4))
        cam.focalDistance.setValue(float(cam.focalDistance.getValue()) * 0.4)
    settle(600)
    length1 = screen_len(view, vp, arrow.position, arrow.position + arrow.normal * arrow.scale * 2)
    check(arrow.scale < scale0 * 0.6 and abs(length1 / length0 - 1) < 0.15,
          'the arrow keeps its screen size on zoom-in: world scale %.3f -> %.3f, pixels %.1f -> %.1f'
          % (scale0, arrow.scale, length0, length1))
    Gui.SendMsgToActiveView('ViewFit')
    settle(600)
    length2 = screen_len(view, vp, arrow.position, arrow.position + arrow.normal * arrow.scale * 2)
    check(abs(length2 / length0 - 1) < 0.15, 'and after fit again: pixels %.1f' % length2)

    # ------------------------------------------------------ Esc, then Enter
    def esc_state():
        return {'panel open': visible(dock), 'preview': overlay() is not None,
                'objects changed': sorted(o.Name for o in doc.Objects) != names0,
                'undo changed': doc.UndoCount != undo0, 'arrow': find_arrow() is not None}

    # W7-X32: one Esc closes one layer (PLAN-021 2B.3: typed text, pending value, then the tool), and the pill
    # still holds the value typed above, so Esc is pressed until the panel closes (at most one per layer).
    # The close is an event (on the background child the cancel retires a running preview first): wait for it,
    # bounded, and name what is left if it never comes.
    # A key reaches FoamCAD only while its window is the active one (as for a user, who clicks into it first);
    # another application's window in front on this shared machine left every Esc unheard.
    presses = 0
    for _ in range(4):
        window.raise_()
        window.activateWindow()
        wait_until(lambda: window.isActiveWindow(), timeout=5.0, step=50)
        app = QtWidgets.QApplication.instance()
        focus = app.focusWidget()
        info('Esc %d: window active %s, focus %s (%s)' % (presses + 1, window.isActiveWindow(), type(focus).__name__,
                                                         focus.objectName() if focus is not None else ''))
        # a real key goes to the focus widget (the pill's field when the pill holds the keyboard), not the dock
        QtTest.QTest.keyClick(focus if focus is not None else dock if visible(dock) else window,
                              QtCore.Qt.Key_Escape)
        presses += 1
        if wait_until(lambda: not visible(dock), timeout=1.5):
            break
    info('Esc presses until the panel closed: %d' % presses)
    t0 = time.monotonic()
    wait_until(lambda: not any(esc_state().values()), timeout=10.0)
    left = [k for k, v in esc_state().items() if v]
    info('Esc settled after %.2f s; left: %s' % (time.monotonic() - t0, left or 'nothing'))
    settle(1000)  # a late preview from a cancelled computation must not come back
    left = [k for k, v in esc_state().items() if v]
    check(not left, 'Esc: panel closed, no preview, no object, no undo entry, no arrow (undo %d -> %d; left: %s)'
          % (undo0, doc.UndoCount, left or 'nothing'))

    dock = open_tool()
    reverse_box(dock).setChecked(False)  # a known start: Reverse is remembered from the tool's last commit (2C.5)
    set_val(dock, 'offset1', 2.0)
    set_val(dock, 'offset2', 1.0)
    dock.findChild(QtWidgets.QPushButton, 'FoamCADThickenReverse').click()
    settle(200)
    wait_preview(dock)
    # --- BUG-296: an MCP thicken while this edit is open
    from Gui.agent_session import _auto_start
    from foamcad.agent.protocol import ApiRequest
    from foamcad.facade import Quantity
    live = _auto_start(doc.Name)
    out = {}

    def worker():
        try:
            out['r'] = live.service.execute_command(ApiRequest(
                operation_id='CAD.SURFACE.THICKEN', request_id='r296', session_id=live.session_id,
                document_id=doc.Name, params={'source': ['Big.Face1'], 'offset1': Quantity(3.0, 'mm')}))
        except Exception as exc:  # noqa: BLE001
            out['r'] = repr(exc)

    def run_worker(limit):
        thread = threading.Thread(target=worker)
        thread.start()
        end = time.monotonic() + limit
        while thread.is_alive() and time.monotonic() < end:
            settle(100)
        return out.get('r')

    r = run_worker(40)
    err = (r.errors[0] if getattr(r, 'errors', None) else {}) if r is not None and not isinstance(r, str) else {}
    check(r is not None and not isinstance(r, str) and not r.ok and err.get('code') == 'BUSY_DOCUMENT'
          and 'tool panel is open' in err.get('message', ''),
          'BUG-296: an MCP thicken while the panel is open is refused with a typed code: %s' % (err or r,))
    check(sorted(o.Name for o in doc.Objects) == names0 and doc.UndoCount == undo0,
          'BUG-296: the document is unchanged (undo %d -> %d)' % (undo0, doc.UndoCount))
    check(visible(dock) and near(val(dock, 'offset1'), 2.0) and near(val(dock, 'offset2'), 1.0)
          and reverse_box(dock).isChecked() and overlay() is not None,
          'BUG-296: the panel is intact: open, edit kept (2 / 1, reversed), preview still shown')

    # ------------------------------------------------ Enter = one undo step
    th = field(dock, 'offset1')
    th.setFocus()
    QtTest.QTest.keyClick(th, QtCore.Qt.Key_Return)
    # G-THICKEN-T2 (b9 r4): on the background child the commit is a deferred receipt ("Working in the
    # background…"); a fixed 1.2 s read it while it was still running. Wait for the commit itself.
    t_enter = time.monotonic()
    wait_until(lambda: doc.UndoCount != undo0, timeout=60.0)
    settle(800)
    info('Enter: committed %s after %.2f s; a tool open after it: %s'
         % (doc.UndoCount != undo0, time.monotonic() - t_enter, tool_dock() is not None))
    new = [o for o in doc.Objects if o.Name not in names0]
    check(len(new) == 1 and doc.UndoCount == undo0 + 1,
          'Enter: one object, one undo step (%s, undo %d -> %d)' % ([o.Name for o in new], undo0, doc.UndoCount))
    # OD-1: the tool was started by a single click (Ribbon.open), so Enter commits and closes it
    check(kept_armed() is None and tool_dock() is None and find_arrow() is None,
          'OD-1: the single-clicked Thicken closes after the Enter commit (armed %s, panel %s, arrow %s)'
          % (kept_armed(), tool_dock() is not None, find_arrow() is not None))
    end_tool()  # Esc on the kept tool: nothing more, and the arrow goes with it
    check(find_arrow() is None and tool_dock() is None and len([o for o in doc.Objects if o.Name not in names0]) == 1
          and doc.UndoCount == undo0 + 1, 'closing the kept tool adds nothing and removes the arrow')
    thick = new[0] if new else None
    if thick is not None:
        bb = thick.Shape.BoundBox
        check(near(bb.ZMin, -2, 1e-2) and near(bb.ZMax, 1, 1e-2), 'the committed solid spans z %.3f..%.3f (reverse, 2 / 1)' % (bb.ZMin, bb.ZMax))
        check(hasattr(thick, 'Offset1') and near(thick.Offset1.Value, 2) and near(thick.Offset2.Value, 1) and thick.Reverse is True,
              'the feature stores Offset1 / Offset2 / Reverse')
    # the same MCP request succeeds once the panel is closed
    out.clear()
    r = run_worker(60)
    check(r is not None and not isinstance(r, str) and r.ok,
          'with the panel closed the MCP thicken commits (%s)' % (r if isinstance(r, str) else str((r.ok, r.errors))))
    for o in [o for o in doc.Objects if o.Name not in names0 and (thick is None or o.Name != thick.Name)]:
        doc.removeObject(o.Name)
    doc.recompute()
    settle()

    # ----------------------------------------------------- BUG-294 re-edit
    if thick is None:
        return
    proxy = thick.ViewObject.Proxy
    check(type(proxy).__name__ == 'ThickenViewProvider', 'BUG-294: the Thicken has a Gui view provider (%r)' % (proxy,))
    undo1 = doc.UndoCount
    Gui.ActiveDocument.setEdit(thick.Name, 0)
    settle(700)
    dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
    check(dock is not None and dock.isVisible() and 'FoamCADThickenOffset1' in [w.objectName() for w in dock.findChildren(QtWidgets.QWidget)],
          'BUG-294: setEdit opens the Thicken panel (no stock task dialog)')
    if dock is None or not visible(dock):
        return
    check(near(val(dock, 'offset1'), 2) and near(val(dock, 'offset2'), 1) and reverse_box(dock).isChecked(),
          'the panel shows the stored 2 / 1 / reversed')
    set_val(dock, 'offset2', 0.5)
    # the 2 / 1 overlay stays until the 0.5 one lands (D-02): wait for the edited value, not the first overlay
    wait_until(lambda: zis(overlay_bbox(), -2, 0.5, 2e-2))
    eb, _ = wait_preview(dock)
    check(zis(eb, -2, 0.5, 2e-2), 'the edit previews z -2..0.5 (%s)' % (z(eb),))
    dock._foamcad_apply_button.click()
    wait_until(lambda: doc.UndoCount != undo1, timeout=60.0)
    settle(800)
    kept = tool_dock()
    info('edit Done: a tool open after it: %s (%s); feature visible while it is: %s'
         % (kept is not None, kept.windowTitle() if kept is not None else None, thick.ViewObject.Visibility))
    end_tool()  # D9 keeps the tool open after Done; Esc leaves it
    bb = thick.Shape.BoundBox
    check(doc.UndoCount == undo1 + 1 and near(thick.Offset2.Value, 0.5)
          and near(bb.ZMin, -2, 1e-2) and near(bb.ZMax, 0.5, 1e-2),
          'BUG-294: Done commits one undo step (undo %d -> %d), Offset2 %.3f, z %.3f..%.3f'
          % (undo1, doc.UndoCount, thick.Offset2.Value, bb.ZMin, bb.ZMax))
    check(thick.ViewObject.Visibility and tool_dock() is None,
          'the committed solid is visible again once the tool is closed')
    undo2 = doc.UndoCount
    Gui.ActiveDocument.setEdit(thick.Name, 0)
    settle(700)
    dock = window.findChild(QtWidgets.QDockWidget, 'FoamCADOptions')
    set_val(dock, 'offset1', 5)
    QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
    settle(300)
    if visible(dock):
        QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
        settle(300)
    check(not visible(dock) and doc.UndoCount == undo2 and near(thick.Offset1.Value, 2) and thick.ViewObject.Visibility,
          'BUG-294: Esc leaves the feature unchanged and visible')


def scenario_strip_background(doc):
    """The mixed-orientation strip with every preview on the background child: the flipped-faces line
    must arrive with the result, and a preview must complete."""
    ribbon = Ribbon(doc)
    check(ribbon.ok, 'the ribbon has a Surface tab')
    if not ribbon.ok:
        return
    z = lambda b: (b[2], b[5]) if b else None  # noqa: E731
    dock = ribbon.open([('Strip', 'Face%d' % i) for i in range(1, 5)])
    check(dock is not None, 'Thicken opens on the 4-face strip')
    if dock is None:
        return
    box, st = wait_preview(dock)
    label = flipped_label(dock)
    check(zis(box, 0, 1), 'strip, One side: one preview, z 0..1 (%s; %s)' % (z(box), st[:80]))
    wait_until(lambda: label is not None and bool(label.text()))
    text = label.text() if label is not None else ''
    check(label is not None and label.isVisible() and text.startswith('2 faces flipped'),
          'the panel says how many faces were flipped (%r)' % text)
    close_dock(dock)


def scenario_save_during_preview(doc):
    """BUG-332: a save of the document while Thicken previews (the 5-minute recovery checkpoint is one)
    hides the preview so the saved file keeps its visibility. The preview must come back afterwards,
    whether it was on screen or still on the background child when the save ran; before, the overlay
    stayed gone and the child's finished result was dropped, with nothing left to ask for a new one."""
    import tempfile
    from Gui import preview_jobs
    from Host import preview_pool
    ribbon = Ribbon(doc)
    dock = ribbon.open([('Plate', 'Face1')])
    check(dock is not None, 'BUG-332: Thicken opens on the plate')
    if dock is None:
        return
    folder = tempfile.mkdtemp(prefix='foamcad-save-')
    z = lambda b: (b[2], b[5]) if b else None  # noqa: E731
    try:
        box, _ = wait_preview(dock)
        check(zis(box, 0, 1), 'BUG-332: the preview is on screen first (z %s)' % (z(box),))
        doc.saveCopy(folder + '/on_screen.FCStd')
        check(wait_until(lambda: overlay_bbox() is not None, timeout=30),
              'BUG-332: a save with the preview on screen: the preview comes back (overlay %s)' % (overlay_bbox(),))
        # a save while the background child still computes the next value
        original = preview_pool.ContainedPreviewRunner.__call__

        entered = []  # the slow runner was called: under load the job can start and finish between two polls

        def slow(self, request_data, cancellation):
            entered.append(1)
            end = time.monotonic() + 1.5
            while time.monotonic() < end and not cancellation.requested:
                time.sleep(0.01)
            return original(self, request_data, cancellation)
        preview_pool.ContainedPreviewRunner.__call__ = slow
        try:
            set_val(dock, 'offset1', 2.75)  # a value no earlier preview used: a cached 2.0 landed at once (BUG-4723)
            check(wait_until(lambda: preview_jobs.busy() or _preview_pending(dock) or entered, timeout=30, step=20),  # C-3: or the lane
                  'BUG-332: the child is computing the new value')
            doc.saveCopy(folder + '/in_flight.FCStd')
            landed = wait_until(lambda: overlay_bbox() is not None and near(overlay_bbox()[5], 2.75, 1e-2), timeout=60)
            check(landed, 'BUG-332: a save while the child computes: the new value still lands (z %s)'
                  % (z(overlay_bbox()),))
        finally:
            preview_pool.ContainedPreviewRunner.__call__ = original
    finally:
        close_dock(dock)
        import shutil
        shutil.rmtree(folder, ignore_errors=True)


def scenario_selection_cleared_in_flight(doc):
    """BUG-333: a click that clears the selection while the background child still computes made the
    finished result stale; it was discarded, the overlay removed and nothing asked for another, so the
    panel showed no preview until the next edit (the "Second Offset handle could not be pressed" failures
    of a slowed child). The panel treats an empty selection as its captured target, so the preview must land."""
    from Gui import preview_jobs
    from Host import preview_pool
    ribbon = Ribbon(doc)
    dock = ribbon.open([('Plate', 'Face1')])
    check(dock is not None, 'BUG-333: Thicken opens on the plate')
    if dock is None:
        return
    original = preview_pool.ContainedPreviewRunner.__call__

    entered = []  # the slow runner was called: under load the job can start and finish between two polls

    def slow(self, request_data, cancellation):
        entered.append(1)
        end = time.monotonic() + 1.5
        while time.monotonic() < end and not cancellation.requested:
            time.sleep(0.01)
        return original(self, request_data, cancellation)
    try:
        box, _ = wait_preview(dock)
        check(zis(box, 0, 1), 'BUG-333: the preview is on screen first')
        preview_pool.ContainedPreviewRunner.__call__ = slow
        set_val(dock, 'offset1', 2.5)  # a value no earlier preview used: a cached one lands at once
        check(wait_until(lambda: preview_jobs.busy() or _preview_pending(dock) or entered, timeout=30, step=20), 'BUG-333: the child is computing the new value')
        Gui.Selection.clearSelection()  # a click beside the handle
        landed = wait_until(lambda: overlay_bbox() is not None and near(overlay_bbox()[5], 2.5, 1e-2), timeout=60)
        check(landed, 'BUG-333: the selection cleared while the child computes: the new value still lands (z %s; %s)'
              % (overlay_bbox() and overlay_bbox()[5], dock._foamcad_status.text()[:80]))
    finally:
        preview_pool.ContainedPreviewRunner.__call__ = original
        close_dock(dock)


def scenario_selection_changes_twice_in_flight(doc):
    """BUG-4735: the panel puts the target back within 200 ms of the click that cleared it (BUG-3720), so one click
    changes the selection twice. A result landing between the two was asked for again under the empty selection, the
    second one was stale as well, and nothing asked a third time: the panel stayed at "Calculating" with the old
    value's preview. Here the first result is held until the selection is gone, the second until it is back."""
    from Gui import job_host
    ribbon = Ribbon(doc)
    dock = ribbon.open([('Plate', 'Face1')])
    check(dock is not None, 'BUG-4735: Thicken opens on the plate')
    if dock is None:
        return
    host, held = job_host.host(), []
    submit = host.submit_preview

    def holding(document, facade, command_id, params, then):
        return submit(document, facade, command_id, params, lambda *result: held.append((then, result)))
    try:
        box, _ = wait_preview(dock)
        check(zis(box, 0, 1), 'BUG-4735: the preview is on screen first')
        host.submit_preview = holding
        set_val(dock, 'offset1', 3.25)  # a value no earlier preview used
        check(wait_until(lambda: held, timeout=60, step=20), 'BUG-4735: the first result is ready')
        Gui.Selection.clearSelection()
        then, result = held.pop(0)
        then(*result)  # lands before the panel's 200 ms check has put the target back
        check(wait_until(lambda: Gui.Selection.getSelectionEx(), timeout=30, step=20),
              'BUG-4735: the panel puts its target back in the view')
        check(wait_until(lambda: held, timeout=60, step=20), 'BUG-4735: the value was asked for again')
        host.submit_preview = submit
        for then, result in held:
            then(*result)
        landed = wait_until(lambda: overlay_bbox() is not None and near(overlay_bbox()[5], 3.25, 1e-2), timeout=20)
        check(landed, 'BUG-4735: the selection changed twice while the worker computed: the new value still lands (z %s; %s)'
              % (overlay_bbox() and overlay_bbox()[5], dock._foamcad_status.text()[:80]))
    finally:
        host.submit_preview = submit
        close_dock(dock)


def _lane_telemetry(dock):
    """F-2: the preview lane and the panel's commit state, for a commit that made nothing."""
    out = {}
    try:
        from Gui import preview as _preview
        lane = _preview._LANES.get(App.ActiveDocument.Name)
        if lane is not None:
            st = lane.state
            out['lane'] = {k: repr(getattr(st, k, None))[:120] for k in ('queued', 'inflight', 'shown', 'stale', '_reasked')
                           if hasattr(st, k)}
    except Exception as exc:  # noqa: BLE001 - telemetry only
        out['lane'] = repr(exc)
    try:
        out['visible'] = visible(dock)
        out['status'] = dock._foamcad_status.text()
        out['preview_state'] = repr(dock._foamcad_preview_state())
        out['can_commit'] = dock._foamcad_can_commit()
        out['apply_enabled'] = dock._foamcad_apply_button.isEnabled()
    except Exception as exc:  # noqa: BLE001 - the panel closed
        out['panel'] = repr(exc)
    try:
        from Gui import preview_jobs
        out['jobs_busy'] = preview_jobs.busy()
    except Exception as exc:  # noqa: BLE001
        out['jobs_busy'] = repr(exc)
    return out


def scenario_commit_stress(doc, count):
    """F-2: Done / Enter on the flat plate, `count` times; each must make exactly one object and one undo step."""
    ribbon = Ribbon(doc)
    made = 0
    for n in range(count):
        use_enter = bool(n % 2)
        # the order the full check runs: a strip preview closed straight before the plate commit (thicken-main-r2)
        strip = ribbon.open([('Strip', 'Face2'), ('Strip', 'Face1'), ('Strip', 'Face3'), ('Strip', 'Face4')])
        if strip is not None:
            wait_preview(strip)
            close_dock(strip)
        dock = ribbon.open([('Plate', 'Face1')])
        if dock is None:
            check(False, 'stress %d: the panel opens' % n)
            continue
        set_val(dock, 'offset1', 2.0)
        set_val(dock, 'offset2', 1.0)
        reverse_button(dock).click()
        settle(200)
        wait_preview(dock)
        names0, undo0 = {o.Name for o in doc.Objects}, doc.UndoCount
        before = _lane_telemetry(dock)
        if use_enter:
            field(dock, 'offset1').setFocus()
            QtTest.QTest.keyClick(field(dock, 'offset1'), QtCore.Qt.Key_Return)
        else:
            dock._foamcad_apply_button.click()
        settle(500)
        new = [o for o in doc.Objects if o.Name not in names0]
        ok = len(new) == 1 and doc.UndoCount == undo0 + 1 and not visible(dock)
        if not ok:
            after = _lane_telemetry(dock)
            settle(3000)
            late = [o.Name for o in doc.Objects if o.Name not in names0]
            print('[INFO] stress %d (%s) made %s, undo %d -> %d; before %r; after %r; 3 s later %s undo %d'
                  % (n, 'Enter' if use_enter else 'Done', [o.Name for o in new], undo0, doc.UndoCount, before,
                     after, late, doc.UndoCount), flush=True)
        made += ok
        for o in new:
            doc.removeObject(o.Name)
        doc.recompute()
        doc.clearUndos()  # the undo stack holds 100 steps; a full stack would read as a missing step
        if visible(dock):
            close_dock(dock)
        settle(200)
    check(made == count, 'commit stress: %d / %d Done/Enter commits made exactly one object and one undo step'
          % (made, count))


class _MainOnly(Exception):
    """FOAMCAD_THICKEN_ONLY=main: stop before the T2 part."""


def run():
    threshold =App.ParamGet('User parameter:BaseApp/Preferences/Mod/FoamCAD/Performance')
    saved_threshold = threshold.GetInt('BackgroundFaceThreshold', 120)
    Gui.activateWorkbench('FoamCADModel')
    settle(500)
    doc = App.newDocument('ThickenGuiCheck')
    settle()
    # the whole check runs past one 600 s session (BUG-2402); FOAMCAD_THICKEN_ONLY=t2 runs just the T2 handle part,
    # =main just the part before it (G-THICKEN-FULL: each half fits one session)
    t2_only = os.environ.get('FOAMCAD_THICKEN_ONLY', '') == 't2'
    main_only = os.environ.get('FOAMCAD_THICKEN_ONLY', '') == 'main'
    try:
        from Gui.history_observer import install
        if os.environ.get('FOAMCAD_THICKEN_ONLY', '') == 'commit':  # F-2 stress: FOAMCAD_THICKEN_REPEAT commits
            feature(doc, 'Plate', Part.makePlane(20, 10))
            feature(doc, 'Strip', N.fx_strip_mixed().shape)
            doc.recompute()
            Gui.SendMsgToActiveView('ViewFit')
            install().reconcile(doc, 'Thicken commit stress fixture')
            settle()
            if os.environ.get('FOAMCAD_THICKEN_BG', '') == '1':  # every preview answered by the background child
                threshold.SetInt('BackgroundFaceThreshold', 0)
            try:
                scenario_commit_stress(doc, int(os.environ.get('FOAMCAD_THICKEN_REPEAT', '20')))
            finally:
                threshold.SetInt('BackgroundFaceThreshold', saved_threshold)
            raise _MainOnly()
        if not t2_only:
            feature(doc, 'Plate', Part.makePlane(20, 10))
            feature(doc, 'CylP', N.fx_cylinder(False).shape)
            arc = Part.makeCylinder(10, 20, V(0, 0, 0), V(0, 0, 1), 60)
            arc = [f for f in arc.Faces if f.Surface.TypeId == 'Part::GeomCylinder'][0]
            arc = arc.rotated(V(0, 0, 0), V(0, 0, 1), 20)
            feature(doc, 'CylArc', arc if N._outward(arc, lambda p: V(0, 0, p.z)) else arc.reversed())
            feature(doc, 'Strip', N.fx_strip_mixed().shape)
            doc.recompute()
            Gui.SendMsgToActiveView('ViewFit')
            install().reconcile(doc, 'Thicken GUI check fixtures')
            settle()
            scenario(doc)
            if Gui.ActiveDocument.getInEdit():
                Gui.ActiveDocument.resetEdit()
            # BUG-316: the same flows with every preview answered by the background child, which is
            # what a loaded machine or a large model does; the default pass above stays on the GUI thread
            threshold.SetInt('BackgroundFaceThreshold', 0)
            MODE[0] = '[background child] '
            scenario_strip_background(doc)
            scenario_save_during_preview(doc)
            scenario_selection_cleared_in_flight(doc)
            scenario_selection_changes_twice_in_flight(doc)
            MODE[0] = ''
            threshold.SetInt('BackgroundFaceThreshold', saved_threshold)
        if main_only:
            raise _MainOnly()
        App.closeDocument(doc.Name)
        doc = App.newDocument('ThickenGuiT2')
        settle()
        feature(doc, 'Big', Part.makePlane(60, 60, V(-30, -30, 0)))
        doc.recompute()
        install().reconcile(doc, 'Thicken GUI T2 fixtures')
        settle()
        scenario_t2(doc)
        if Gui.ActiveDocument.getInEdit():
            Gui.ActiveDocument.resetEdit()
        App.closeDocument(doc.Name)
        doc = App.newDocument('ThickenGuiT2Background')
        settle()
        feature(doc, 'Big', Part.makePlane(60, 60, V(-30, -30, 0)))
        doc.recompute()
        install().reconcile(doc, 'Thicken GUI T2 background fixtures')
        settle()
        threshold.SetInt('BackgroundFaceThreshold', 0)
        MODE[0] = '[background child] '
        scenario_t2(doc)
    except _MainOnly:
        pass
    except Exception:  # noqa: BLE001
        check(False, 'the GUI scenario raised:\n' + traceback.format_exc())
    finally:
        MODE[0] = ''
        threshold.SetInt('BackgroundFaceThreshold', saved_threshold)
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
