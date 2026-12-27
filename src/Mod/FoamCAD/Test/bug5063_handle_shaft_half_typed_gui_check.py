# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5063 and BUG-5064: a drag handle's arrow takes a press on every pixel of its shaft, and a number half typed into
an in-canvas box waits while another program is in front.

BUG-5063: Coin's cube, the arrow's bar, lets a ray slip through where one of its edges faces the eye, so a press exactly
on the shaft's centre line picked what lies behind the handle. For Pull, the Move triad and surface Thicken, at several
sizes of the view: no pixel along the centre line, or one beside it, misses, and pixels clear of the bar are not the
handle's; a real press on the centre line takes the handle.

BUG-5064: "3." in the box became the value 2 when another program came in front, and the next digit replaced it. For the
value box (Pull, Draft, Round Edge) and the label of a second handle: the text stays, typing goes on in it, a value the
program sets does not wipe it; back in FoamCAD the box has the keyboard, Enter commits one undo step, a click on empty
canvas accepts, Esc cancels. Leaving the box inside FoamCAD takes the text as before.

Run: python Distribution/gui_evidence.py --script Test/bug5063_handle_shaft_half_typed_gui_check.py
"""
import sys
import time
import traceback
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from pivy import coin
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from another_program import another_program  # noqa: E402
from Gui import input_tools, options_host  # noqa: E402

E, Qt = QtCore.QEvent, QtCore.Qt
failed, passed = [], [0]


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
    if ok:
        passed[0] += 1
    else:
        failed.append(label)
    return bool(ok)


settle = QtTest.QTest.qWait


def wait_for(condition, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        settle(100)
    return False


def front():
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


def view_of(doc):
    return Gui.getDocument(doc.Name).ActiveView


def new_doc(name, plate=False):
    doc = App.newDocument(name)
    body = doc.addObject("Part::Feature", "Body")
    body.Shape = Part.makePlane(60, 60, App.Vector(-30, -30, 0)) if plate else Part.makeBox(30, 20, 10)
    doc.recompute()
    view = view_of(doc)
    view.setAnimationEnabled(False)
    view.viewIsometric()
    view.fitAll()
    settle(600)
    front()
    return doc


def open_tool(doc, command, tool, pick):
    options_host.save_options(tool, {})  # from its defaults, not from an earlier run's values
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, *pick)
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


# ---- BUG-5063 ----

def bars(view):
    """The two ends of the bar of every arrow on screen, in view pixels, as the scene draws them now."""
    root = view.getViewer().getSoRenderManager().getSceneGraph()
    region = view.getViewer().getSoRenderManager().getViewportRegion()
    deep = coin.SoBaseKit.isSearchingChildren()
    coin.SoBaseKit.setSearchingChildren(True)
    try:
        search = coin.SoSearchAction()
        search.setType(coin.SoCube.getClassTypeId())
        search.setInterest(coin.SoSearchAction.ALL)
        search.apply(root)
        found, paths = [], search.getPaths()
        for i in range(paths.getLength()):
            path = coin.cast(paths[i], "SoFullPath")
            kinds = [path.getNode(k).getTypeId().getName().getString() for k in range(path.getLength())]
            if "Translate1Dragger" not in kinds:
                continue
            place = coin.SoGetMatrixAction(region)
            place.apply(path)
            matrix, half = place.getMatrix(), path.getTail().width.getValue() / 2
            ends = [matrix.multVecMatrix(coin.SbVec3f(x, 0, 0)) for x in (-half, half)]
            found.append(tuple(pixel(view, App.Vector(*e.getValue())) for e in ends))
        return found
    finally:
        coin.SoBaseKit.setSearchingChildren(deep)


def pixel(view, point):
    vp = canvas()
    x, y = view.getPointOnViewport(point)
    ratio = vp.devicePixelRatioF()
    return x / ratio, vp.height() - (y + 1) / ratio


def takes(view, at):
    return input_tools._front_dragger(view, canvas(), at) is not None


def along(bar, beside=0.0):
    """The pixels nearest to the line *beside* pixels off the bar's centre line, its middle nine tenths."""
    (x0, y0), (x1, y1) = bar
    length = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** .5
    ux, uy = (x1 - x0) / length, (y1 - y0) / length
    steps = int(length * .9 * 2)
    out = []
    for k in range(steps + 1):
        t = length * .05 + k / 2.0
        at = (round(x0 + ux * t - uy * beside), round(y0 + uy * t + ux * beside))
        if at not in out:
            out.append(at)
    return out


