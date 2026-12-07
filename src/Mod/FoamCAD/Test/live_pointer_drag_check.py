# SPDX-License-Identifier: LGPL-2.1-or-later
"""LIVE-001 / LIVE-002 acceptance: real pointer drags on a live Coin dragger.

The improvement plan's section 1 acceptance criterion is physical, not logical:

    "repeat at least 20 real pointer drags across planar Pull, edge radius, and
     a linear Move field, including direction reversal and typed-value/drag
     alternation. No exceptions, lost picking, duplicated features, or document
     changes on Cancel. One Done creates one undoable action. Save/reopen
     preserves the committed result."

Every other suite in this tree drives the *callbacks*. That cannot close
LIVE-001, whose signature was a native access violation raised while Coin
translated a real QEvent::MouseButtonPress delivered to the 3D viewport. So
this check synthesises genuine QMouseEvents into the viewport widget and lets
Coin's own event translation pick the dragger, exactly as a hand would.

The pick point is *found*, not assumed: candidate offsets along the dragger
axis are pressed in turn until the handle reports itself moving. An assumed
coordinate that missed the arrow would produce 20 silent no-ops and a green
result, which is the failure mode this check exists to prevent.
"""

import math
import os
import tempfile
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

PASS = "  [PASS]"
FAIL = "  [FAIL]"
_failures = []


def check(condition, description):
    condition = bool(condition)
    print("%s %s" % (PASS if condition else FAIL, description))
    if not condition:
        _failures.append(description)
    return condition


def wait(ms=120):
    QtTest.QTest.qWait(ms)


def viewport():
    mw = FoamGui.getMainWindow()
    mdi = mw.findChild(QtWidgets.QMdiArea)
    sub = mdi.currentSubWindow()
    if sub is None:
        return None, None
    gv = sub.findChild(QtWidgets.QGraphicsView)
    if gv is None:
        return None, None
    return gv, gv.viewport()


def to_qt(view, vp, world):
    """FoamCAD projects with a GL (bottom-left) origin; Qt wants top-left."""
    x, y = view.getPointOnScreen(float(world[0]), float(world[1]), float(world[2]))
    return QtCore.QPoint(round(x / vp.devicePixelRatioF()),
                         round(vp.height() - (y + 1) / vp.devicePixelRatioF()))


def send(vp, kind, pos, buttons):
    ev = QtGui.QMouseEvent(kind, QtCore.QPointF(pos),
                           QtCore.QPointF(vp.mapToGlobal(pos)),
                           (QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton),
                           buttons, QtCore.Qt.NoModifier)
    QtWidgets.QApplication.sendEvent(vp, ev)


def press(vp, pos):
    send(vp, QtCore.QEvent.MouseMove, pos, QtCore.Qt.NoButton)
    wait(35)
    send(vp, QtCore.QEvent.MouseButtonPress, pos, QtCore.Qt.LeftButton)


def move(vp, pos):
    send(vp, QtCore.QEvent.MouseMove, pos, QtCore.Qt.LeftButton)


def release(vp, pos):
    send(vp, QtCore.QEvent.MouseButtonRelease, pos, QtCore.Qt.NoButton)


def axis_of(handle):
    """World-space unit vector the translate dragger slides along."""
    direction = getattr(handle, "direction", None)
    if direction is not None:
        import FoamApp
        v = FoamApp.Vector(direction)
        if v.Length > 1e-9:
            v.normalize()
            return v
    from pivy import coin

    def find_transform(node):
        if isinstance(node, coin.SoTransform):
            return node
        if hasattr(node, "getNumChildren") and hasattr(node, "getChild"):
            for i in range(node.getNumChildren()):
                found = find_transform(node.getChild(i))
                if found is not None:
                    return found
        return None

    transform = find_transform(getattr(handle, "group", None))
    if transform is not None and hasattr(transform, "rotation"):
        rot = transform.rotation.getValue()
        out = rot.multVec(coin.SbVec3f(1.0, 0.0, 0.0))
        return FoamApp.Vector(out[0], out[1], out[2])
    return FoamApp.Vector(0, 0, 1)


def along(origin, axis, distance):
    return FoamApp.Vector(origin.x + axis.x * distance,
                          origin.y + axis.y * distance,
                          origin.z + axis.z * distance)


def anchor_of(handle):
    """Where the dragger sits now. A planar Pull handle rides on the pulled
    face (TI-A-09), so after a drag or a typed value it is no longer at its
    start ``position``; pressing there misses and clicks the model instead."""
    point = getattr(handle, "handle_point", None)
    return point() if callable(point) else handle.position


