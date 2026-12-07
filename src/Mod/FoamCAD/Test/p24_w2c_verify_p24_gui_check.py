"""PLAN-024 wave 2 lane 2-C: live re-verification of rows fixed in wave 1 (BUG-2930, BUG-2933).

BUG-2933: with one sketch selected, Mirror Sketch is reachable from the ribbon (under Attach) and enabled.
BUG-2930: in sketch edit, Join Curves with two curves selected is enabled and joins them.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def lines(doc):
    import FoamApp
    import Part
    V = FoamApp.Vector
    sketch = doc.getObject("Sk")
    sketch.addGeometry(Part.LineSegment(V(0, 0, 0), V(30, 0, 0)), False)
    sketch.addGeometry(Part.LineSegment(V(30, 0, 0), V(30, 20, 0)), False)
    doc.recompute()
    return sketch.GeometryCount


def edit(doc):
    import FoamGui
    FoamGui.ActiveDocument.setEdit(doc.getObject("Sk"))
    return bool(FoamGui.ActiveDocument.getInEdit())


def state(doc):
    import FoamGui
    sketch = doc.getObject("Sk")
    command = FoamGui.Command.get("Sketcher_JoinCurves")
    sketch.recompute()
    normal = [type(g).__name__ for i, g in enumerate(sketch.Geometry) if not sketch.getConstruction(i)]
    return {"geometry": sketch.GeometryCount, "curves": normal, "edges": len(sketch.Shape.Edges),
            "join_active": bool(command.isActive()) if command is not None else None,
            "editing": bool(FoamGui.ActiveDocument.getInEdit())}


def mirror_active(_doc):
    import FoamGui
    command = FoamGui.Command.get("Sketcher_MirrorSketch")
    return bool(command.isActive()) if command is not None else None


def leave_edit(_doc):
    import FoamGui
    FoamGui.ActiveDocument.resetEdit()


def scenario(live, lane):
    ok = live.ex("CAD.SKETCH.CREATE", name="Sk", plane="XY")[0]
    if not lane.check(ok, "fixture: a sketch through the facade"):
        return
    lane.note("geometry: %s" % live.gui(lines))
    live.esc_to_idle()

    # -- BUG-2933: Mirror Sketch with one sketch selected ------------------------------------------------------
    where = live.ribbon.get("Sketcher_MirrorSketch")
    lane.note("Mirror Sketch on the ribbon: %s" % (where,))
    live.select("Sk")
    lane.check(bool(where) and where[1] is not None and "Merge" not in str(where[1]),
               "BUG-2933: Mirror Sketch is on the ribbon, not under Merge", where)
    tab, parent, label = where
    live.tab(tab)
    entry = None
    for _attempt in range(6):
        probe = live.c.tool("input_probe", widget="FoamCADRibbon_" + parent)[0]
        geo = (probe.get("widget") or {}).get("geometry") or {}
        w, h = geo.get("width", 60), geo.get("height", 60)
        live.ptr(action="click", widget="FoamCADRibbon_" + parent, point=[w - 8, h // 2], wait_ms=400)
        entry = live.entry(live.menu_entries() or [], label)
        if entry is not None:
            break
    live.shot("mirror-sketch-menu")
    lane.check(entry is not None and entry.get("enabled") is not False,
               "BUG-2933: one sketch selected, the Mirror Sketch entry is reachable and enabled", entry)
    lane.check(live.gui(mirror_active) is True, "BUG-2933: Sketcher_MirrorSketch is active with one sketch selected")
    live.keys("Escape", wait_ms=400)
    live.esc_to_idle()

    # -- BUG-2930: Join Curves in sketch edit ------------------------------------------------------------------
    lane.check(live.gui(edit), "sketch edit opens")
    live.select("Sk.Edge1", "Sk.Edge2")
    before = live.gui(state)
    lane.note("before Join Curves: %s" % before)
    lane.check(before["join_active"] is True, "BUG-2930: Join Curves is enabled with two curves selected", before)
    out, err = live.open_tool("Sketcher_JoinCurves", wait_ms=1500)
    after = live.gui(state)
    live.shot("join-curves")
    lane.note("Join Curves: %s -> %s (%s)" % (before, after, out))
    lane.check(not err and len(before["curves"]) == 2 and len(after["curves"]) == 1,
               "BUG-2930: Join Curves from the ribbon joins the two curves into one", after)
    live.gui(leave_edit)
    live.esc_to_idle()


L.run(scenario, "p24_w2c_verify", timeout=600)
