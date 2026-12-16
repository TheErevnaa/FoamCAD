# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check: the theme is the user's, and every box follows it (BUG-4633, BUG-4641, BUG-4643).

The theme is switched the user's way: Preferences, General, the theme box, OK.

* BUG-4633: Preferences opened and closed with OK leaves the theme alone, also after its name was emptied (as
  Preferences' Reset does; FreeCAD Light used to be picked then); the Light theme on a dark Windows (ERE-3 runs in
  dark app mode) gives a light palette, so the Options panel's background is light under its dark text;
* BUG-4641: the in-canvas value box and the Fillet chips have no sky blue; their border is black in Light and the
  theme's border colour in Dark;
* BUG-4643: the Model workflow dialog's "Active Session" line is readable in both themes.

Screenshots of the Options panel with the value box, the chips and the workflow dialog, Light and Dark, go to
P24_CHECK_EVIDENCE/d1_theme.

    python Distribution/gui_evidence.py --script Test/d1_theme_gui_check.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import shiboken6
from PySide6 import QtCore, QtGui, QtWidgets

from Gui import options_host

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _qt_live  # noqa: E402 - BUG-4533: live top-level widgets only

OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()) / "d1_theme"
OUT.mkdir(parents=True, exist_ok=True)
MAIN = App.ParamGet("User parameter:BaseApp/Preferences/MainWindow")
SKY = "0, 180, 240"


def check(ok, label):
    print(("[PASS] " if ok else "[FAIL] ") + label, flush=True)


def pump(seconds, until=None):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        QtWidgets.QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.005)
    return until is None


def lightness():
    return QtWidgets.QApplication.palette().color(QtGui.QPalette.Window).lightness()


def preferences(choose=None):
    """Open Preferences, optionally pick *choose* in General's theme box as a user does, and press OK.
    Returns what was seen: the theme box's text when it opened."""
    seen = {}

    def drive(tries=[0]):  # noqa: B006 - a counter across the retries
        dialog = QtWidgets.QApplication.activeModalWidget()
        combo = dialog.findChild(QtWidgets.QComboBox, "themesCombobox") if dialog is not None else None
        if combo is None:
            tries[0] += 1
            if tries[0] < 100:
                QtCore.QTimer.singleShot(100, drive)
            elif dialog is not None:
                seen["error"] = "no theme box in %s" % dialog.metaObject().className()
                dialog.reject()
            return
        seen["shown"] = combo.currentText()
        seen["items"] = [combo.itemText(i) for i in range(combo.count())]
        if choose is not None:
            index = combo.findText(choose)
            combo.setCurrentIndex(index)
            combo.activated.emit(index)
        box = dialog.findChild(QtWidgets.QDialogButtonBox)
        ok = box.button(QtWidgets.QDialogButtonBox.Ok) if box is not None else None
        if ok is not None:
            ok.click()
        else:
            seen["error"] = "no OK button"
            dialog.accept()

    QtCore.QTimer.singleShot(300, drive)
    Gui.runCommand("Std_DlgPreferences")
    pump(1.5)  # the style sheet reload is a delayed handler
    return seen


def close_tool():
    dock = options_host._find()
    if dock is not None and shiboken6.isValid(dock):
        try:
            dock._foamcad_close()
        except Exception:  # noqa: BLE001
            dock.close()
    pump(0.4)


def open_tool(command):
    Gui.runCommand(command)
    pump(3.0, lambda: options_host._find() is not None and getattr(options_host._find(), "_foamcad_handle", None))
    pump(0.8)
    return options_host._find()


