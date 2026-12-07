# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-B, BUG-2764: the new Solid-feature controls reach the model when the user commits (live).

The keys check (bug2764_solid_keys_p24_gui_check) shows the controls exist; this one types into them and
presses Done, all through the MCP input tools, then reads the document:
  - Round Edge: Advanced Name -> the round is that object and the box lost material;
  - Loft: Advanced Name + Align section wires cleared -> Part::Loft CheckCompatibility False;
  - Revolve, Datum, Sweep: Advanced Name -> the new object has that name.
Each commit adds one undo step.

Run: python <gui_slot.py> <token> --runtime <h|baseline> --script Test/bug2764_solid_keys_commit_p24_gui_check.py
     --json <path>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def _square(z):
    def make(Part, V):
        return Part.makePolygon([V(0, 0, z), V(10, 0, z), V(10, 10, z), V(0, 10, z), V(0, 0, z)])
    return make


def _undo_count(live):
    return live.undo()


def _commit_named(live, lane, label, action, select, name, extra=None):
    live.esc_to_idle()
    live.select(*select)
    live.open_tool(action)
    panel = live.panel()
    if not lane.check(bool(panel.get("fields")), "%s: the tool opens an options panel" % label):
        return None
    before = _undo_count(live)
    out, err = live.set_field("name", name, group="Advanced")
    lane.check(not err, "%s: Name typed into the Advanced field" % label, str(out)[:200])
    if extra:
        extra()
    live.shot("%s-set" % label.replace(" ", "_"))
    live.commit()
    live.wait_closed(10.0)
    made = live.gui(lambda doc: doc.getObject(name) is not None)
    lane.check(made, "%s: Done made the object named %s" % (label, name))
    after = _undo_count(live)
    lane.note("%s undo before=%r after=%r" % (label, before, after))
    if isinstance(before, int) and isinstance(after, int):
        lane.check(after == before + 1, "%s: the commit is one undo step" % label, "%r -> %r" % (before, after))
    live.esc_to_idle()
    return made


def scenario(live, lane):
    mm = live.mm
    ok, v = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(20), width=mm(20), height=mm(20))
    lane.note("fixture Box: %s" % ("committed" if ok else str(v)[:200]))
    live.feature("LoftLow", _square(0))
    live.feature("LoftHigh", _square(30))
    live.feature("SweepPath", lambda Part, V: Part.makeLine(V(5, 5, 0), V(5, 5, -40)))

    def rev_sketch(doc):  # a sketch, so Revolve's default axis (the sketch's V_Axis) applies
        import FoamApp
        import Part
        sketch = doc.addObject("Sketcher::SketchObject", "RevSketch")
        corners = [FoamApp.Vector(*p) for p in ((30, 0, 0), (40, 0, 0), (40, 10, 0), (30, 10, 0))]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            sketch.addGeometry(Part.LineSegment(a, b))
        doc.recompute()
        return sketch.Name

    live.gui(rev_sketch)
    volume = live.gui(lambda doc: doc.getObject("Box").Shape.Volume)

    if _commit_named(live, lane, "Round Edge", "FoamCAD_DirectPullEdgeRound", ["Box.Edge1"], "RoundGui"):
        after = live.gui(lambda doc: doc.getObject("RoundGui").Shape.Volume)
        lane.check(after < volume - 1e-6, "Round Edge: the named round removed material", "%r -> %r" % (volume, after))

    def clear_compat():
        lane.check(live.tick("check_compatibility", False, group="Advanced"),
                   "Loft: Align section wires cleared by a click")

    if _commit_named(live, lane, "Loft", "FoamCAD_Loft", ["LoftLow", "LoftHigh"], "LoftGui", clear_compat):
        flag = live.gui(lambda doc: getattr(doc.getObject("LoftGui"), "CheckCompatibility", None))
        lane.check(flag is False, "Loft: CheckCompatibility False on the committed loft", repr(flag))
    _commit_named(live, lane, "Revolve", "FoamCAD_Revolve", ["RevSketch"], "RevolveGui")
    _commit_named(live, lane, "Datum", "FoamCAD_CreateDatum", ["Box.Face6"], "DatumGui")
    _commit_named(live, lane, "Sweep", "FoamCAD_Sweep", ["LoftHigh", "SweepPath"], "SweepGui")
    missed = getattr(live, "missed", [])
    lane.check(not missed, "every typed field showed its text", missed)


L.run(scenario, "bug2764_solid_keys_commit_p24_gui_check")
