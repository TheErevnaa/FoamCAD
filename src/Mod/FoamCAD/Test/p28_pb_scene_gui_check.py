# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 PB: the new-document scene and the Scene tree entry, driven through the live GUI.

    python Distribution/gui_evidence.py --script Test/p28_pb_scene_gui_check.py

Env: P28_OUT = output folder (default %TEMP%/foamcad-p28_pb_scene_gui_check).

Rows (one [PASS]/[FAIL] line each, the row id first):
  SC19 / PF01-PF03 / PF07  a new empty document gets the scene, the StartRig lights and the grid (AutoScene hook);
  PF04                     AutoGroundPlane gives that grid its ground; AutoScene off gives no scene;
  SC18 / PF09 / PF10       the new scene has shadows and ambient occlusion on;
  SC12                     its While navigating is 'Pause all effects';
  SC15 / SC16              the Scene tree entry: folder icon, 'Display effects...' menu row and double click open
                           Scene Settings;
  SC20                     Shadows on with no caster adds the directional 'Sun' at 0.4, one undo step;
  PF05                     AutoSceneOnOpen adds the scene to a reopened file that had none.
The Scene preferences are exported first and put back at the end.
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
from Gui.commands import invoke
from Gui.scene_fx import pb_scene

OUT = os.environ.get("P28_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()),
                                             "foamcad-p28_pb_scene_gui_check"))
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


def run(op, **params):
    """One facade command as the GUI sends it; the result once it ended."""
    box = []
    invoke(op, then=box.append, **params)
    pump(10.0, lambda: bool(box))
    return box[0] if box else None


def settings_dock():
    window = FoamGui.getMainWindow()
    return next((d for d in window.findChildren(QtWidgets.QDockWidget, "FoamCADOptions")
                 if getattr(d, "_foamcad_tool_id", "") == "FoamCAD_SceneSettings" and d.isVisible()), None)


def close_dock():
    dock = settings_dock()
    if dock is not None:
        dock._foamcad_close()
        pump(0.5)


def new_document(name):
    doc = FoamApp.newDocument(name)
    FoamApp.setActiveDocument(doc.Name)
    return doc


