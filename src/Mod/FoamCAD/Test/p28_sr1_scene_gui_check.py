# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 SR-1: scene lights and their gizmos, driven through the live GUI.

    python Distribution/gui_evidence.py --script Test/p28_sr1_scene_gui_check.py

Env: P28_OUT = output folder (default %TEMP%/foamcad-p28_sr1_scene_gui_check); P28_MOVES = mouse moves per drag (20).

All through the GUI path: the Display > Scene commands (Gui.commands_scene), Qt mouse and key events sent to the
3D view's viewport (the gizmo's event filter takes them), Std_Undo, and save / reopen.
  1. a box, its cached scene box measured off the GUI thread (bounds), Add Point Light: one light, selected, its
     Coin node in the view's light group, its gizmo in the view;
  2. a drag of the light's badge: the light moves, the document is written once (one undo step), the GUI-thread
     ms of every move is recorded (stall monitor span ``scene_gizmo_move``);
  3. Std_Undo puts the light back;
  4. a drag ended with Esc: nothing in the document changes and the Coin light is back where it was;
  5. Three-point rig: three more lights, one undo step;
  6. save, close, reopen: the four lights are there and lit in the reopened view.
"""
import json
import os
import statistics
import tempfile
import time
import traceback

import FoamApp
import FoamGui
from PySide6 import QtCore, QtGui, QtWidgets

from foamcad.scene import model as m
from foamcad.scene import objects as so
from Gui import commands_scene, scene_fx, stall_monitor
from Gui.scene_fx import gizmo
from Gui.scene_fx import light_display as lights
from Gui.scene_fx import lights as light_nodes
from Gui.scene_fx import nodes, rig
from Gui.scene_fx import scene_box as bounds

OUT = os.environ.get("P28_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()),
                                             "foamcad-p28_sr1_scene_gui_check"))
MOVES = int(os.environ.get("P28_MOVES", "20"))
MOVE_LIMIT_MS = 16.0

passed = failed = 0
result = {"steps": {}, "notes": []}


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s %s" % ("PASS" if condition else "FAIL", label, detail), flush=True)


def pump(seconds, until=None):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.002)
    return until is None


def view_of(doc):
    return FoamGui.getDocument(doc.Name).ActiveView


def location(doc, name):
    light = doc.getObject(name)
    v = light.Location
    return (float(v.x), float(v.y), float(v.z))


def coin_location(doc, name):
    """The location field of the light's Coin node (rig builds the nodes; one per view, the first one read)."""
    node = light_nodes.nodes_named(name)[0]
    return tuple(float(c) for c in nodes.field_text(node, "location").split())


def near_coin(stored, coin):
    """A stored location against the Coin field's text: an SbVec3f is single precision and its text keeps about six
    significant digits (46.925824 reads 46.9258), so it matches to 1e-5 of its size."""
    return all(abs(a - b) <= 1e-5 * max(1.0, abs(a)) for a, b in zip(stored, coin))


def light_group(view):
    """The view's group of lights that cast no shadow (rig: just before the model), or None."""
    return nodes.find_child(view.getSceneGraph(), rig.LIGHTS_NAME)


def hook_of(doc):
    display = scene_fx.display_of(doc)
    return next(iter(display.gizmos.hooks.values()))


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


def qt_pos(hook, coin_xy):
    """Coin viewport pixel (y up) -> the viewport widget's logical position (y down)."""
    ratio = hook.widget.devicePixelRatioF()
    x, y = coin_xy
    return QtCore.QPointF(x / ratio, hook.widget.height() - (y + 1.0) / ratio)


def mouse(hook, kind, pos, buttons):
    widget = hook.widget
    button = QtCore.Qt.LeftButton if kind != QtCore.QEvent.MouseMove else QtCore.Qt.NoButton
    event = QtGui.QMouseEvent(kind, pos, QtCore.QPointF(widget.mapToGlobal(pos.toPoint())), button, buttons,
                              QtCore.Qt.NoModifier)
    QtWidgets.QApplication.sendEvent(widget, event)


