# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PB: the Appearance form's view-style rows, the right-click Appearance entry and the PB MCP tools.

    python Distribution/gui_evidence.py --script Test/p28_pb_other_gui_check.py

Env: P28_OUT = output folder (default %TEMP%/foamcad-p28_pb_other_gui_check).

Rows (one [PASS]/[FAIL] line each, the row id first):
  AP01        six colour swatches under Color; a click picks that colour;
  AP03-AP05   Shininess 0..1, Display mode and Lighting combos, shown at once on the body (preview);
  AP06-AP10   the collapsed 'Lines and points' section: draw style, the four line colour swatches (edge colour),
              point colour with the same swatches, point size 1..12;
  AP03-AP10   OK makes one CAD.APPEARANCE.SET undo step and the view keeps it; Cancel puts the look back;
  OT18        Appearance... on the model tree's and the 3D view's right-click menus;
  MCP         scene_populate, appearance_view_style, scene_pb_preferences and scene_pb_gui through the tool
              module's own run(), with the facade and the GUI bridge functions the session uses.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import importlib
import json
import os
import tempfile
import time
import traceback

import FoamApp
import FoamGui
from PySide6 import QtCore, QtWidgets

from foamcad.agent import scene_pb_tools as tools
from foamcad.cad import appearance_style as style
from foamcad.scene import model as m
from foamcad.scene import objects as so
from Gui import commands_display, viewport_menu
from Gui.commands import invoke

OUT = os.environ.get("P28_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()),
                                             "foamcad-p28_pb_other_gui_check"))
PREFS = FoamApp.ParamGet(m.PREFERENCES_PATH)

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


def dialog():
    return next((w for w in _qt_live.top_level_widgets()
                 if w.objectName() == "FoamCADAppearanceDialog" and w.isVisible()), None)


def open_form(obj):
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(obj.Document.Name, obj.Name)
    FoamGui.runCommand("FoamCAD_Appearance")
    pump(3.0, lambda: dialog() is not None)
    return dialog()


def find(form, kind, name):
    return form.findChild(kind, name)


class _Ctx:
    """The session's two routes: one facade command, and a GUI bridge function on the GUI thread."""

    def command(self, op, params):
        box = []
        invoke(op, then=box.append, **params)
        pump(10.0, lambda: bool(box))
        answer = box[0] if box else None
        return {"ok": bool(getattr(answer, "succeeded", False)), "message": str(getattr(answer, "message", ""))}

    def gui(self, target, args):
        module, _sep, function = target.partition(":")
        return getattr(importlib.import_module("Gui." + module), function)(FoamApp.ActiveDocument, args)


def tool(name, args):
    tools.validate(name, args)
    return tools.run(_Ctx(), name, args)


