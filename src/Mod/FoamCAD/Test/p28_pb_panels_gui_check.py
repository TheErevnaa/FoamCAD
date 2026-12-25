# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PB: the Scene Settings panel, the light card and the floating property view, through the live GUI.

    python Distribution/gui_evidence.py --script Test/p28_pb_panels_gui_check.py

Env: P28_OUT = output folder (default %TEMP%/foamcad-p28_pb_panels_gui_check).

Rows (one [PASS]/[FAIL] line each, the row id first):
  PN04  AO radius shows 'Auto' at 0 and stops at nice(size * 0.25);
  PN06  the shadow / AO detail fields are hidden while their effect is off;
  PN07  the two info chips and the Three-point / Studio / Sun / Turntable buttons (Sun is then the only light, BUG-4638);
  PN08  an edit shows at once (preview), Cancel puts the view back and leaves the document as it was;
  PN11  the light card: 330 px wide, 150 px from the top, 14 px from the right of the 3D view;
  PN12  two quick slider moves are one undo step after the 700 ms burst;
  PN13  intensity slider + number, colour, cast shadows;  PN14  the sun's compass dial;  PN15  spot soft edge;
  PN18  the card hides while a task dialog is open and keeps clear of the floating property view;
  PN22  the floating property view: Properties and Task tabs holding the stock property and task views;
  PN23  Fixed / Rolled up / Autohide (rolls up, slides away after the delay, comes back at the edge), AutoTask.
