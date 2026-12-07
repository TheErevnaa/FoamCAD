# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2745 (High): Convert Entities refuses a vertex-only pick as MCP does (live).

Baseline fault (PLAN-023 L2-007, confirmed by V1): a vertex-only pick (Box Vertex1) committed 8 edges / 160.0, the
whole body (one undo step); MCP refuses the same source with INVALID_GEOMETRY.
Acceptance (PLAN-024 wave 1, lane 1-A): Convert refuses a vertex-only pick as MCP does.

Fixture over MCP: Box 10 mm, sketch SVx on XY. MCP control: CAD.SKETCH.CONVERT source=['Box.Vertex1'] is refused.
GUI: entering edit on SVx and picking Box.Vertex1 are fixture set-up on the GUI thread; the tool is opened by its
ribbon entry and committed with the panel's Done button through input_pointer. The sketch must stay empty and no undo
step may be added.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2745_convert_vertex_pick_p24_gui_check.py ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def arm(doc):
    import FoamGui
    FoamGui.Selection.clearSelection()
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is None:
        gdoc.setEdit("SVx")
    FoamGui.Selection.addSelection(doc.Name, "Box", "Vertex1")
    return [s.SubElementNames for s in FoamGui.Selection.getSelectionEx(doc.Name)]


def sketch_fp(doc):
    sk = doc.getObject("SVx")
    doc.recompute()
    return sk.GeometryCount, round(sum(e.Length for e in sk.Shape.Edges), 6)


def leave(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(10), width=mm(10), height=mm(10))
    live.ex("CAD.SKETCH.CREATE", name="SVx", plane="XY")
    ok, v = live.ex("CAD.SKETCH.CONVERT", sketch="SVx", source=["Box.Vertex1"])
    lane.note("MCP CAD.SKETCH.CONVERT source=['Box.Vertex1']: %s" % str(v)[:300])
    lane.check(not ok, "control: MCP refuses the vertex-only source")
    lane.note("selection: %s" % live.gui(arm))
    undo0 = live.undo()
    live.open_tool("FoamCAD_SketchConvertEntities")
    panel = live.panel()
    live.shot("convert-vertex-open")
    if lane.check(bool(panel.get("fields")), "the Convert Entities panel opens", panel.get("objectName")):
        live.commit("Done", wait_ms=3000)
    st = live.ui()
    live.shot("convert-vertex-after")
    geo, length = live.gui(sketch_fp)
    lane.note("status=%r" % (st.get("status_bar") or {}).get("message"))
    lane.check(geo == 0, "the vertex-only pick converts nothing (sketch geometry %d, length %s)" % (geo, length))
    lane.check(live.undo() == undo0, "no undo step is added (%s -> %s)" % (undo0, live.undo()))
    live.esc_to_idle()
    live.gui(leave)


L.run(scenario, "bug2745_convert_vertex_pick_p24_gui_check")