def press_takes(at):
    """A real press at *at* moves a handle: it is held, and let go where it was pressed."""
    vp, point = canvas(), QtCore.QPointF(*at)
    dock = options_host._find()
    handle = dock._foamcad_handle
    handle = getattr(handle, "active", None) or handle
    mouse(vp, E.MouseMove, point, Qt.NoButton)
    settle(60)
    mouse(vp, E.MouseButtonPress, point, Qt.LeftButton)
    settle(60)
    held = any(getattr(h, "moving", False) for h in [handle] + list(getattr(handle, "companions", ()) or ()))
    mouse(vp, E.MouseButtonRelease, point, Qt.NoButton)
    settle(300)
    return held


def shaft(title, command, tool, pick, plate=False, press=True, sizes=12):
    doc = new_doc("Bug5063" + tool, plate)
    try:
        dock = open_tool(doc, command, tool, pick)
        if not check(dock is not None, "%s: the tool opens" % title):
            return
        view = view_of(doc)
        height = view.getCameraNode().height.getValue()
        looked, missed, beside = 0, [], []
        for k in range(sizes):
            view.getCameraNode().height.setValue(height * (1 + .037 * k))
            settle(200)  # the handle follows the camera
            for bar in bars(view):
                if ((bar[1][0] - bar[0][0]) ** 2 + (bar[1][1] - bar[0][1]) ** 2) ** .5 < 25:
                    continue  # it points at the eye
                line = along(bar)
                looked += len(line)
                holes = [at for at in line if not takes(view, at)]
                missed += [(k, at) for at in holes]
                if k == 0:
                    beside += [at for at in along(bar, 12.0) + along(bar, -12.0) if takes(view, at)
                               and all(abs(((b[1][0] - b[0][0]) * (b[0][1] - at[1]) - (b[0][0] - at[0])
                                            * (b[1][1] - b[0][1]))) > 11 * 25 for b in bars(view) if b is not bar)]
        check(looked > 100 and not missed, "%s: every pixel on the shaft's centre line is the handle's" % title,
              "%d of %d miss: %s" % (len(missed), looked, missed[:6]))
        check(title.startswith("Move") or not beside, "%s: 12 pixels beside the shaft the handle takes no press" % title,
              beside[:6])
        view.getCameraNode().height.setValue(height)
        settle(400)
        if press:
            line = along(bars(view)[0])
            got = [(at, press_takes(at)) for at in line[len(line) // 4::max(1, len(line) // 6)][:4]
                   if vp_free(at)]
            check(got and all(h for _at, h in got), "%s: a real press on the centre line takes the handle" % title, got)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, "%s: runs to its end" % title, traceback.format_exc()[-300:])
    finally:
        close_tool()
        App.closeDocument(doc.Name)
        settle(300)


def vp_free(at):
    return canvas().childAt(int(at[0]), int(at[1])) is None


# ---- BUG-5064 ----

def type_text(edit, text):
    def keyboard():  # other checks on the machine may put their window in front at any moment
        front()
        if not edit.hasFocus():
            edit.setFocus(Qt.MouseFocusReason)
        settle(400)
        return edit.hasFocus()
    check(wait_for(keyboard, 60.0), "set-up: FoamCAD in front, the box has the keyboard")
    edit.selectAll()
    QtTest.QTest.keyClicks(edit, text)
    settle(150)


def keyboard_in(edit):
    return edit.window().focusWidget() is edit