PN16, PN17 and PN19 are lane PA's (Test/p28_pa_lights_gui_check.py). The Scene preferences are put back at the end.
"""
import json
import os
import tempfile
import time
import traceback

import FoamApp
import FoamGui
from PySide6 import QtCore, QtWidgets

from foamcad.scene import model as m
from foamcad.scene import objects as so
from Gui import commands_scene, scene_fx
from Gui.scene_fx import light_card, panels, pb_floating, rig
from Gui.scene_fx import scene_box as bounds

OUT = os.environ.get("P28_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()),
                                             "foamcad-p28_pb_panels_gui_check"))
PREFS = FoamApp.ParamGet(m.PREFERENCES_PATH)
CARD = light_card.CARD_NAME

passed = failed = 0
result = {"rows": {}}


def check(row, label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    result["rows"].setdefault(row, []).append(bool(condition))
    print("[%s] %s %s %s" % ("PASS" if condition else "FAIL", row, label, detail), flush=True)


def pump(seconds, until=None):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        if until is not None and until():
            return True
        time.sleep(0.002)
    return until is None


def card():
    shown = light_card._STATE["card"]
    return shown if shown is not None and shown.isVisible() else None


def child(name, kind=QtWidgets.QWidget):
    shown = card()
    return shown.findChild(kind, CARD + name) if shown is not None else None


def add(kind, label):
    doc = FoamApp.ActiveDocument
    before = {o.Name for o in so.lights_of(doc)}
    commands_scene.add_light(kind, label)
    pump(5.0, lambda: {o.Name for o in so.lights_of(doc)} - before)
    new = [o for o in so.lights_of(doc) if o.Name not in before]
    if new:
        scene_fx.select(doc, new[0].Name)
        light_card.refresh()
        pump(2.0, lambda: card() is not None)
    return new[0] if new else None


def intersects(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


class _Task:  # a plain task dialog, as any tool opens one
    def __init__(self):
        self.form = QtWidgets.QWidget()
        self.form.setWindowTitle("P28 PB task")

    def reject(self):
        FoamGui.Control.closeDialog()
        return True


def scene_panel_rows(doc):
    dock = panels.open_scene_settings(doc)
    pump(1.0)
    check("PN07", "Scene Settings opened", dock is not None)
    if dock is None:
        return
    fields = dock._foamcad_fields
    radius = fields.get("ao_radius", (None,))[0]
    box = bounds.box(doc)
    diagonal = sum((box[i + 3] - box[i]) ** 2 for i in range(3)) ** 0.5 if box else 0.0
    check("PN04", "AO radius special value 'Auto'", radius is not None and radius.specialValueText() == "Auto")
    check("PN04", "AO radius maximum nice(size * 0.25)", radius is not None and box is not None
          and abs(radius.maximum() - panels.ao_radius_maximum(diagonal)) < 1e-6,
          "%s vs %s" % (getattr(radius, "maximum", lambda: None)(), panels.ao_radius_maximum(diagonal)))
    shadows, ao = fields["shadows"][0], fields["ambient_occlusion"][0]
    shadows.setChecked(False)
    ao.setChecked(False)
    pump(0.3)
    def put_away(key):  # a length field (AO radius) is hidden with its spin box + unit row, not on its own
        widget = fields[key][0]
        return widget.isHidden() or widget.parentWidget().isHidden()

    check("PN06", "shadow detail hidden while shadows are off",
          all(put_away(k) for k in panels.SHADOW_DETAIL if k in fields))
    check("PN06", "AO detail hidden while AO is off", all(put_away(k) for k in panels.AO_DETAIL if k in fields))
    ao.setChecked(True)
    pump(0.3)
    check("PN06", "AO detail shown again", not any(fields[k][0].isHidden() for k in panels.AO_DETAIL if k in fields))
    chips = [dock.findChild(QtWidgets.QLabel, "FoamCADSceneChip%d" % i) for i in range(2)]
    pump(0.8)
    check("PN07", "two info chips with text", all(c is not None and c.text() for c in chips),
          str([c.text() for c in chips if c is not None]))
    names = ("rig_three", "rig_studio", "rig_sun", "turntable")
    buttons = {n: dock.findChild(QtWidgets.QPushButton, "FoamCADSceneAction_" + n) for n in names}
    check("PN07", "Three-point / Studio / Sun / Turntable buttons", all(buttons.values()))
    # PN08: the preview, then Cancel (the scene was saved with shadows on, AO on)
    stored = so.read_fields(so.scene_of(doc), m.SCENE_FIELDS)
    check("PN08", "the edit shows at once (preview)", rig.PREVIEW.get(doc.Name) is not None,
          str(rig.PREVIEW.get(doc.Name)))
    dock._foamcad_close()
    pump(1.0)
    check("PN08", "Cancel drops the preview", doc.Name not in rig.PREVIEW)
    check("PN08", "Cancel leaves the document as it was",
          so.read_fields(so.scene_of(doc), m.SCENE_FIELDS) == stored)
    lights = len(so.lights_of(doc))
    dock = panels.open_scene_settings(doc)
    pump(0.5)
    sun = dock.findChild(QtWidgets.QPushButton, "FoamCADSceneAction_rig_sun") if dock is not None else None
    if sun is not None:
        sun.click()
        # BUG-4638 (owner 2026-12-08): a preset replaces the lights of the scene
        check("PN07", "Sun button leaves one light, a sun",
              lights > 1 and pump(5.0, lambda: [str(o.Kind) for o in so.lights_of(doc)] == [m.KIND_DIRECTIONAL]),
              "%d -> %d" % (lights, len(so.lights_of(doc))))
    if dock is not None and hasattr(dock, "_foamcad_close"):
        dock._foamcad_close()
        pump(0.5)


def card_rows(doc):
    spot = add(m.KIND_SPOT, "Spot")
    shown = card()
    check("PN11", "the light card shows for the selected light", shown is not None)
    if shown is None:
        return
    widget = scene_fx._active_view_widget()
    corner = widget.mapFromGlobal(shown.pos())
    check("PN11", "card 330 px wide", shown.width() == light_card.WIDTH, str(shown.width()))
    check("PN11", "card 150 px from the top", abs(corner.y() - light_card.TOP) <= 2, str(corner.y()))
    check("PN11", "card 14 px from the right", abs(widget.width() - corner.x() - shown.width()
                                                     - light_card.MARGIN) <= 2, str(corner.x()))
    check("PN13", "intensity slider and number", child("Intensity", QtWidgets.QSlider) is not None
          and child("IntensityValue") is not None)
    check("PN13", "colour button", child("Color") is not None)
    check("PN13", "cast shadows toggle", child("Shadows") is not None and child("Shadows").isVisible())
    soft = child("DropOffRate", QtWidgets.QSlider)
    check("PN15", "spot soft edge slider", soft is not None and soft.isVisible())
    # PN12: two quick moves, one undo step
    slider = child("Intensity", QtWidgets.QSlider)
    before = doc.UndoCount
    slider.setValue(30)
    pump(0.1)
    slider.setValue(40)
    pump(light_card.COMMIT_MS / 1000.0 + 1.5, lambda: abs(float(spot.Intensity) - 0.4) < 1e-6)
    pump(0.5)
    check("PN12", "the burst lands as one undo step", doc.UndoCount == before + 1,
          "%d -> %d" % (before, doc.UndoCount))
    check("PN12", "the last value is stored", abs(float(spot.Intensity) - 0.4) < 1e-6, str(spot.Intensity))
    # PN14: the sun's dial
    add(m.KIND_DIRECTIONAL, "Sun dial")
    dial = child("Azimuth")
    check("PN14", "compass dial for the sun", dial is not None and dial.isVisible())
    check("PN15", "no soft edge for a sun", child("DropOffRate", QtWidgets.QSlider) is None
          or not child("DropOffRate", QtWidgets.QSlider).isVisible())
    # PN18: a task dialog
    FoamGui.Control.showDialog(_Task())
    check("PN18", "the card hides while a task is open", pump(2.0, lambda: card() is None))
    FoamGui.Control.closeDialog()
    check("PN18", "the card comes back after the task", pump(3.0, lambda: card() is not None))


def floating_rows(doc):
    PREFS.SetString("PanelVisibility", "Fixed")
    PREFS.SetString("PanelGeometry", "")
    PREFS.SetBool("AutoTask", True)
    PREFS.SetBool("KeepOpenOnTask", True)
    PREFS.SetInt("PanelAnimMs", 0)  # no animation: the geometry is final at once
    started = pb_floating.set_enabled(True)
    pump(0.5)
    panel = pb_floating._PANEL[0]
    check("PN22", "the floating property view opens", started and panel is not None and panel.isVisible())
    if panel is None:
        return
    check("PN22", "Properties and Task tabs", [panel.tabs.tabText(i) for i in range(panel.tabs.count())] != []
          and panel.tabs.count() == 2)
    check("PN22", "it holds the stock property view", "Properties" in panel.borrowed
          and panel.isAncestorOf(panel.borrowed["Properties"].widget))
    check("PN22", "and the stock task view", "Task" in panel.borrowed)
    # PN18: the card keeps clear of it
    light_card.refresh()
    pump(0.5)
    shown, rect = card(), pb_floating.occupied()
    check("PN18", "the card keeps clear of the floating panel", shown is None or rect is None or not intersects(
        (shown.x(), shown.y(), shown.width(), shown.height()), rect), "%s / %s" % (
        None if shown is None else (shown.x(), shown.y(), shown.width(), shown.height()), rect))
    # PN23: AutoTask
    FoamGui.Control.showDialog(_Task())
    check("PN23", "AutoTask: the Task tab shows with a task", pump(2.0, lambda: panel.tabs.currentIndex() == 1))
    FoamGui.Control.closeDialog()
    check("PN23", "back to Properties when it closes", pump(2.0, lambda: panel.tabs.currentIndex() == 0))
    # PN23: Rolled up and Autohide with the mouse away from it. The panel reads a fixed pointer, not the desktop's
    # mouse: whoever uses the desktop during the run moved the real one in and out of the panel (fix-PN23).
    host = panel.host
    g = panel.geometry()
    right = pb_floating.side_of(g.x(), g.width(), host.width()) == "right"
    away_x = g.left() // 2 if right else (g.right() + host.width()) // 2
    away = host.mapToGlobal(QtCore.QPoint(away_x, host.height() // 2))
    pointer = [away]
    real_pointer = pb_floating._cursor_pos, pb_floating._buttons_down
    pb_floating._cursor_pos, pb_floating._buttons_down = (lambda: pointer[0]), (lambda: False)
    try:
        clear = not g.adjusted(-4, -4, 4, 4).contains(host.mapFromGlobal(away))  # the away point misses the panel
        panel.shown_until = 0
        panel.set_mode("Rolled up")
        check("PN23", "Rolled up: only the tabs",
              pump(pb_floating.HIDE_DELAY_MS / 1000.0 + 1.5, lambda: panel.rolled))
        panel.roll(False)
        panel.set_mode("Autohide")
        panel.shown_until = 0
        check("PN23", "Autohide: slides away after the delay",
              clear and pump(pb_floating.HIDE_DELAY_MS / 1000.0 + 1.5, lambda: bool(panel.hidden_side)),
              "%s (away x %d, panel %s)" % (panel.hidden_side, away_x, g.getRect()))
        hidden = panel.hidden_side
        pointer[0] = host.mapToGlobal(QtCore.QPoint(host.width() - 1 if hidden == "right" else 0,
                                                    host.height() // 2))
        check("PN23", "the screen edge brings it back", bool(hidden) and pump(1.5, lambda: not panel.hidden_side))
        pointer[0] = away
        panel.set_mode("Fixed")
    finally:
        pb_floating._cursor_pos, pb_floating._buttons_down = real_pointer
    pump(0.3)
    check("PN23", "Fixed: open", not panel.rolled and not panel.hidden_side)
    panel.mode_button.click()
    check("PN23", "the mode button cycles to Rolled up", pb_floating.mode_of(PREFS.GetString("PanelVisibility"))
          == "Rolled up")
    pb_floating.set_enabled(False)
    pump(0.5)
    check("PN22", "off again: the property view is back in its dock", pb_floating._PANEL[0] is None
          and not any(isinstance(w, QtWidgets.QFrame) and w.objectName() == pb_floating.PANEL_NAME and w.isVisible()
                      for w in QtWidgets.QApplication.allWidgets()))


def main():
    os.makedirs(OUT, exist_ok=True)
    PREFS.SetBool("AutoScene", False)
    PREFS.SetBool("FloatingLightCard", True)
    PREFS.SetBool("FloatingPanel", False)
    doc = FoamApp.newDocument("P28PBPanels")
    FoamApp.setActiveDocument(doc.Name)
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 30, 20
    doc.recompute()
    view = FoamGui.getDocument(doc.Name).ActiveView
    view.viewIsometric()
    view.fitAll()
    bounds.mark_dirty(doc)
    pump(5.0, lambda: bounds.measured(doc))
    card_rows(doc)
    scene_panel_rows(doc)
    floating_rows(doc)


backup = os.path.join(OUT, "Scene-before.FCParam")
try:
    os.makedirs(OUT, exist_ok=True)
    PREFS.Export(backup)
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    print("[FAIL] p28_pb_panels_gui_check raised", flush=True)
    failed += 1
finally:
    try:
        pb_floating.stop()
        if os.path.isfile(backup):
            PREFS.Clear()
            PREFS.Import(backup)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    result["passed"], result["failed"] = passed, failed
    try:
        with open(os.path.join(OUT, "p28_pb_panels.json"), "w") as f:
            json.dump(result, f, indent=1, default=str)
    except OSError:
        pass
    print("[%s] p28_pb_panels_gui_check: %d passed, %d failed" % ("PASS" if not failed else "FAIL", passed, failed),
          flush=True)
    try:
        for d in list(FoamApp.listDocuments().values()):
            FoamApp.closeDocument(d.Name)
    except Exception:  # noqa: BLE001
        pass