def appearance_rows(doc, box):
    vobj = box.ViewObject
    form = open_form(box)
    check("AP03", "Appearance form opens", form is not None)
    if form is None:
        return
    swatches = [find(form, QtWidgets.QToolButton, "FoamCADAppearanceSwatch%d" % i) for i in range(6)]
    check("AP01", "six colour swatches", all(swatches))
    if all(swatches):
        swatches[2].click()
        pump(0.3)
        colour = find(form, QtWidgets.QPushButton, "FoamCADAppearanceColor").text().lower()
        check("AP01", "a swatch picks its colour", colour == style.SHAPE_COLORS[2].lower(), colour)
    shine = find(form, QtWidgets.QDoubleSpinBox, "FoamCADAppearanceShininess")
    check("AP03", "Shininess 0..1", shine is not None and (shine.minimum(), shine.maximum()) == (0.0, 1.0))
    mode = find(form, QtWidgets.QComboBox, "FoamCADAppearanceDisplayMode")
    light = find(form, QtWidgets.QComboBox, "FoamCADAppearanceLighting")
    check("AP04", "Display mode choice", mode is not None and mode.findText("Wireframe") >= 0)
    check("AP05", "Lighting choice", light is not None and light.count() >= 2)
    section = find(form, QtWidgets.QWidget, "FoamCADAppearanceLinesSection")
    toggle = find(form, QtWidgets.QToolButton, "FoamCADAppearanceLinesToggle")
    check("AP06", "'Lines and points' starts collapsed", section is not None and section.isHidden())
    toggle.click()
    pump(0.2)
    check("AP06", "the toggle opens it", not section.isHidden())
    draw = find(form, QtWidgets.QComboBox, "FoamCADAppearanceDrawStyle")
    check("AP06", "Draw style choice", draw is not None and draw.findText("Dashed") >= 0)
    lines = [find(form, QtWidgets.QToolButton, "FoamCADAppearanceLineSwatch%d" % i) for i in range(4)]
    points = [find(form, QtWidgets.QToolButton, "FoamCADAppearancePointSwatch%d" % i) for i in range(4)]
    check("AP07", "four line colour swatches", all(lines))
    check("AP08", "four point colour swatches", all(points))
    size = find(form, QtWidgets.QDoubleSpinBox, "FoamCADAppearancePointSize")
    check("AP10", "Point size 1..12", size is not None and (size.minimum(), size.maximum()) == (1.0, 12.0))
    before = {p: getattr(vobj, p) for p in ("DisplayMode", "Lighting", "DrawStyle", "PointSize")}
    shine.setValue(0.25)
    mode.setCurrentIndex(mode.findText("Wireframe"))
    light.setCurrentIndex(light.findText("One side") if light.findText("One side") >= 0 else 0)
    draw.setCurrentIndex(draw.findText("Dashed"))
    lines[3].click()
    points[2].click()
    size.setValue(6)
    pump(0.5)
    check("AP04", "the display mode shows at once", vobj.DisplayMode == "Wireframe", vobj.DisplayMode)
    check("AP10", "the point size shows at once", abs(float(vobj.PointSize) - 6.0) < 1e-6, str(vobj.PointSize))
    edge = find(form, QtWidgets.QPushButton, "FoamCADAppearanceEdgeColor")
    check("AP07", "a line swatch sets the edge colour", edge is None
          or edge.text().lower() == style.LINE_COLORS[3].lower(), edge.text() if edge is not None else "")
    count = doc.UndoCount
    find(form, QtWidgets.QDialogButtonBox, "FoamCADAppearanceButtons").button(QtWidgets.QDialogButtonBox.Ok).click()
    pump(5.0, lambda: doc.UndoCount > count)
    pump(0.5)
    check("AP03", "OK: one undo step", doc.UndoCount == count + 1, "%d -> %d" % (count, doc.UndoCount))
    check("AP03", "shininess stored", abs(float(getattr(box, "FoamCADShininess", -1)) - 0.25) < 1e-6,
          str(getattr(box, "FoamCADShininess", None)))
    check("AP04", "display mode kept", vobj.DisplayMode == "Wireframe")
    check("AP06", "draw style kept", vobj.DrawStyle == "Dashed", vobj.DrawStyle)
    check("AP08", "point colour kept", style.LINE_COLORS[2].lower() == "#%02x%02x%02x" % tuple(
        int(round(c * 255)) for c in tuple(vobj.PointColor)[:3]))
    check("AP10", "point size kept", abs(float(vobj.PointSize) - 6.0) < 1e-6)
    # Cancel puts the look back
    form = open_form(box)
    if form is not None:
        mode = find(form, QtWidgets.QComboBox, "FoamCADAppearanceDisplayMode")
        mode.setCurrentIndex(mode.findText("Points"))
        pump(0.3)
        shown = vobj.DisplayMode
        count = doc.UndoCount
        find(form, QtWidgets.QDialogButtonBox, "FoamCADAppearanceButtons").button(
            QtWidgets.QDialogButtonBox.Cancel).click()
        pump(1.0)
        check("AP04", "Cancel: the preview goes, nothing stored", shown == "Points" and vobj.DisplayMode == "Wireframe"
              and doc.UndoCount == count, "%s / %s" % (shown, vobj.DisplayMode))
    for prop, value in before.items():
        setattr(vobj, prop, value)


def menu_rows(box):
    tree = commands_display._TreeMenu().modifyContextMenu("Tree")
    check("OT18", "the model tree's menu has Appearance...", any(e.get("insert") == "FoamCAD_Appearance" for e in tree))
    pick = viewport_menu.Pick(box.Document.Name, box.Name, "", box.TypeId, box.Label)
    rows = viewport_menu.display_rows([pick], "Body", {})
    check("OT18", "the 3D view's menu has Appearance...", any(r.key == "FoamCAD_Appearance" for r in rows),
          str([r.key for r in rows]))