def main():
    os.makedirs(OUT, exist_ok=True)
    PREFS.SetBool("AutoScene", True)
    PREFS.SetString("StartRig", "Three-point")
    PREFS.SetBool("AutoGrid", True)
    PREFS.SetBool("AutoGroundPlane", True)
    PREFS.SetString("DefGridStyle", "Compass rose")
    PREFS.SetBool("AutoSceneOnOpen", False)
    for key in ("Shadows", "AmbientOcclusion"):
        PREFS.RemBool(key)  # the factory values (the scene defaults are stored under the field names)
    PREFS.RemString("WhileNavigating")

    # SC19 / PF01-PF04 / PF07 / SC18 / PF09 / PF10 / SC12: a new empty document
    doc = new_document("P28PBScene")
    ready = pump(10.0, lambda: so.scene_of(doc) is not None and len(so.lights_of(doc)) == 3
                 and so.grid_of(doc) is not None)
    scene, grid = so.scene_of(doc), so.grid_of(doc)
    check("SC19", "new empty document: scene, lights and grid", ready,
          str([o.Label for o in so.lights_of(doc)]))
    check("PF01", "AutoScene on: the scene is made", scene is not None)
    check("PF02", "StartRig Three-point: three lights", len(so.lights_of(doc)) == 3)
    check("PF03", "AutoGrid on: a grid", grid is not None)
    check("PF07", "DefGridStyle: the new grid is a compass rose", grid is not None and grid.Style == "Compass rose",
          str(getattr(grid, "Style", None)))
    check("PF04", "AutoGroundPlane on: the grid has its ground", grid is not None and bool(grid.GroundPlane))
    check("SC18", "new scene: shadows and AO on", scene is not None and scene.Shadows and scene.AmbientOcclusion)
    check("PF09", "DefShadows default True", scene is not None and bool(scene.Shadows))
    check("PF10", "DefAO default True", scene is not None and bool(scene.AmbientOcclusion))
    check("SC12", "While navigating: Pause all effects", scene is not None
          and scene.WhileNavigating == m.NAV_PAUSE_ALL, str(getattr(scene, "WhileNavigating", None)))
    check("SC19", "the new document is not marked modified", not FoamGui.getDocument(doc.Name).Modified)
    check("SC19", "the whole scene is one undo step", doc.UndoCount <= 1, "UndoCount=%d" % doc.UndoCount)

    # SC15 / SC16: the Scene tree entry
    vobj = scene.ViewObject if scene is not None else None
    proxy = getattr(vobj, "Proxy", None)
    check("SC15", "Scene entry has the scene view provider", isinstance(proxy, pb_scene.SceneViewProvider))
    check("SC15", "ShowRoom's scene folder icon (lane PI, OT17)",
          proxy is not None and proxy.getIcon().endswith("FolderTreeIcon.svg"))
    if proxy is not None:
        menu = QtWidgets.QMenu()
        proxy.setupContextMenu(vobj, menu)
        action = next((a for a in menu.actions() if a.objectName() == "FoamCADSceneDisplayEffects"), None)
        check("SC16", "context menu has 'Display effects...'", action is not None)
        if action is not None:
            action.trigger()
            check("SC16", "the menu row opens Scene Settings", pump(3.0, lambda: settings_dock() is not None))
            close_dock()
        proxy.doubleClicked(vobj)
        check("SC16", "double click opens Scene Settings", pump(3.0, lambda: settings_dock() is not None))
        close_dock()

    # PF01 off / a document made with a body at once
    PREFS.SetBool("AutoScene", False)
    plain = new_document("P28PBPlain")
    pump(1.5)
    check("PF01", "AutoScene off: no scene", so.scene_of(plain) is None)
    PREFS.SetBool("AutoScene", True)
    busy = new_document("P28PBBusy")
    busy.addObject("Part::Box", "Box")
    busy.recompute()
    pump(1.5)
    check("SC19", "a document with a body at once gets no scene", so.scene_of(busy) is None)

    # SC20: shadows on with no caster
    FoamApp.setActiveDocument(plain.Name)
    box = plain.addObject("Part::Box", "Box")
    plain.recompute()
    before = plain.UndoCount
    answer = run(m.OP_SET, shadows=True)
    suns = [o for o in so.lights_of(plain) if o.Label == "Sun"]
    check("SC20", "Shadows on: the command succeeded", getattr(answer, "succeeded", False),
          str(getattr(answer, "message", "")))
    check("SC20", "a directional 'Sun' is added", len(suns) == 1 and str(suns[0].Kind) == m.KIND_DIRECTIONAL)
    check("SC20", "its intensity is 0.4", bool(suns) and abs(float(suns[0].Intensity) - 0.4) < 1e-9)
    check("SC20", "one undo step", plain.UndoCount == before + 1, "%d -> %d" % (before, plain.UndoCount))
    check("SC20", "the warning names the Sun", any("Sun" in w for w in getattr(answer, "warnings", ()) or ()),
          str(getattr(answer, "warnings", "")))

    # PF05: AutoSceneOnOpen on an old file
    PREFS.SetBool("AutoScene", False)
    old = new_document("P28PBOld")
    old.addObject("Part::Box", "Box")
    old.recompute()
    path = os.path.join(OUT, "p28_pb_old.FCStd")
    old.saveAs(path)
    FoamApp.closeDocument(old.Name)
    PREFS.SetBool("AutoSceneOnOpen", True)
    reopened = FoamApp.openDocument(path)
    check("PF05", "AutoSceneOnOpen: the reopened file gets a scene",
          pump(10.0, lambda: so.scene_of(reopened) is not None))
    PREFS.SetBool("AutoSceneOnOpen", False)
    del box


backup = os.path.join(OUT, "Scene-before.FCParam")
try:
    os.makedirs(OUT, exist_ok=True)
    PREFS.Export(backup)
    main()
except Exception:  # noqa: BLE001
    traceback.print_exc()
    print("[FAIL] p28_pb_scene_gui_check raised", flush=True)
    failed += 1
finally:
    try:
        if os.path.isfile(backup):
            PREFS.Clear()
            PREFS.Import(backup)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    result["passed"], result["failed"] = passed, failed
    try:
        with open(os.path.join(OUT, "p28_pb_scene.json"), "w") as f:
            json.dump(result, f, indent=1, default=str)
    except OSError:
        pass
    print("[%s] p28_pb_scene_gui_check: %d passed, %d failed" % ("PASS" if not failed else "FAIL", passed, failed),
          flush=True)
    try:
        for d in list(FoamApp.listDocuments().values()):
            FoamApp.closeDocument(d.Name)
    except Exception:  # noqa: BLE001
        pass
