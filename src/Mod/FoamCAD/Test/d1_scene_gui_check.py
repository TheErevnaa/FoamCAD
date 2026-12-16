# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI check: Scene Settings header (BUG-4637), lighting presets (BUG-4638), light badges (BUG-4634).

* BUG-4637: Display > Scene Settings at the Options panel's normal width and at 300 px: no sideways scroll, every
  header button shows its whole text, the chips wrap inside the panel.
* BUG-4638: a hand-added light, then Three-point lights, Studio lights and Sun from the panel's header buttons:
  each preset leaves only its own lights and no empty rig folder.
* BUG-4721: a preset's lights get the plain names ("Key light", not "Key light001") although the lights they
  replace were deleted moments before.
* BUG-4634: with no light selected no light's gizmo is drawn and none takes a press, also with a light hidden in
  the tree; selecting a light in the tree shows its gizmo only.

Screenshots of the panel and of the 3D view (no light selected, one selected) go to P24_CHECK_EVIDENCE/d1_scene.

    python Distribution/gui_evidence.py --script Test/d1_scene_gui_check.py
"""
import os
import re
import tempfile
import time
from pathlib import Path

import FoamApp
import FoamGui
from PySide6 import QtCore, QtWidgets

from foamcad.scene import model as m
from foamcad.scene import objects as so
from Gui import commands_scene, options_host, scene_fx

OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()) / "d1_scene"
OUT.mkdir(parents=True, exist_ok=True)
PREFS = FoamApp.ParamGet(m.PREFERENCES_PATH)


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


def panel():
    pump(3.0, lambda: options_host.active_tool() == "FoamCAD_SceneSettings" or options_host._find() is not None)
    return options_host._find()


def fits(dock, name, width):
    """BUG-4637: the panel at *width* px: no sideways scroll; each header button shows its whole text."""
    window = FoamGui.getMainWindow()
    if window.dockWidgetArea(dock) != QtCore.Qt.NoDockWidgetArea and not dock.isFloating():
        window.resizeDocks([dock], [width], QtCore.Qt.Horizontal)
    else:
        dock.resize(width, dock.height())
    pump(0.6)
    scroll = dock.findChild(QtWidgets.QScrollArea)
    bar = scroll.horizontalScrollBar().maximum() if scroll is not None else -1
    view = scroll.viewport().width() if scroll is not None else 0
    wide = [w.objectName() or type(w).__name__ for w in scroll.widget().findChildren(QtWidgets.QWidget)
            if w.isVisible() and max(w.minimumSizeHint().width(), w.minimumWidth()) > view] if scroll else []
    check(scroll is not None and bar == 0, "%s: Scene Settings fits %d px without a sideways scroll (viewport %d, "
          "scroll %d)%s" % (name, dock.width(), view, bar, "; wider: " + ", ".join(wide[:6]) if wide else ""))
    header = dock.findChild(QtWidgets.QWidget, "FoamCADSceneHeader")
    check(header is not None and header.isVisible(), "%s: the header is shown" % name)
    cut = []
    for button in (scroll.widget().findChildren(QtWidgets.QPushButton) if scroll else ()):
        if not button.isVisible() or not button.text():
            continue
        text = button.fontMetrics().horizontalAdvance(button.text().replace("&", ""))
        right = button.mapTo(scroll.viewport(), QtCore.QPoint(button.width(), 0)).x() if scroll else 0
        if text > button.width() - 4 or right > view:
            cut.append("%s (%d px text in %d px, right edge %d of %d)" % (button.text(), text, button.width(),
                                                                         right, view))
    check(not cut, "%s: every button shows its whole text inside the panel%s" % (name, ": " + "; ".join(cut)
                                                                                  if cut else ""))
    for index in range(2):
        chip = dock.findChild(QtWidgets.QLabel, "FoamCADSceneChip%d" % index)
        if chip is not None and chip.isVisible():
            right = chip.mapTo(scroll.viewport(), QtCore.QPoint(chip.width(), 0)).x()
            check(right <= view, "%s: chip %d '%s' stays inside the panel (right %d of %d)"
                  % (name, index, chip.text(), right, view))
    dock.grab().save(str(OUT / ("scene_settings_%s.png" % name)))


def lights(doc):
    return so.lights_of(doc)


def folders(doc):
    return so.objects_of(doc, m.TYPE_FOLDER)


RIGS = {"rig:three": m.RIG_THREE_POINT, "rig:studio": m.RIG_STUDIO, "rig:sun": m.RIG_SUN}


def preset(dock, doc, key, label):
    """Click a header preset button; afterwards the scene holds the preset's lights and nothing else."""
    from foamcad.scene.handlers import RIG_FOLDERS, rig_lights
    rig = RIGS[key]
    wanted = sorted(name for name, _values in rig_lights(rig))
    button = dock.findChild(QtWidgets.QPushButton, "FoamCADSceneAction_" + key.replace(":", "_"))
    check(button is not None and button.isEnabled(), "BUG-4638: the '%s' button is in the header" % label)
    before = sorted(o.Label for o in lights(doc))
    undo = doc.UndoCount
    button.click()
    pump(6.0, lambda: doc.UndoCount > undo)
    pump(0.8)
    now = lights(doc)
    labels = sorted(o.Label for o in now)
    bases = sorted(re.sub(r"\d{3}$", "", name) for name in labels)
    check(bases == wanted, "BUG-4638: %s leaves only its own lights (before %s; now %s; preset %s)"
          % (label, before, labels, wanted))
    # BUG-4721: the deleted lights' labels are free again, so the preset's lights get the plain names
    check(labels == wanted, "BUG-4721: %s names its lights plainly (now %s; preset %s)" % (label, labels, wanted))
    empty = [f.Label for f in folders(doc) if not list(getattr(f, "Group", None) or ())]
    check(not empty, "BUG-4638: %s leaves no empty rig folder (%s)" % (label, empty))
    names = sorted(f.Label for f in folders(doc))
    expected = [RIG_FOLDERS[rig]] if rig in RIG_FOLDERS else []
    check(names == expected, "BUG-4638: %s leaves only its own folder (%s)" % (label, names))
    return now