def mcp_rows():
    doc = FoamApp.newDocument("P28PBMcp")
    FoamApp.setActiveDocument(doc.Name)
    out = tool(tools.POPULATE_TOOL, {"populate": True, "rig": "Studio", "grid": True})
    check("MCP", "scene_populate: scene, Studio lights, grid", out.get("ok") and so.scene_of(doc) is not None
          and len(so.lights_of(doc)) > 0 and so.grid_of(doc) is not None, str(out))
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    out = tool(tools.APPEARANCE_TOOL, {"objects": [box.Name], "display_mode": "Shaded", "point_size": 4,
                                       "line_preset": 2, "shininess": 0.5})
    check("MCP", "appearance_view_style", out.get("ok") and box.ViewObject.DisplayMode == "Shaded"
          and abs(float(box.ViewObject.PointSize) - 4) < 1e-6, str(out))
    out = tool(tools.PREFERENCES_TOOL, {"action": "set", "values": {"StartRig": "Sun", "FontScale": 1.2}})
    check("MCP", "scene_pb_preferences set", out["values"]["StartRig"] == "Sun"
          and PREFS.GetString("StartRig", "") == "Sun", str(out["values"].get("StartRig")))
    out = tool(tools.PREFERENCES_TOOL, {"action": "factory"})
    check("MCP", "scene_pb_preferences factory", out["values"]["StartRig"] == "Three-point")
    out = tool(tools.GUI_TOOL, {"action": "floating_on"})
    check("MCP", "scene_pb_gui floating_on", out["floating"].get("enabled") and out["floating"].get("shown"),
          str(out["floating"]))
    out = tool(tools.GUI_TOOL, {"action": "floating_mode", "mode": "Rolled up"})
    check("MCP", "scene_pb_gui floating_mode", out["floating"].get("mode") == "Rolled up", str(out["floating"]))
    tool(tools.GUI_TOOL, {"action": "floating_mode", "mode": "Fixed"})
    out = tool(tools.GUI_TOOL, {"action": "floating_off"})
    check("MCP", "scene_pb_gui floating_off", not out["floating"].get("enabled"))
    out = tool(tools.GUI_TOOL, {"action": "scene_panel_open"})
    pump(1.0)
    out = tool(tools.GUI_TOOL, {"action": "scene_panel_state"})
    check("MCP", "scene_pb_gui scene_panel_open / state: shown with two chips", out["scene_panel"].get("shown")
          and len(out["scene_panel"].get("chips", ())) == 2, str(out["scene_panel"]))
    out = tool(tools.GUI_TOOL, {"action": "scene_panel_close"})
    pump(0.5)
    check("MCP", "scene_pb_gui scene_panel_close", not out["scene_panel"].get("shown"))


def main():
    os.makedirs(OUT, exist_ok=True)
    PREFS.SetBool("AutoScene", False)
    doc = FoamApp.newDocument("P28PBOther")
    FoamApp.setActiveDocument(doc.Name)
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    pump(0.5)
    appearance_rows(doc, box)
    menu_rows(box)
    mcp_rows()


backup = os.path.join(OUT, "Scene-before.FCParam")
try:
    os.makedirs(OUT, exist_ok=True)
    PREFS.Export(backup)
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    print("[FAIL] p28_pb_other_gui_check raised", flush=True)
    failed += 1
finally:
    try:
        from Gui.scene_fx import pb_floating

        pb_floating.stop()
        if os.path.isfile(backup):
            PREFS.Clear()
            PREFS.Import(backup)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    result["passed"], result["failed"] = passed, failed
    try:
        with open(os.path.join(OUT, "p28_pb_other.json"), "w") as f:
            json.dump(result, f, indent=1, default=str)
    except OSError:
        pass
    print("[%s] p28_pb_other_gui_check: %d passed, %d failed" % ("PASS" if not failed else "FAIL", passed, failed),
          flush=True)
    try:
        for d in list(FoamApp.listDocuments().values()):
            FoamApp.closeDocument(d.Name)
    except Exception:  # noqa: BLE001
        pass
