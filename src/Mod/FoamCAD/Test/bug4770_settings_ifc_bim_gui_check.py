# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, PLAN-037 lane d3: settings that act at once, and the BIM / IFC panels send what they show.

- BUG-4770: a file saved with white automatic edges opens with black ones on a light background, and back; the
  file is not marked changed.
- BUG-4771: Preferences > Keep the Tasks panel open after editing acts on the next sketch edit, no restart.
- BUG-4806: Preferences > Recovery copies kept per document reaches the store that is already in use.
- BUG-4807: the ticks of the ribbon's More tools menu follow Preferences.
- BUG-4760: IFC Export sends "(no class: proxy)" and a cleared storey; IfcDoor and IfcWindow are in the list.
- BUG-4799: the BIM Grid panel has no IFC class field (a grid has none).
- BUG-4800: a BIM panel remembers level "(none)".
- BUG-4823: the offset-face chamfer's Offset Face Distance, a record nothing reads, cannot be edited.
Run: Distribution/gui_evidence.py --script Test/bug4770_settings_ifc_bim_gui_check.py
"""
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp as App  # noqa: E402
import FoamGui as Gui  # noqa: E402
from job_wait import resolve, wait_idle  # noqa: E402
from PySide6 import QtCore, QtWidgets  # noqa: E402

from foamcad.facade import Quantity  # noqa: E402
from Gui import preferences_page as page_module, theme_lines as tl  # noqa: E402
from Gui.commands import invoke  # noqa: E402

OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="bug4770_"))
DARK, LIGHT = 522133503, 4160223231
ROOT = page_module.ROOT
WINDOW = Gui.getMainWindow()
passed = failed = 0


def check(ok, label, detail=""):
    global passed, failed
    passed += int(bool(ok))
    failed += int(not ok)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)
    return bool(ok)


def settle(seconds=0.6):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.01)


def mm(value):
    return Quantity(float(value), "mm")


def new_document(name):
    doc = App.newDocument(name)
    Gui.setActiveDocument(doc.Name)
    settle(0.5)
    return doc


def panel(command):
    Gui.runCommand(command)
    settle(0.8)
    dock = WINDOW.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
    return dock if dock is not None and dock.isVisible() else None


def done(dock):
    dock._foamcad_apply()
    settle(0.3)
    wait_idle()
    settle(0.8)


def save_page(**values):
    """Preferences > FoamCAD with *values* set in its widgets, then OK."""
    page = page_module.PreferencesPage()
    page.loadSettings()
    for key, value in values.items():
        page_module.set_setting(page.widgets[key][3], page.widgets[key][1], value)
    page.saveSettings()
    settle(0.5)


# ------------------------------------------------------------------ BUG-4770
def edges_on_open():
    group = App.ParamGet(tl.VIEW)
    flags = {k: group.GetBool(k, k == "Simple") for k in ("Simple", "Gradient", "RadialGradient")}
    colours = {k: group.GetUnsigned(k, d) for k, d in (("BackgroundColor", DARK), (tl.LINE_KEY, tl.STOCK_LINE))}
    try:
        for key in flags:
            group.SetBool(key, key == "Simple")
        for name, made_on, opened_on, wanted in (("dark_to_light", DARK, LIGHT, 0.0), ("light_to_dark", LIGHT, DARK, 1.0)):
            group.SetUnsigned("BackgroundColor", made_on)
            doc = new_document("Edges_" + name)
            box = doc.addObject("Part::Box", "Box")
            own = doc.addObject("Part::Box", "Own")
            own.ViewObject.LineColor = (1.0, 0.0, 0.0)
            doc.recompute()
            before = tuple(round(c, 2) for c in box.ViewObject.LineColor[:3])
            path = str(OUT / (name + ".foamcad"))
            doc.saveAs(path)
            App.closeDocument(doc.Name)
            settle()
            group.SetUnsigned("BackgroundColor", opened_on)
            doc = App.openDocument(path)
            settle(2.0)
            after = tuple(round(c, 2) for c in doc.Box.ViewObject.LineColor[:3])
            check(before == (1.0 - wanted,) * 3 and after == (wanted,) * 3,
                  "BUG-4770: %s: automatic edges follow the background" % name, [before, after])
            check(tuple(doc.Own.ViewObject.LineColor[:3]) == (1.0, 0.0, 0.0), "%s: a chosen edge colour stays" % name)
            check(not Gui.getDocument(doc.Name).Modified, "%s: the opened file is not marked changed" % name)
            App.closeDocument(doc.Name)
            settle(0.3)
    finally:
        for key, value in flags.items():
            group.SetBool(key, value)
        group.SetUnsigned("BackgroundColor", colours["BackgroundColor"])
        group.SetUnsigned(tl.LINE_KEY, colours[tl.LINE_KEY])


# ------------------------------------------------------------------ BUG-4771, 4806, 4807
def after_edit(doc, tasks):
    """Is Tasks shown after one sketch edit that started with Tasks hidden?"""
    tasks.hide()
    settle(1.0)
    Gui.getDocument(doc.Name).setEdit(doc.Sketch.Name)
    settle(1.5)
    during = tasks.isVisible()
    Gui.getDocument(doc.Name).resetEdit()
    settle(2.0)
    return during, tasks.isVisible()


def settings():
    from Gui import autosave

    layout, plain = App.ParamGet(ROOT + "/Layout"), App.ParamGet(ROOT)
    saved = {("/Layout", k): layout.GetBool(k, False) for k in ("TasksPinned", "IdleSuggestions")}
    saved.update({("", k): plain.GetBool(k, False) for k in ("ShowToolGuides", "ShowRuler")})
    keep = plain.GetInt("AutosaveKeep", 10)
    doc = new_document("Settings")
    doc.addObject("Sketcher::SketchObject", "Sketch")
    doc.recompute()
    settle(1.0)
    tasks = WINDOW.findChild(QtWidgets.QDockWidget, "Tasks")
    try:
        save_page(TasksPinned=False, IdleSuggestions=False)
        first = after_edit(doc, tasks)
        check(first == (True, False), "Tasks unpinned: shown during the edit, hidden after it", first)
        save_page(TasksPinned=True)
        second = after_edit(doc, tasks)
        check(second == (True, True), "BUG-4771: Keep Tasks open set in Preferences: Tasks stays after the edit", second)
        pin = next((a for a in tasks.actions() if a.isCheckable()), None)
        check(pin is not None and pin.isChecked(), "BUG-4771: the Tasks dock's own tick follows")
        save_page(TasksPinned=False)
        third = after_edit(doc, tasks)
        check(third == (True, False) and not pin.isChecked(), "BUG-4771: switched off again: Tasks hides after the edit",
              [third, pin.isChecked()])
        pin.trigger()
        check(layout.GetBool("TasksPinned", False), "the Tasks dock's tick still stores the setting")

        store = autosave.recovery_store()
        save_page(AutosaveKeep=3)
        check(store.keep == 3 and autosave.recovery_store() is store,
              "BUG-4806: Recovery copies kept reaches the store in use", store.keep)

        menu = WINDOW.findChild(QtWidgets.QToolButton, "FoamCADMoreTools").menu()
        labels = {"IdleSuggestions": "Idle modeling suggestions", "ShowToolGuides": "Tool guides",
                  "ShowRuler": "Separate distance ruler"}
        for wanted in (True, False):
            save_page(**{key: wanted for key in labels})
            menu.popup(QtCore.QPoint(200, 200))
            settle(0.4)
            ticks = {key: next(a.isChecked() for a in menu.actions() if a.text().replace("&", "") == text)
                     for key, text in labels.items()}
            menu.close()
            settle(0.2)
            check(set(ticks.values()) == {wanted}, "BUG-4807: More tools ticks follow Preferences (%s)" % wanted, ticks)
        stored = [layout.GetBool("IdleSuggestions", True), plain.GetBool("ShowToolGuides", True),
                  plain.GetBool("ShowRuler", True)]
        check(stored == [False] * 3, "opening the menu stores nothing", stored)
    finally:
        for (group, key), value in saved.items():
            App.ParamGet(ROOT + group).SetBool(key, value)
        save_page(AutosaveKeep=keep)
        App.closeDocument(doc.Name)
        settle(0.3)


# ------------------------------------------------------------------ BUG-4760
def ifc_panel(path):
    dock = panel("FoamCAD_PublishIfc")
    table = dock.findChild(QtWidgets.QTableWidget, "FoamCADIfcObjects")
    dock.findChild(QtWidgets.QLineEdit, "FoamCADIfcPath").setText(str(path))
    return dock, {table.item(r, 1).text(): (table.cellWidget(r, 2), table.cellWidget(r, 3))
                  for r in range(table.rowCount())}


def written(path):
    report = json.loads(Path(str(path) + ".report.json").read_text(encoding="utf-8"))
    return {o["object"]: (o["class"], o["storey"]) for o in report["objects"]}


def ifc():
    doc = new_document("IfcRows")
    for name in ("One", "Two"):
        resolve(invoke("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(900), width=mm(200), height=mm(2100)))
    settle()
    first, second, third = (OUT / ("%s.ifc" % n) for n in ("first", "second", "third"))
    dock, rows = ifc_panel(first)
    offered = [rows["One"][0].itemText(i) for i in range(rows["One"][0].count())]
    check({"IfcDoor", "IfcWindow"} <= set(offered), "BUG-4760: IfcDoor and IfcWindow are in the class list", offered)
    for name in ("One", "Two"):
        rows[name][0].setCurrentText("IfcWall")
        rows[name][1].setCurrentText("Level 7")
    done(dock)
    check(written(first)["One"] == ("IfcWall", "Level 7"), "a class and storey set in the table are written", written(first))

    undo = doc.UndoCount
    dock, rows = ifc_panel(second)
    check(rows["One"][0].currentText() == "IfcWall" and rows["One"][1].currentText() == "Level 7",
          "the next panel shows the stored class and storey")
    rows["One"][0].setCurrentIndex(0)
    rows["One"][1].setCurrentText("")
    done(dock)
    got = written(second)
    check(got["One"][0] == "IfcBuildingElementProxy", "BUG-4760: (no class: proxy) is written, not the stored class", got)
    check(got["One"][1] != "Level 7", "BUG-4760: a cleared storey is written, not the stored one", got)
    check(got["Two"] == ("IfcWall", "Level 7"), "the untouched row keeps its stored class and storey", got)
    check(doc.UndoCount == undo + 1, "the export is one undo step", [undo, doc.UndoCount])

    dock, rows = ifc_panel(third)
    shown = (rows["One"][0].currentText(), rows["One"][1].currentText())
    check(shown[0] != "IfcWall" and shown[1] == "", "BUG-4760: the next panel shows the cleared row", shown)
    dock.close()
    settle(0.3)
    doc.undo()
    settle(0.5)
    check((doc.One.IfcClass, doc.One.IfcStorey) == ("IfcWall", "Level 7"), "one Undo brings the stored values back",
          (doc.One.IfcClass, doc.One.IfcStorey))
    App.closeDocument(doc.Name)
    settle(0.3)


# ------------------------------------------------------------------ BUG-4799, 4800
def bim():
    from Gui import bim_panel

    doc = new_document("BimPanels")
    level = resolve(invoke("CAD.BIM.LEVEL", elevation=mm(0), height=mm(3000), label="Ground"))
    check(level.succeeded, "a level to choose", level.message)
    dock = panel("FoamCAD_BimGrid")
    fields = dock._foamcad_fields
    check("ifc_type" not in fields, "BUG-4799: Grid shows no IFC class", sorted(fields))
    if "ifc_type" in fields:
        fields["ifc_type"][0].setText("Grid")
    undo, count = doc.UndoCount, len(doc.Objects)
    done(dock)
    check(len(doc.Objects) > count and doc.UndoCount == undo + 1, "BUG-4799: Grid with every field used is made, one step",
          [count, len(doc.Objects), undo, doc.UndoCount])

    def slab(choose):
        dock = panel("FoamCAD_BimSlab")
        box = dock._foamcad_fields["level"][0]
        shown = box.currentText()
        if choose is None:
            dock.close()
            settle(0.3)
            return shown
        box.setCurrentText(choose)
        count = len(doc.Objects)
        done(dock)
        check(len(doc.Objects) > count, "slab made with level %s" % choose)
        dock = WINDOW.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        if dock is not None and dock.isVisible():
            dock.close()
            settle(0.3)
        return shown

    slab("Ground")
    shown = slab(bim_panel.NO_LEVEL)
    check(shown == "Ground", "the level used last is offered again", shown)
    shown = slab(None)
    check(shown == bim_panel.NO_LEVEL, "BUG-4800: level (none) is remembered too", shown)
    slab("Ground")
    dock = panel("FoamCAD_BimLevel")  # no level field: the remembered one stays
    done(dock)
    shown = slab(None)
    check(shown == "Ground", "a tool without a level field leaves the remembered level", shown)
    App.closeDocument(doc.Name)
    settle(0.3)


# ------------------------------------------------------------------ BUG-4823
def chamfer():
    doc = new_document("OffsetChamfer")
    box = resolve(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="Cube", length=mm(20), width=mm(20), height=mm(20)))
    name = box.created[0].identifier
    made = resolve(invoke("CAD.CHAMFER", base=name, mode="offset_face", edges=[1], distance=mm(2)))
    if check(made.succeeded, "an offset-face chamfer", made.message):
        obj = doc.getObject(made.created[0].identifier)
        volume = obj.Shape.Volume
        check("ReadOnly" in obj.getEditorMode("OffsetFaceDistance"),
              "BUG-4823: Offset Face Distance is a record, not an editable size", obj.getEditorMode("OffsetFaceDistance"))
        obj.OffsetFaceDistance = 4
        doc.recompute()
        print("[INFO] set to 4 from Python: volume %.3f -> %.3f" % (volume, obj.Shape.Volume), flush=True)
    App.closeDocument(doc.Name)
    settle(0.3)


OUT.mkdir(parents=True, exist_ok=True)
for part in (edges_on_open, settings, ifc, bim, chamfer):
    try:
        part()
    except Exception:  # noqa: BLE001 - the next part still runs
        check(False, "%s ran" % part.__name__, traceback.format_exc()[-900:])
print("%d passed, %d failed" % (passed, failed), flush=True)
