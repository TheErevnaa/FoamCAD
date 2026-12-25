# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-4101, every one-dimension size/offset arrow has one head.

    python Distribution/gui_evidence.py --script Test/bug4101_one_head_arrows_gui_check.py

The owner clicked a surface and saw an arrow with a head at both ends. Live, on real picks (each tool opened with
its command on the selection, as the ribbon does):

* Pull on a flat face (distance) and on a cylinder face; Move on a face (offset) and on a body (the X/Y/Z triad);
  surface Thicken (its skin handles and its direction arrow); Shell (thickness);
* every arrow shows one head (one cone in its normal and its active part; the stock dragger has two);
* a size arrow's head points along its axis for a positive value and turns for a negative one, typed or while a
  drag crosses zero, and the drag still goes both ways; the triad's heads sit on the + side, in the axis colours;
* the Thicken direction arrow shows one head for Normal and one, turned, for Reverse.

A screenshot of each state goes to ``FOAMCAD_SHOTS`` (default: a temp folder). The record line ends the run.
"""
import gc
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

import FoamApp
import FoamGui
import Part
from PySide6 import QtTest, QtWidgets
from pivy import coin

V = FoamApp.Vector
SHOTS = Path(os.environ.get("FOAMCAD_SHOTS") or tempfile.mkdtemp(prefix="foamcad-bug4101-"))
_failures = []
_passes = [0]
record = {}


def check(condition, text):
    condition = bool(condition)
    print("  [%s] %s" % ("PASS" if condition else "FAIL", text), flush=True)
    if condition:
        _passes[0] += 1
    else:
        _failures.append(text)
    return condition


def wait(ms=200):
    QtTest.QTest.qWait(ms)


def until(condition, timeout_s):
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if condition():
            return True
        wait(50)
    return bool(condition())


def cones(node):
    search = coin.SoSearchAction()
    search.setType(coin.SoCone.getClassTypeId())
    search.setInterest(coin.SoSearchAction.ALL)
    search.setSearchingAll(True)
    search.apply(node)
    return search.getPaths().getLength()


def heads(dragger):
    return [cones(dragger.getPart(name, False)) for name in ("translator", "translatorActive")]


def turn(handle):
    return round(handle.heads[0].scaleFactor.getValue()[0]) if handle.heads else None


def shot(tag):
    path = SHOTS / ("%s.png" % tag)
    try:
        FoamGui.activeDocument().activeView().saveImage(str(path), 1200, 800, "Current")
        record.setdefault("shots", []).append(str(path))
    except Exception as exc:  # noqa: BLE001 - a missing shot is reported, not fatal
        print("  (no screenshot %s: %s)" % (tag, exc), flush=True)


def options():
    window = FoamGui.getMainWindow()
    for dock in window.findChildren(QtWidgets.QDockWidget, "FoamCADOptions"):
        if dock.isVisible() and getattr(dock, "_foamcad_handle", None) is not None:
            return dock
    return None


def close_tool():
    dock = options()
    if dock is not None:
        dock._foamcad_close()
        wait(300)
    try:
        from Gui import toolmode
        toolmode.disarm("check")
    except Exception:  # noqa: BLE001 - nothing armed
        pass
    wait(200)


def open_tool(doc, command, picks):
    close_tool()
    FoamGui.Selection.clearSelection()
    for name, sub in picks:
        if sub:
            FoamGui.Selection.addSelection(doc.Name, name, sub)
        else:
            FoamGui.Selection.addSelection(doc.Name, name)
    wait(200)
    FoamGui.runCommand(command)
    until(lambda: options() is not None, 8.0)
    wait(500)
    return options()


def size_handles(dock):
    main = dock._foamcad_handle
    main = getattr(main, "active", None) or main  # Move's wrapper
    return main, [main] + list(getattr(main, "companions", ()) or ())


def drag(handle, travel):
    handle.on_start(handle.dragger)
    handle.dragger.translation = (travel, 0, 0)
    handle.on_motion(handle.dragger)


def size_family(tag, dock, field=None):
    """Every arrow of the open tool's size handle: one head, turned by the sign, typed and dragged."""
    main, handles = size_handles(dock)
    if not check(main is not None and hasattr(main, "heads"), "%s: the panel carries a size handle (%s)"
                 % (tag, type(main).__name__)):
        return
    name = field or main.name
    record[tag] = {"field": name, "handles": [(h.name, heads(h.dragger)) for h in handles]}
    check(all(heads(h.dragger) == [1, 1] for h in handles), "%s: every arrow has one head %s"
          % (tag, record[tag]["handles"]))
    widget = dock._foamcad_fields[main.name][0]
    start = widget.value()
    widget.setValue(abs(start) or 2.0)
    wait(300)
    check(turn(main) == 1, "%s: %s = %g, the head points along the arrow (%s)" % (tag, main.name, widget.value(),
                                                                                  turn(main)))
    shot("%s_plus" % tag)
    if widget.minimum() < 0:
        widget.setValue(-2.0)
        wait(300)
        check(turn(main) == -1, "%s: typed %g, the head turns (%s)" % (tag, widget.value(), turn(main)))
        shot("%s_minus" % tag)
        widget.setValue(1.0)
        wait(200)
        drag(main, -6.0 / max(main.scale, 1e-9))
        live = (widget.value(), turn(main))
        main.dragger.translation = (6.0 / max(main.scale, 1e-9), 0, 0)
        main.on_motion(main.dragger)
        back = (widget.value(), turn(main))
        main.on_finish(main.dragger)
        wait(300)
        check(live[0] < 0 and live[1] == -1, "%s: dragged back past zero, the head turns mid-drag %s" % (tag, live))
        check(back[0] > 0 and back[1] == 1, "%s: dragged forward again, it turns back %s" % (tag, back))
    else:
        before = widget.value()
        drag(main, 0.5 / max(main.scale, 1e-9))
        up = widget.value()
        main.dragger.translation = (-0.25 / max(main.scale, 1e-9), 0, 0)
        main.on_motion(main.dragger)
        down = widget.value()
        main.on_finish(main.dragger)
        wait(300)
        check(up > before and down < up and turn(main) == 1,
              "%s: a size that is never negative drags both ways (%g -> %g -> %g), head ahead (%s)"
              % (tag, before, up, down, turn(main)))
    pick = main.pick_style.style.getValue() if getattr(main, "pick_style", None) is not None else None
    check(pick == coin.SoPickStyle.SHAPE_ON_TOP, "%s: the arrow keeps its on-top pick style (%s)" % (tag, pick))


