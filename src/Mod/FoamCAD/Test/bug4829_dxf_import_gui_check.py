# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 lane c2, the Import DXF panel and the Update from file card in the live window (MCP input tools).

BUG-4829: a column of three equal squares on the underside of a box: the region rows say where they are, and the ticked one is
extruded. BUG-4847: that solid follows the sketch. BUG-4864: a layer that is off is listed as off and starts
unticked. BUG-4762: Update from File opens with the settings of the import.
Numbers without a window (every plane and face, reopen, overlaps): bug4829_dxf_regions_check.py.
"""

import tempfile
import time
from pathlib import Path

import dxf_corpus as C
import p24_live as L

NAME = "bug4829_dxf_import_gui_check"


def rect(x0, y0, x1, y1, layer="0"):
    return [C.line(layer, x0, y0, x1, y0), C.line(layer, x1, y0, x1, y1), C.line(layer, x1, y1, x0, y1),
            C.line(layer, x0, y1, x0, y0)]


def scenario(live, lane):
    folder = Path(tempfile.mkdtemp(prefix="foamcad_dxf_gui_"))
    row = folder / "row.dxf"
    row.write_text(C.dxf(rect(0, 0, 10, 10) + rect(0, 20, 10, 30) + rect(0, 40, 10, 50)), encoding="utf-8")
    off = folder / "off.dxf"
    off.write_text(C.dxf(rect(0, 0, 40, 20, "PLATE") + rect(60, 0, 80, 20, "NOTES"), layers=("PLATE", "NOTES"))
                   .replace("NOTES\n 70\n0\n 62\n7\n", "NOTES\n 70\n0\n 62\n-7\n", 1), encoding="utf-8")

    def settle(seconds=60.0):
        from job_wait import jobs_idle
        end = time.monotonic() + seconds
        while not live.gui(lambda _doc: jobs_idle()) and time.monotonic() < end:
            time.sleep(0.2)
        time.sleep(0.5)

    def panel(path):
        def show(_doc):  # the file chooser is the system's own window: its answer is handed over
            from Gui import dxf_import_dialog
            dxf_import_dialog.open_dialog(str(path))
        live.gui(show)
        time.sleep(1.0)

    def widget(name, look):
        def find(_doc):
            import FoamGui
            from PySide6 import QtWidgets
            found = [w for w in FoamGui.getMainWindow().findChildren(QtWidgets.QWidget, name) if w.isVisible()]
            return look(found[-1]) if found else None
        return live.gui(find)

    def rows(name):
        return widget(name, lambda w: [(w.item(i).text(), w.item(i).checkState().value == 2)
                                       for i in range(w.count())]) or []

    def tick(name, index):
        """A click on the box of a row."""
        at = widget(name, lambda w: (w.scrollToItem(w.item(index)), w.visualItemRect(w.item(index)))[1].getRect())
        live.ptr(action="click", widget=name, point=[at[0] + 10, at[1] + at[3] // 2], wait_ms=900)

    def solids():
        def look(doc):
            out = []
            for obj in doc.Objects:
                if obj.TypeId == "Part::Extrusion":
                    sketch = next(o for o in doc.Objects if o.Name.startswith("DXFSketch") and "_" not in o.Name)
                    shape = obj.Shape.copy()
                    shape.Placement = sketch.Placement.inverse().multiply(shape.Placement)
                    box = shape.BoundBox
                    out.append([round(v, 4) + 0.0 for v in (box.XMin, box.YMin, box.XMax, box.YMax)])
            return out
        return live.gui(look)

    # ---- BUG-4829, 4847 ---------------------------------------------------------------------------------------------
    live.gui(lambda doc: (setattr(doc.addObject("Part::Box", "Block"), "Length", 100),
                          setattr(doc.Block, "Width", 100), setattr(doc.Block, "Height", 100), doc.recompute()) and None)
    live.select("Block.Face5")
    objects = live.gui(lambda doc: len(doc.Objects))
    u = live.undo()
    panel(row)
    live.shot("row")
    seen = rows("FoamCADDxfRegions")
    lane.check(len(seen) == 3 and all(("5, %d" % y) in text for (text, _on), y in zip(seen, (5, 25, 45))),
               "BUG-4829: each region row says where it is in the drawing", seen)
    tick("FoamCADDxfRegions", 1)
    tick("FoamCADDxfRegions", 2)
    lane.check([on for _text, on in rows("FoamCADDxfRegions")] == [True, False, False], "only the first is ticked",
               rows("FoamCADDxfRegions"))
    live.tick("extrude")
    combo = live.field("operation") or {}
    if combo.get("value") != "add":
        widget(combo.get("objectName") or "FoamCADOption_operation", lambda w: w.setCurrentText("add"))
    live.commit("Done", wait_ms=3000)
    settle()
    lane.check(solids() == [[0, 0, 10, 10]], "BUG-4829: the lowest square of the drawing is extruded", solids())
    lane.check(live.undo() - u == 1, "one undo step", live.undo() - u)
    live.esc_to_idle()

    def widen(doc):
        import FoamApp
        sketch = next(o for o in doc.Objects if o.Name.startswith("DXFSketch") and "_" not in o.Name)
        doc.openTransaction("Widen")
        for index, line in enumerate(list(sketch.Geometry)):
            for pos, point in ((1, line.StartPoint), (2, line.EndPoint)):
                if abs(point.x) < 1e-6:
                    move = getattr(sketch, "moveGeometry", None) or sketch.movePoint
                    move(index, pos, FoamApp.Vector(-7, point.y, 0), False)
        doc.commitTransaction()
        doc.recompute()
    live.gui(widen)
    lane.check(solids() == [[-7, 0, 10, 10]], "BUG-4847: the square is widened in the sketch, the solid follows", solids())
    live.keys("Ctrl+Z", wait_ms=1500)
    settle()
    lane.check(solids() == [[0, 0, 10, 10]], "one Undo takes the edit back, the solid too", solids())
    live.keys("Ctrl+Z", wait_ms=1500)
    settle()
    lane.check(live.gui(lambda doc: len(doc.Objects)) == objects, "a second Undo takes the import back")

    # ---- BUG-4864 -----------------------------------------------------------------------------------------------------
    live.gui(lambda _doc: __import__("FoamGui").Selection.clearSelection())
    panel(off)
    live.shot("off")
    seen = rows("FoamCADDxfLayers")
    lane.check([on for _text, on in seen] == [False, True] and "off" in seen[0][0],
               "BUG-4864: the layer that is off is listed as off and unticked", seen)
    lane.check(len(rows("FoamCADDxfRegions")) == 1, "its region is left out", rows("FoamCADDxfRegions"))
    tick("FoamCADDxfLayers", 0)
    lane.check(len(rows("FoamCADDxfRegions")) == 2, "ticked by hand it is read", rows("FoamCADDxfRegions"))
    u = live.undo()
    live.keys("Escape", wait_ms=800)
    live.esc_to_idle()
    lane.check(live.undo() == u and live.gui(lambda doc: len(doc.Objects)) == objects, "Esc imports nothing")

    # ---- BUG-4762 -----------------------------------------------------------------------------------------------------
    live.ex("SKETCH.IMPORT.DXF", file=str(row), name="Scaled", scale=2.0, anchor="min", layers=["0"],
            origin=[live.mm(1.23456789), live.mm(3)], tolerance=live.mm(0.02), open_chains="model", units="cm")
    settle()
    live.gui(lambda _doc: __import__("FoamGui").Selection.clearSelection())
    live.open_tool("FoamCAD_UpdateFromFile", wait_ms=2000)
    live.shot("card")
    R = "FoamCADReimport"
    shown = {key: widget(R + key, lambda w: round(w.value(), 9)) for key in ("Scale", "OriginX", "OriginY", "Tolerance")}
    shown.update({key: widget(R + key, lambda w: w.currentText()) for key in ("Units", "Anchor", "OpenChains")})
    shown["Layers"] = widget(R + "Layers", lambda w: w.text())
    want = {"Scale": 2.0, "OriginX": 1.23456789, "OriginY": 3.0, "Tolerance": 0.02, "Units": "cm", "Anchor": "min",
            "OpenChains": "model", "Layers": "0"}
    lane.check(shown == want, "BUG-4762: Update from File opens with the settings of the import", shown)
    box = lambda: live.gui(lambda doc: [round(getattr(doc.Scaled.Shape.BoundBox, k), 5) for k in  # noqa: E731
                                        ("XMin", "YMin", "XMax", "YMax")])
    before, u = box(), live.undo()
    live.ptr(action="click", widget=R + "Preview", wait_ms=3000)
    lane.check(live.undo() == u and box() == before, "Preview changes nothing", box())
    row.write_text(C.dxf(rect(0, 0, 15, 10) + rect(0, 20, 10, 30) + rect(0, 40, 10, 50)), encoding="utf-8")
    live.ptr(action="click", widget=R + "Update", wait_ms=3000)
    settle()
    lane.check(live.undo() - u == 1 and before == [1.23457, 3, 201.23457, 1003]
               and box() == [1.23457, 3, 301.23457, 1003],
               "BUG-4762: Update keeps the scale, unit and place of the import, one undo step", (live.undo() - u, before, box(), widget(R + "Summary", lambda w: w.text())))
    live.keys("Escape", wait_ms=800)
    live.esc_to_idle()

    # ---- BUG-4847: a chosen region that moved clear of its old place in the file ----------------------------------------
    away = row.parent / "away.dxf"
    away.write_text(C.dxf(rect(0, 0, 10, 10) + rect(0, 20, 10, 30)), encoding="utf-8")
    live.ex("SKETCH.IMPORT.DXF", file=str(away), name="Away", extrude=True, extrude_distance=live.mm(5),
            extrude_regions=[1], sync_regions=False)
    settle()
    away.write_text(C.dxf(rect(0, 0, 10, 10) + rect(200, 20, 210, 30)), encoding="utf-8")
    live.select("Away")
    live.open_tool("FoamCAD_UpdateFromFile", wait_ms=2000)
    for button in ("Preview", "Update"):
        live.ptr(action="click", widget=R + button, wait_ms=3000)
        settle()
        said = widget(R + "Summary", lambda w: w.text())
        live.shot("behind-" + button.lower())
        lane.check("(5, 25)" in str(said) and "keeps its old shape" in str(said),
                   "BUG-4847: %s names the region left behind" % button, said)
    live.keys("Escape", wait_ms=800)


L.run(scenario, NAME, timeout=600)
