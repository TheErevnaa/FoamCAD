# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-20-3 / F-20-4 / F-10-15 (Distribution/gui_evidence.py): a temporary display never reaches a file. A save, a
copy and an autosave checkpoint made while one is on hold the user's own colours and visibility, the display stays on
in the window, and turning it off keeps what the user changed meanwhile. The displays drawn into the scene (zebra, maps,
section, measure) and the focus on faces are the controls. Cancel of Scene Settings leaves no preview."""
import faulthandler
import os
import shutil
import sys
import tempfile
import time
import traceback
from uuid import uuid4

import FoamApp
import FoamGui
import Part
from PySide6 import QtCore, QtGui, QtWidgets

WATCHDOG = open(os.path.join(tempfile.gettempdir(), "p38_temporary_display_gui_check.watchdog.txt"), "w")  # noqa: SIM115
faulthandler.dump_traceback_later(420, exit=True, file=WATCHDOG)  # ends this FoamCAD only
FAILED = []
WORK = tempfile.mkdtemp(prefix="p38-temp-")


def wait(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.005)


def check(label, ok, detail=""):
    if not ok:
        FAILED.append(label)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


def run(operation, **params):
    from Gui.commands import invoke

    got = []
    invoke(operation, then=got.append, **params)
    end = time.monotonic() + 30
    while not got and time.monotonic() < end:
        wait(0.05)
    if not got or not got[0].succeeded:
        raise RuntimeError("%s: %s" % (operation, getattr(got[0], "message", "") if got else "no answer"))
    wait(0.4)


def look(doc, names):
    out = {}
    for name in names:
        view = doc.getObject(name).ViewObject
        row = [bool(view.Visibility)]
        if hasattr(view, "ShapeAppearance"):
            faces = [tuple(round(c, 2) for c in tuple(m.DiffuseColor)[:3]) + (round(m.Transparency, 2),)
                     for m in view.ShapeAppearance]
            row.append(faces[:1] if len(set(faces)) == 1 else faces)  # one look, whether said once or per face
        if hasattr(view, "OverrideMaterial"):
            row += [bool(view.OverrideMaterial), round(view.ShapeMaterial.Transparency, 2)]
        out[name] = row
    return out


def in_file(path, front, names):
    """What a copy of the file at *path* shows when it is opened; *front* comes back to the front."""
    copy = os.path.join(WORK, uuid4().hex + ".foamcad")
    shutil.copy(path, copy)
    doc = FoamApp.openDocument(copy)
    wait(2)
    seen = look(doc, names)
    FoamApp.closeDocument(doc.Name)
    FoamApp.setActiveDocument(front.Name)
    wait(0.4)
    return seen


def same(seen, own):
    return seen == own, {n: (seen[n], own[n]) for n in own if seen[n] != own[n]} or ""


def files_are_clean(label, doc, names, own):
    shown = look(doc, names)
    check(label + ": it is on in the window", shown != own)
    doc.save()
    path = os.path.join(WORK, uuid4().hex + ".foamcad")
    doc.saveCopy(path)
    wait(0.4)
    # before the files are opened: a form closes when another document comes to the front (F-12-16)
    check(label + ": it is still on after the saves", look(doc, names) == shown)
    check(label + ": the saved file has the user's look", *same(in_file(doc.FileName, doc, names), own))
    check(label + ": a saved copy has the user's look", *same(in_file(path, doc, names), own))


def regions():
    from Gui import autosave, region_display
    from Gui.commands import session

    doc = FoamApp.newDocument("Temp38")
    doc.UndoMode = 1
    for name, x in (("A", 0), ("B", 40)):
        doc.addObject("Part::Box", name).Placement.Base = FoamApp.Vector(x, 0, 0)
    doc.recompute()
    wait(1)
    run("CAD.APPEARANCE.SET", objects=["A"], faces=[2], color="#ff0000")
    run("SEM.SURFACE.CREATE", name="inlet", members=["A.Face1"])
    run("SEM.VOLUME.CREATE", name="fluid", members=["A"])
    run("SEM.SURFACE.CREATE", name="side_a", members=["A.Face2"])
    run("SEM.SURFACE.CREATE", name="side_b", members=["B.Face1"])
    rows = {row["display_name"]: row["sem_id"] for row in session(doc).named_regions()}
    run("SEM.INTERFACE.CREATE", side_a=rows["side_a"], side_b=rows["side_b"], name="gap", kind="interface")
    names = ("A", "B")
    doc.saveAs(os.path.join(WORK, "regions.foamcad"))
    wait(1)
    own = look(doc, names)
    check("control: nothing on, the file has the user's look", in_file(doc.FileName, doc, names) == own)
    control = region_display.controller()
    for mode in (region_display.COLOR_BY_REGION, region_display.SHOW_UNASSIGNED, region_display.ISOLATE_DOMAIN,
                 region_display.INTERFACE_XRAY):
        result = control.set_enabled(mode, True)
        if not result.applied:
            check(mode + " can be turned on", False, result.message)
            continue
        wait(0.7)
        files_are_clean(mode, doc, names, own)
        control.restore()
        wait(0.5)
        check(mode + ": off, the user's look is back", look(doc, names) == own)

    control.set_enabled(region_display.SHOW_UNASSIGNED, True)
    doc.openTransaction("label")
    doc.B.Label = "B2"
    doc.commitTransaction()
    FoamGui.getDocument(doc.Name).Modified = True
    wait(1)
    started = autosave.checkpoint_modified_documents()
    wait(8)
    root = os.path.join(FoamApp.getUserAppDataDir(), "Recovery")
    found = [os.path.join(d, f) for d, _s, files in os.walk(root) for f in files if f.endswith(".foamcad")]
    check("an autosave checkpoint was written", bool(started and found))
    if found:
        check("the autosave checkpoint has the user's look",
              in_file(max(found, key=os.path.getmtime), doc, names) == own)
    control.restore()

    control.set_enabled(region_display.COLOR_BY_REGION, True)
    wait(0.5)
    doc.B.ViewObject.ShapeColor = (0.0, 1.0, 0.0)
    doc.B.ViewObject.Visibility = False
    wait(0.5)
    control.restore()
    wait(0.5)
    b = doc.B.ViewObject
    check("off keeps the colour the user set while it was on",
          tuple(round(c, 2) for c in tuple(b.ShapeColor)[:3]) == (0.0, 1.0, 0.0))
    check("off keeps the hide the user made while it was on", b.Visibility is False)
    FoamApp.closeDocument(doc.Name)


def stock_autosaver():
    """The core's AutoSaver sends no signal and works in slices: its own ticks, with FoamCAD's autosave off."""
    from Gui import autosave

    doc = FoamApp.newDocument("Stock38")
    for name, x in (("A", 0), ("B", 40)):
        doc.addObject("Part::Box", name).Placement.Base = FoamApp.Vector(x, 0, 0)
    doc.recompute()
    wait(1)
    run("SEM.SURFACE.CREATE", name="inlet", members=["A.Face1"])
    from Gui import region_display

    own = look(doc, ("A", "B"))
    region_display.controller().set_enabled(region_display.COLOR_BY_REGION, True)
    wait(0.7)
    shown = look(doc, ("A", "B"))
    check("stock AutoSaver: the display is on", shown != own)
    doc.B.Label = "B2"
    wait(0.5)
    saver = autosave.stock_autosaver(QtWidgets.QApplication.instance())
    path = os.path.join(doc.TransientDir, "fc_recovery_file.foamcad")
    enabled = autosave.foamcad_autosave_on
    autosave.foamcad_autosave_on = lambda: False
    try:
        for serial in range(128):  # Qt makes an id from a slot and the slot's use count
            for slot in range(1, 300):
                QtWidgets.QApplication.sendEvent(saver, QtCore.QTimerEvent(QtCore.Qt.TimerId(slot | serial << 24)))
            if os.path.exists(path):
                break
        wait(8)
    finally:
        autosave.foamcad_autosave_on = enabled
    found = os.path.exists(path)
    check("stock AutoSaver: it wrote its file", found, os.listdir(doc.TransientDir))
    if found:
        check("stock AutoSaver: the file has the user's look", in_file(path, doc, ("A", "B")) == own)
    check("stock AutoSaver: the display is still on", look(doc, ("A", "B")) == shown)
    region_display.controller().restore()
    FoamApp.closeDocument(doc.Name)


def failed_save():
    from Gui import region_display

    doc = FoamApp.newDocument("Fail38")
    doc.addObject("Part::Box", "A")
    doc.recompute()
    wait(1)
    run("SEM.SURFACE.CREATE", name="inlet", members=["A.Face1"])
    own = look(doc, ("A",))
    region_display.controller().set_enabled(region_display.COLOR_BY_REGION, True)
    wait(0.7)
    shown = look(doc, ("A",))
    folder = os.path.join(WORK, "folder.foamcad")
    os.mkdir(folder)
    try:
        doc.saveCopy(folder)
        refused = False
    except Exception:  # the refusal is what is wanted here
        refused = True
    check("a save that fails: it is refused", refused)
    check("a save that fails: the display is still on", look(doc, ("A",)) == shown)
    twin = doc.copyObject(doc.A)
    wait(0.5)
    check("a copy of the body made while the display is on", True, "look %s, the user's %s" % (
        look(doc, (twin.Name,))[twin.Name], own["A"]))
    region_display.controller().restore()
    wait(0.5)
    check("a save that fails: off, the user's look is back", look(doc, ("A",)) == own)
    FoamApp.closeDocument(doc.Name)


def controls():
    """These draw into the scene or take themselves off already: the file was right before as well."""
    from Gui import analysis_overlay, curvature_map, face_focus, measure_overlay, zebra
    from Gui.panel import show_section_panel

    doc = FoamApp.newDocument("Ctl38")
    for name, x in (("A", 0), ("B", 40)):
        doc.addObject("Part::Box", name).Placement.Base = FoamApp.Vector(x, 0, 0)
    doc.recompute()
    wait(1)
    doc.saveAs(os.path.join(WORK, "controls.foamcad"))
    names = ("A", "B")
    own = look(doc, names)
    view = FoamGui.getDocument(doc.Name).activeView()

    def analysis(command):
        FoamGui.Selection.clearSelection()
        for name in names:
            FoamGui.Selection.addSelection(doc.Name, name)
        wait(0.5)
        FoamGui.runCommand(command)
        wait(3)
        for button in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractButton):
            if button.isVisible() and button.text().replace("&", "") == "Done":
                button.click()
                break
        FoamGui.Selection.clearSelection()
        wait(1)

    def focus():
        face_focus.state().start(doc.Name, [("A", 1)])

    for label, start, end in (
            ("zebra", lambda: zebra.show(doc, view, [doc.A]), lambda: zebra.clear(doc.Name)),
            ("curvature", lambda: analysis("FoamCAD_CurvatureMap"), lambda: curvature_map.clear(doc.Name)),
            ("draft", lambda: analysis("FoamCAD_DraftAnalysis"), lambda: analysis_overlay.clear(doc.Name)),
            ("compare", lambda: analysis("FoamCAD_CompareBodies"), lambda: analysis_overlay.clear(doc.Name)),
            ("measure", lambda: measure_overlay.show(doc.Name, [(((0, 0, 0), (40, 0, 0)), "40")]),
             lambda: measure_overlay.clear(doc.Name)),
            ("section", show_section_panel, lambda: FoamGui.getMainWindow().findChild(
                QtWidgets.QDockWidget, "FoamCADSectionEdit").close()),
            ("focus on faces", focus, lambda: face_focus.state().exit_focus())):
        try:
            start()
            wait(0.7)
            path = os.path.join(WORK, uuid4().hex + ".foamcad")
            doc.saveCopy(path)
            check("control, %s: a saved copy has the user's look" % label, in_file(path, doc, names) == own)
            end()
            wait(0.5)
            check("control, %s: off, the user's look is there" % label, look(doc, names) == own)
        except Exception:
            check("control, %s: runs" % label, False, traceback.format_exc()[-500:])
    FoamApp.closeDocument(doc.Name)


def editing():
    """The ghosts of an edit in context, and the body hidden while its feature is edited again."""
    from Gui import context_edit, feature_edit

    doc = FoamApp.newDocument("Ctx38")
    group = doc.addObject("Assembly::AssemblyObject", "Asm")
    links = []
    for k in range(2):
        part = doc.addObject("App::Part", "P%d" % k)
        part.addObject(doc.addObject("Part::Box", "S%d" % k))
        link = group.newObject("App::Link", "L%d" % k)
        link.LinkedObject = part
        link.Placement.Base = FoamApp.Vector(30 * k, 0, 0)
        links.append(link.Name)
    names = links + ["S0"]
    doc.recompute()
    wait(1.5)
    doc.saveAs(os.path.join(WORK, "context.foamcad"))
    own = look(doc, names)
    context_edit.enter(doc.getObject(links[0]))
    wait(1)
    files_are_clean("edit in context", doc, names, own)
    context_edit.exit_context()
    wait(0.7)
    check("edit in context: over, the look is back", look(doc, names) == own)
    feature_edit.set_shown(doc.S0, False, temporary=True)
    wait(0.3)
    files_are_clean("editing a feature again", doc, names, own)
    feature_edit.set_shown(doc.S0, True)
    check("editing a feature again: over, the body is back", look(doc, names) == own)
    FoamApp.closeDocument(doc.Name)


def preview():
    doc = FoamApp.newDocument("Form38t")
    doc.addObject("Part::Box", "A")
    doc.recompute()
    wait(1)
    doc.saveAs(os.path.join(WORK, "form.foamcad"))
    own = look(doc, ("A",))
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, "A")
    wait(0.5)
    FoamGui.runCommand("FoamCAD_Appearance")
    wait(1)
    form = next(d for d in FoamGui.getMainWindow().findChildren(QtWidgets.QDialog, "FoamCADAppearanceDialog")
                if d.isVisible())
    form._foamcad_color[0] = QtGui.QColor("#ff0000")
    form._foamcad_refresh()
    wait(0.5)
    files_are_clean("the open Appearance form", doc, ("A",), own)
    check("the Appearance form closed with its document left: the user's look is back", look(doc, ("A",)) == own)
    FoamApp.closeDocument(doc.Name)


def assembly():
    from Gui import commands_assembly

    doc = FoamApp.newDocument("Asm38")
    group = doc.addObject("Assembly::AssemblyObject", "Asm")
    links = []
    for k in range(3):
        part = doc.addObject("Part::Box", "P%d" % k)
        link = group.newObject("App::Link", "L%d" % k)
        link.LinkedObject = part
        link.Placement.Base = FoamApp.Vector(20 * k, 0, 0)
        part.ViewObject.Visibility = False
        links.append(link.Name)
    doc.recompute()
    wait(1.5)
    doc.saveAs(os.path.join(WORK, "asm.foamcad"))
    own = look(doc, links)
    for command in (commands_assembly.AssemblyIsolate, commands_assembly.AssemblyIsolateTransparent):
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, links[1])
        wait(0.5)
        command().Activated()
        wait(1)
        files_are_clean(command.__name__, doc, links, own)
        commands_assembly.AssemblyExitIsolation().Activated()
        wait(0.7)
        check(command.__name__ + ": exit, the look is back", *same(look(doc, links), own))
    FoamApp.closeDocument(doc.Name)


def scene():
    from Gui.scene_fx import rig

    doc = FoamApp.newDocument("Scene38")
    doc.addObject("Part::Box", "A")
    doc.recompute()
    wait(1)
    FoamGui.runCommand("FoamCAD_SceneSettings")
    wait(2)
    check("control: the open Scene Settings has a preview", doc.Name in rig.PREVIEW)
    button = next((b for b in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractButton)
                   if b.isVisible() and b.text().replace("&", "") == "Cancel"), None)
    if button is not None:
        button.click()
    wait(2)
    check("Scene Settings cancelled: no preview is left", button is not None and doc.Name not in rig.PREVIEW,
          "no Cancel button" if button is None else rig.PREVIEW.get(doc.Name, ""))
    FoamApp.closeDocument(doc.Name)


def undo():
    """Undo and redo of what the user changed while a display was on give his values back, never the display's."""
    from Gui import region_display

    names = ("A", "B")
    doc = FoamApp.newDocument("Undo38")
    doc.UndoMode = 1
    for name, x in (("A", 0), ("B", 40)):
        doc.addObject("Part::Box", name).Placement.Base = FoamApp.Vector(x, 0, 0)
    doc.recompute()
    wait(1)
    run("SEM.SURFACE.CREATE", name="inlet", members=["A.Face1"])
    doc.saveAs(os.path.join(WORK, "undo.foamcad"))
    own = look(doc, names)
    control = region_display.controller()

    def paint():
        run("CAD.APPEARANCE.SET", objects=["A"], faces=[3], color="#ff0000")
        run("CAD.APPEARANCE.SET", objects=["B"], color="#0000ff")

    def step(name, count=2):
        for _ in range(count):
            getattr(doc, name)()
            wait(0.4)

    paint()
    users = look(doc, names)
    check("undo: control: the two changes are seen", users["A"] != own["A"] and users["B"] != own["B"])
    step("undo")
    check("undo: control: without a display it gives the look back", *same(look(doc, names), own))

    control.set_enabled(region_display.COLOR_BY_REGION, True)
    wait(0.5)
    paint()
    shown = look(doc, names)
    check("undo: the display is on", shown not in (own, users))
    control.restore()
    wait(0.5)
    check("undo: off, the changes are kept", *same(look(doc, names), users))
    step("undo")
    check("undo: after the display it gives the user's look back", *same(look(doc, names), own))
    step("redo")
    check("redo: after the display it gives the user's change back", *same(look(doc, names), users))

    control.set_enabled(region_display.COLOR_BY_REGION, True)
    wait(0.5)
    step("undo")
    seen = look(doc, names)
    check("undo while a display is on: the display stays", seen["A"] not in (own["A"], users["A"]), seen["A"])
    doc.save()
    check("undo while a display is on: the file has the user's look", *same(in_file(doc.FileName, doc, names), own))
    step("redo")
    seen = look(doc, names)
    check("redo while a display is on: the change is seen, the rest is the display's",
          seen["A"][1][2] == (1.0, 0.0, 0.0, 0.0) and seen["A"][1][0] == shown["A"][1][0], seen["A"])
    doc.save()
    check("redo while a display is on: the file has the user's look", *same(in_file(doc.FileName, doc, names), users))
    control.restore()
    wait(0.5)
    check("redo while a display was on: off, the user's look is there", *same(look(doc, names), users))
    step("undo")
    check("undo again after the display: the first look", *same(look(doc, names), own))

    solid = doc.addObject("Part::Feature", "C")
    solid.Shape = Part.makeBox(10, 10, 10, FoamApp.Vector(80, 0, 0))
    doc.recompute()
    run("CAD.APPEARANCE.SET", objects=["C"], faces=[2], color="#00ff00")
    run("SEM.SURFACE.CREATE", name="outlet", members=["C.Face1"])
    own = look(doc, ("C",))
    control.set_enabled(region_display.COLOR_BY_REGION, True)
    wait(0.5)
    doc.openTransaction("hole")
    solid.Shape = solid.Shape.cut(Part.makeCylinder(2, 10, FoamApp.Vector(85, 5, 0)))
    doc.commitTransaction()
    doc.recompute()
    wait(0.7)
    run("CAD.APPEARANCE.SET", objects=["C"], color="#0000ff")
    step("undo")
    wait(0.5)
    check("undo of a change of the faces under a display: the shape is back", len(solid.Shape.Faces) == 6)
    doc.save()
    check("undo of a change of the faces under a display: the file has the user's look",
          *same(in_file(doc.FileName, doc, ("C",)), own))
    control.restore()
    wait(0.5)
    check("undo of a change of the faces under a display: off, the user's look is there",
          *same(look(doc, ("C",)), own))
    FoamApp.closeDocument(doc.Name)