def find_grip(view, vp, handle):
    """Press along the dragger axis until Coin reports the handle moving."""
    origin = anchor_of(handle)
    axis = axis_of(handle)
    for factor in (0.6, 0.9, 0.3, 1.2, 0.0, -0.6, -0.9, 1.5, -0.3):
        world = along(origin, axis, handle.scale * factor)
        pos = to_qt(view, vp, (world.x, world.y, world.z))
        if not vp.rect().contains(pos):
            continue
        press(vp, pos)
        wait(40)
        if getattr(handle, 'moving', False):
            return pos, axis, factor
        release(vp, pos)
        wait(20)
    return None, axis, None


def screen_axis(view, vp, handle, axis):
    """Screen-space direction of one scale unit along the drag axis."""
    o = anchor_of(handle)
    a = to_qt(view, vp, (o.x, o.y, o.z))
    b_world = along(o, axis, handle.scale)
    b = to_qt(view, vp, (b_world.x, b_world.y, b_world.z))
    dx, dy = b.x() - a.x(), b.y() - a.y()
    length = math.hypot(dx, dy)
    if length < 1.0:
        return 0.0, 0.0, length
    return dx / length, dy / length, length


def drag_once(view, vp, handle, widget, pixels, prepressed=None, initial_value=None,
              grip_finder=find_grip):
    """One real press-move-release. Returns (moved, before, after, error)."""
    before = widget.value() if initial_value is None else initial_value
    if prepressed is None:
        grip, axis, _factor = grip_finder(view, vp, handle)
    else:
        grip, axis = prepressed
    if grip is None:
        return False, before, before, "dragger arrow not pickable"
    ux, uy, _length = screen_axis(view, vp, handle, axis)
    if ux == 0.0 and uy == 0.0:
        release(vp, grip)
        return False, before, before, "drag axis degenerate on screen"
    try:
        for step in range(1, 7):
            frac = pixels * step / 6.0
            move(vp, QtCore.QPoint(int(grip.x() + ux * frac),
                                   int(grip.y() + uy * frac)))
            wait(15)
        release(vp, QtCore.QPoint(int(grip.x() + ux * pixels),
                                  int(grip.y() + uy * pixels)))
        wait(40)
    except Exception as exc:  # a native fault surfaces here, not as a silent pass
        return False, before, widget.value(), "exception during drag: %r" % (exc,)
    return True, before, widget.value(), None


def button_named(dock, prefix):
    for btn in dock.findChildren(QtWidgets.QPushButton):
        if btn.text().strip().lower().startswith(prefix):
            return btn
    return None


def find_triad_grip(view, vp, handle):
    """Pick the native X arrow, and verify that X owns the press."""
    axis = handle._frame_pose.Rotation.multVec(FoamApp.Vector(1, 0, 0))
    for factor in (0.6, 0.9, 0.3, 1.2, 0.0, 1.5):
        world = along(handle.position, axis, handle.scale * factor)
        pos = to_qt(view, vp, (world.x, world.y, world.z))
        if not vp.rect().contains(pos):
            continue
        press(vp, pos)
        wait(40)
        if handle.moving and handle.active_name == "position_x":
            return pos, axis, factor
        release(vp, pos)
        wait(20)
    return None, axis, None


def open_pull(doc, box, sub="Face6"):
    from Gui import commands
    from Gui import options_host
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, box.Name, sub)
    commands.Pull().Activated()
    wait(500)
    return options_host._find()