def click_outside(doc):
    vp, view = canvas(), view_of(doc)
    ratio = vp.devicePixelRatioF()
    at = next(QtCore.QPointF(x, y) for x in range(12, vp.width() // 2, 25) for y in range(12, vp.height() // 2, 25)
              if not view.getObjectsInfo((round(x * ratio), round((vp.height() - y) * ratio - 1)))
              and vp.childAt(x, y) is None)
    for kind, buttons in ((E.MouseMove, Qt.NoButton), (E.MouseButtonPress, Qt.LeftButton),
                          (E.MouseButtonRelease, Qt.NoButton)):
        mouse(vp, kind, at, buttons)
        settle(60)


def volume(doc):
    return max(o.Shape.Volume for o in doc.Objects if getattr(o, "Shape", None) is not None and o.Shape.Solids
               and o.ViewObject.Visibility)


#: title: command, tool, pick, field, the volume of the 30 x 20 x 10 box once 3.6 is applied (None: only that it changed)
TOOLS = {"Pull": ("FoamCAD_Pull", "Pull", ("Body", "Face6"), "distance", 30 * 20 * 13.6),
         "Draft": ("FoamCAD_Draft", "Draft", ("Body", "Face1"), "angle", None),
         "Round Edge": ("FoamCAD_DirectPullEdgeRound", "Pull", ("Body", "Edge1"), "distance", None)}


def half_typed(title, way):
    """"3.", another program in front and FoamCAD back, "6", then *way*: Enter, a click on empty canvas, or Esc."""
    command, tool, pick, name, expected = TOOLS[title]
    label = "%s, %s" % (title, way)
    doc = new_doc("Bug5064")
    try:
        dock = open_tool(doc, command, tool, pick)
        if not check(dock is not None and name in dock._foamcad_fields, "%s: the tool opens" % label):
            return
        box, edit = dock._foamcad_fields[name][0], dock._foamcad_handle.pill.line_edit
        undo0, volume0 = doc.UndoCount, volume(doc)
        type_text(edit, "3.")
        settle(400)  # the panel follows every digit (BUG-5167)
        check(edit.text() == "3." and box.value() == 3.0, "%s: the panel follows the digits, the text stays" % label,
              "box %r, value %r" % (edit.text(), box.value()))
        with another_program(check, settle):
            check(edit.text() == "3." and box.value() == 3.0,
                  "%s: half typed '3.', another program in front leaves it" % label,
                  "box %r, value %r" % (edit.text(), box.value()))
            if way == "a click behind it":
                box.setValue(4.4)
                settle(400)
                check(edit.text() == "3.", "%s: a value the program sets meanwhile does not wipe it" % label, edit.text())
                QtTest.QTest.keyClicks(edit, "6")
                click_outside(doc)
                settle(300)
        if way != "a click behind it":
            front()
            settle(400)
            check(keyboard_in(edit) and edit.text() == "3.", "%s: back in FoamCAD the box has the keyboard and the text"
                  % label, "%s %r, keyboard %s" % (keyboard_in(edit), edit.text(),
                                                   QtWidgets.QApplication.focusWidget()))
            QtTest.QTest.keyClicks(QtWidgets.QApplication.focusWidget() or edit, "6")
            settle(200)
            check(edit.text() == "3.6", "%s: typing goes on in it" % label, edit.text())
            if way == "a click":
                click_outside(doc)
            else:
                QtTest.QTest.keyClick(edit, {"Enter": Qt.Key_Return, "Esc": Qt.Key_Escape}[way])
        if way == "Esc":
            settle(900)
            check(options_host._find() is None or not options_host._find().isVisible(), "%s: closes the tool" % label)
            check(doc.UndoCount == undo0 and volume(doc) == volume0, "%s: the model is as it was, no undo step" % label,
                  "undo %d -> %d" % (undo0, doc.UndoCount))
            return
        done = wait_for(lambda: doc.UndoCount > undo0 and abs(volume(doc) - volume0) > 1e-6)
        settle(500)
        check(done and doc.UndoCount == undo0 + 1 and (expected is None or abs(volume(doc) - expected) < 1e-3),
              "%s: 3.6 is applied in one undo step" % label,
              "volume %.4f -> %.4f, undo %d -> %d" % (volume0, volume(doc), undo0, doc.UndoCount))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, "%s: runs to its end" % label, traceback.format_exc()[-300:])
    finally:
        close_tool()
        App.closeDocument(doc.Name)
        settle(300)


def typed_behind():
    """Keys sent into the box while FoamCAD is behind: its panel field had the keyboard last, the box keeps the text."""
    doc = new_doc("Bug5064Behind")
    try:
        dock = open_tool(doc, "FoamCAD_Pull", "Pull", ("Body", "Face6"))
        box, edit = dock._foamcad_fields["distance"][0], dock._foamcad_handle.pill.line_edit
        front()
        box.setFocus(Qt.OtherFocusReason)
        settle(400)
        with another_program(check, settle):
            edit.setFocus(Qt.MouseFocusReason)
            edit.selectAll()
            QtTest.QTest.keyClicks(edit, "3.")
            settle(300)
        check(front(), "set-up: FoamCAD is back in front")
        settle(800)
        check(keyboard_in(edit) and edit.text() == "3.", "typed behind another program: FoamCAD back in front, the box "
              "has the keyboard and the text", "%s %r, value %r" % (keyboard_in(edit), edit.text(), box.value()))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, "typed behind: runs to its end", traceback.format_exc()[-300:])
    finally:
        close_tool()
        App.closeDocument(doc.Name)
        settle(300)


