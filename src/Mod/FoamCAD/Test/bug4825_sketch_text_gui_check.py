# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 lane c2, the Sketch Text dialog in the live window (MCP input tools; the session record is the result).

BUG-4825: the text goes into the sketch the dialog was opened for: changing to another document (each has a
"Sketch"), or closing the document, closes the dialog; another look at the same document does not.
BUG-4863: Height, position, spacing and angle take what the Fillet radius takes ("1 in", "20/4"); text that is no
value is refused, and an existing text opens with its full values.
"""

import json
import time

import p24_live as L

NAME = "bug4825_sketch_text_gui_check"
D = "FoamCADSketchText"


def scenario(live, lane):
    def settle(seconds=60.0):
        from job_wait import jobs_idle
        end = time.monotonic() + seconds
        while not live.gui(lambda _doc: jobs_idle()) and time.monotonic() < end:
            time.sleep(0.2)
        time.sleep(0.5)

    def is_open():
        def look(_doc):
            import FoamGui
            from PySide6 import QtWidgets
            return any(d.isVisible() for d in FoamGui.getMainWindow().findChildren(QtWidgets.QDialog, D + "Dialog"))
        return live.gui(look)

    def read(name):
        def look(_doc):
            import FoamGui
            from PySide6 import QtWidgets
            found = [w for w in FoamGui.getMainWindow().findChildren(QtWidgets.QWidget, D + name) if w.isVisible()]
            if not found:
                return None
            return found[-1].value() if hasattr(found[-1], "value") else found[-1].text()
        return live.gui(look)

    def tab(label):
        def click(_doc):
            import FoamGui
            from PySide6 import QtCore, QtTest, QtWidgets
            for bar in FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea).findChildren(QtWidgets.QTabBar):
                for i in range(bar.count()):
                    if bar.isVisible() and bar.tabText(i).replace("&", "").startswith(label):
                        QtTest.QTest.mouseClick(bar, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                                                bar.tabRect(i).center())
                        return True
            return False
        done = live.gui(click)
        time.sleep(0.8)
        return done

    def edit(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        gui = FoamGui.getDocument(doc.Name)
        if gui.getInEdit() is not None:
            gui.resetEdit()
        gui.setEdit("Sketch")

    def open_text():
        live.gui(edit)
        time.sleep(0.4)
        live.open_tool("FoamCAD_SketchText", wait_ms=1500)
        time.sleep(0.6)

    def put(name, text, then=None):
        live.ptr(action="double_click", widget=D + name, wait_ms=200)
        live.keys("Ctrl+A", widget=D + name, wait_ms=100)
        live.typ(text, widget=D + name, wait_ms=300)
        if then:
            live.keys(then, wait_ms=1200)

    def ok():
        live.ptr(action="click", widget=D + "Buttons", item="OK", wait_ms=1500)
        settle()

    def count(document):
        def look(_doc):
            import FoamApp
            return FoamApp.getDocument(document).getObject("Sketch").GeometryCount
        return live.gui(look)

    def groups():
        def look(doc):
            from foamcad.cad.sketch_transform import text_groups
            return json.loads(json.dumps(text_groups(doc.getObject("Sketch"))))
        return live.gui(look)

    made, _reply = live.ex("CAD.SKETCH.CREATE", name="Sketch", plane="XY")
    own = live.made["document"]

    def second(doc):
        import FoamApp
        import FoamGui
        other = FoamApp.newDocument("OtherOne")
        other.UndoMode = 1
        other.addObject("Sketcher::SketchObject", "Sketch")
        other.recompute()
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.ActiveDocument = FoamGui.getDocument(doc.Name)
        return doc.Label, other.Label
    mine, other = live.gui(second)
    time.sleep(1.0)
    lane.check(made and tab(mine), "two documents, each with a Sketch, the first in front", (mine, other))

    # ---- BUG-4825 -------------------------------------------------------------------------------------------------
    open_text()
    put("String", "AB")
    lane.check(is_open(), "the dialog opens")
    lane.check(tab(mine) and is_open(), "a click on the tab of the same document leaves it open")
    lane.check(tab(other), "the tab of the other document is clicked")
    live.shot("other-tab")
    lane.check(not is_open(), "BUG-4825: the dialog closes when another document comes to the front")
    if is_open():
        ok()
    lane.check(count("OtherOne") == 0, "BUG-4825: the second document's sketch is unchanged", count("OtherOne"))
    lane.check(count(own) == 0, "nothing is added to the first one either", count(own))
    tab(mine)
    live.esc_to_idle()

    # ---- BUG-4863 -------------------------------------------------------------------------------------------------
    u = live.undo()
    open_text()
    put("String", "AB")
    put("Height", "1 in", "Tab")
    put("X", "20/4", "Tab")
    put("Angle", "0.5 rad", "Tab")
    lane.check(abs((read("Height") or 0) - 25.4) < 1e-6, "BUG-4863: Height '1 in' is 25.4 mm", read("Height"))
    lane.check(abs((read("X") or 0) - 5) < 1e-6, "BUG-4863: Position X '20/4' is 5 mm", read("X"))
    live.shot("filled")
    ok()
    found = groups()
    lane.check(len(found) == 1 and abs(found[0]["height"] - 25.4) < 1e-6 and not is_open(),
               "BUG-4863: OK writes the text 25.4 mm high", found)
    lane.check(live.undo() - u == 1, "one undo step", live.undo() - u)

    # text that is no value: Enter and OK keep the dialog and add nothing
    before = count(own)
    for how in ("Enter", "OK"):
        open_text()
        put("String", "C")
        put("Height", "3 furlongs", "Return" if how == "Enter" else None)
        if how == "OK":
            live.ptr(action="click", widget=D + "Buttons", item="OK", wait_ms=1500)
        settle()
        lane.check(is_open() and count(own) == before and "furlongs" in str(read("Status")),
                   "BUG-4863: %s with '3 furlongs' as Height is refused with a reason" % how,
                   (count(own) - before, read("Status")))
        live.keys("Escape", widget=D + "String", wait_ms=600)
        lane.check(not is_open() and count(own) == before, "Esc closes it, nothing added", count(own) - before)
        live.esc_to_idle()

    # a text with finer values is edited without rounding them; Enter commits
    live.ex("CAD.SKETCH.TEXT", sketch="Sketch", text="D", height=live.mm(12.345678), edit=1,
            position=[live.mm(1.234567), live.mm(0)], angle=live.deg(0))
    settle()
    u = live.undo()
    open_text()
    live.keys("Down", widget=D + "Edit", wait_ms=500)
    lane.check(abs((read("Height") or 0) - 12.345678) < 1e-9, "BUG-4863: an existing text opens with its full height",
               read("Height"))
    put("String", "E", "Return")
    settle()
    found = groups()
    lane.check(len(found) == 1 and found[0]["text"] == "E" and abs(found[0]["height"] - 12.345678) < 1e-9
               and abs(found[0]["position"][0] - 1.234567) < 1e-9, "Enter rewrites it, its size kept", found)
    lane.check(live.undo() - u == 1, "one undo step", live.undo() - u)

    # ---- BUG-4825: the document is closed under the dialog ----------------------------------------------------------
    def third(_doc):
        import FoamApp
        import FoamGui
        FoamApp.setActiveDocument("OtherOne")
        FoamGui.ActiveDocument = FoamGui.getDocument("OtherOne")
        FoamGui.ActiveDocument.setEdit("Sketch")
    live.esc_to_idle()
    live.gui(third)
    time.sleep(0.8)
    live.open_tool("FoamCAD_SketchText", wait_ms=1500)
    time.sleep(0.6)
    put("String", "F")
    lane.check(is_open(), "the dialog opens on the second document")

    def close(_doc):
        import FoamApp
        import FoamGui
        FoamGui.getDocument("OtherOne").resetEdit()
        FoamApp.closeDocument("OtherOne")
    live.gui(close)
    time.sleep(1.0)
    lane.check(not is_open(), "BUG-4825: closing the document closes the dialog")
    if is_open():
        live.keys("Escape", widget=D + "String", wait_ms=600)
    lane.check(count(own) > 0 and groups() == found, "the first document is as it was")


L.run(scenario, NAME, timeout=600)