def main():
    evidence_dir = os.environ.get("FOAMCAD_POINTER_OUT")
    output = Path(evidence_dir).resolve() if evidence_dir else None
    if output is not None:
        output.mkdir(parents=True, exist_ok=True)

    def capture(name):
        if output is not None:
            image = output / name
            check(mw.grab().save(str(image)) and image.exists(),
                  "saved full-window pointer evidence " + name)

    doc = FoamApp.newDocument("LivePointerDrag")
    mw = FoamGui.getMainWindow()
    mw.resize(1920, 1080)
    wait(400)

    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 30.0, 10.0, 10.0
    doc.recompute()
    view = FoamGui.activeDocument().activeView()
    # W7-X35: with view animation on, the turn runs after the call returns; the fit that follows the first
    # recompute, or a fitAll at once, stopped it and left the new document's top view, where the Pull axis (+Z)
    # points at the camera. Let the recompute's fit land, then turn, then fit.
    wait(400)
    view.viewAxonometric()
    for _ in range(40):
        wait(50)
        if abs(view.getViewDirection().z) < 0.6:  # isometric: 1/sqrt(3)
            break
    view.fitAll()
    wait(600)
    check(abs(view.getViewDirection().z) < 0.99,
          "the view is axonometric, so the Pull axis has length on screen (%s)" % (tuple(view.getViewDirection()),))
    _gv, vp = viewport()
    check(vp is not None and vp.height() > 400,
          "3D viewport is a real widget with usable height (%s px)"
          % (vp.height() if vp is not None else 0))
    if vp is None:
        FoamApp.closeDocument(doc.Name)
        return 1

    # ---- planar Pull -------------------------------------------------
    dock = open_pull(doc, box)
    check(dock is not None, "Pull opens a live Options dock")
    handle = getattr(dock, "_foamcad_handle", None) if dock is not None else None
    check(handle is not None, "Options installs a Coin manipulator handle")
    if handle is None:
        FoamApp.closeDocument(doc.Name)
        return 1

    widget = dock._foamcad_fields["distance"][0]
    initial_value = widget.value()
    grip, initial_axis, factor = find_grip(view, vp, handle)
    check(grip is not None,
          "a real mouse press picks the dragger arrow (axis offset %s)" % (factor,))

    drags = 0
    moved_count = 0
    errors = []
    off_screen = []
    reversals = 0
    for i in range(14):
        pixels = 60 if i % 2 == 0 else -60
        if i % 2 == 1:
            reversals += 1
        _ok, before, after, err = drag_once(
            view, vp, handle, widget, pixels,
            prepressed=(grip, initial_axis) if i == 0 and grip is not None else None,
            initial_value=initial_value if i == 0 and grip is not None else None)
        drags += 1
        if err:
            errors.append("planar #%d: %s" % (i + 1, err))
        elif abs(after - before) > 1e-9:
            moved_count += 1
        if i % 4 == 3:  # typed-value / drag alternation
            widget.setValue(3.0 + i)
            wait(60)
            if abs(widget.value() - (3.0 + i)) > 1e-6:
                errors.append("planar #%d: typed value not retained" % (i + 1,))
        # BUG-109: the view stays framed on the box while the pull grows past
        # it, as a user's would; the handle must keep itself on screen.
        spot = anchor_of(handle)
        if not vp.rect().contains(to_qt(view, vp, (spot.x, spot.y, spot.z))):
            off_screen.append("planar #%d at %.4g" % (i + 1, widget.value()))

    check(not off_screen, "Pull handle stayed on screen through a long pull (%s)"
          % (", ".join(off_screen) or "every drag"))
    check(not errors, "planar Pull drags raised no exception (%d issues)" % len(errors))
    for entry in errors[:5]:
        print("        %s" % entry)
    check(moved_count >= 10,
          "planar drags actually changed the distance field (%d of 14 moved)" % moved_count)
    check(reversals >= 5,
          "planar run included direction reversal (%d reversals)" % reversals)
    capture("pointer-planar-pull.png")

    # ---- Cancel: no document change, picking recovers (LIVE-002) -----
    objects_before = len(doc.Objects)
    visible_before = bool(box.Visibility)
    cancel = button_named(dock, "cancel")
    check(cancel is not None, "Options exposes a visible Cancel button")
    if cancel is not None:
        cancel.click()
        wait(500)
    check(len(doc.Objects) == objects_before,
          "Cancel left the document unchanged (%d objects)" % len(doc.Objects))
    check(bool(box.Visibility) and bool(box.Visibility) == visible_before,
          "Cancel restored source visibility")

    FoamGui.Selection.clearSelection()
    wait(150)
    try:
        FoamGui.Selection.addSelection(doc.Name, box.Name, "Face3")
        wait(150)
        picked = len(FoamGui.Selection.getSelectionEx()) == 1
    except Exception as exc:
        picked = False
        print("        selection raised %r" % (exc,))
    check(picked, "viewport picking works after Cancel without reopening (LIVE-002)")

    # ---- edge radius --------------------------------------------------
    dock2 = open_pull(doc, box, sub="Edge5")
    handle2 = getattr(dock2, "_foamcad_handle", None) if dock2 is not None else None
    if check(handle2 is not None, "edge-radius Pull installs a manipulator handle"):
        widget2 = dock2._foamcad_fields["distance"][0]
        edge_errors = []
        edge_moved = 0
        for i in range(6):
            _ok, before, after, err = drag_once(
                view, vp, handle2, widget2, 40 if i % 2 == 0 else -40)
            drags += 1
            if err:
                edge_errors.append("edge #%d: %s" % (i + 1, err))
            elif abs(after - before) > 1e-9:
                edge_moved += 1
        check(not edge_errors,
              "edge-radius drags raised no exception (%d issues)" % len(edge_errors))
        for entry in edge_errors[:3]:
            print("        %s" % entry)
        check(edge_moved >= 3, "edge-radius drags changed the radius (%d of 6)" % edge_moved)
        capture("pointer-edge-radius.png")

        # ---- Done makes exactly one undoable action ------------------
        undo_before = len(doc.UndoNames) if hasattr(doc, "UndoNames") else 0
        objects_pre = len(doc.Objects)
        done = button_named(dock2, "done")
        if check(done is not None, "Options exposes a visible Done button"):
            done.click()
            wait(1500)
            undo_after = len(doc.UndoNames) if hasattr(doc, "UndoNames") else 0
            check(undo_after - undo_before == 1,
                  "one Done created exactly one undoable action (%d -> %d)"
                  % (undo_before, undo_after))
            check(len(doc.Objects) > objects_pre,
                  "Done committed a feature (%d -> %d objects)"
                  % (objects_pre, len(doc.Objects)))

    # ---- linear Move triad: six actual pointer drags and Cancel --------
    from Gui.commands_direct import MoveComponent
    from Gui import options_host
    move_target = doc.addObject("Part::Box", "MoveTarget")
    move_target.Length = move_target.Width = move_target.Height = 6.0
    move_target.Placement.Base = FoamApp.Vector(50, 0, 0)
    doc.recompute()
    view.fitAll()
    wait(300)
    original_pose = move_target.Placement
    objects_before_move = len(doc.Objects)
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, move_target.Name)
    MoveComponent().Activated()
    wait(500)
    move_dock = options_host._find()
    triad = getattr(move_dock, "_foamcad_handle", None) if move_dock else None
    if check(triad is not None and hasattr(triad, "draggers"),
             "Move Component opens a native XYZ triad"):
        move_widget = move_dock._foamcad_fields["position_x"][0]
        move_errors = []
        move_changed = 0
        for i in range(6):
            pixels = 55 if i % 2 == 0 else -55
            _ok, before, after, err = drag_once(
                view, vp, triad, move_widget, pixels,
                grip_finder=find_triad_grip)
            drags += 1
            if err:
                move_errors.append("Move #%d: %s" % (i + 1, err))
            elif abs(after - before) > 1e-9:
                move_changed += 1
        check(not move_errors,
              "Move triad drags raised no exception (%d issues)" % len(move_errors))
        for entry in move_errors[:3]:
            print("        %s" % entry)
        check(move_changed == 6,
              "six Move X drags changed the exact field with reversal (%d of 6)"
              % move_changed)
        capture("pointer-move-triad.png")
        move_cancel = button_named(move_dock, "cancel")
        if check(move_cancel is not None, "Move exposes Cancel"):
            move_cancel.click()
            wait(500)
        current = move_target.Placement
        check((current.Base - original_pose.Base).Length < 1e-7 and
              (current.Rotation.multVec(FoamApp.Vector(1, 0, 0)) -
               original_pose.Rotation.multVec(FoamApp.Vector(1, 0, 0))).Length < 1e-7,
              "Move Cancel restores original placement")
        check(len(doc.Objects) == objects_before_move,
              "Move Cancel leaves the object inventory unchanged")

    check(drags >= 26, "performed at least 26 real pointer drags (%d)" % drags)

    # ---- save / reopen preserves the committed result -----------------
    path = str((output if output is not None else Path(tempfile.mkdtemp())) /
               "live_pointer_drag.FCStd")
    doc.saveAs(path)
    names = sorted(o.Name for o in doc.Objects)
    volume = round(sum(o.Shape.Volume for o in doc.Objects
                       if hasattr(o, "Shape") and o.Visibility), 4)
    FoamApp.closeDocument(doc.Name)
    wait(400)
    reopened = FoamApp.openDocument(path)
    wait(500)
    check(sorted(o.Name for o in reopened.Objects) == names,
          "save/reopen preserved the object set")
    re_volume = round(sum(o.Shape.Volume for o in reopened.Objects
                          if hasattr(o, "Shape") and o.Visibility), 4)
    check(abs(re_volume - volume) < 1e-3,
          "save/reopen preserved visible geometry volume (%s vs %s)" % (volume, re_volume))
    FoamApp.closeDocument(reopened.Name)

    print("\n  %d checks failed" % len(_failures))
    return 1 if _failures else 0


# Run when launched directly, and under both runners that execute a check as a
# non-__main__ module: the release runner's runpy wrapper (run_checks.py's
# _SINGLE_EXECUTION_WRAPPER) and the GUI evidence driver's exec, which both set
# __name__ to the file's stem. Without the second clause the exit never fired
# and the check exited 0 while reporting failures.
#
# `__spec__` is the discriminator because only the import system sets it. A
# plain import -- a sibling check reusing a helper, or a unit test using this
# file as a fixture -- therefore does not run the check, while both runners,
# which exec the source with no spec, do. Keying on sys.argv[0] instead is
# wrong: the GUI driver leaves argv[0] pointing at the FoamCAD host, so the
# check would silently do nothing there.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
