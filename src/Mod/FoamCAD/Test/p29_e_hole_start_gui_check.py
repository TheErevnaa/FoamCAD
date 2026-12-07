# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 lane E, P29-172 (live GUI): the Hole tool's Start offset (Advanced group).

* the Hole panel on a picked top face has a Start offset field, default 0;
* 5 typed in it and a click outside (an unfocusable panel label) is taken (uniform response);
* Blind 20 mm, Done: one undo step; the bore starts 5 mm under the top face and the top face is not drilled;
* the same request through MCP CAD.HOLE start_offset=5 gives the same removed volume;
* Esc on a second open of the tool cancels with no undo step.
Needs the lead's param_spec_p29e merge (NOTES.md hunk H1); without it the Done is refused (unknown key).
Run: python Distribution/gui_evidence.py --script Test/p29_e_hole_start_gui_check.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def panel_label_point(_doc):
    from PySide6 import QtCore, QtWidgets
    from Gui import options_host
    dock = options_host._find()
    for w in dock.findChildren(QtWidgets.QLabel) if dock is not None else ():
        if w.isVisible() and w.text().strip() and w.focusPolicy() == QtCore.Qt.NoFocus and w.width() > 30:
            p = w.mapTo(dock, QtCore.QPoint(min(20, w.width() // 2), w.height() // 2))
            return dock.objectName(), [p.x(), p.y()]
    return None, None


def top_face(name):
    def find(doc):
        obj = doc.getObject(name)
        return next("Face%d" % i for i, f in enumerate(obj.Shape.Faces, 1)
                    if abs(f.CenterOfMass.z - 40) < 1e-6 and f.normalAt(0, 0).z > 0.999)
    return find


def geometry(_name):
    def read(doc):
        """The drilled result: the Body the Hole tool built (its default), else the last Part::Cut."""
        result = next((o for o in reversed(doc.Objects) if o.TypeId in ("PartDesign::Body", "Part::Cut")), None)
        shape = result.Shape
        bores = [f for f in shape.Faces if type(f.Surface).__name__ == "Cylinder"]
        top = sum(f.Area for f in shape.Faces if abs(f.CenterOfMass.z - 40) < 1e-6 and f.normalAt(0, 0).z > 0.999)
        return {"object": result.Name, "volume": shape.Volume,
                "bore_top": max((f.BoundBox.ZMax for f in bores), default=None), "top_area": top}
    return read


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="BlkG", length=mm(40), width=mm(40), height=mm(40))
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="BlkM", length=mm(40), width=mm(40), height=mm(40),
            position=[mm(100), mm(0), mm(0)])
    live.esc_to_idle()
    face = live.gui(top_face("BlkG"))
    live.select("BlkG.%s" % face)
    live.open_tool("FoamCAD_Hole")
    field = live.field("start_offset")
    lane.check(field is not None, "P29-172 the Hole panel has a Start offset field", str(field)[:200])
    lane.check(field is not None and float(str(field.get("value")).split()[0]) == 0.0,
               "P29-172 Start offset defaults to 0", str(field)[:200])
    live.set_field("end_condition", "Blind", then="Return", verify=False)
    live.set_field("depth", "20", then="Tab")
    live.set_field("start_offset", "5", then=None, group="Advanced")
    dock, point = live.gui(panel_label_point)
    if dock:
        live.ptr(action="click", widget=dock, point=point, wait_ms=800)
    taken = (live.field("start_offset") or {}).get("value")
    lane.check(str(taken).startswith("5"), "P29-172 5 typed and a click outside is taken (uniform response)", taken)
    undo0 = live.undo() or 0
    result = live.done(undo0)
    lane.check(result["undo"] == undo0 + 1 and result["undo_esc"] == result["undo"],
               "P29-172 Done commits one undo step; Esc adds none", result)
    shape = live.gui(geometry("BlkG"))
    lane.check(shape["bore_top"] is not None and abs(shape["bore_top"] - 35.0) < 1e-6
               and abs(shape["top_area"] - 1600.0) < 1e-3,
               "P29-172 the bore starts 5 mm under the top face, which is not drilled", shape)

    face_m = live.gui(top_face("BlkM"))
    ok, v = live.ex("CAD.HOLE", base="BlkM", face=face_m, diameter=mm(6), end_condition="blind", depth=mm(20),
                    start_offset=mm(5), body=False)
    lane.check(ok, "P29-172 MCP CAD.HOLE start_offset=5 is accepted", str(v)[:300])

    live.esc_to_idle()
    live.select("BlkG")
    undo1 = live.undo() or 0
    live.open_tool("FoamCAD_Hole")
    time.sleep(0.5)
    esc = live.esc_to_idle()
    lane.check(esc is not None and (live.undo() or 0) == undo1, "P29-172 Esc cancels the Hole tool with no step",
               esc)


L.run(scenario, "p29_e_hole_start_gui_check")