def shown(display, name):
    from pivy import coin
    gizmo = display.gizmos.gizmos.get(name)
    return gizmo is not None and gizmo.root.whichChild.getValue() == coin.SO_SWITCH_ALL


def pick_items(display, view):
    def screen_of(point):
        x, y = view.getPointOnScreen(float(point[0]), float(point[1]), float(point[2]))
        return float(x), float(y)
    return display.gizmos.pick_items(screen_of)


def badges(doc, view, label):
    """BUG-4634: no light selected: no gizmo drawn, none pickable."""
    scene_fx.sync_now(doc)
    pump(0.6)
    display = scene_fx.display_of(doc)
    names = [o.Name for o in lights(doc)]
    drawn = [n for n in names if shown(display, n)]
    check(names and not drawn, "BUG-4634 %s: no light selected, no gizmo drawn (%d lights, drawn: %s)"
          % (label, len(names), drawn))
    items = pick_items(display, view)
    check(not items, "BUG-4634 %s: no light takes a press (%d pickable)" % (label, len(items)))
    return display, names


def main():
    auto = ("AutoScene" in PREFS.GetBools(), PREFS.GetBool("AutoScene", True))
    PREFS.SetBool("AutoScene", False)
    doc = FoamApp.newDocument("D1Scene")
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 40, 30, 20
    doc.recompute()
    view = FoamGui.getDocument(doc.Name).ActiveView
    view.viewIsometric()
    view.fitAll()
    pump(0.8)
    window = FoamGui.getMainWindow()
    try:
        # a light added by hand first: a preset replaces it too (BUG-4638)
        commands_scene.add_light(m.KIND_POINT, "Hand")
        pump(3.0, lambda: len(lights(doc)) == 1)
        check(len(lights(doc)) == 1, "fixture: one hand-added light")
        FoamGui.runCommand("FoamCAD_SceneSettings")
        dock = panel()
        check(dock is not None and dock.isVisible(), "Display > Scene Settings opens its Options panel")
        if dock is None:
            return
        fits(dock, "normal", max(dock.width(), 330))
        fits(dock, "300px", 300)
        three = preset(dock, doc, "rig:three", "Three-point lights")
        studio = preset(dock, doc, "rig:studio", "Studio lights")
        sun = preset(dock, doc, "rig:sun", "Sun")
        check(len(sun) == 1, "BUG-4638: Sun leaves exactly one light (%d)" % len(sun))
        three = preset(dock, doc, "rig:three", "Three-point lights again")
        check(len(three) == 3, "BUG-4638: Three-point lights chosen again makes its three lights (%d), not six"
              % len(three))
        # one Undo puts the Sun back (the replaced rig, one step); Redo brings the plain-named rig again
        FoamGui.runCommand("Std_Undo")
        pump(1.0)
        now = sorted(o.Label for o in lights(doc))
        check(now == ["Sun"], "BUG-4721: one Undo restores the replaced rig (%s)" % now)
        FoamGui.runCommand("Std_Redo")
        pump(1.0)
        now = sorted(o.Label for o in lights(doc))
        check(now == ["Fill light", "Key light", "Rim light"], "BUG-4721: Redo brings the rig back with its plain "
              "names (%s)" % now)
        three = lights(doc)
        dock.grab().save(str(OUT / "scene_settings_after_presets.png"))
        try:
            dock._foamcad_close()
        except Exception:  # noqa: BLE001
            dock.close()
        pump(0.5)

        FoamGui.Selection.clearSelection()
        view.fitAll()
        display, names = badges(doc, view, "after a preset")
        window.grab().save(str(OUT / "lights_none_selected.png"))
        doc.getObject(names[0]).Visibility = False  # a light hidden in the tree (the owner's case)
        doc.recompute()
        pump(0.8)
        badges(doc, view, "with a light hidden in the tree")
        doc.getObject(names[0]).Visibility = True
        doc.recompute()
        pump(0.5)

        scene_fx.select(doc, names[1])
        scene_fx.sync_now(doc)
        pump(1.0)
        drawn = [n for n in names if shown(display, n)]
        check(drawn == [names[1]], "BUG-4634: selecting %s shows its gizmo only (drawn: %s)" % (names[1], drawn))
        items = pick_items(display, view)
        check([i[0] for i in items] == [names[1]], "BUG-4634: only the selected light takes a press (%s)"
              % [i[0] for i in items])
        window.grab().save(str(OUT / "lights_one_selected.png"))
        FoamGui.Selection.clearSelection()
        scene_fx.sync_now(doc)
        pump(0.8)
        check(not [n for n in names if shown(display, n)], "BUG-4634: clearing the selection hides it again")
    finally:
        if auto[0]:
            PREFS.SetBool("AutoScene", auto[1])
        else:
            PREFS.RemBool("AutoScene")
        FoamApp.closeDocument(doc.Name)
    print("screenshots: %s" % OUT, flush=True)


if __name__ in ("__main__", "d1_scene_gui_check") or globals().get("__spec__") is None:
    main()
