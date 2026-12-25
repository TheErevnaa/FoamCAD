# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5061: a plain click on an in-canvas handle leaves its value as it was, to the last digit.

The release of every press on a handle ran the drag step once more, and that step rounds to the drag increment (0.5 mm,
1 degree) and to a vertex under the pointer: a click on the arrow of a Thicken offset of 0.004 mm made it 1.5 mm, and
the form took it for a typed value, which the next click in the empty view applied.

With real mouse events on the 3D view, the increment on, for a length (Pull), an angle (Draft), a radius (Round Edge)
and both offsets of Thicken:
  - a click, with nothing and then with a vertex under the pointer, keeps the value; no undo step; the form does not
    count it as typed;
  - a drag of a few pixels changes the value to a step of the increment, and counts as typed;
  - a drag that comes back to its start, then released, leaves the start value;
  - BUG-5062: a value the program sets after a drag shows in the in-canvas box and stays: the box still had the drag's
    text, and leaving the form took it for a typed value (with FoamCAD's window active, and behind another program);
  - text really typed into that box is still the user's: a click on empty canvas applies it, a value the program sets
    meanwhile does not wipe it, nor does another program coming to the front (BUG-4975); once accepted with Tab, a
    value the program sets shows as after a drag;
  - a double click on the in-canvas label puts the keyboard into its box and keeps the value.

Run: python Distribution/gui_evidence.py --script Test/bug5061_handle_click_gui_check.py
"""
import sys
import time
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
import shiboken6
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from _edge_surface_live import PressLog  # noqa: E402
from another_program import another_program  # noqa: E402
from Gui import input_tools, manipulator, options_host  # noqa: E402

E, Qt = QtCore.QEvent, QtCore.Qt
V = App.Vector
failed, passed = [], [0]


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
    if ok:
        passed[0] += 1
    else:
        failed.append(label)
    return bool(ok)


def settle(ms):
    QtTest.QTest.qWait(ms)


def wait_for(condition, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        settle(100)
    return False


def front():
    """The main window active, as a user's click makes it: a box in the view hears no key otherwise."""
    window = Gui.getMainWindow()

    def active():
        if QtWidgets.QApplication.activeWindow() is window:
            return True
        window.raise_()
        window.activateWindow()
        settle(900)
        return False
    return wait_for(active, 30.0)


def canvas():
    sub = Gui.getMainWindow().findChild(QtWidgets.QMdiArea).currentSubWindow()
    return sub.findChild(QtWidgets.QGraphicsView).viewport()


def mouse(widget, kind, at, buttons):
    at = QtCore.QPointF(at)
    QtWidgets.QApplication.sendEvent(widget, QtGui.QMouseEvent(
        kind, at, QtCore.QPointF(widget.mapToGlobal(at)),
        Qt.NoButton if kind == E.MouseMove else Qt.LeftButton, buttons, Qt.NoModifier))


def rows(doc):
    return {r["id"]: r for r in input_tools._state(doc, {}).get("handles", [])}


def typed(dock):
    """The names the form counts as edited by the user (options_host.show_options ``edited``)."""
    leave = dock._foamcad_leave
    return set(dict(zip(leave.__code__.co_freevars, leave.__closure__))["edited"].cell_contents)


def find_handle(dock, name):
    main = dock._foamcad_handle
    return next(h for h in [main] + list(main.companions) if h.name == name)


def set_value(dock, name, value):
    """The value put into the form by the program: no keyboard in the box, so it does not count as typed."""
    canvas().setFocus()
    dock._foamcad_fields[name][0].setValue(value)
    settle(900)


def step(kind):
    return manipulator.drag_increment(kind)


def on_step(value, size):
    return abs(value / size - round(value / size)) < 1e-6


def click(doc, dock, name, value, label, vertex=False):
    label += ", vertex under the pointer" if vertex else ""
    row = rows(doc).get(name)
    if not check(row is not None and row["inside"] and row["grabbable"], "%s: the handle can be pressed" % label, row):
        return None
    box, vp, at = dock._foamcad_fields[name][0], canvas(), QtCore.QPointF(*row["pixel"])
    undo0, typed0, value0, seen = doc.UndoCount, typed(dock), box.value(), []
    box.valueChanged.connect(lambda *_: seen.append(box.value()))
    check(abs(value0 - value) < 1e-9 and name not in typed0, "%s: starts at %g, not typed" % (label, value),
          "value %r typed %s" % (value0, sorted(typed0)))
    mouse(vp, E.MouseMove, at, Qt.NoButton)
    settle(60)
    mouse(vp, E.MouseButtonPress, at, Qt.LeftButton)
    settle(60)
    held = bool(find_handle(dock, name).moving)
    mouse(vp, E.MouseButtonRelease, at, Qt.NoButton)
    settle(700)
    check(held, "%s: the press takes the handle" % label)
    if vertex and not shiboken6.isValid(box):
        # the click is a pick of the vertex as well (BUG-297), and the tool started again on that
        check(not seen, "%s: a click keeps the value to the last digit" % label, "%r, then %s" % (value0, seen))
        return row
    check(not seen and box.value() == value0, "%s: a click keeps the value to the last digit" % label,
          "%r -> %r, on the way %s" % (value0, box.value(), seen))
    check(typed(dock) == typed0, "%s: a click is no typed value" % label,
          "%s -> %s" % (sorted(typed0), sorted(typed(dock))))
    check(doc.UndoCount == undo0 and dock.isVisible(), "%s: a click makes no undo step and leaves the tool open" % label,
          "undo %d -> %d" % (undo0, doc.UndoCount))
    return row


def drag(doc, dock, name, label, back):
    """Drag along the handle's own path by 1.6 steps (6 pixels at least); *back*: to the start again before release."""
    row, box, vp = rows(doc)[name], dock._foamcad_fields[name][0], canvas()
    handle = find_handle(dock, name)
    size = step(handle.fields[name].kind)
    (x0, y0), (x1, y1) = row["drag_path"][0], row["drag_path"][-1]
    length = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** .5
    if row["role"] == "angle":
        reach = 1.6 * size * manipulator.ANGLE_DRAG_PX_PER_DEGREE
    else:
        reach = 1.6 * size * row["pixels_per_mm"]
    reach = min(length, max(6.0, reach))
    value0, seen = box.value(), []
    points = [QtCore.QPointF(x0 + (x1 - x0) * reach / length * k / 6.0, y0 + (y1 - y0) * reach / length * k / 6.0)
              for k in range(7)]
    mouse(vp, E.MouseMove, points[0], Qt.NoButton)
    settle(60)
    log = PressLog(doc)
    mouse(vp, E.MouseButtonPress, points[0], Qt.LeftButton)
    log.close()
    settle(60)
    held = handle.moving
    print("   %s, read at %s grabbable %s: held %s, %s" % (label, row["pixel"], row["grabbable"], held, log.said()),
          flush=True)
    check(held, "%s: the press of the drag takes the handle" % label)
    for at in points[1:] + (points[-2::-1] if back else []):
        mouse(vp, E.MouseMove, at, Qt.LeftButton)
        settle(40)
        seen.append(round(box.value(), 6))
    mouse(vp, E.MouseButtonRelease, points[0] if back else points[-1], Qt.NoButton)
    settle(700)
    if back:
        check(any(abs(v - value0) > 1e-6 for v in seen) and box.value() == value0,
              "%s: a drag that comes back to its start leaves the start value" % label,
              "%r, on the way %s, released at %r" % (value0, seen, box.value()))
    else:
        check(box.value() != value0 and on_step(box.value(), size) and name in typed(dock),
              "%s: a drag of %d pixels changes the value to a step of %g and counts as typed" % (label, reach, size),
              "%r, on the way %s, released at %r, typed %s" % (value0, seen, box.value(), sorted(typed(dock))))


def has_keyboard(edit):
    """Also while FoamCAD's window is not the active one: the keyboard is then with the widget its window keeps."""
    return edit.window().focusWidget() is edit


def set_after_drag(doc, dock, name, label):
    """BUG-5062: a drag with the keyboard in the box, then the program sets another value: the box shows it, and
    leaving the form keeps it."""
    dock._foamcad_handle.pill.line_edit.setFocus(Qt.MouseFocusReason)
    settle(200)
    drag(doc, dock, name, label, back=False)
    box, pill = dock._foamcad_fields[name][0], dock._foamcad_handle.pill
    dragged, had, active = box.value(), has_keyboard(pill.line_edit), pill.line_edit.hasFocus()
    box.setValue(3.7)
    settle(600)
    text = pill.line_edit.text()
    pill.take_typed_text()  # what every way of leaving the form does first (options_host flush_input)
    check(had and text == "3.7" and abs(box.value() - 3.7) < 1e-9,
          "%s: a value set after the drag shows in the box and stays" % label,
          "dragged to %r, window active %s, the box had the keyboard %s and shows %r, value %r"
          % (dragged, active, had, text, box.value()))


def label_double_click(doc, dock, name, label):
    key = rows(doc)[name].get("canvas_label")
    if key:
        frame = Gui.getMainWindow().findChild(QtWidgets.QFrame, key)
        edit = frame.findChild(QtWidgets.QLineEdit)
    else:
        pill = dock._foamcad_handle.pill
        frame, edit = pill.widget, pill.line_edit
    front()
    canvas().setFocus()
    settle(200)
    caption = next(c for c in frame.findChildren(QtWidgets.QLabel) if c.isVisible() and c.text().strip())
    at, value0, undo0 = QtCore.QPointF(caption.rect().center()), dock._foamcad_fields[name][0].value(), doc.UndoCount
    had = has_keyboard(edit)
    for kind, buttons in ((E.MouseButtonPress, Qt.LeftButton), (E.MouseButtonRelease, Qt.NoButton),
                          (E.MouseButtonDblClick, Qt.LeftButton), (E.MouseButtonRelease, Qt.NoButton)):
        mouse(caption, kind, at, buttons)
        settle(60)
    settle(300)
    check(not had and has_keyboard(edit) and dock._foamcad_fields[name][0].value() == value0 and doc.UndoCount == undo0,
          "%s: a double click on the in-canvas label opens its box and keeps the value" % label,
          "%s, focus %s -> %s, value %r -> %r" % (frame.objectName(), had, has_keyboard(edit), value0,
                                                 dock._foamcad_fields[name][0].value()))


def open_tool(doc, command, tool, picks):
    options_host.save_options(tool, {})  # the tool starts from its defaults, not from an earlier run's values
    Gui.Selection.clearSelection()
    for name, sub in picks:
        Gui.Selection.addSelection(doc.Name, name, sub)
    settle(300)
    Gui.runCommand(command)
    settle(900)
    return options_host._find()


def close_tool():
    dock = options_host._find()
    if dock is not None and dock.isVisible():
        dock._foamcad_close()
    from Gui import toolmode
    toolmode.disarm("check")
    settle(400)


def under_pointer(doc, dock, name, size):
    """The world point on the pointer's ray at the handle's grab pixel, *size* mm further along the handle's axis than
    the ray's nearest point to it: a vertex there makes a drag value differ by about *size*."""
    view = Gui.getDocument(doc.Name).ActiveView
    vp, row, handle = canvas(), rows(doc)[name], find_handle(dock, name)
    ratio = vp.devicePixelRatioF()
    x, y = round(row["pixel"][0] * ratio), round((vp.height() - row["pixel"][1]) * ratio - 1)
    on_ray, ray = view.getPoint(x, y), view.getViewDirection()
    axis = V(handle.direction)
    axis.normalize()
    start = handle.handle_point()
    along = ray.dot(axis)
    return on_ray + ray * (((start - on_ray).dot(axis) + size) / along)


def snap_seen(doc, name):
    """The marker vertex is among what the view finds at the handle's pixel; and what it finds there."""
    view, vp, row = Gui.getDocument(doc.Name).ActiveView, canvas(), rows(doc)[name]
    ratio = vp.devicePixelRatioF()
    at = (round(row["pixel"][0] * ratio), round((vp.height() - row["pixel"][1]) * ratio - 1))
    found = [(i.get("Object"), i.get("Component")) for i in view.getObjectsInfo(at) or ()]
    return any(o == "Mark" and str(c).startswith("Vertex") for o, c in found), found


def quiet_pick(doc, command, tool, picks, oblique):
    """The first of *picks* whose handle has nothing else, or the pick itself, behind the pixel it is pressed at: a click
    on a handle also picks what lies behind it (BUG-297), and a new pick opens the form again for that one.
    *oblique*: its axis is not square to the view, else no vertex under the pointer is further along it."""
    view, vp = Gui.getDocument(doc.Name).ActiveView, canvas()
    ratio = vp.devicePixelRatioF()
    for pick in picks:
        dock = open_tool(doc, command, tool, [pick])
        handle = getattr(dock, "_foamcad_handle", None) if dock is not None else None
        row = rows(doc).get(handle.name) if handle is not None else None
        square = oblique and abs(view.getViewDirection().dot(V(handle.direction).normalize())) < .1 if row else True
        if row is not None and row["inside"] and row["grabbable"] and not square:
            at = (round(row["pixel"][0] * ratio), round((vp.height() - row["pixel"][1]) * ratio - 1))
            behind = [(i.get("Object"), i.get("Component")) for i in view.getObjectsInfo(at) or ()]
            if not behind or behind[0] == pick:
                close_tool()
                print("   %s on %s (behind the handle: %s)" % (command, pick, behind[:1]), flush=True)
                return [pick]
        close_tool()
    return picks[:1]


def scenario(title, command, tool, make, picks, fields):
    """*picks*: what the tool may be started on; *fields*: {name: (start value, mm of the vertex off the handle or
    None)}."""
    doc = App.newDocument("Bug5061" + tool)
    try:
        make(doc)
        doc.recompute()
        view = Gui.getDocument(doc.Name).ActiveView
        view.setAnimationEnabled(False)
        view.viewIsometric()
        view.fitAll()
        settle(600)
        front()
        picks = quiet_pick(doc, command, tool, picks, any(off is not None for _value, off in fields.values()))
        for name, (value, off) in fields.items():
            label = title if len(fields) == 1 else "%s %s" % (title, name)
            mark = None
            for vertex in (False, True) if off is not None else (False,):
                dock = open_tool(doc, command, tool, picks)
                if not check(dock is not None and name in dock._foamcad_fields, "%s: the tool opens" % label):
                    return
                for other, (start, _off) in fields.items():
                    set_value(dock, other, start)
                if vertex:
                    seen, found = snap_seen(doc, name)
                    if not check(seen, "%s: a vertex lies under the pointer" % label, "%s, at %s, handle %s along %s" % (
                            found, mark, find_handle(dock, name).handle_point(), find_handle(dock, name).direction)):
                        continue
                if click(doc, dock, name, value, label, vertex) is None:
                    return
                if vertex:
                    continue
                mark = under_pointer(doc, dock, name, off) if off is not None else None
                label_double_click(doc, dock, name, label)
                set_value(dock, name, value)
                drag(doc, dock, name, label, back=True)
                set_value(dock, name, value)
                drag(doc, dock, name, label, back=False)
                set_value(dock, name, value)
                front()
                set_after_drag(doc, dock, name, label + ", keyboard in the box")
                if title.startswith("Pull"):
                    with another_program(check, settle):
                        set_value(dock, name, value)
                        set_after_drag(doc, dock, name, label + ", behind another program")
                    front()
                close_tool()
                if mark is not None:
                    point = doc.addObject("Part::Feature", "Mark")
                    point.Shape = Part.Vertex(mark)
                    doc.recompute()
                    settle(300)
            close_tool()
            if mark is not None:
                doc.removeObject("Mark")
                doc.recompute()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, "%s: runs to its end" % title, traceback.format_exc()[-300:])
    finally:
        close_tool()
        App.closeDocument(doc.Name)
        settle(300)


