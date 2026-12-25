# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-C (BUG-2765 Sketcher half, BUG-2844): the stock Sketcher tools from the GUI against their typed MCP
ops (route_diff), live.

Each stock tool runs from its ribbon control in a FoamCAD window: the draw tools (Point, Slot, Arc Slot, Polygon,
Oblong, Polyline, 3-Point Circle, 3-Point Arc) by input_pointer clicks at sketch points of a sketch in edit; the
edit tools (Split by a click, Join Curves / Construction / Driving-Reference on a selection) on a fixture sketch;
Carbon Copy by a click on the source sketch's line; the sketch tools (Merge, Mirror Sketch, Reorient, Attach) on
selected sketches through their dialogs (input_pointer on the dialog's own buttons); and Sketch Chamfer in its
distance-and-angle mode. The same change is then made over MCP (session_execute) with the op's parameters read
from the GUI result (exact centres, radii, angles), on a twin sketch, and the two sketches must match: geometry
(type, construction, points, radii, order-free, within 1e-6 mm), constraint types, degrees of freedom; and each
GUI tool commits one undo step.

Fixtures over MCP (facade); entering edit, the top orthographic camera and the selection of sub-elements are
fixture set-up on the GUI thread, which also reads the sketches. Picks stay 3 mm or more off both axes and off
other geometry (the stock tools snap onto them within about 1 mm and add the constraint).
Run: python <gui_slot.py> <token> --runtime h --script Test/sketch_native_p24_gui_check.py --json <out>
"""
import math
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import p24_live as L  # noqa: E402

TOL = 1e-6


# ------------------------------------------------------------------ fixture set-up and reading (GUI thread)
def armer(name):
    def arm(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        gdoc = FoamGui.getDocument(doc.Name)
        if gdoc.getInEdit() is not None:
            gdoc.resetEdit()
        gdoc.setEdit(name)
        view = gdoc.ActiveView
        animated = view.isAnimationEnabled()
        view.setAnimationEnabled(False)  # a turn still running moves the camera set below
        view.viewTop()
        view.setAnimationEnabled(animated)
        view.setCameraType("Orthographic")
        view.getCameraNode().height.setValue(60)
        view.getCameraNode().position.setValue(-4, 0, 100)
        return gdoc.getInEdit() is not None
    return arm


def leave(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()
    FoamGui.Selection.clearSelection()


def names(doc):
    return [o.Name for o in doc.Objects]


def read(name):
    """Geometry, constraint types, Driving flags, DoF and placement of sketch *name*."""
    def get(doc):
        from foamcad.cad.sketch_edit import sketch_status
        sk = doc.getObject(name)
        sk.solve()  # DoF of a sketch the GUI did not solve last (the MCP twin) is otherwise stale
        geo = []
        for i, g in enumerate(sk.Geometry):
            t = type(g).__name__
            d = {"t": t, "c": bool(sk.getConstruction(i)), "r": 0.0, "a": None}
            if t == "Point":
                d["p"] = [(g.X, g.Y)]
            elif t == "Circle":
                d["p"], d["r"] = [(g.Center.x, g.Center.y)], g.Radius
            elif t == "ArcOfCircle":
                d["p"] = [(g.Center.x, g.Center.y), (g.StartPoint.x, g.StartPoint.y), (g.EndPoint.x, g.EndPoint.y)]
                d["r"], d["a"] = g.Radius, (g.FirstParameter, g.LastParameter)
            elif hasattr(g, "StartPoint"):
                d["p"] = [(g.StartPoint.x, g.StartPoint.y), (g.EndPoint.x, g.EndPoint.y)]
            else:
                d["p"] = []
            geo.append(d)
        status = sketch_status(sk)
        pl = sk.Placement
        return {"geo": geo, "cons": sorted(c.Type for c in sk.Constraints),
                "driving": [bool(c.Driving) for c in sk.Constraints], "dof": status.get("dof"),
                "state": status.get("state"), "mode": str(sk.MapMode),
                "placement": (tuple(round(v, 9) for v in (pl.Base.x, pl.Base.y, pl.Base.z)),
                              tuple(round(v, 9) for v in pl.Rotation.Q))}
    return get


def _gap(a, b):
    """Largest point/radius difference of two geometries of one type (a line may run either way)."""
    pa, pb = a["p"], b["p"]
    if len(pa) != len(pb):
        return math.inf
    straight = max([math.dist(x, y) for x, y in zip(pa, pb)] or [0.0])
    if a["t"] in ("LineSegment", "BSplineCurve") and len(pa) == 2:
        straight = min(straight, max(math.dist(pa[0], pb[1]), math.dist(pa[1], pb[0])))
    return max(straight, abs(a["r"] - b["r"]))


def compare(g, m):
    """(same, worst gap, detail) of two sketch reads: geometry order-free, constraint types, DoF."""
    kinds = Counter((d["t"], d["c"]) for d in g["geo"])
    if kinds != Counter((d["t"], d["c"]) for d in m["geo"]):
        return False, None, "kinds GUI %s MCP %s" % (dict(kinds), dict(Counter((d["t"], d["c"]) for d in m["geo"])))
    free, worst = list(m["geo"]), 0.0
    for d in g["geo"]:
        best = min((x for x in free if (x["t"], x["c"]) == (d["t"], d["c"])), key=lambda x: _gap(d, x))
        worst = max(worst, _gap(d, best))
        free.remove(best)
    same = worst < TOL and g["cons"] == m["cons"] and g["dof"] == m["dof"]
    return same, worst, "worst %.3g mm; constraints GUI %s MCP %s; dof GUI %s MCP %s" % (
        worst, dict(Counter(g["cons"])), dict(Counter(m["cons"])), g["dof"], m["dof"])


def rounded(read_):
    return [(d["t"], d["c"], [(round(x, 3), round(y, 3)) for x, y in d["p"]], round(d["r"], 3)) for d in read_["geo"]]


def undo_names(doc):
    return list(doc.UndoNames)


def steps_since(live, before):
    """Undo steps added since the undo names *before* were read. The undo stack is capped (100 steps), so a
    count difference reads 0 once it is full; the names shift instead."""
    after = live.gui(undo_names)
    for k in range(len(after) + 1):
        tail = after[k:]
        if tail == before[:len(tail)] and (tail or not before or k == len(after)):
            return k
    return None


# ------------------------------------------------------------------ cases
class Case:
    def __init__(self, live, lane, label):
        self.live, self.lane, self.label = live, lane, label

    def check(self, ok, text, detail=""):
        return self.lane.check(ok, "%s: %s" % (self.label, text), detail)

    def sketches(self, *pairs):
        ok = all(self.live.ex("CAD.SKETCH.CREATE", name=n, plane="XY")[0] for n in pairs)
        return self.check(ok, "fixture sketches %s" % (pairs,))

    def route_diff(self, gui_name, mcp_name, op, params, extra=""):
        live = self.live
        made, reply = live.ex(op, **params)
        g, m = live.gui(read(gui_name)), live.gui(read(mcp_name))
        same, _worst, detail = compare(g, m)
        self.lane.note("%s: GUI %s | MCP %s" % (self.label, rounded(g), rounded(m)))
        self.check(made, "%s commits over MCP" % op, "" if made else str(reply)[:300])
        self.check(made and same, "route_diff: GUI and %s give the same sketch%s" % (op, extra), detail)
        self.check(g["state"] not in ("over",), "the GUI result solves clean", g["state"])
        return g, m


def draw(live, lane, label, action, picks, end_keys=("Escape",), answers=()):
    """Open *action* on the sketch in edit, answer its dialog, click *picks*; returns the undo steps it made."""
    undo0 = live.gui(undo_names)
    out, _err = live.open_tool(action, wait_ms=1200)
    lane.note("%s: ribbon %s -> %s" % (label, action, str(out)[:160]))
    dialog(live, lane, label, answers)
    for x, y in picks:
        live.ptr(action="move", point=[x + 0.5, y + 0.5, 0], wait_ms=150)
        live.ptr(action="move", point=[x, y, 0], wait_ms=150)
        live.ptr(action="click", point=[x, y, 0], wait_ms=600)
    live.shot("%s-drawn" % label.replace(" ", "_"))
    for k in end_keys:
        live.keys(k, wait_ms=600)
    return steps_since(live, undo0)


def draw_case(live, lane, label, action, picks, gname, mname, mcp, near=None, end_keys=("Escape",), answers=(),
              steps_want=1):
    """A draw tool: picks on *gname*, then mcp(read) -> (op, params) on *mname*; near(read) -> (ok, detail)."""
    c = Case(live, lane, label)
    if not c.sketches(gname, mname):
        return
    c.check(live.gui(armer(gname)), "sketch %s is in edit" % gname)
    steps = draw(live, lane, label, action, picks, end_keys, answers)
    g = live.gui(read(gname))
    live.gui(leave)
    if not c.check(bool(g["geo"]), "the picks draw geometry", rounded(g)):
        return
    if steps_want == 1:
        c.check(steps == 1, "one undo step", steps)
    else:
        lane.note("%s: %s undo steps (the stock tool commits each segment; proposed row P24-W4C-002)" % (label, steps))
    if near is not None:
        ok, detail = near(g)
        c.check(ok, "the result lies on the picks (within 0.25 mm, pixel rounding)", detail)
    op, params = mcp(g)
    c.route_diff(gname, mname, op, params)


def P(live, xy):
    return [live.mm(xy[0]), live.mm(xy[1])]


def by_type(g, t, construction=None):
    return [d for d in g["geo"] if d["t"] == t and (construction is None or d["c"] == construction)]


def case_point(live, lane):
    def mcp(g):
        return "CAD.SKETCH.GEOMETRY.CREATE", dict(sketch="PtM", geometry="point", center=P(live, g["geo"][0]["p"][0]))
    draw_case(live, lane, "point", "Sketcher_CreatePoint", [(5, 7)], "PtG", "PtM", mcp,
              near=lambda g: (math.dist(g["geo"][0]["p"][0], (5, 7)) < 0.25, g["geo"][0]["p"]))


def case_slot(live, lane):
    def mcp(g):
        arcs = by_type(g, "ArcOfCircle")
        return "CAD.SKETCH.SLOT", dict(sketch="SlotM", points=[P(live, a["p"][0]) for a in arcs],
                                      radius=live.mm(arcs[0]["r"]))
    picks = [(-14, 4), (4, 13), (-6.3, 11.2)]
    draw_case(live, lane, "slot", "Sketcher_CreateSlot", picks, "SlotG", "SlotM", mcp,
              near=lambda g: (max(min(math.dist(a["p"][0], p) for a in by_type(g, "ArcOfCircle"))
                                  for p in picks[:2]) < 0.25, [a["p"][0] for a in by_type(g, "ArcOfCircle")]))


def case_arc_slot(live, lane):
    def mcp(g):
        arcs = sorted(by_type(g, "ArcOfCircle"), key=lambda a: -a["r"])
        outer, cap = arcs[0], arcs[-1] if len(arcs) == 3 else arcs[1]
        caps = [a for a in arcs if math.dist(a["p"][0], outer["p"][0]) > 1e-6]
        half = caps[0]["r"]
        return "CAD.SKETCH.ARC_SLOT", dict(sketch="ArcSlotM", center=P(live, outer["p"][0]),
                                          radius=live.mm(outer["r"] - half), width=live.mm(2 * half),
                                          start_angle=live.deg(math.degrees(outer["a"][0])),
                                          end_angle=live.deg(math.degrees(outer["a"][1])), ends="round")
    picks = [(-8, -8), (1, -4), (-15, -1), (-2.45, -2.45)]
    draw_case(live, lane, "arc slot", "Sketcher_CreateArcSlot", picks, "ArcSlotG", "ArcSlotM", mcp,
              near=lambda g: (math.dist(sorted(by_type(g, "ArcOfCircle"), key=lambda a: -a["r"])[0]["p"][0],
                                        picks[0]) < 0.25, None))


def case_polygon(live, lane):
    def mcp(g):
        circle = by_type(g, "Circle")[0]
        return "CAD.SKETCH.POLYGON", dict(sketch="PolyM", sides=len(by_type(g, "LineSegment")),
                                         center=P(live, circle["p"][0]),
                                         corner=P(live, by_type(g, "LineSegment")[0]["p"][0]))
    draw_case(live, lane, "polygon", "Sketcher_CreateRegularPolygon", [(-6, -6), (2, -3)], "PolyG", "PolyM", mcp,
              answers=[("item", "OK")],  # the stock command asks for the number of sides first (default 6)
              near=lambda g: (math.dist(by_type(g, "Circle")[0]["p"][0], (-6, -6)) < 0.25
                              and math.dist(by_type(g, "LineSegment")[0]["p"][0], (2, -3)) < 0.25,
                              "%d sides (the dialog keeps the last count)" % len(by_type(g, "LineSegment"))))


def case_oblong(live, lane):
    def mcp(g):
        arcs = by_type(g, "ArcOfCircle")
        r = arcs[0]["r"]
        xs, ys = [a["p"][0][0] for a in arcs], [a["p"][0][1] for a in arcs]
        return "CAD.SKETCH.RECTANGLE", dict(sketch="OblM", points=[P(live, (min(xs) - r, min(ys) - r)),
                                                                  P(live, (max(xs) + r, max(ys) + r))],
                                           corner_radius=live.mm(r))
    draw_case(live, lane, "oblong", "Sketcher_CreateOblong", [(-14, -8), (6, 6), (-12, -6)], "OblG", "OblM", mcp,
              near=lambda g: (len(by_type(g, "ArcOfCircle")) == 4, "%d arcs" % len(by_type(g, "ArcOfCircle"))))


def case_polyline(live, lane):
    def mcp(g):
        lines = by_type(g, "LineSegment")
        return "CAD.SKETCH.POLYLINE", dict(sketch="PlM", points=[P(live, d["p"][0]) for d in lines],
                                          closed=True)
    picks = [(-14, -6), (6, -4), (-2, 8), (-14, -6)]
    draw_case(live, lane, "polyline", "Sketcher_CreatePolyline", picks, "PlG", "PlM", mcp,
              near=lambda g: (len(by_type(g, "LineSegment")) == 3, "%d lines" % len(by_type(g, "LineSegment"))),
              end_keys=("Escape", "Escape"), steps_want=None)


def case_circle3(live, lane):
    def mcp(g):
        c = by_type(g, "Circle")[0]
        cx, cy = c["p"][0]
        pts = [(cx + c["r"] * math.cos(a), cy + c["r"] * math.sin(a)) for a in (0.3, 2.0, 4.0)]
        return "CAD.SKETCH.GEOMETRY.CREATE", dict(sketch="C3M", geometry="circle", through=[P(live, p) for p in pts])
    # picks 4 mm or more off the 10 mm grid lines and the axes: the stock tool snapped (-12, -6) to (-10, -6)
    picks = [(-15, -4), (-5, 5), (5, -5)]
    draw_case(live, lane, "3-point circle", "Sketcher_Create3PointCircle", picks, "C3G", "C3M", mcp,
              near=lambda g: (max(abs(math.dist(by_type(g, "Circle")[0]["p"][0], p) - by_type(g, "Circle")[0]["r"])
                                  for p in picks) < 0.25, None))


def case_arc3(live, lane):
    def mcp(g):
        a = by_type(g, "ArcOfCircle")[0]
        cx, cy = a["p"][0]
        mid = (a["a"][0] + a["a"][1]) / 2
        return "CAD.SKETCH.GEOMETRY.CREATE", dict(
            sketch="A3M", geometry="arc",
            through=[P(live, a["p"][1]), P(live, (cx + a["r"] * math.cos(mid), cy + a["r"] * math.sin(mid))),
                     P(live, a["p"][2])])
    picks = [(-15, -4), (5, -5), (-5, 5)]  # the stock 3-point arc: both ends, then a point on it
    draw_case(live, lane, "3-point arc", "Sketcher_Create3PointArc", picks, "A3G", "A3M", mcp,
              near=lambda g: (max(abs(math.dist(by_type(g, "ArcOfCircle")[0]["p"][0], p)
                                      - by_type(g, "ArcOfCircle")[0]["r"]) for p in picks) < 0.25, None))


# ------------------------------------------------------------------ edit tools on a fixture
def two_lines(live, name, a, b, c):
    """Lines a-b and b-c (not constrained), over MCP."""
    return (live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")[0]
            and live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=P(live, a),
                        end=P(live, b))[0]
            and live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=P(live, b),
                        end=P(live, c))[0])


def case_split(live, lane):
    c = Case(live, lane, "split")
    ok = all(live.ex("CAD.SKETCH.CREATE", name=n, plane="XY")[0]
             and live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=n, geometry="line", start=P(live, (-14, -6)),
                         end=P(live, (10, -6)))[0] for n in ("SplitG", "SplitM"))
    if not c.check(ok, "fixture: a line from (-14,-6) to (10,-6) in SplitG and SplitM"):
        return
    c.check(live.gui(armer("SplitG")), "SplitG is in edit")
    steps = draw(live, lane, "split", "Sketcher_Split", [(3, -6)])
    g = live.gui(read("SplitG"))
    live.gui(leave)
    lines = by_type(g, "LineSegment")
    if not c.check(len(lines) == 2, "the click cuts the line in two", rounded(g)):
        return
    c.check(steps == 1, "one undo step", steps)
    cut = next(p for p in lines[0]["p"] if any(math.dist(p, q) < 1e-9 for q in lines[1]["p"]))
    c.check(math.dist(cut, (3, -6)) < 0.25, "the cut is where the click was", cut)
    c.route_diff("SplitG", "SplitM", "CAD.SKETCH.SPLIT", dict(sketch="SplitM", geometry=0, point=P(live, cut)))


def select_in_edit(live, name, subs):
    def sel(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        for s in subs:
            FoamGui.Selection.addSelection(doc.Name, name, s)
        return [n for x in FoamGui.Selection.getSelectionEx(doc.Name) for n in x.SubElementNames]
    return live.gui(sel)


def selection_case(live, lane, label, action, gname, mname, subs, op, params, fixture):
    """A tool that acts at once on a selection in the sketch in edit."""
    c = Case(live, lane, label)
    if not c.check(fixture(gname) and fixture(mname), "fixture sketches %s and %s" % (gname, mname)):
        return
    c.check(live.gui(armer(gname)), "%s is in edit" % gname)
    picked = select_in_edit(live, gname, subs)
    c.check(sorted(picked) == sorted(subs), "fixture selection %s" % subs, picked)
    undo0 = live.gui(undo_names)
    out, _err = live.open_tool(action, wait_ms=1500)
    lane.note("%s: ribbon %s -> %s" % (label, action, str(out)[:160]))
    live.shot("%s-done" % label.replace(" ", "_"))
    steps = steps_since(live, undo0)
    live.esc_to_idle()
    live.gui(leave)
    c.check(steps == 1, "one undo step", steps)
    return c.route_diff(gname, mname, op, params)


def case_join(live, lane):
    selection_case(live, lane, "join", "Sketcher_JoinCurves", "JoinG", "JoinM", ["Vertex2", "Vertex3"],
                   "CAD.SKETCH.JOIN", dict(sketch="JoinM", geometry=[0, 1]),
                   lambda n: two_lines(live, n, (-14, -6), (-2, -6), (6, 8)))


def case_construction(live, lane):
    got = selection_case(live, lane, "construction", "Sketcher_ToggleConstruction", "ConsG", "ConsM",
                         ["Edge1", "Edge2"], "CAD.SKETCH.CONSTRUCTION", dict(sketch="ConsM", geometry=[0, 1]),
                         lambda n: two_lines(live, n, (-14, -6), (-2, -6), (6, 8)))
    if got:
        lane.check(all(d["c"] for d in got[0]["geo"]), "construction: both lines are construction now (toggle)")


def case_driving(live, lane):
    def fixture(n):
        return (two_lines(live, n, (-14, -6), (-2, -6), (6, 8))
                and live.ex("CAD.SKETCH.CONSTRAINT.ADD", sketch=n, constraint="distance", geometry=0,
                            value=live.mm(12))[0])
    got = selection_case(live, lane, "driving", "Sketcher_ToggleDrivingConstraint", "DrvG", "DrvM",
                         ["Constraint1"], "CAD.SKETCH.CONSTRAINT.DRIVING", dict(sketch="DrvM", constraint=0),
                         fixture)
    if got:
        g, m = got
        lane.check(g["driving"] == m["driving"] == [False], "driving: the dimension is reference on both routes",
                   "GUI %s MCP %s" % (g["driving"], m["driving"]))


def case_carbon_copy(live, lane):
    c = Case(live, lane, "carbon copy")
    ok = two_lines(live, "CcSrc", (-14, 9), (2, 9), (8, 14)) and live.ex(
        "CAD.SKETCH.CONSTRAINT.ADD", sketch="CcSrc", constraint="horizontal", geometry=0)[0]
    if not c.check(ok and c.sketches("CcG", "CcM"), "fixture: source CcSrc (2 lines, Horizontal), CcG, CcM"):
        return
    c.check(live.gui(armer("CcG")), "CcG is in edit")
    steps = draw(live, lane, "carbon copy", "Sketcher_CarbonCopy", [(-6, 9)])
    g = live.gui(read("CcG"))
    live.gui(leave)
    if not c.check(len(g["geo"]) == 2, "a click on the source's line copies its 2 lines", rounded(g)):
        return
    c.check(steps == 1, "one undo step", steps)
    c.route_diff("CcG", "CcM", "CAD.SKETCH.CARBON_COPY", dict(sketch="CcM", source="CcSrc"))


def case_chamfer_angle(live, lane):
    c = Case(live, lane, "chamfer by angle")
    if not c.check(two_lines(live, "ChG", (6, -8), (-10, -8), (-10, 8))
                   and two_lines(live, "ChM", (6, -8), (-10, -8), (-10, 8)), "fixture: a 90 deg corner at (-10,-8)"):
        return
    c.check(live.gui(armer("ChG")), "ChG is in edit")
    undo0 = live.gui(undo_names)
    live.open_tool("FoamCAD_SketchChamfer", wait_ms=1500)
    picked = select_in_edit(live, "ChG", ["Vertex2"])
    lane.note("chamfer: picked %s" % picked)
    live.ptr(action="click", widget="FoamCADSketchChamferByAngle", wait_ms=400)
    for widget, text in (("FoamCADSketchChamferDistance", "2"), ("FoamCADSketchChamferAngle", "30")):
        live.ptr(action="click", widget=widget, wait_ms=300)
        live.keys("End", wait_ms=300)
        live.keys("shift+Home", wait_ms=300)
        live.typ(text, wait_ms=300)
    live.shot("chamfer-angle-set")
    live.keys("Return", wait_ms=2500)
    steps = steps_since(live, undo0)
    live.keys("Escape", wait_ms=800)
    probe, probe_err = live.c.tool("input_probe", widget="FoamCADSketchChamferByAngle")
    closed = bool(probe_err) or not ((probe.get("widget") or {}).get("visible", True))
    steps_esc = steps_since(live, undo0)
    g = live.gui(read("ChG"))
    live.gui(leave)
    c.check(steps == 1, "Enter commits one undo step", steps)
    c.check(steps_esc == steps, "Esc closes without another undo step", steps_esc)
    c.check(closed, "one Esc closes the chamfer dock", str(probe)[:160])
    c.route_diff("ChG", "ChM", "CAD.SKETCH.CHAMFER", dict(sketch="ChM", edges=[0, 1], distance=live.mm(2),
                                                          angle=live.deg(30)))
    lines = by_type(g, "LineSegment")
    want = 2 * math.sin(math.radians(30)) / math.sin(math.radians(120))
    cut = [d for d in lines if math.dist(d["p"][0], d["p"][1]) < 4]
    c.check(len(cut) == 1 and sorted(round(math.dist(p, (-10, -8)), 6) for p in cut[0]["p"])
            == sorted([2.0, round(want, 6)]), "the cut is 2 mm along one side and 2 sin30/sin120 along the other",
            cut)


# ------------------------------------------------------------------ sketch tools through their dialogs
def dialog(live, lane, label, steps):
    """Answer the modal dialog the tool opens: *steps* are ('widget', name) clicks or ('item', text) button clicks.

    Polygon asks only when the double-click time has passed (the click rule, BUG-4737), so the dialog is awaited."""
    end = time.monotonic() + 10
    while steps and not live.ui().get("modal") and time.monotonic() < end:
        time.sleep(0.2)
    for kind, what in steps:
        if kind == "keys":
            out, err = live.keys(what, wait_ms=600)
        else:
            kw = {"widget": what} if kind == "widget" else {"item": what}
            out, err = live.ptr(action="click", wait_ms=800, **kw)
        lane.note("%s: dialog %s %s -> %s" % (label, kind, what, str(out)[:160]))


def sketch_tool(live, lane, label, action, selection, answers):
    """Run sketch-level *action* (no sketch in edit) on *selection*; returns (new objects, undo steps)."""
    live.esc_to_idle()
    live.gui(leave)
    before = set(live.gui(names))
    live.select(*selection)
    time.sleep(1.0)  # the ribbon re-reads its enablement on a timer (worker thread: the GUI keeps running)
    undo0 = live.gui(undo_names)
    out, _err = live.open_tool(action, wait_ms=900)
    lane.note("%s: ribbon %s -> %s" % (label, action, str(out)[:160]))
    for answer in answers:
        dialog(live, lane, label, answer)
    live.shot("%s-done" % label.replace(" ", "_"))
    steps = steps_since(live, undo0)
    return sorted(set(live.gui(names)) - before), steps


def fill(live, name):
    return two_lines(live, name, (-14, -6), (-2, -6), (6, 8)) and live.ex(
        "CAD.SKETCH.CONSTRAINT.ADD", sketch=name, constraint="horizontal", geometry=0)[0]


def case_merge(live, lane):
    c = Case(live, lane, "merge")
    ok = fill(live, "MgA") and live.ex("CAD.SKETCH.CREATE", name="MgB", plane="XY")[0] and live.ex(
        "CAD.SKETCH.GEOMETRY.CREATE", sketch="MgB", geometry="circle", center=P(live, (8, 8)), radius=live.mm(3))[0]
    if not c.check(ok, "fixture: MgA (2 lines, Horizontal), MgB (a circle)"):
        return
    new, steps = sketch_tool(live, lane, "merge", "Sketcher_MergeSketches", ["MgA", "MgB"], [])
    if not c.check(len(new) == 1, "Merge makes one new sketch", new):
        return
    c.check(steps == 1, "one undo step", steps)
    made, _ = live.ex("CAD.SKETCH.MERGE", sketches=["MgA", "MgB"], name="MgM")
    g, m = live.gui(read(new[0])), live.gui(read("MgM"))
    same, _w, detail = compare(g, m)
    c.check(made and same, "route_diff: GUI and CAD.SKETCH.MERGE give the same sketch", detail)


def case_mirror(live, lane):
    c = Case(live, lane, "mirror sketch")
    if not c.check(fill(live, "MiS"), "fixture: MiS (2 lines, Horizontal)"):
        return
    new, steps = sketch_tool(live, lane, "mirror sketch", "Sketcher_MirrorSketch", ["MiS"],
                             [[("widget", "YAxisRadioButton"), ("item", "OK")]])
    if not c.check(len(new) == 1, "Mirror Sketch (Y-axis) makes one new sketch", new):
        return
    lane.note("mirror sketch: undo %s" % (live.gui(lambda doc: (doc.UndoCount, doc.UndoNames[:3],
                                                                   getattr(doc, "HasPendingTransaction", None))),))
    c.check(steps == 1, "one undo step", steps)
    made, _ = live.ex("CAD.SKETCH.MIRROR_SKETCH", sketch="MiS", about="y_axis", name="MiM")
    g, m = live.gui(read(new[0])), live.gui(read("MiM"))
    same, _w, detail = compare(g, m)
    c.check(made and same, "route_diff: GUI and CAD.SKETCH.MIRROR_SKETCH give the same sketch", detail)


def case_reorient(live, lane):
    c = Case(live, lane, "reorient")
    if not c.check(fill(live, "RoG") and fill(live, "RoM"), "fixture: RoG and RoM"):
        return
    live.esc_to_idle()
    live.gui(leave)
    live.select("RoG")
    undo0 = live.gui(undo_names)
    live.open_tool("Sketcher_ReorientSketch", wait_ms=900)
    dialog(live, lane, "reorient", [("widget", "XZ_radioButton"), ("widget", "Reverse_checkBox"),
                                    ("widget", "Offset_doubleSpinBox")])
    # select the whole text by keys, after the focus-in has settled (a ctrl+a 150 ms after the click was lost once
    # and "4 mm" landed before the old "0", giving 40 mm)
    live.keys("End", wait_ms=300)
    live.keys("shift+Home", wait_ms=300)
    live.typ("4 mm", wait_ms=300)
    probe = live.c.tool("input_probe", widget="Offset_doubleSpinBox")[0]
    lane.note("reorient: offset field reads %s" % str((probe.get("widget") or {}).get("text"))[:60])
    dialog(live, lane, "reorient", [("item", "OK")])
    steps = steps_since(live, undo0)
    c.check(steps == 1, "one undo step", steps)
    made, _ = live.ex("CAD.SKETCH.REORIENT", sketch="RoM", plane="XZ", reverse=True, offset=live.mm(4))
    g, m = live.gui(read("RoG")), live.gui(read("RoM"))
    c.check(made and g["placement"][0] == m["placement"][0] and
            max(abs(a - b) for a, b in zip(g["placement"][1], m["placement"][1])) < 1e-9,
            "route_diff: GUI and CAD.SKETCH.REORIENT give the same placement",
            "GUI %s MCP %s" % (g["placement"], m["placement"]))


def case_attach(live, lane):
    c = Case(live, lane, "attach")
    ok = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="AtBox", length=live.mm(20), width=live.mm(20),
                 height=live.mm(10))[0]
    # the stock command lists every other sketch by label: AAttG sorts first, so OK picks it
    if not c.check(ok and c.sketches("AAttG", "ZAttM"), "fixture: AtBox, sketches AAttG and ZAttM"):
        return
    # first dialog: the sketch (AAttG is the first label: this case runs first); second: the mode, which opens on
    # the sketch's current one (Deactivated), so the suggested mode is picked from the list as a person does
    _new, steps = sketch_tool(live, lane, "attach", "Sketcher_MapSketch", ["AtBox.Face6"],
                              [[("item", "OK")], [("keys", "alt+Down"), ("item", "Plane face (suggested)"),
                                                  ("item", "OK")]])
    c.check(steps == 1, "one undo step", steps)
    made, _ = live.ex("CAD.SKETCH.ATTACH", sketch="ZAttM", support=["AtBox.Face6"])
    g, m = live.gui(read("AAttG")), live.gui(read("ZAttM"))
    c.check(made and g["mode"] == m["mode"] and g["placement"] == m["placement"],
            "route_diff: GUI and CAD.SKETCH.ATTACH give the same mode and placement",
            "GUI %s %s MCP %s %s" % (g["mode"], g["placement"], m["mode"], m["placement"]))


CASES = (case_attach, case_point, case_slot, case_arc_slot, case_polygon, case_oblong, case_polyline, case_circle3, case_arc3,
         case_split, case_join, case_construction, case_driving, case_carbon_copy, case_chamfer_angle,
         case_merge, case_mirror, case_reorient)


def scenario(live, lane):
    for fn in CASES:
        try:
            fn(live, lane)
        except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the others still run
            lane.check(False, "%s ran to its end" % fn.__name__, "%s: %s" % (type(exc).__name__, exc))
            live.esc_to_idle()
            live.gui(leave)


L.run(scenario, "sketch_native_p24_gui_check", timeout=840)
