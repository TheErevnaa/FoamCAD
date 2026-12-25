# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PA, lights area: the light card, the light panel, the scene panel's lights and the rigs at the upstream
ShowRoom behaviour, driven through the live GUI.

    python Distribution/gui_evidence.py --script Test/p28_pa_lights_gui_check.py

Prints one [PASS] / [FAIL] line per showroom-parity row id (LT.., SC20, PN..). Everything goes through the GUI
path: Display > Scene commands, the floating light card's own buttons (found by objectName), the options panels'
fields and Done, Std_Undo. Env: P28_OUT = output folder.
"""
import json
import os
import tempfile
import time
import traceback

import FoamApp
import FoamGui
from PySide6 import QtWidgets

from foamcad.scene import light_actions as la
from foamcad.scene import model as m
from foamcad.scene import objects as so
from Gui import commands_scene, options_host, scene_fx
from Gui.commands import invoke
from Gui.scene_fx import gizmo, light_card
from Gui.scene_fx import scene_box as bounds

OUT = os.environ.get("P28_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()),
                                             "foamcad-p28_pa_lights_gui_check"))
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


def near(a, b, tol=1e-3):
    return all(abs(float(x) - float(y)) <= tol for x, y in zip(a, b))


def vec(v):
    return (float(v.x), float(v.y), float(v.z)) if hasattr(v, "x") else tuple(float(c) for c in v)


def card():
    return light_card._STATE["card"]


def card_child(name):
    c = card()
    return c.findChild(QtWidgets.QWidget, light_card.CARD_NAME + name) if c is not None else None


def show_card(doc, name):
    scene_fx.select(doc, name)
    return pump(2.0, lambda: card() is not None and card().isVisible() and card().light is not None
                and card().light.Name == name)


def add(doc, kind, label):
    before = {o.Name for o in so.lights_of(doc)}
    commands_scene.add_light(kind, label)
    pump(2.0, lambda: len(so.lights_of(doc)) > len(before))
    return next(o.Name for o in so.lights_of(doc) if o.Name not in before)


def panel(tool):
    return pump(2.0, lambda: options_host.active_tool() == tool) and options_host._find()


def close_panel():
    dock = options_host._find()
    if dock is not None and getattr(dock, "_foamcad_close", None):
        dock._foamcad_close()
    pump(0.3)


def set_field(dock, name, value):
    widget = dock._foamcad_fields[name][0]
    if isinstance(value, bool):
        widget.setChecked(value)
    elif hasattr(widget, "setValue"):
        widget.setValue(value)
    else:
        widget.setText(str(value))


def labels_of(dock):
    return " ".join(w.text() for w in dock.findChildren(QtWidgets.QLabel))


PREFS = FoamApp.ParamGet(m.PREFERENCES_PATH)
#: PLAN-028 PB (SC19): AutoScene gives a new empty document the Three-point rig; LT33 / SC20 need one with no light,
#: so this session turns it off (the user's value is put back at the end)
AUTO_SCENE = ("AutoScene" in PREFS.GetBools(), PREFS.GetBool("AutoScene", True))


def main():
    os.makedirs(OUT, exist_ok=True)
    PREFS.SetBool("AutoScene", False)
    # SC20 in a document with no light: Shadows on adds a Sun at the upstream strength
    empty = FoamApp.newDocument("P28PANoLights")
    pump(0.3)
    FoamGui.runCommand("FoamCAD_SceneSettings")
    dock = panel("FoamCAD_SceneSettings")
    check("LT33", bool(dock) and dock.findChild(QtWidgets.QLabel, "FoamCADSceneNoLights") is not None,
          "no-lights note")
    close_panel()
    invoke(m.OP_SET, shadows=True)
    pump(2.0, lambda: so.lights_of(empty))
    sun = so.lights_of(empty)
    check("SC20", len(sun) == 1 and abs(float(sun[0].Intensity) - 0.4) < 1e-9,
          "automatic sun intensity %s" % (sun[0].Intensity if sun else None))
    FoamApp.closeDocument(empty.Name)

    doc = FoamApp.newDocument("P28PALights")
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 30, 20
    doc.recompute()
    view = FoamGui.getDocument(doc.Name).ActiveView
    view.viewIsometric()
    view.fitAll()
    pump(0.5)
    bounds.mark_dirty(doc)
    pump(5.0, lambda: bounds.measured(doc))
    centre = la.box_extent(bounds.box(doc))[0]

    # LT11 / LT16 the upstream defaults in this build
    location = next(f for f in m.LIGHT_FIELDS if f.name == "Location")
    check("LT11", tuple(location.default) == (0.0, -1.0, 0.0), str(location.default))
    check("LT16", m.KIND_DEFAULTS[m.KIND_SPOT] == {"Direction": (-1.0, 0.0, 0.0), "Target": (-50.0, -1.0, 0.0)})
    check("LT09", gizmo.size_factor() > 0, "GizmoSize scales the gizmo (Scale left hidden): %.2f"
          % gizmo.size_factor())

    # LT04 (Improved): a new light is selected and its card shows at once; Ctrl+Z is the one step that removes it
    undo = doc.UndoCount
    first = add(doc, m.KIND_POINT, "First")
    scene_fx.sync_now(doc)
    check("LT04", show_card(doc, first) and doc.UndoCount == undo + 1, "card shown for the new light")
    FoamGui.runCommand("Std_Undo")
    pump(1.0, lambda: doc.getObject(first) is None)
    check("LT04", doc.getObject(first) is None, "one undo step removes it")

    spot, point, sun =add(doc, m.KIND_SPOT, "Spot"), add(doc, m.KIND_POINT, "Point"), \
        add(doc, m.KIND_DIRECTIONAL, "Sun")
    scene_fx.sync_now(doc)

    # PN16 / LT38 the card's quick actions per kind; Aim at the model puts the target on the model's centre
    # a new spot already aims at the model's centre (handlers.new_light_values): move its target off it first, so
    # that Aim at the model has something to do
    invoke(m.OP_LIGHT_SET, light=spot, target=[centre[0] + 15.0, centre[1], centre[2]])
    pump(2.0, lambda: not near(vec(doc.getObject(spot).Target), centre))
    shown = show_card(doc, spot)
    check("PN16", shown and light_card.card_state()["actions"] == list(la.KIND_ACTIONS[m.KIND_SPOT]),
          str(light_card.card_state().get("actions")))
    undo = doc.UndoCount
    button = card_child("Action_" + la.AIM_AT_MODEL)
    button.click()
    pump(2.0, lambda: near(vec(doc.getObject(spot).Target), centre))
    check("LT38", near(vec(doc.getObject(spot).Target), centre) and doc.UndoCount == undo + 1,
          "target %s, centre %s" % (vec(doc.getObject(spot).Target), centre))
    show_card(doc, point)
    check("PN16", light_card.card_state()["actions"] == list(la.KIND_ACTIONS[m.KIND_POINT]))
    card_child("Action_" + la.ABOVE_MODEL).click()
    pump(2.0, lambda: vec(doc.getObject(point).Location)[2] > centre[2] + 1.0)
    at = vec(doc.getObject(point).Location)
    check("LT38", near(at[:2], centre[:2]) and at[2] > centre[2], "above the model: %s" % (at,))
    check("PN19", light_card.card_state().get("hint") == light_card.HINT, "card hint")

    # LT35 swatches; LT33 the card's on switch
    card_child("Swatch2").click()
    pump(2.0, lambda: near(vec(doc.getObject(point).Color)[:3], (1.0, 0xE0 / 255, 0xB3 / 255), 0.01))
    check("LT35", near(vec(doc.getObject(point).Color)[:3], (1.0, 0xE0 / 255, 0xB3 / 255), 0.01),
          str(doc.getObject(point).Color))

    # LT34 the presets, the one the sun stands on checked
    show_card(doc, sun)
    card_child("Noon").click()
    pump(2.0, lambda: abs(float(doc.getObject(sun).Azimuth) - 180.0) < 1e-6)
    pump(0.5)
    light_card.refresh()
    state = light_card.card_state()
    check("LT34", abs(float(doc.getObject(sun).Elevation) - 62.0) < 1e-6, "Noon = (180, 62)")
    check("LT39", state.get("presets") == ["Noon"], "checked presets %s" % state.get("presets"))

    # PN17 Close hides the card until another light is selected; Pin keeps it
    card_child("Close").click()
    pump(0.3)
    light_card.refresh()
    check("PN17", not light_card.card_state()["shown"], "closed")
    check("PN17", show_card(doc, spot), "back on another light")
    card().pin.click()
    scene_fx.select(doc, point)
    pump(1.0)
    check("PN17", light_card.card_state().get("light") == spot, "pinned on the spot")
    card().pin.click()
    pump(0.3)

    # LT04 / GZ26 route: All options opens the light panel
    show_card(doc, spot)
    card_child("AllOptions").click()
    dock = panel("FoamCAD_SceneLights")
    check("PN19", bool(dock), "All options -> light panel")
    # LT39 / LT40 the panel's instructions: status and hint; LT36 the spot's Aim fields
    text = labels_of(dock) if dock else ""
    check("LT40", "Light: on" in text and "Shadows:" in text, "status chips in the instructions")
    check("LT40", la.light_hint(m.KIND_SPOT) in text, "hint in the instructions")
    if dock:
        undo = doc.UndoCount
        set_field(dock, "aim_azimuth", 90.0)
        set_field(dock, "aim_elevation", 30.0)
        dock._foamcad_apply()
        want = la.aim_direction(90.0, 30.0)
        pump(2.0, lambda: near(vec(doc.getObject(spot).Direction), want))
        check("LT36", near(vec(doc.getObject(spot).Direction), want), "direction %s want %s"
              % (vec(doc.getObject(spot).Direction), want))
    close_panel()

    # PN19 the scene panel lists the lights with an Edit button each
    FoamGui.runCommand("FoamCAD_SceneSettings")
    dock = panel("FoamCAD_SceneSettings")
    edit = dock.findChild(QtWidgets.QPushButton, "FoamCADSceneEdit_" + point) if dock else None
    check("LT33", edit is not None and "light_%s_intensity" % point in dock._foamcad_fields, "light rows")
    if dock:
        set_field(dock, "light_%s_intensity" % point, 0.25)
        dock._foamcad_apply()
        pump(2.0, lambda: abs(float(doc.getObject(point).Intensity) - 0.25) < 1e-6)
        check("LT33", abs(float(doc.getObject(point).Intensity) - 0.25) < 1e-6, "light row applied")
    close_panel()
    FoamGui.runCommand("FoamCAD_SceneSettings")
    dock = panel("FoamCAD_SceneSettings")
    edit = dock.findChild(QtWidgets.QPushButton, "FoamCADSceneEdit_" + point) if dock else None
    if edit is not None:
        edit.click()
    check("LT33", bool(panel("FoamCAD_SceneLights")), "Edit opens the light panel")
    close_panel()

    # LT30 a rig's lights in their own folder; LT31 the Sun rig on the ribbon
    undo = doc.UndoCount
    FoamGui.runCommand("FoamCAD_RigStudio")
    pump(2.0, lambda: any(o.Label == "Studio lights" for o in doc.Objects))
    folder = next((o for o in doc.Objects if o.Label == "Studio lights"), None)
    check("LT30", folder is not None and len(folder.Group) == 3 and doc.UndoCount == undo + 1,
          "folder with %s lights" % (len(folder.Group) if folder else None))
    count = len(so.lights_of(doc))
    FoamGui.runCommand("FoamCAD_RigSun")
    pump(2.0, lambda: len(so.lights_of(doc)) == 1)
    # BUG-4638 (owner 2026-12-08): a preset replaces the lights of the scene
    check("LT31", count > 1 and [str(o.Kind) for o in so.lights_of(doc)] == [m.KIND_DIRECTIONAL],
          "Sun rig leaves one light, a sun")
    FoamGui.runCommand("Std_Undo")
    pump(1.0)
    check("LT31", len(so.lights_of(doc)) == count, "one undo step")


try:
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    print("[FAIL] p28_pa_lights_gui_check raised", flush=True)
    failed += 1
finally:
    result["passed"], result["failed"] = passed, failed
    try:
        os.makedirs(OUT, exist_ok=True)
        with open(os.path.join(OUT, "p28_pa_lights.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1, default=str)
    except OSError:
        pass
    if AUTO_SCENE[0]:
        PREFS.SetBool("AutoScene", AUTO_SCENE[1])
    else:
        PREFS.RemBool("AutoScene")
    print("[%s] p28_pa_lights_gui_check: %d passed, %d failed" % ("PASS" if not failed else "FAIL", passed, failed),
          flush=True)
    try:
        for d in list(FoamApp.listDocuments().values()):
            FoamApp.closeDocument(d.Name)
    except Exception:  # noqa: BLE001
        pass
