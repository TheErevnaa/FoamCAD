# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 37, live: a tool says what to pick (run in Distribution/gui_evidence.py).

F-13-4 with a spreadsheet, group, drawing page or material selected each tool names it and says what to pick: no
traceback, no panel; with nothing selected no traceback. F-13-5 H and I in the 3D view with nothing selected say what
to select."""
import os
import threading
import time
import traceback

threading.Timer(600, lambda: os._exit(3)).start()  # a window that hangs ends itself

TOOLS = ("Fillet", "Chamfer", "DirectMoveBody", "DirectMoveComponent", "PatternCircular", "Revolve", "LinkLinearArray",
         "LinkCircularArray", "CurveStations", "SurfaceFromCurves", "EditSurface", "DraftAnalysis", "WallThickness",
         "EnclosureBox", "EnclosureSphere", "EnclosureCylinder", "EnclosureCustom", "RotatingRegion", "PorousRegion",
         "RefinementVolume", "CapAllOpenings", "PrepFixTopology", "PrepFillHoles",
         "RepairFixAll", "Pad")
KINDS = ("Spreadsheet::Sheet", "App::DocumentObjectGroup", "TechDraw::DrawPage", "App::MaterialObjectPython")


def main():
    import FoamApp as App
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets as W

    from Gui import i18n, ribbon, statusbar, toolmode

    app, window = W.QApplication.instance(), FoamGui.getMainWindow()

    def check(label, condition, detail=""):
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " | %s" % (detail,) if detail != "" else ""),
              flush=True)

    def settle(seconds=0.8):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    def report():
        view = window.findChild(W.QTextEdit, "Report view") or window.findChild(W.QTextEdit)
        return view.toPlainText()

    def panel():
        found = window.findChild(W.QDockWidget, "FoamCADOptions")
        return found.windowTitle() if found is not None and found.isVisible() else None

    def close_all():
        for name in list(App.listDocuments()):
            App.closeDocument(name)
        settle(0.3)

    def pressed(kind, tool):
        """The report lines and the panel after `tool` ran with only an object of `kind` selected. The three Repair
        tools stay armed after a wrong pick (C-6); the panel that waits for the pick does not count."""
        close_all()
        doc = App.newDocument("Wrong")
        doc.addObject("Part::Box", "Box")
        doc.addObject(kind or "App::DocumentObjectGroup", "Odd")
        doc.recompute()
        settle(0.3)
        FoamGui.Selection.clearSelection()
        if kind is not None:
            FoamGui.Selection.addSelection(doc.Name, "Box" if kind == "Part::Cylinder" else "Odd")
        settle(0.2)
        before = len(report())
        ribbon._trigger_menu_action("FoamCAD_" + tool)
        settle(1.2)
        return report()[before:], None if toolmode._ARMED[0] is not None else panel()

    def broken(said):
        return any(sign in said for sign in ("Traceback", "has no attribute", "internal error"))

    def tools():
        for tool in TOOLS:
            for kind in KINDS:
                said, form = pressed(kind, tool)
                check("F-13-4 %s with %s: named, no traceback, no panel" % (tool, kind), "Odd has no geometry" in said
                      and not broken(said) and form is None, "%s %s" % (form or "", said[-160:]))
            said, form = pressed(None, tool)
            check("F-13-4 %s with nothing selected: no traceback" % tool, not broken(said), said[-160:])
        for tool in ("DirectMoveBody", "Fillet", "LinkLinearArray"):  # controls: a body still opens the tool
            said, form = pressed("Part::Cylinder", tool)
            check("control: %s with a body" % tool, "has no geometry" not in said and "Traceback" not in said, form)

    def keys():
        close_all()
        doc = App.newDocument("Keys")
        doc.addObject("Part::Box", "Box")
        doc.recompute()
        settle()

        def key(letter, modifier=QtCore.Qt.NoModifier):
            window.activateWindow()
            viewport = FoamGui.ActiveDocument.ActiveView.graphicsView().viewport()
            viewport.setFocus()
            settle(0.3)
            before = len(report())
            QtTest.QTest.keyClick(viewport, getattr(QtCore.Qt, "Key_" + letter), modifier)
            settle(0.8)
            return report()[before:]

        for language, hide, isolate in (
                ("en", "select the objects to show or hide first", "select what it acts on first"),
                ("de", "wählen Sie zuerst die Objekte aus", "wählen Sie zuerst aus, worauf")):
            i18n.set_language(language)
            FoamGui.Selection.clearSelection()
            for letter, text in (("H", hide), ("I", isolate)):
                said = key(letter)
                shown = statusbar._BODY[0]._foamcad_prompt.text()
                check("F-13-5 %s with nothing selected, %s: report view" % (letter, language), text in said,
                      said[-200:])
                check("F-13-5 %s with nothing selected, %s: status line" % (letter, language), text[:20] in shown,
                      shown)
        i18n.set_language("")
        FoamGui.Selection.addSelection(doc.Name, "Box")
        key("H")
        check("control: H hides the selected body", not doc.Box.ViewObject.Visibility)
        FoamGui.Selection.clearSelection()
        key("H", QtCore.Qt.ShiftModifier)
        check("control: Shift+H shows it again", doc.Box.ViewObject.Visibility)

    window.showMaximized()
    settle(1.5)
    for part in (tools, keys):
        try:
            part()
        except Exception:  # noqa: BLE001 - the other part goes on
            check(part.__name__, False, traceback.format_exc()[-600:])
    close_all()
    print("SUMMARY done", flush=True)


main()