def drag_badge(doc, name, dx_px, esc=False):
    """Press on the light's badge, MOVES moves to dx_px to the right, then release (or Esc first)."""
    hook = hook_of(doc)
    badge = gizmo._screen(hook.view, scene_fx.display_of(doc).gizmos.gizmos[name].grips["badge"])
    start = qt_pos(hook, badge)
    before = len(gizmo.MOVE_MS)
    mouse(hook, QtCore.QEvent.MouseButtonPress, start, QtCore.Qt.LeftButton)
    for i in range(1, MOVES + 1):
        mouse(hook, QtCore.QEvent.MouseMove, start + QtCore.QPointF(dx_px * i / MOVES, 0.0), QtCore.Qt.LeftButton)
        QtWidgets.QApplication.processEvents()
    moved_coin = coin_location(doc, name)
    if esc:
        QtWidgets.QApplication.sendEvent(hook.widget, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape,
                                                                        QtCore.Qt.NoModifier))
    mouse(hook, QtCore.QEvent.MouseButtonRelease, start + QtCore.QPointF(dx_px, 0.0), QtCore.Qt.NoButton)
    pump(0.3)
    return list(gizmo.MOVE_MS)[before:], moved_coin


def main():
    os.makedirs(OUT, exist_ok=True)
    mon = stall_monitor.active()
    check("stall monitor running (gui_evidence.py)", mon is not None)
    doc = FoamApp.newDocument("P28SceneCheck")
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 30, 20
    doc.recompute()
    view = view_of(doc)
    view.viewIsometric()
    view.fitAll()
    pump(0.5)

    # 1. the cached box and Add Point Light
    bounds.mark_dirty(doc)
    check("scene box measured off the GUI thread", pump(5.0, lambda: bounds.measured(doc)), str(bounds.box(doc)))
    commands_scene.add_light(m.KIND_POINT, "Point")
    pump(2.0, lambda: scene_fx.selected_light(doc) is not None)
    found = so.lights_of(doc)
    check("Add Point Light: one light", len(found) == 1, str([o.Name for o in found]))
    if not found:
        return
    name = found[0].Name
    check("the new light is selected", getattr(scene_fx.selected_light(doc), "Name", None) == name)
    scene_fx.sync_now(doc)
    display = scene_fx.display_of(doc)
    root = view.getSceneGraph()
    group = light_group(view)
    check("its Coin light is in the view's light group",
          group is not None and group.getNumChildren() == 1 and len(light_nodes.nodes_named(name)) == 1)
    check("its gizmo is in the view", root.findChild(display.gizmos.root) >= 0 and name in display.gizmos.gizmos)
    check("its handles are inside the view (zoomed out to them)", frame_gizmos(doc))

    # 2. drag the badge
    at0 = location(doc, name)
    undo0 = doc.UndoCount
    ms, moved = drag_badge(doc, name, 80.0)
    at1 = location(doc, name)
    check("drag moves the light", max(abs(a - b) for a, b in zip(at0, at1)) > 1e-3, "%s -> %s" % (at0, at1))
    check("the drag is one undo step", doc.UndoCount == undo0 + 1, "%d -> %d" % (undo0, doc.UndoCount))
    check("the Coin light followed the mouse during the drag",
          max(abs(a - b) for a, b in zip(at0, moved)) > 1e-3, str(moved))
    spans = [s for s in (list(mon.spans) if mon else []) if s["stage"] == "scene_gizmo_move"]
    result["steps"]["drag"] = {"moves": len(ms), "ms": ms, "from": at0, "to": at1,
                               "stall_spans": len(spans)}
    if ms:
        result["move_ms"] = {"n": len(ms), "median": statistics.median(ms), "max": max(ms),
                             "mean": statistics.mean(ms)}
        check("GUI-thread ms per drag move <= %.0f (max)" % MOVE_LIMIT_MS, max(ms) <= MOVE_LIMIT_MS,
              "median %.2f ms, max %.2f ms over %d moves" % (statistics.median(ms), max(ms), len(ms)))
    check("every move recorded by the stall monitor", mon is None or len(spans) >= len(ms),
          "%d spans" % len(spans))

    # 3. undo
    FoamGui.runCommand("Std_Undo")
    pump(1.0)
    at2 = location(doc, name)
    check("Std_Undo restores the light", max(abs(a - b) for a, b in zip(at0, at2)) < 1e-6, str(at2))
    pump(0.5)
    scene_fx.sync_now(doc)
    check("the Coin light is back too", near_coin(at0, coin_location(doc, name)), str(coin_location(doc, name)))

    # 4. Esc cancels
    scene_fx.select(doc, name)
    pump(0.3)
    undo1 = doc.UndoCount
    _ms, moved = drag_badge(doc, name, 60.0, esc=True)
    check("Esc drag showed a move first", max(abs(a - b) for a, b in zip(at0, moved)) > 1e-3)
    check("Esc cancels: the document is unchanged",
          max(abs(a - b) for a, b in zip(at0, location(doc, name))) < 1e-6 and doc.UndoCount == undo1)
    check("Esc cancels: the Coin light is back", near_coin(at0, coin_location(doc, name)), str(coin_location(doc, name)))

    # 5. Three-point rig
    undo2 = doc.UndoCount
    commands_scene.add_rig(m.RIG_THREE_POINT)
    pump(1.0, lambda: len(so.lights_of(doc)) == 3)
    # BUG-4638 (owner 2026-12-08): a preset replaces the lights of the scene
    check("Three-point rig leaves its three lights only", len(so.lights_of(doc)) == 3,
          str(len(so.lights_of(doc))))
    check("the rig is one undo step", doc.UndoCount == undo2 + 1)
    scene_fx.sync_now(doc)
    kept = len(scene_fx.display_of(doc).kept)
    check("all three lights shine (budget: %d GL lights beside the view's own)" % m.MAX_GL_LIGHTS, kept == 3, str(kept))

    # 6. save and reopen
    path = os.path.join(OUT, "p28_sr1_scene.FCStd")
    doc.saveAs(path)
    labels = sorted(o.Label for o in so.lights_of(doc))
    FoamApp.closeDocument(doc.Name)
    pump(0.5)
    doc = FoamApp.openDocument(path)
    pump(2.0, lambda: scene_fx.display_of(doc, create=False) is not None)
    check("reopen keeps the lights", sorted(o.Label for o in so.lights_of(doc)) == labels, str(labels))
    display = scene_fx.display_of(doc, create=False)
    group = light_group(view_of(doc))
    check("reopened view is lit by them", display is not None and group is not None
          and group.getNumChildren() == 3)
    check("node intensities match the stored lights", display is not None and all(
        abs(float(nodes.field_text(light_nodes.nodes_named(o.Name)[0], "intensity"))
            - lights.as_light(o.Name, str(o.Kind), lights.light_values(o)).intensity) < 1e-6
        for o in so.lights_of(doc)))


try:
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    print("[FAIL] p28_sr1_scene_gui_check raised", flush=True)
    failed += 1
finally:
    result["passed"], result["failed"] = passed, failed
    try:
        os.makedirs(OUT, exist_ok=True)
        with open(os.path.join(OUT, "p28_sr1_scene.json"), "w") as f:
            json.dump(result, f, indent=1, default=str)
    except OSError:
        pass
    print("[%s] p28_sr1_scene_gui_check: %d passed, %d failed" % ("PASS" if not failed else "FAIL", passed, failed),
          flush=True)
    try:
        for d in list(FoamApp.listDocuments().values()):
            FoamApp.closeDocument(d.Name)
    except Exception:  # noqa: BLE001
        pass