def boxes(name, light):
    """The value box on Pull and the chips on Fillet, and the Options panel's background."""
    doc = App.ActiveDocument
    box = doc.getObject("Box")
    word = "Light" if light else "Dark"
    border = "0, 0, 0" if light else "12, 12, 12"
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, box.Name, "Face6", 10.0, 10.0, 20.0)
    pump(0.3)
    dock = open_tool("FoamCAD_Pull")
    check(dock is not None, "%s: Pull opens its Options panel" % word)
    if dock is not None:
        scroll = dock.findChild(QtWidgets.QScrollArea)
        image = scroll.viewport().grab().toImage() if scroll is not None else None
        if image is not None:
            corner = QtGui.QColor(image.pixel(4, image.height() - 4)).lightness()
            check((corner > 127) == light, "%s: the Options panel's background is %s (lightness %d at its foot)"
                  % (word, "light" if light else "dark", corner))
            label = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsTarget")
            if label is not None:
                text = label.palette().color(label.foregroundRole()).lightness()
                check(abs(text - corner) > 100, "%s: the panel's text stands out from its background (text %d, "
                      "background %d)" % (word, text, corner))
        pills = [w for w in Gui.getMainWindow().findChildren(QtWidgets.QWidget, "FoamCADFloatingPill")
                 if w.isVisible()]
        check(bool(pills), "%s: the in-canvas value box is shown" % word)
        for pill in pills[:1]:
            sheet = pill.styleSheet()
            check(SKY not in sheet and "rgba(%s, 210)" % border in sheet,
                  "%s: the value box's border is %s, no sky blue" % (word, "black" if light else "the theme's (#0c0c0c)"))
            back = QtGui.QColor(pill.grab().toImage().pixel(pill.width() // 2, 3)).lightness()
            check((back > 127) == light, "%s: the value box is %s (lightness %d)" % (word, word.lower(), back))
        Gui.getMainWindow().grab().save(str(OUT / ("%s_pull.png" % name)))
    close_tool()
    Gui.Selection.clearSelection()
    edge = next(i for i, e in enumerate(box.Shape.Edges, 1)
                if abs(e.BoundBox.ZMin - 20.0) < 1e-6 and abs(e.BoundBox.ZMax - 20.0) < 1e-6)
    Gui.Selection.addSelection(doc.Name, box.Name, "Edge%d" % edge)
    pump(0.3)
    dock = open_tool("FoamCAD_Fillet")
    chips = [f for f in Gui.getMainWindow().findChildren(QtWidgets.QFrame, "FoamCADChip") if f.isVisible()]
    check(bool(chips), "%s: Fillet shows its chips in the view" % word)
    for chip in chips[:1]:
        sheet = chip.styleSheet()
        check(SKY not in sheet and border in sheet, "%s: the chip's border is %s, no sky blue"
              % (word, "black" if light else "the theme's"))
    Gui.getMainWindow().grab().save(str(OUT / ("%s_fillet.png" % name)))
    close_tool()
    Gui.Selection.clearSelection()

    Gui.runCommand("FoamCAD_WorkflowHistory")
    found = pump(4.0, lambda: any(d.isVisible() and d.windowTitle() == "Model workflow"
                                  for d in _qt_live.top_level_widgets() if isinstance(d, QtWidgets.QDialog)))
    dialogs = [d for d in _qt_live.top_level_widgets()
               if isinstance(d, QtWidgets.QDialog) and d.isVisible() and d.windowTitle() == "Model workflow"]
    check(found and bool(dialogs), "%s: Model workflow opens" % word)
    for dialog in dialogs:
        line = next((w for w in dialog.findChildren(QtWidgets.QLabel) if w.text().startswith("Active Session")), None)
        check(line is not None, "%s: the workflow dialog has its session line" % word)
        if line is not None:
            image = line.grab().toImage()
            values = sorted(QtGui.QColor(image.pixel(x, y)).lightness()
                            for x in range(0, image.width(), 2) for y in range(0, image.height(), 2))
            spread = values[-1] - values[0] if values else 0
            check(spread > 120, "%s: the session line reads clearly (text against background: lightness %d..%d)"
                  % (word, values[0] if values else -1, values[-1] if values else -1))
        dialog.grab().save(str(OUT / ("%s_workflow.png" % name)))
        dialog.close()
    pump(0.4)


def main():
    window = Gui.getMainWindow()
    started = MAIN.GetString("Theme", "")
    print("start: Theme %r, StyleSheet %r, palette lightness %d" % (started, MAIN.GetString("StyleSheet", ""),
                                                                    lightness()), flush=True)
    doc = App.newDocument("D1Theme")
    box = doc.addObject("Part::Box", "Box")
    box.Length = box.Width = box.Height = 20.0
    doc.recompute()
    Gui.activeDocument().activeView().viewIsometric()
    Gui.SendMsgToActiveView("ViewFit")
    pump(1.0)
    try:
        seen = preferences("FreeCAD Dark")
        check("error" not in seen, "Preferences > General has the theme box (%s)" % seen.get("error", seen.get("items")))
        check(MAIN.GetString("Theme", "") == "FreeCAD Dark" and lightness() < 128,
              "BUG-4633: FreeCAD Dark chosen in Preferences gives the Dark theme (Theme %r, lightness %d)"
              % (MAIN.GetString("Theme", ""), lightness()))
        boxes("dark", False)

        seen = preferences()
        check(seen.get("shown") == "FreeCAD Dark" and MAIN.GetString("Theme", "") == "FreeCAD Dark"
              and lightness() < 128, "BUG-4633: Preferences closed with OK keeps the Dark theme (box %r, Theme %r, "
              "lightness %d)" % (seen.get("shown"), MAIN.GetString("Theme", ""), lightness()))

        MAIN.RemString("Theme")  # what Preferences' Reset does to the theme's name
        pump(1.5)
        check(MAIN.GetString("Theme", "") == "FreeCAD Dark" and lightness() < 128,
              "BUG-4633: an emptied theme name stays the theme the user runs (Theme %r, lightness %d)"
              % (MAIN.GetString("Theme", ""), lightness()))
        seen = preferences()
        check(seen.get("shown") == "FreeCAD Dark" and MAIN.GetString("Theme", "") == "FreeCAD Dark"
              and lightness() < 128, "BUG-4633: Preferences after the reset shows and keeps Dark, not FreeCAD Light "
              "(box %r, Theme %r, lightness %d)" % (seen.get("shown"), MAIN.GetString("Theme", ""), lightness()))
        window.grab().save(str(OUT / "dark_after_reset.png"))

        preferences("FreeCAD Light")
        check(MAIN.GetString("Theme", "") == "FreeCAD Light" and lightness() > 127,
              "BUG-4633: FreeCAD Light chosen gives a light palette on this Windows (Theme %r, lightness %d)"
              % (MAIN.GetString("Theme", ""), lightness()))
        boxes("light", True)
    finally:
        close_tool()
        for dialog in _qt_live.top_level_widgets():
            if isinstance(dialog, QtWidgets.QDialog) and dialog.isVisible() and dialog.windowTitle() == "Model workflow":
                dialog.close()
        App.closeDocument(doc.Name)
    print("screenshots: %s" % OUT, flush=True)


if __name__ in ("__main__", "d1_theme_gui_check") or globals().get("__spec__") is None:
    main()
