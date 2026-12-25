"""W7-X23 BUG-3024, GUI route: Fill Holes from the ribbon on the fixtures of w7x23_fill_visibility_check (the
headless/MCP route) leaves the same objects shown: only FillHole; Box, the cutting tool and the drilled body hidden.

Fixtures through session_execute; the fill itself by real input (Structure row click, ribbon Fill > Fill Holes).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p24_live as L  # noqa: E402


def _in_hidden_body(o):
    """BUG-3680/3919: a face edit on a Body's tip hides the Body; nothing in a hidden Body is drawn, whatever its
    features' own Visibility (the same rule as in w7x23_fill_visibility_check)."""
    body = o.getParentGeoFeatureGroup() if hasattr(o, "getParentGeoFeatureGroup") else None
    return getattr(body, "TypeId", "") == "PartDesign::Body" and not body.Visibility


def _shown(live):
    def read(doc):
        return {o.Name: bool(o.Visibility) and not _in_hidden_body(o) for o in doc.Objects
                if hasattr(o, "Shape") and not o.TypeId.startswith("App::") and o.TypeId != "PartDesign::Body"}
    return live.gui(read)


def _fill_by_ribbon(live, lane, label, base, before):
    """Select ``base`` in the Structure tree, click Fill > Fill Holes; check that of the objects made since
    ``before`` only the fill shows."""
    clicks = live.tree_select(base)

    def selected(_doc):
        import FoamGui
        return [(s.ObjectName, list(s.SubElementNames)) for s in FoamGui.Selection.getSelectionEx()]
    if not live.gui(selected):  # the row is not in the tree's view (a feature inside a collapsed Body)
        lane.note("%s: Structure click %s selected nothing; selecting %s directly" % (label, str(clicks)[:200], base))
        live.select(base)
    undo0 = live.undo() or 0
    lane.note("%s selection before the click: %s" % (label, live.gui(selected)))
    out = live.open_tool("FoamCAD_FillHole", wait_ms=3000)
    panel = live.panel()
    lane.note("%s panel: %s" % (label, {k: panel.get(k) for k in ("objectName", "title", "instructions", "text")}))
    d = live.done(undo0)  # the Fill panel: Done fills (one undo step), Esc to idle adds none
    fills = [n for n in _shown(live) if n.startswith("FillHole") and n not in before]
    lane.check(len(fills) == 1 and d["undo"] == undo0 + 1 and d["undo_esc"] == d["undo"],
               "%s: the ribbon Fill Holes + Done made the fill, one undo step" % label,
               "click=%s fills=%s undo0=%d done=%s" % (str(out)[:120], fills, undo0, d))
    vis = {n: v for n, v in _shown(live).items() if n not in before}
    lane.check([n for n, v in vis.items() if v] == fills,
               "BUG-3024 %s: GUI route shows only the fill, as the MCP route does" % label, vis)


def scenario(live, lane):
    mm = live.mm
    # 1) the L1 fill_hole fixture: a hole drilled into Face6
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(20), width=mm(20), height=mm(20))
    ok, reply = live.ex("CAD.HOLE", base="Box", face="Face6", diameter=mm(6), end_condition="through_all",
                        position=[mm(10), mm(10), mm(20)], name="Hole")
    lane.check(ok, "fixture: CAD.HOLE on Box.Face6", str(reply)[:200])
    _fill_by_ribbon(live, lane, "hole fixture", "Hole", set())
    # 2) Box minus Cylinder by the Combine tool's Subtract op
    before = set(_shown(live))
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box2", length=mm(20), width=mm(20), height=mm(20),
            position=[mm(40), mm(0), mm(0)])
    live.ex("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(3), height=mm(20),
            position=[mm(50), mm(10), mm(0)])
    ok, reply = live.ex("DIRECT.COMBINE.SUBTRACT", base="Box2", tool="Cyl", name="Cut")
    lane.check(ok, "fixture: DIRECT.COMBINE.SUBTRACT Box2 - Cyl", str(reply)[:200])
    _fill_by_ribbon(live, lane, "combine fixture", "Cut", before)


L.run(scenario, "w7x23_fill_visibility_p24_gui_check", timeout=400)