def fixture(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def face_index(obj, test):
    return next(i for i, f in enumerate(obj.Shape.Faces, 1) if test(f))


def top_face(obj):
    return face_index(obj, lambda f: type(f.Surface).__name__ == "Plane"
                      and abs(f.normalAt(*f.Surface.parameter(f.CenterOfMass)).z - 1) < 1e-6
                      and abs(f.CenterOfMass.z - obj.Shape.BoundBox.ZMax) < 1e-6)


def fresh(name):
    doc = FoamApp.newDocument(name)
    FoamApp.setActiveDocument(doc.Name)
    FoamGui.activeDocument().activeView().viewAxonometric()
    wait(300)
    return doc


def section(title):
    print("\n%s" % title, flush=True)


def pull(doc):
    section("Pull on a flat face and on a cylinder face")
    block = fixture(doc, "Block", Part.makeBox(40, 30, 20))
    FoamGui.SendMsgToActiveView("ViewFit")
    dock = open_tool(doc, "FoamCAD_Pull", [("Block", "Face%d" % top_face(block))])
    if check(dock is not None, "Pull opens on Block's top face"):
        size_family("pull_flat", dock)
    close_tool()
    rod = fixture(doc, "Rod", Part.makeCylinder(8, 30, V(80, 0, 0)))
    FoamGui.SendMsgToActiveView("ViewFit")
    side = face_index(rod, lambda f: type(f.Surface).__name__ == "Cylinder")
    dock = open_tool(doc, "FoamCAD_Pull", [("Rod", "Face%d" % side)])
    if check(dock is not None, "Pull opens on Rod's cylinder face"):
        record["pull_curved_mode"] = dock._foamcad_fields["mode"][0].currentText() \
            if "mode" in dock._foamcad_fields and hasattr(dock._foamcad_fields["mode"][0], "currentText") else None
        size_family("pull_curved", dock)
    close_tool()


def move(doc):
    section("Move: a face offset and the X/Y/Z triad")
    block = doc.getObject("Block")
    dock = open_tool(doc, "FoamCAD_MoveFace", [("Block", "Face%d" % top_face(block))])
    if check(dock is not None, "Move opens on Block's top face"):
        main, _ = size_handles(dock)
        if hasattr(main, "heads"):
            size_family("move_face", dock)
        else:
            check(False, "Move on a face shows its offset arrow (%s)" % type(main).__name__)
    close_tool()
    dock = open_tool(doc, "FoamCAD_MoveFace", [("Block", "")])
    if not check(dock is not None, "Move opens on the Block body"):
        return
    triad = dock._foamcad_handle
    triad = getattr(triad, "active", None) or triad
    arrows = {name: d for d, name in getattr(triad, "draggers", {}).items() if name.startswith("position_")}
    if not check(len(arrows) == 3, "Move shows the triad's three arrows (%s)" % sorted(arrows)):
        return
    from Gui import manipulator
    got = {}
    for name, dragger in arrows.items():
        part = dragger.getPart("translator", False)
        nodes = [part.getChild(i) for i in range(part.getNumChildren())]
        scale = next((n for n in nodes if n.isOfType(coin.SoScale.getClassTypeId())), None)
        colour = next((n for n in nodes if hasattr(n, "diffuseColor")), None)
        got[name] = (heads(dragger), scale.scaleFactor.getValue()[0] if scale else None,
                     [round(v, 3) for v in colour.diffuseColor.getValues()[0]] if colour else None)
    record["move_triad"] = got
    check(len(got) == 3 and all(g[0] == [1, 1] for g in got.values()), "Move: every axis arrow has one head %s" % got)
    check(all(g[1] == 1 for g in got.values()), "Move: each head on the axis' + side")
    check(all(g[2] == [round(v, 3) for v in manipulator._AXIS_COLORS[n[-1].upper()]] for n, g in got.items()),
          "Move: the arrows keep their axis colours")
    shot("move_triad")
    widget = dock._foamcad_fields["position_x"][0]
    before = widget.value()
    dragger = arrows["position_x"]
    triad.start(triad, dragger)
    dragger.translation = (-2, 0, 0)
    triad.motion(triad, dragger)
    down = widget.value()
    dragger.translation = (2, 0, 0)
    triad.motion(triad, dragger)
    up = widget.value()
    triad.finish(triad, dragger)
    wait(300)
    check(down < before < up, "Move: the X arrow still drags both ways (%g, %g, %g)" % (down, before, up))
    close_tool()


def find_arrow():
    for obj in gc.get_objects():
        if type(obj).__name__ == "ThickenDirectionArrow" and not getattr(obj, "closed", True):
            return obj
    return None


def thicken(doc):
    section("Surface Thicken: the skin handles and the direction arrow")
    fixture(doc, "Plate", Part.makePlane(40, 30, V(0, 60, 0)))
    FoamGui.SendMsgToActiveView("ViewFit")
    dock = open_tool(doc, "FoamCAD_SurfaceThicken", [("Plate", "Face1")])
    if not check(dock is not None, "Thicken opens on Plate.Face1"):
        return
    size_family("thicken", dock)
    arrow = None
    until(lambda: find_arrow() is not None, 3.0)
    arrow = find_arrow()
    if check(arrow is not None, "Thicken shows its direction arrow"):
        record["thicken_arrow"] = {arrow.side: heads(arrow.dragger)}
        check(arrow.side != "Symmetric" and heads(arrow.dragger) == [1, 1],
              "Thicken arrow: one head for %s %s" % (arrow.side, heads(arrow.dragger)))
        shot("thicken_arrow_%s" % arrow.side.lower())
        first = arrow.side
        button = dock.findChild(QtWidgets.QPushButton, "FoamCADThickenReverse")
        if check(button is not None, "Thicken has its Reverse button"):
            button.click()
            until(lambda: find_arrow() is not None and find_arrow().drawn_side != first, 3.0)
            arrow = find_arrow()
            wait(300)
            record["thicken_arrow"][arrow.side] = heads(arrow.dragger)
            check(arrow.side != first and heads(arrow.dragger) == [1, 1],
                  "Thicken arrow: one head for %s too %s" % (arrow.side, heads(arrow.dragger)))
            shot("thicken_arrow_%s" % arrow.side.lower())
    close_tool()


def shell(doc):
    section("Shell: the thickness arrow")
    block = doc.getObject("Block")
    dock = open_tool(doc, "FoamCAD_Shell", [("Block", "Face%d" % top_face(block))])
    if check(dock is not None, "Shell opens on Block's top face"):
        size_family("shell", dock)
    close_tool()


def main():
    window = FoamGui.getMainWindow()
    window.resize(1600, 1000)
    wait(400)
    SHOTS.mkdir(parents=True, exist_ok=True)
    doc = fresh("Bug4101Arrows")
    try:
        for step in (pull, move, thicken, shell):
            try:
                step(doc)
            except Exception:  # noqa: BLE001 - one broken section must not hide the others
                traceback.print_exc()
                check(False, "%s ran without an exception" % step.__name__)
                close_tool()
    finally:
        close_tool()
        FoamApp.closeDocument(doc.Name)
        wait(200)
    print("\n  record: %s" % record, flush=True)
    print("BUG-4101 ONE HEAD ARROWS GUI: %d pass, %d fail" % (_passes[0], len(_failures)), flush=True)
    return 1 if _failures else 0


if __name__ in ("__main__", "bug4101_one_head_arrows_gui_check") or globals().get("__spec__") is None:
    raise SystemExit(main())
