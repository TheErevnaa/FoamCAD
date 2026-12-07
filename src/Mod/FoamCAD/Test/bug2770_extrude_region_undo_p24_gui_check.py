# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-A, BUG-2770: Extrude Region from inside sketch edit commits one undo step, and the Pull card that
follows neither aims at an unrelated body nor reports a refusal after a successful commit (live).

Baseline (PLAN-023 L2-015, run gui_sketch_c): the in-edit commit added 2 undo steps ("Sketch recompute" + "Pull
Sketch Region"); the card defaulted target_body to an unrelated Box (sent although hidden under Result Modify);
after a successful commit the status read "refused: Planar Pull requires selected faces". The undo step is fixed in
Gui/commands_sketch.py. The target_body default is the document's sole solid, hidden under Result Modify, and equals
the facade's own candidate list there, so it changes nothing; the target and status checks guard that. PullResult vs
MCP's Pad+Body is by design (TI-A-18) and only noted.

Fixture over MCP (facade): the 30 x 15 closed sketch SR on XY (CAD.SKETCH.CONSTRAIN) and an unrelated 30x10x10 Box
at (0, 40, 0), as the L2 run. Entering edit on SR is fixture set-up on the GUI thread; the created objects, the undo
names and the card's status line are read on the GUI thread. The tool is opened from the ribbon, the distance typed
into the card and committed with Done.
Run: python <gui_slot.py> <token> --runtime b --script Test/bug2770_extrude_region_undo_p24_gui_check.py ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def edit(doc):
    import FoamGui
    FoamGui.Selection.clearSelection()
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is None:
        gdoc.setEdit("SR")
    return gdoc.getInEdit() is not None


def snapshot(doc):
    from Gui.options_host import _find
    dock = _find()
    status = getattr(dock, "_foamcad_status", None) if dock is not None and dock.isVisible() else None
    made = []
    for obj in doc.Objects:
        if obj.Name in ("SR", "Box") or not getattr(obj, "Shape", None) or not obj.Shape.Solids:
            continue
        target = getattr(obj, "TargetBody", None)
        made.append({"name": obj.Name, "type": obj.TypeId, "volume": round(obj.Shape.Volume, 3),
                     "policy": getattr(obj, "ResultPolicy", None), "target": getattr(target, "Name", None)})
    return {"undo": list(doc.UndoNames), "made": made, "card_status": status.text() if status is not None else None,
            "card_tool": getattr(dock, "_foamcad_tool_id", None) if dock is not None and dock.isVisible() else None}


def scenario(live, lane):
    mm = live.mm
    ok = live.ex("CAD.SKETCH.CONSTRAIN", name="SR", width=mm(30), height=mm(15), plane="XY")[0]
    ok = ok and live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(30), width=mm(10), height=mm(10),
                        position=[mm(0), mm(40), mm(0)])[0]
    if not lane.check(ok and live.gui(edit), "fixture: SR (30 x 15) in edit and an unrelated Box"):
        return
    before = live.gui(snapshot)
    undo0 = live.undo()
    live.open_tool("FoamCAD_SketchExtrudeRegion")
    panel = live.panel()
    live.shot("extrude-region-open")
    lane.note("panel %s tool %s target_body field %s" % (panel.get("objectName"), panel.get("tool_id"),
                                                         live.field("target_body", panel)))
    if not lane.check(live.field("distance", panel) is not None, "Extrude Region opens the Pull card"):
        live.esc_to_idle()
        return
    live.set_field("distance", "5 mm", then="Tab")
    live.commit("Done", wait_ms=3000)
    st = live.ui()
    after = live.gui(snapshot)
    live.shot("extrude-region-after")
    new = after["undo"][:len(after["undo"]) - len(before["undo"])]
    lane.note("undo %s -> %s, new steps %s; made %s" % (undo0, live.undo(), new, after["made"]))
    lane.note("status bar %r; card %s %r" % ((st.get("status_bar") or {}).get("message"), after["card_tool"],
                                              after["card_status"]))
    lane.check(len(after["made"]) == 1 and abs(after["made"][0]["volume"] - 2250.0) < 1e-3,
               "one 30 x 15 x 5 solid is made (volume 2250)", "made %s" % after["made"])
    lane.check(len(new) == 1, "the in-edit commit is one undo step", "new steps %s" % new)
    lane.check(all(m["target"] != "Box" for m in after["made"]), "the result does not target the unrelated Box",
               "made %s" % after["made"])
    shown = " ".join(str(t) for t in ((st.get("status_bar") or {}).get("message"), after["card_status"]) if t)
    lane.check("refused" not in shown.lower() and "requires selected faces" not in shown,
               "no refusal is reported after the successful commit", "shown %r" % shown)
    live.esc_to_idle()


L.run(scenario, "bug2770_extrude_region_undo_p24_gui_check")