def type_text(dock, text):
    """Keys into the in-canvas box, as after a click in it."""
    edit = dock._foamcad_handle.pill.line_edit
    edit.setFocus(Qt.MouseFocusReason)
    settle(150)
    edit.selectAll()
    QtTest.QTest.keyClicks(edit, text)
    settle(150)
    return edit


def click_outside(doc):
    vp, view = canvas(), Gui.getDocument(doc.Name).ActiveView
    ratio = vp.devicePixelRatioF()
    at = next(QtCore.QPointF(x, y) for x in range(12, vp.width() // 2, 25) for y in range(12, vp.height() // 2, 25)
              if not view.getObjectsInfo((round(x * ratio), round((vp.height() - y) * ratio - 1)))
              and vp.childAt(x, y) is None)
    mouse(vp, E.MouseMove, at, Qt.NoButton)
    settle(60)
    mouse(vp, E.MouseButtonPress, at, Qt.LeftButton)
    settle(60)
    mouse(vp, E.MouseButtonRelease, at, Qt.NoButton)


def typed_scenario():
    """What was typed into the in-canvas box of Pull stays the user's (D9, BUG-4975)."""
    doc = App.newDocument("Bug5062Typed")
    try:
        height = 10.0
        box(doc)
        doc.recompute()
        view = Gui.getDocument(doc.Name).ActiveView
        view.setAnimationEnabled(False)
        view.viewIsometric()
        view.fitAll()
        settle(600)

        def top():
            solids = [o for o in doc.Objects if getattr(o, "Shape", None) is not None and o.Shape.Solids
                      and o.ViewObject.Visibility]
            return max(solids, key=lambda o: o.Shape.BoundBox.ZMax)

        def start():
            front()
            body = top()
            face = next(i for i, f in enumerate(body.Shape.Faces, 1) if f.normalAt(0, 0).z > .9)
            return open_tool(doc, "FoamCAD_Pull", "Pull", [(body.Name, "Face%d" % face)])

        def applied(value, label):
            nonlocal height
            undo0 = doc.UndoCount
            click_outside(doc)
            done = wait_for(lambda: doc.UndoCount == undo0 + 1 and abs(top().Shape.BoundBox.ZMax - height - value) < 1e-6)
            check(done, label, "height %g -> %g, undo %d -> %d" % (height, top().Shape.BoundBox.ZMax, undo0,
                                                                  doc.UndoCount))
            height = top().Shape.BoundBox.ZMax
            close_tool()

        dock = start()
        type_text(dock, "2.3")
        applied(2.3, "typed 2.3: a click on empty canvas applies it")

        dock = start()
        edit = type_text(dock, "3.1")
        dock._foamcad_fields["distance"][0].setValue(5.0)
        settle(400)
        check(edit.text() == "3.1", "typed 3.1, not accepted yet: a value set by the program does not wipe it", edit.text())
        applied(3.1, "typed 3.1: it is what a click on empty canvas applies")

        dock = start()
        edit = type_text(dock, "1.7")
        QtTest.QTest.keyClick(edit, Qt.Key_Tab)
        settle(400)
        field = dock._foamcad_fields["distance"][0]
        taken = field.value()
        field.setValue(4.4)
        settle(400)
        shown = dock._foamcad_handle.pill.line_edit.text()
        check(abs(taken - 1.7) < 1e-9 and shown == "4.4", "typed 1.7 and accepted with Tab: a value the program sets then "
              "shows in the box", "accepted %r, box %r, value %r" % (taken, shown, field.value()))
        applied(4.4, "and is what a click on empty canvas applies")

        # Another program coming in front is no leaving of the box: "2." stays as it is (BUG-5064)
        dock = start()
        edit = type_text(dock, "2.")
        with another_program(check, settle):
            check(edit.text() == "2.", "half typed '2.', then another program in front: it stays",
                  "box %r, value %r" % (edit.text(), dock._foamcad_fields["distance"][0].value()))
            applied(2.0, "and a click on empty canvas applies it")
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, "typed values: runs to its end", traceback.format_exc()[-300:])
    finally:
        close_tool()
        App.closeDocument(doc.Name)
        settle(300)


