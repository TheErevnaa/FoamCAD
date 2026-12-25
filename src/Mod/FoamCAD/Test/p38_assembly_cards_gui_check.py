# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-038 lane 27 in the window (F-7-13, F-7-7, F-3-1, F-16-2).

Each command prints whether FoamCAD was the active window; that is a record, not a [PASS]/[FAIL] row.
"""

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from p38_world import World, at, check, mm, run, watchdog  # noqa: E402

import FoamApp  # noqa: E402
import FoamGui  # noqa: E402
from PySide6 import QtCore, QtWidgets  # noqa: E402

app = QtWidgets.QApplication.instance()


def settle(seconds=1.0):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def until(condition, seconds=12.0):
    end = time.time() + seconds
    while not condition() and time.time() < end:
        settle(0.1)
    return bool(condition())


def shown(name):
    return next((w for w in app.allWidgets() if w.objectName() == name and w.isVisible()), None)


def command(name, *select):
    FoamGui.Selection.clearSelection()
    for item in select:
        FoamGui.Selection.addSelection(*item)
    FoamGui.runCommand(name)
    settle(1.5)
    print("    %s: FoamCAD was the active window: %s" % (name, app.activeWindow() is not None), flush=True)


def interference_card():
    """F-7-13: the interference card after a part or its document is gone"""
    w = World().two(joined=False, place=(5, 0, 0))
    settle()
    command("FoamCAD_AssemblyInterference", (w.doc.Name, w.asm))
    FoamGui.Selection.clearSelection()
    table = shown("FoamCADInterferenceTable")
    shown("FoamCADInterferenceCheck").click()
    check("control: one clash listed", until(lambda: table.rowCount() == 1), True)
    w.do("CAD.ASSEMBLY.DELETE.OCCURRENCE", assembly=w.asm, target="LB")
    settle()
    table.selectRow(0)
    settle()
    summary = shown("FoamCADInterferenceSummary")
    text = summary.text() if summary else ""
    check("listed part deleted: the text names what happened", "no longer in the assembly" in text, True)
    FoamApp.closeDocument(w.doc.Name)
    settle(1.5)
    card = shown("FoamCADAssemblyInterferenceCard")
    check("document closed: the card is gone", card is None, True)
    if card is not None:
        card.close()


def parts_list_card():
    """F-7-13: the parts list after its document is closed"""
    w = World().two(joined=False, place=(5, 0, 0))
    settle()
    command("FoamCAD_AssemblyBom", (w.doc.Name, w.asm))
    check("control: opened", shown("FoamCADAssemblyBomDialog") is not None, True)
    FoamApp.closeDocument(w.doc.Name)
    settle(1.5)
    card = shown("FoamCADAssemblyBomDialog")
    check("document closed: the card is gone", card is None, True)
    if card is not None:
        card.close()


def edit_while_exploded():
    """F-7-7: a dimension changed while the exploded view is shown"""
    w = World().two()
    w.explode(apply=True)
    settle()
    w.doc.openTransaction("edit")
    w.doc.A.Height = 40
    w.doc.commitTransaction()
    command("Std_Refresh")
    check("still exploded", w.z(), 140.0)
    w.apply()
    settle()
    check("assembled again", w.z(), 40.0)


def suppress_patterned_hole():
    """F-3-1: Suppress Feature on a hole that a pattern repeats"""
    w = World()
    w.box("Block", 60, 40, 20)
    w.do("CAD.HOLE", base="Block", face="Face6", diameter=mm(6), position=at(10, 10, 20))
    w.do("CAD.PATTERN.LINEAR", base="Hole", count=4, spacing=mm(12), axis="X")
    settle()
    check("control: four holes", round(w.doc.Body.Shape.Volume, 1), 45738.1)
    command("FoamCAD_SuppressFeature", (w.doc.Name, "Body", "Hole."))
    check("control: the hole is suppressed", until(lambda: w.doc.Hole.Suppressed), True)
    settle()
    check("no hole left", round(w.doc.Body.Shape.Volume, 1), 48000.0)


def undo_redo_array():
    """F-16-2: Undo and Redo of an expanded link array"""
    w = World()
    w.box("Box", 20, 20, 20)
    w.do("CAD.PATTERN.LINK_LINEAR", base="Box", spacing=mm(30), count=3, expand=True)
    settle()
    name = next(o.Name for o in w.doc.Objects if o.isDerivedFrom("Part::FeaturePython"))

    def places():
        return [round(e.Placement.Base.x, 3) for e in w.doc.getObject(name).ElementList]

    check("control: made", places(), [0.0, 30.0, 60.0])
    command("Std_Undo")
    check("control: Undo takes it away", w.doc.getObject(name) is None, True)
    command("Std_Redo")
    check("Redo brings it back in place", places(), [0.0, 30.0, 60.0])


def offer_at_opening():
    """F-16-2: a file saved with the elements at 0, 1, 2 mm is opened: a text and a Restore button"""
    def opened(step):
        w = World()
        w.box("Box", 20, 20, 20)
        w.do("CAD.PATTERN.LINK_LINEAR", base="Box", spacing=mm(30), count=3, expand=True)
        name = next(o.Name for o in w.doc.Objects if o.isDerivedFrom("Part::FeaturePython"))
        for i, element in enumerate(w.doc.getObject(name).ElementList):
            element.Placement = FoamApp.Placement(FoamApp.Vector(step * i, 0, 0), FoamApp.Rotation())
        w.doc.recompute()
        path = os.path.join(tempfile.mkdtemp(prefix="p38_"), "array.FCStd")
        w.doc.saveAs(path)
        FoamApp.closeDocument(w.doc.Name)
        settle()
        found = {}

        def look():  # a timer also runs while a message box waits
            text = next((x for x in app.allWidgets() if isinstance(x, QtWidgets.QLabel) and x.isVisible()
                         and "instead of the places of the array" in x.text()), None)
            button = next((x for x in app.allWidgets() if isinstance(x, QtWidgets.QPushButton) and x.isVisible()
                           and x.text().replace("&", "") == "Restore"), None)
            if text is not None and button is not None and not found:
                found["text"] = text.text()
                button.click()

        timer = QtCore.QTimer()
        timer.timeout.connect(look)
        timer.start(200)
        doc = FoamApp.openDocument(path)
        settle(4)
        timer.stop()
        print("    opening: FoamCAD was the active window: %s" % (app.activeWindow() is not None), flush=True)
        return found, [round(e.Placement.Base.x, 3) for e in doc.getObject(name).ElementList]

    found, places = opened(30)
    check("control: right places: no offer", (found, places), ({}, [0.0, 30.0, 60.0]))
    found, places = opened(1)
    check("wrong places: the offer appears", bool(found), True)
    check("Restore pressed: the places of the array", places, [0.0, 30.0, 60.0])


def old_pattern_at_opening():
    """F-3-1: a file with a pattern that still shows its suppressed holes is opened: named, nothing changed"""
    from p38_pattern_native_check import BLOCK, holes, old_shape_saved, volume  # noqa: PLC0415

    w = old_shape_saved()
    until(lambda: shown("FoamCADOldPatternShape"))
    box = shown("FoamCADOldPatternShape")
    check("the pattern is named", bool(box) and w.doc.getObject(w.pattern).Label + " still shows its old shape" in box.text(),
          True)
    check("control: nothing changed", volume(w), holes(4))
    if box:
        box.button(QtWidgets.QMessageBox.Ok).click()
        settle()
        check("OK closes it, nothing changed", (shown("FoamCADOldPatternShape"), volume(w)), (None, holes(4)))
    w.doc.getObject(w.pattern).enforceRecompute()  # Mark to Recompute in the tree
    FoamGui.runCommand("Std_Refresh")  # F5
    settle()
    check("marked, F5: up to date", volume(w), BLOCK)


if __name__ in ("__main__", "p38_assembly_cards_gui_check"):
    watchdog(170)
    FoamGui.activateWorkbench("AssemblyWorkbench")
    settle()
    sys.exit(run(interference_card, parts_list_card, edit_while_exploded, suppress_patterned_hole, undo_redo_array,
                 offer_at_opening, old_pattern_at_opening))