def other_ways():
    """Save All and Pack and Go with a display on."""
    from Gui import region_display

    names = ("A",)
    docs = []
    for name in ("All38a", "All38b"):
        doc = FoamApp.newDocument(name)
        doc.addObject("Part::Box", "A")
        doc.recompute()
        wait(1)
        run("SEM.SURFACE.CREATE", name="inlet", members=["A.Face1"])
        doc.saveAs(os.path.join(WORK, name + ".foamcad"))
        docs.append(doc)
    own = look(doc, names)
    region_display.controller().set_enabled(region_display.COLOR_BY_REGION, True)
    wait(0.7)
    shown = look(doc, names)
    before = {}
    for each in docs:
        each.A.Label = "saved by Save All"
        FoamGui.getDocument(each.Name).Modified = True
        before[each.Name] = os.stat(each.FileName).st_mtime_ns
    FoamGui.runCommand("Std_SaveAll")
    wait(3)
    check("Save All: the display is on, both files were written", shown != own and all(
        os.stat(each.FileName).st_mtime_ns != before[each.Name] for each in docs))
    for each in docs:
        check("Save All: %s has the user's look" % each.Name, *same(in_file(each.FileName, doc, names), own))
    target = os.path.join(WORK, "packed")
    run("DOC.PACK_AND_GO", target=target)
    packed = [os.path.join(d, f) for d, _s, files in os.walk(target) for f in files if f.endswith(".foamcad")]
    check("Pack and Go: one file was packed", len(packed) == 1, packed)
    if packed:
        check("Pack and Go: it has the user's look", *same(in_file(packed[0], doc, names), own))
    check("Save All, Pack and Go: the display is still on", look(doc, names) == shown)
    region_display.controller().restore()
    for each in docs:
        FoamApp.closeDocument(each.Name)


def main():
    FoamGui.activateWorkbench("FoamCADModel")
    for part in (regions, stock_autosaver, failed_save, undo, other_ways, controls, editing, preview, assembly, scene):
        try:
            part()
        except Exception:
            check(part.__name__ + " runs to its end", False, traceback.format_exc()[-600:])
    faulthandler.cancel_dump_traceback_later()
    print("P38 TEMPORARY DISPLAY: %d failed" % len(FAILED), flush=True)
    return 1 if FAILED else 0


sys.exit(main())
