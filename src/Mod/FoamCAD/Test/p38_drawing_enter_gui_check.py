# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, PLAN-038 lane 31: F-8-13 Enter applies a drawing panel after a pick on the sheet.

The click leaves the keyboard on the sheet, where Return did nothing in every options panel. A panel whose values were
not touched asks once first (rule D5), so the second Return counts too. Control: the keyboard in the panel.
Run: Distribution/gui_evidence.py --script Test/p38_drawing_enter_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # this module runs its scenario at import: not here
try:
    import w3f_drawing_p24_gui_check as W  # noqa: E402
finally:
    L.run = _run
import FoamApp as App  # noqa: E402
import FoamGui  # noqa: E402
from p24_live import on_gui  # noqa: E402

REC = W.RECORDER
NO_FOCUS = "none: window not active"


def scenario(live, lane):
    from Gui.input_tools import _activate
    from foamcad.drawing import dims_ext as DX

    REC.install()
    s, mm = W.Sheet(live, lane), live.mm
    doc = App.getDocument(live.made["document"])
    live.esc_to_idle()
    live.feature("Plate", lambda Part, V: Part.makeBox(100, 60, 20))
    live.ex("DRAWING.NEW_SHEET", name="Sheet1")
    live.ex("DRAWING.VIEW.BASE", sheet="Sheet1", source=["Plate"], direction="top", scale=1.0, name="Top", x=mm(110), y=mm(200))
    lane.check(s.open_page("Sheet1"), "control: the sheet is open")
    time.sleep(1.5)
    live.tab(live.ribbon["FoamCAD_DrawingDimension"][0])

    def corner():
        from PySide6 import QtCore
        at = W._page().mapToScene(QtCore.QPoint(0, 0))
        return round(at.x()), round(at.y())

    def status():
        dock = W._dock()
        return dock._foamcad_status.text()[:120] if dock is not None else "closed"

    def focus(panel):
        def read():
            from PySide6 import QtWidgets
            if panel:
                fields = W._dock()._foamcad_fields
                next(w for w in fields.get("name") or next(iter(fields.values())) if hasattr(w, "setFocus")).setFocus()
            widget = QtWidgets.QApplication.focusWidget()
            return type(widget).__name__ if widget is not None else NO_FOCUS
        return on_gui(read)

    for action, point in (("FoamCAD_DrawingDimension", (60, 60, 20)), ("FoamCAD_DrawingDetail", (70, 30, 20)),
                          ("FoamCAD_DrawingSection", (70, 30, 20))):
        for panel in (True, False) if action == "FoamCAD_DrawingDimension" else (False,):
            live.esc_to_idle()
            live.select()
            live.open_tool(action)
            s.settle(lambda: bool(live.panel().get("fields")), 10)
            for _ in range(20):  # the page settles beside the panel before it is clicked
                was = on_gui(corner)
                time.sleep(0.4)
                if on_gui(corner) == was:
                    break
            undo = live.undo()
            s.click(*on_gui(lambda p=point: DX.to_page(doc.getObject("Top"), p)))
            time.sleep(0.8)
            where = []
            for _ in range(4):  # an inactive window gives the sheet the keyboard when a key activates it: tried again
                for _ in range(10):  # a window of another program can take the activation; the key then has no widget
                    now = focus(panel)
                    if now != NO_FOCUS:
                        break
                    on_gui(lambda: _activate(FoamGui.getMainWindow()))
                    time.sleep(0.5)
                live.keys("Return", wait_ms=1500)
                where.append("%s then %s" % (now, focus(False)))
                if s.settle(lambda: live.undo() > undo, 4):
                    break
            s.settle(lambda: live.undo() > undo, 12)  # a section can be applied in the background
            steps = live.undo() - undo
            lane.check(steps == 1, "%s %s: Return with the keyboard %s applies it, one undo step" % (
                "control:" if panel else "F-8-13", action, "in the panel" if panel else "on the sheet"), "%d, focus %s, status %r" % (steps, where, on_gui(status)))
            live.esc_to_idle()
            if steps:
                live.keys("Ctrl+Z", wait_ms=1500)
                s.settle(lambda: live.undo() == undo, 8)


L.run(scenario, "p38_drawing_enter", timeout=300)
