# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PB: the PB rows of Preferences > FoamCAD, driven through the page the Preferences dialog shows.

    python Distribution/gui_evidence.py --script Test/p28_pb_preferences_gui_check.py

Env: P28_OUT = output folder (default %TEMP%/foamcad-p28_pb_preferences_gui_check).

Rows (one [PASS]/[FAIL] line each, the row id first):
  PF01-PF08, PF24, PF34  each PB row is on the page with FoamCAD's default; a changed widget is stored by OK
                         (saveSettings); FontScale 0.8..1.4 and PanelAnimMs 0..2000;
  PF34                   FloatingPanel on in the page opens the floating property view at once, off closes it;
  PF41                   Export settings... writes the Scene group to a parameter file; Reset all fills every
                         Scene row with FoamCAD's own value and OK stores it;
  PF06                   a picture in Your texture folder joins the Appearance texture list;
  PF29                   the one-time import of the reference add-on's settings (once, then never again).
The Scene preferences are exported first and put back at the end.
"""
import json
import os
import tempfile
import time
import traceback

import FoamApp
from PySide6 import QtCore, QtWidgets

from foamcad.scene import model as m
from Gui import commands_display, preferences_page
from Gui.scene_fx import pb_floating, pb_scene

OUT = os.environ.get("P28_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()),
                                             "foamcad-p28_pb_preferences_gui_check"))
PREFS = FoamApp.ParamGet(m.PREFERENCES_PATH)
ROWS = {"AutoScene": "PF01", "StartRig": "PF02", "AutoGrid": "PF03", "AutoGroundPlane": "PF04",
        "AutoSceneOnOpen": "PF05", "UserTextureDir": "PF06", "DefGridStyle": "PF07", "FontScale": "PF08",
        m.WARN_ADDON_KEY: "PF24"}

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


def shown(widget, kind):
    if kind is bool:
        return widget.isChecked()
    if kind in (int, float):
        return widget.value()
    if kind is str:
        return widget.text()
    return kind[widget.currentIndex()]


def other(kind, default):
    """A value of `kind` that is not `default`."""
    if kind is bool:
        return not default
    if kind is int:
        return default + 50
    if kind is float:
        return round(default + 0.2, 2)
    if kind is str:
        return OUT
    return next(choice for choice in kind if choice != default)


def stored(key, kind, default):
    if kind is bool:
        return PREFS.GetBool(key, default)
    if kind is int:
        return PREFS.GetInt(key, default)
    if kind is float:
        return PREFS.GetFloat(key, default)
    return PREFS.GetString(key, default)


def main():
    os.makedirs(OUT, exist_ok=True)
    for _g, key, _l, _k, _d, _t in preferences_page._pb_settings():
        for remove in (PREFS.RemBool, PREFS.RemInt, PREFS.RemFloat, PREFS.RemString):
            remove(key)
    page = preferences_page.PreferencesPage()
    page.loadSettings()
    rows = preferences_page._pb_settings()
    for _group, key, _label, kind, default, _tip in rows:
        row = ROWS.get(key, "PF34")
        widget = page.form.findChild(QtWidgets.QWidget, "FoamCADPref_" + key)
        check(row, "%s on the page with its default" % key, widget is not None and shown(widget, kind) == default,
              repr(shown(widget, kind)) if widget is not None else "missing")
    low, high = page.widgets["FontScale"][3].minimum(), page.widgets["FontScale"][3].maximum()
    check("PF08", "FontScale 0.8..1.4", abs(low - 0.8) < 1e-9 and abs(high - 1.4) < 1e-9, "%s..%s" % (low, high))
    low, high = page.widgets["PanelAnimMs"][3].minimum(), page.widgets["PanelAnimMs"][3].maximum()
    check("PF34", "PanelAnimMs 0..2000", (low, high) == (0, 2000), "%s..%s" % (low, high))
    # every row changed in the page, then OK; FloatingPanel stays off for now
    for _group, key, _label, kind, default, _tip in rows:
        if key != "FloatingPanel":
            preferences_page.set_setting(page.widgets[key][3], kind, other(kind, default))
    page.saveSettings()
    for _group, key, _label, kind, default, _tip in rows:
        if key != "FloatingPanel":
            check(ROWS.get(key, "PF34"), "%s stored by OK" % key, stored(key, kind, default) == other(kind, default),
                  repr(stored(key, kind, default)))
    # PF34: the floating property view follows the page at once
    PREFS.SetInt("PanelAnimMs", 0)
    page.loadSettings()
    page.widgets["FloatingPanel"][3].setChecked(True)
    page.saveSettings()
    check("PF34", "FloatingPanel on: the floating property view opens", pump(2.0, lambda: pb_floating.state()["shown"]))
    page.widgets["FloatingPanel"][3].setChecked(False)
    page.saveSettings()
    check("PF34", "FloatingPanel off: it closes", pump(2.0, lambda: pb_floating._PANEL[0] is None))
    # PF41: Export settings... and Reset all
    target = os.path.join(OUT, "Scene-export.FCParam")
    if os.path.exists(target):
        os.remove(target)
    real = QtWidgets.QFileDialog.getSaveFileName
    QtWidgets.QFileDialog.getSaveFileName = staticmethod(lambda *a, **k: (target, ""))
    try:
        page.form.findChild(QtWidgets.QPushButton, "FoamCADPref_SceneExport").click()
    finally:
        QtWidgets.QFileDialog.getSaveFileName = real
    text = open(target, encoding="utf-8", errors="replace").read() if os.path.isfile(target) else ""
    check("PF41", "Export settings... writes the Scene group", "AutoScene" in text and "PanelEasing" in text,
          "%d bytes" % len(text))
    page.form.findChild(QtWidgets.QPushButton, "FoamCADPref_SceneResetAll").click()
    check("PF41", "Reset all fills FoamCAD's own values", all(
        shown(page.widgets[key][3], kind) == default for _g, key, _l, kind, default, _t in rows))
    check("PF41", "Reset all stores nothing before OK", stored("StartRig", m.START_RIGS, "Three-point")
          != "Three-point")
    page.saveSettings()
    check("PF41", "OK after Reset all stores them", all(
        stored(key, kind, default) == default for _g, key, _l, kind, default, _t in rows))
    # PF06: a picture in the user's folder joins the Appearance texture list
    folder = os.path.join(OUT, "textures")
    os.makedirs(folder, exist_ok=True)
    picture = os.path.join(folder, "p28_pb_tile.png")
    if not os.path.isfile(picture):
        from PySide6 import QtGui

        image = QtGui.QImage(8, 8, QtGui.QImage.Format_RGB32)
        image.fill(QtGui.QColor("#3d7cc9"))
        image.save(picture)
    PREFS.SetString("UserTextureDir", folder)
    offered = dict(commands_display._user_textures(()))
    check("PF06", "Your texture folder: its picture is offered", offered.get("p28_pb_tile.png") == picture,
          str(offered))
    PREFS.SetString("UserTextureDir", "")
    # PF29: the one-time import
    theirs = FoamApp.ParamGet(pb_scene.REFERENCE_PATH)
    PREFS.RemBool(pb_scene.IMPORTED_KEY)
    had = theirs.GetString("StartRig", "")
    theirs.SetString("StartRig", "Studio")
    first = pb_scene.import_reference_settings()
    check("PF29", "first start: the reference settings are copied", first.get("StartRig") == "Studio"
          and PREFS.GetString("StartRig", "") == "Studio", str(first))
    PREFS.SetString("StartRig", "Sun")
    again = pb_scene.import_reference_settings()
    check("PF29", "never again after that", again == {} and PREFS.GetString("StartRig", "") == "Sun")
    if had:
        theirs.SetString("StartRig", had)
    else:
        theirs.RemString("StartRig")


backup = os.path.join(OUT, "Scene-before.FCParam")
try:
    os.makedirs(OUT, exist_ok=True)
    PREFS.Export(backup)
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    print("[FAIL] p28_pb_preferences_gui_check raised", flush=True)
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
        with open(os.path.join(OUT, "p28_pb_preferences.json"), "w") as f:
            json.dump(result, f, indent=1, default=str)
    except OSError:
        pass
    print("[%s] p28_pb_preferences_gui_check: %d passed, %d failed" % ("PASS" if not failed else "FAIL", passed,
                                                                        failed), flush=True)