def inside_foamcad():
    """The text is taken as before when the box is left inside FoamCAD: the view, or another window of FoamCAD."""
    doc = new_doc("Bug5064Inside")
    other = QtWidgets.QDialog(Gui.getMainWindow())
    try:
        for where in ("the view", "another window of FoamCAD"):
            dock = open_tool(doc, "FoamCAD_Pull", "Pull", ("Body", "Face6"))
            box, edit = dock._foamcad_fields["distance"][0], dock._foamcad_handle.pill.line_edit
            def leave():
                """Whether the box was left straight for *where*, with no other program in front before or meanwhile."""
                type_text(edit, "3.")
                if QtWidgets.QApplication.focusWidget() is not edit:
                    return False
                if where == "the view":
                    canvas().setFocus()
                    return True
                other.show()
                other.activateWindow()
                QtWidgets.QApplication.processEvents()
                if other.isActiveWindow():
                    return True
                other.hide()
                return False
            check(wait_for(leave, 120.0), "set-up: the box is left for %s" % where)
            settle(900)
            check(abs(box.value() - 3) < 1e-9 and edit.text() == "3", "the box left for %s: '3.' is taken as 3" % where,
                  "box %r, value %r" % (edit.text(), box.value()))
            other.hide()
            front()
            close_tool()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, "leaving inside FoamCAD: runs to its end", traceback.format_exc()[-300:])
    finally:
        other.deleteLater()
        close_tool()
        App.closeDocument(doc.Name)
        settle(300)


def second_label():
    """The label of a handle that has not the value box: Thicken's other offset."""
    doc = new_doc("Bug5064Label", plate=True)
    try:
        dock = open_tool(doc, "FoamCAD_SurfaceThicken", "SurfaceThicken", ("Body", "Face1"))
        entry = next(e for e in dock._foamcad_handle.layer.entries.values() if e.frame.isVisible())
        name, edit = entry.handle.name, entry.edit
        box = dock._foamcad_fields[name][0]
        before = box.value()
        type_text(edit, "3.")
        with another_program(check, settle):
            check(edit.text() == "3." and box.value() == before, "label of %s: another program in front leaves '3.'" % name,
                  "label %r, value %r -> %r" % (edit.text(), before, box.value()))
        front()
        settle(400)
        check(keyboard_in(edit) and edit.text() == "3.", "label of %s: back in FoamCAD it has the keyboard and the text"
              % name, "%s %r" % (keyboard_in(edit), edit.text()))
        QtTest.QTest.keyClicks(edit, "6")
        settle(200)
        check(edit.text() == "3.6", "label of %s: typing goes on in it" % name, edit.text())
        undo0 = doc.UndoCount
        click_outside(doc)
        check(wait_for(lambda: doc.UndoCount == undo0 + 1), "label of %s: a click on empty canvas commits one step" % name,
              "undo %d -> %d" % (undo0, doc.UndoCount))
        made = max((o.Shape.Volume for o in doc.Objects if getattr(o, "Shape", None) is not None and o.Shape.Solids),
                   default=0)
        print("   volume %.4f, %.4f mm thick" % (made, made / 3600), flush=True)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check(False, "label: runs to its end", traceback.format_exc()[-300:])
    finally:
        close_tool()
        App.closeDocument(doc.Name)
        settle(300)


shaft("Pull", "FoamCAD_Pull", "Pull", ("Body", "Face6"))
shaft("Move triad", "FoamCAD_DirectMoveBody", "Move", ("Body", ""), press=False, sizes=4)
shaft("Thicken", "FoamCAD_SurfaceThicken", "SurfaceThicken", ("Body", "Face1"), plate=True)
for way in ("Enter", "a click", "Esc", "a click behind it"):
    half_typed("Pull", way)
half_typed("Draft", "a click")
half_typed("Round Edge", "Enter")
typed_behind()
inside_foamcad()
second_label()
print("BUG-5063, BUG-5064: %d passed, %d failed" % (passed[0], len(failed)), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
