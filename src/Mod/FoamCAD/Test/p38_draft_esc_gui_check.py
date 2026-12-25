# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-14-4, live: Esc on a Draft tool of the ribbon leaves the model as it was (run in gui_evidence.py).

Trimex on a picked face of a solid made a "Face" object before anything was clicked; Esc left it, without an undo step.
Every Draft tool of the ribbon that waits for picks is started on a face, an edge, a body and a wire, and left with
Esc. CONTROL: Trimex with a typed distance makes its solid in one undo step, and that step takes all of it back."""
import os
import threading
import time

threading.Timer(900, lambda: os._exit(3)).start()  # a window that hangs ends itself


def main():
    import FoamApp as App
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    from Gui.ribbon_spec import iter_buttons

    app, window = QtWidgets.QApplication.instance(), FoamGui.getMainWindow()

    def check(label, condition, detail=""):
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " | %s" % (detail,) if detail != "" else ""),
              flush=True)

    def settle(seconds):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    def close_modal():
        modal = app.activeModalWidget()
        if modal is not None:
            modal.reject() if hasattr(modal, "reject") else modal.close()

    timer = QtCore.QTimer()
    timer.timeout.connect(close_modal)
    timer.start(400)

    def escape():
        view = FoamGui.ActiveDocument.ActiveView
        target = app.focusWidget() or view.graphicsView().viewport()
        QtTest.QTest.keyClick(target, QtCore.Qt.Key_Escape)

    def names(doc):
        return sorted((o.Name, o.TypeId, bool(getattr(o.ViewObject, "Visibility", False)),
                       round(o.Shape.Area, 3) if hasattr(o, "Shape") else 0) for o in doc.Objects)

    def model():
        import Draft

        for name in list(App.listDocuments()):
            App.closeDocument(name)
        doc = App.newDocument("DraftEsc")
        doc.addObject("Part::Box", "Box")
        wire = Draft.make_wire([App.Vector(30, 0, 0), App.Vector(40, 0, 0), App.Vector(40, 10, 0)])
        doc.recompute()
        doc.clearUndos()
        FoamGui.Selection.clearSelection()  # make_wire selects its wire
        FoamGui.ActiveDocument.ActiveView.viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle(0.4)
        return doc, wire.Name

    model()
    settle(3.0)  # the ribbon loads the Draft tools a second after the first document
    import DraftTools  # noqa: F401

    instant = ("Snap_", "Toggle", "Layer", "Style", "Upgrade", "Downgrade", "SelectPlane", "Clone", "Array")
    tools = sorted({button.action for _tab, _group, button in iter_buttons() if button.action.startswith("Draft_")
                    and not any(word in button.action for word in instant)})
    check("the Draft tools were found", len(tools) > 15 and "Draft_Trimex" in tools, tools)
    for tool in tools:
        left, started = [], False
        for pick in (("Box", "Face6"), ("Box", "Edge1"), ("Box", ""), ("wire", ""), None):
            doc, wire = model()
            if pick:
                FoamGui.Selection.addSelection(doc.Name, wire if pick[0] == "wire" else pick[0], pick[1])
            before = names(doc)
            FoamGui.runCommand(tool, 0)
            settle(0.6)
            started = started or getattr(App, "activeDraftCommand", None) is not None
            for _press in range(3):
                if getattr(App, "activeDraftCommand", None) is None and not FoamGui.Control.activeDialog():
                    break
                escape()
                settle(0.5)
            settle(0.3)
            # a tool that acts at once on what is picked leaves an undo step: that is its result, not a remnant
            if names(doc) != before and doc.UndoCount == 0:
                left.append((pick, [row for row in names(doc) if row not in before]))
        if not started:
            print("[NOTE] %s did not wait for a pick" % tool, flush=True)
        check("%s: Esc leaves nothing behind" % tool, not left, left)
        if tool in ("Draft_Trimex", "Draft_Wire", "Draft_Move"):
            check("CONTROL %s was started" % tool, started)

    doc, _wire = model()
    before = names(doc)
    FoamGui.Selection.addSelection(doc.Name, "Box", "Face6")
    FoamGui.runCommand("Draft_Trimex", 0)
    settle(0.6)
    tool = App.activeDraftCommand
    tool.point = App.Vector(5, 5, 30)
    tool.numericRadius(7.0)
    settle(1.0)
    made = [o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids and o.Name != "Box"]
    check("CONTROL Trimex extrudes the picked face by the typed distance",
          len(made) == 1 and abs(made[0].Shape.Volume - 700.0) < 1e-6, [(o.Name, o.Shape.Volume) for o in made])
    steps = doc.UndoCount
    doc.undo()
    settle(0.5)
    check("Trimex: one undo step takes all of it back", steps == 1 and names(doc) == before, (steps, names(doc)))
    print("SUMMARY done", flush=True)


main()
