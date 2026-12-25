# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PA, gizmos area: the light gizmos at the upstream ShowRoom behaviour, driven through the live GUI.

    python Distribution/gui_evidence.py --script Test/p28_pa_gizmos_gui_check.py

Prints one [PASS] / [FAIL] line per showroom-parity row id (GZ01 ... GZ30). Everything goes through the GUI path:
Display > Scene commands (Gui.commands_scene), Qt mouse events sent to the 3D view's viewport (the gizmo's event
filter takes them), and the selection. Env: P28_OUT = output folder.
"""
import json
import os
import tempfile
import time
import traceback

import FoamApp
import FoamGui
from PySide6 import QtCore, QtGui, QtWidgets

from foamcad.scene import model as m
from foamcad.scene import objects as so
from Gui import commands_scene, options_host, scene_fx
from Gui.commands import invoke
from Gui.scene_fx import gizmo
from Gui.scene_fx import gizmo_images as images
from Gui.scene_fx import gizmo_math as g
from Gui.scene_fx import scene_box as bounds

OUT = os.environ.get("P28_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()),
                                             "foamcad-p28_pa_gizmos_gui_check"))
passed = failed = 0
result = {"rows": {}}


def check(row, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    result["rows"].setdefault(row, []).append(bool(condition))
    print("[%s] %s %s" % ("PASS" if condition else "FAIL", row, detail), flush=True)


def pump(seconds, until=None):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.002)
    return until is None


def hook_of(doc):
    return next(iter(scene_fx.display_of(doc).gizmos.hooks.values()))


def frame_gizmos(doc, tries=8):
    """Zoom out until every handle of every shown gizmo is inside the viewport: a new light stands above the
    model (handlers.new_light_values) and leaves a view fitted to the model alone."""
    hook = hook_of(doc)
    layer = scene_fx.display_of(doc).gizmos
    ratio = hook.widget.devicePixelRatioF()
    width, height, margin = hook.widget.width() * ratio, hook.widget.height() * ratio, 40.0 * ratio
    for _ in range(tries):
        points = [gizmo._screen(hook.view, p) for gz in layer.gizmos.values() for p in gz.grips.values()]
        if all(margin <= x <= width - margin and margin <= y <= height - margin for x, y in points):
            return True
        hook.view.getCameraNode().scaleHeight(1.5)
        pump(0.3)
        hook.rescale()
        pump(0.2)
    return False


def layer_of(doc):
    return scene_fx.display_of(doc).gizmos


def qt_pos(hook, coin_xy):
    ratio = hook.widget.devicePixelRatioF()
    x, y = coin_xy
    return QtCore.QPointF(x / ratio, hook.widget.height() - (y + 1.0) / ratio)


def grip_pos(doc, name, grip, dx=0.0):
    hook = hook_of(doc)
    at = qt_pos(hook, gizmo._screen(hook.view, layer_of(doc).gizmos[name].grips[grip]))
    return at + QtCore.QPointF(dx, 0.0)


def mouse(doc, kind, pos, buttons=QtCore.Qt.NoButton):
    widget = hook_of(doc).widget
    button = QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove else QtCore.Qt.LeftButton
    event = QtGui.QMouseEvent(kind, pos, QtCore.QPointF(widget.mapToGlobal(pos.toPoint())), button, buttons,
                              QtCore.Qt.NoModifier)
    QtWidgets.QApplication.sendEvent(widget, event)


def click(doc, pos):
    mouse(doc, QtCore.QEvent.MouseButtonPress, pos, QtCore.Qt.LeftButton)
    mouse(doc, QtCore.QEvent.MouseButtonRelease, pos)
    pump(0.3)


def selected(doc):
    return getattr(scene_fx.selected_light(doc), "Name", None)


def add(doc, kind, label):
    before = {o.Name for o in so.lights_of(doc)}
    commands_scene.add_light(kind, label)
    pump(2.0, lambda: len(so.lights_of(doc)) > len(before))
    return next(o.Name for o in so.lights_of(doc) if o.Name not in before)


def main():
    from pivy import coin

    os.makedirs(OUT, exist_ok=True)
    doc = FoamApp.newDocument("P28PAGizmos")
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 30, 20
    doc.recompute()
    view = FoamGui.getDocument(doc.Name).ActiveView
    view.viewIsometric()
    view.fitAll()
    pump(0.5)
    bounds.mark_dirty(doc)
    pump(5.0, lambda: bounds.measured(doc))
    spot, point, sun = add(doc, m.KIND_SPOT, "Spot"), add(doc, m.KIND_POINT, "Point"), \
        add(doc, m.KIND_DIRECTIONAL, "Sun")
    # the point light starts where the spot does (handlers.new_light_values): put it on the far side of the model so
    # their badges do not overlap, then zoom out until every handle is on screen
    b = bounds.box(doc)
    centre, size = [(b[i] + b[i + 3]) / 2.0 for i in range(3)], sum((b[i + 3] - b[i]) ** 2 for i in range(3)) ** 0.5
    invoke(m.OP_LIGHT_SET, light=point, location=[centre[0] - 0.6 * size, centre[1] + 0.6 * size,
                                                  centre[2] + 0.3 * size])
    pump(2.0, lambda: abs(float(doc.getObject(point).Location.x) - (centre[0] - 0.6 * size)) < 1e-6)
    scene_fx.sync_now(doc)
    pump(0.5)
    check("fixture", frame_gizmos(doc), "every gizmo handle inside the view")
    layer = layer_of(doc)
    gz = layer.gizmos

    # GZ01 glyph badges: an SoImage badge per light, painted for its kind and state
    check("GZ01", all(gz[n].badge.isOfType(coin.SoImage.getClassTypeId()) and gz[n]._painted.get("badge")
                      in images.BADGE_STATES for n in (spot, point, sun)),
          str({n: gz[n]._painted.get("badge") for n in (spot, point, sun)}))
    check("GZ09", g.ARROW_PX == 78, "arrow length %d px" % g.ARROW_PX)

    # GZ30 BUG-4634 (owner 2026-12-08): an unselected light shows no badge and takes no press; a selected sun's badge
    # does not drag
    scene_fx.select(doc, point)
    pump(0.5, lambda: selected(doc) == point)
    undo = doc.UndoCount
    check("GZ30", gz[spot].root.whichChild.getValue() == coin.SO_SWITCH_NONE
          and gz[point].root.whichChild.getValue() == coin.SO_SWITCH_ALL, "only the selected light shows its badge")
    click(doc, grip_pos(doc, spot, "badge"))
    check("GZ30", selected(doc) != spot and doc.UndoCount == undo,
          "a click where an unselected light stands does not select it (%s)" % selected(doc))
    scene_fx.select(doc, sun)
    pump(0.5, lambda: selected(doc) == sun)
    direction = tuple(doc.getObject(sun).Direction)
    start = grip_pos(doc, sun, "badge")
    mouse(doc, QtCore.QEvent.MouseButtonPress, start, QtCore.Qt.LeftButton)
    for i in range(1, 11):
        mouse(doc, QtCore.QEvent.MouseMove, start + QtCore.QPointF(4.0 * i, 0.0), QtCore.Qt.LeftButton)
    mouse(doc, QtCore.QEvent.MouseButtonRelease, start + QtCore.QPointF(40.0, 0.0))
    pump(1.0, lambda: selected(doc) == sun)
    check("GZ30", selected(doc) == sun and tuple(doc.getObject(sun).Direction) == direction,
          "a drag on the sun's badge keeps it selected and as it was")

    # GZ22 hit radii: 20 px off the badge's centre still hits it (BADGE_R 22 x size factor)
    off = 20.0 * gizmo.size_factor()
    scene_fx.select(doc, point)
    pump(0.5, lambda: selected(doc) == point)
    at = grip_pos(doc, point, "badge", dx=off)
    check("GZ22", gizmo.press_taken_at(hook_of(doc).view, at.x(), at.y()) == (point, "badge"),
          "press %.1f px off the badge" % off)
    click(doc, at)
    check("GZ22", selected(doc) == point, "that press keeps the light selected")

    # GZ04 hover state, GZ29 cursors: a hand over a badge, size-all over a grip
    widget = hook_of(doc).widget
    mouse(doc, QtCore.QEvent.MouseMove, grip_pos(doc, point, "badge"))
    pump(0.2)
    check("GZ04", gz[point].hover == "badge" and gz[point]._painted.get("badge") == "selected",
          str(gz[point]._painted.get("badge")))  # only a selected light has a badge, and "selected" wins over "hover"
    check("GZ29", widget.cursor().shape() == QtCore.Qt.PointingHandCursor, "badge: %s" % widget.cursor().shape())
    scene_fx.select(doc, spot)
    pump(0.5, lambda: selected(doc) == spot)
    mouse(doc, QtCore.QEvent.MouseMove, grip_pos(doc, spot, "target"))
    pump(0.2)
    check("GZ29", widget.cursor().shape() == QtCore.Qt.SizeAllCursor, "grip: %s" % widget.cursor().shape())
    check("GZ04", gz[spot]._painted.get("target") == "hover", "target grip hover")
    mouse(doc, QtCore.QEvent.MouseMove, QtCore.QPointF(3.0, 3.0))
    pump(0.2)
    check("GZ29", widget.cursor().shape() == QtCore.Qt.ArrowCursor, "away: %s" % widget.cursor().shape())

    # GZ12 the target handle carries its dot
    target_row = next(row for row in gz[spot]._grip_images() if row[0] == "target")
    check("GZ12", target_row[3] == images.ACCENT, "dot %s" % target_row[3])

    # GZ13 the translucent spot cone: in the depth-tested group, shown while the spot is selected
    cone = gz[spot].cone_root
    check("GZ13", layer.depth.findChild(cone) >= 0 and cone.whichChild.getValue() == coin.SO_SWITCH_ALL,
          "cone shown for the selected spot")
    scene_fx.select(doc, point)
    pump(0.5, lambda: selected(doc) == point)
    check("GZ13", cone.whichChild.getValue() == coin.SO_SWITCH_NONE, "cone hidden once unselected")

    # GZ15 the sun's compass: four ticks and N E S W
    check("GZ15", sorted(gz[sun].letters) == sorted("NESW") and gz[sun].ticks_c.point.getNum() == 8,
          "%d tick points" % gz[sun].ticks_c.point.getNum())

    # GZ06 ghost and GZ07 chip while moving a light; GZ08 the target drag has a chip and no ghost
    at0 = tuple(doc.getObject(point).Location)
    start = grip_pos(doc, point, "badge")
    mouse(doc, QtCore.QEvent.MouseButtonPress, start, QtCore.Qt.LeftButton)
    for i in range(1, 11):
        mouse(doc, QtCore.QEvent.MouseMove, start + QtCore.QPointF(5.0 * i, 0.0), QtCore.Qt.LeftButton)
        QtWidgets.QApplication.processEvents()
    check("GZ06", gz[point].ghost_sw.whichChild.getValue() == coin.SO_SWITCH_ALL, "ghost at the start")
    check("GZ07", gz[point].drag_sw.whichChild.getValue() == coin.SO_SWITCH_ALL, "chip shown while dragging")
    mouse(doc, QtCore.QEvent.MouseButtonRelease, start + QtCore.QPointF(50.0, 0.0))
    pump(0.5)
    check("GZ07", gz[point].drag_sw.whichChild.getValue() == coin.SO_SWITCH_NONE
          and tuple(doc.getObject(point).Location) != at0, "chip gone after the release, light moved")
    scene_fx.select(doc, spot)
    pump(0.5, lambda: selected(doc) == spot)
    start = grip_pos(doc, spot, "target")
    mouse(doc, QtCore.QEvent.MouseButtonPress, start, QtCore.Qt.LeftButton)
    for i in range(1, 6):
        mouse(doc, QtCore.QEvent.MouseMove, start + QtCore.QPointF(4.0 * i, 0.0), QtCore.Qt.LeftButton)
        QtWidgets.QApplication.processEvents()
    check("GZ08", gz[spot].drag_sw.whichChild.getValue() == coin.SO_SWITCH_ALL
          and gz[spot].ghost_sw.whichChild.getValue() == coin.SO_SWITCH_NONE
          and g.chip_text("target", {}) == "Target", "target chip, no ghost")
    QtWidgets.QApplication.sendEvent(widget, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape,
                                                             QtCore.Qt.NoModifier))
    mouse(doc, QtCore.QEvent.MouseButtonRelease, start)
    pump(0.3)

    # GZ05 a light that is off: its badge greys (kept pickable, a deviation from upstream's hiding)
    invoke(m.OP_LIGHT_SET, light=point, on=False)
    pump(1.0, lambda: gz[point]._painted.get("badge") == "off")
    scene_fx.sync_now(doc)
    check("GZ05", gz[point]._painted.get("badge") == "off", str(gz[point]._painted.get("badge")))
    invoke(m.OP_LIGHT_SET, light=point, on=True)
    pump(0.5)

    # GZ26 a double-click on a light's badge opens its light panel
    scene_fx.select(doc, spot)
    pump(0.5, lambda: selected(doc) == spot)
    at = grip_pos(doc, spot, "badge")
    mouse(doc, QtCore.QEvent.MouseButtonPress, at, QtCore.Qt.LeftButton)
    mouse(doc, QtCore.QEvent.MouseButtonRelease, at)
    mouse(doc, QtCore.QEvent.MouseButtonDblClick, at, QtCore.Qt.LeftButton)
    mouse(doc, QtCore.QEvent.MouseButtonRelease, at)
    opened = pump(2.0, lambda: options_host.active_tool() == "FoamCAD_SceneLights")
    check("GZ26", opened, "active tool %r" % options_host.active_tool())
    dock = options_host._find()
    if dock is not None and getattr(dock, "_foamcad_close", None):
        dock._foamcad_close()
    pump(0.3)


try:
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    print("[FAIL] p28_pa_gizmos_gui_check raised", flush=True)
    failed += 1
finally:
    result["passed"], result["failed"] = passed, failed
    try:
        os.makedirs(OUT, exist_ok=True)
        with open(os.path.join(OUT, "p28_pa_gizmos.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1, default=str)
    except OSError:
        pass
    print("[%s] p28_pa_gizmos_gui_check: %d passed, %d failed" % ("PASS" if not failed else "FAIL", passed, failed),
          flush=True)
    try:
        for d in list(FoamApp.listDocuments().values()):
            FoamApp.closeDocument(d.Name)
    except Exception:  # noqa: BLE001
        pass