def box(doc):
    solid = doc.addObject("Part::Feature", "Body")
    solid.Shape = Part.makeBox(30, 20, 10)


def plate(doc):
    sheet = doc.addObject("Part::Feature", "Sheet")
    sheet.Shape = Part.makePlane(60, 60, V(-30, -30, 0))


def main():
    check(step("length") == .5 and step("angle") == 1.0, "the drag increment is on",
          "length %g mm, angle %g deg" % (step("length"), step("angle")))
    scenario("Pull (length)", "FoamCAD_Pull", "Pull", box, [("Body", "Face6")], {"distance": (2.3, .4)})
    scenario("Draft (angle)", "FoamCAD_Draft", "Draft", box, [("Body", "Face%d" % i) for i in range(1, 5)],
             {"angle": (2.3, None)})
    scenario("Round Edge (radius)", "FoamCAD_DirectPullEdgeRound", "Pull", box,
             [("Body", "Edge%d" % i) for i in (10, *range(1, 10), 11, 12)], {"distance": (2.3, .4)})
    scenario("Thicken (offset)", "FoamCAD_SurfaceThicken", "SurfaceThicken", plate, [("Sheet", "Face1")],
             {"offset1": (2.3, .4), "offset2": (1.3, .4)})
    typed_scenario()
    print("BUG-5061: %d passed, %d failed" % (passed[0], len(failed)), flush=True)


main()
if failed:
    raise RuntimeError("; ".join(failed))
