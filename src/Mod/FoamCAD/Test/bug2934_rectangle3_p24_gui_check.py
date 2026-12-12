# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-L, BUG-2934: 3-Point Rectangle and Center 3-Point Rectangle draw a true rectangle (live).

23A A4-sketchdraft (evidence Rect3_p3_4, FoamCAD_SketchRectangle3Center_a): the stock ThreePoints and CenterAnd3Points
methods of the rectangle tool draw a parallelogram through the third pick, so the GUI result differs from
CAD.SKETCH.RECTANGLE (three_point: the third pick sets only the width, perpendicular to the first side;
centre_three_point: the second corner on the circle through the first, towards the third pick): 3-Point gave
x=-16 instead of -14, Centre 3-Point was 2.77 mm off. Fixed by the core patch
W1/L/PATCH-core-sketcher-rectangle-bug2934.diff (DrawSketchHandlerRectangle.h), so this check fails until the lead
builds it.

Fixture over MCP (facade): sketches on XY. Entering edit and a top orthographic camera are fixture set-up on the GUI
thread; geometry and constraints are read on the GUI thread. The tool is opened from the ribbon (Sketch tab), the
picks are input_pointer clicks at sketch points (pixel rounding: up to 0.1 mm, so corners are compared within
0.25 mm; the defect is about 2 mm or more). The same picks go to CAD.SKETCH.RECTANGLE over MCP on a second sketch.
Run: python <gui_slot.py> <token> --runtime c --script Test/bug2934_rectangle3_p24_gui_check.py --json <out>
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import p24_live as L  # noqa: E402

from foamcad.cad.sketch_transform import rectangle_corners  # noqa: E402

TOL = 0.25
CASES = (  # label, ribbon action, CAD.SKETCH.RECTANGLE mode, picks (sketch mm), GUI sketch, MCP sketch
    ("3-point", "FoamCAD_SketchRectangle3", "three_point", ((-14, -6), (6, -6), (4, 6)), "R3G", "R3M"),
    # picks stay >= 3 mm off both axes: within ~1 mm the cursor snaps onto the axis (stock SnapManager; a third pick at
    # (-1, 7) became (0, 7) and the width 5.41 instead of 5.86 mm)
    ("3-point turned", "FoamCAD_SketchRectangle3", "three_point", ((-14, -6), (4, 3), (-3, 7)), "R3TG", "R3TM"),
    ("centre 3-point", "FoamCAD_SketchRectangle3Center", "centre_three_point", ((-4, -4), (6, 4), (-4, 6)),
     "RCG", "RCM"),
)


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


def read(name):
    """(corners of the rectangle's lines in order, constraint types) of sketch *name*."""
    def get(doc):
        sk = doc.getObject(name)
        lines = [g for i, g in enumerate(sk.Geometry)
                 if type(g).__name__ == "LineSegment" and not sk.getConstruction(i)]
        return ([(g.StartPoint.x, g.StartPoint.y, g.EndPoint.x, g.EndPoint.y) for g in lines],
                sorted({c.Type for c in sk.Constraints}))
    return get


def square_corners(lines):
    """Every corner is a right angle (|cos| < 1e-6 between consecutive lines)."""
    worst = 0.0
    for i in range(len(lines)):
        a, b = lines[i], lines[(i + 1) % len(lines)]
        ua, ub = (a[2] - a[0], a[3] - a[1]), (b[2] - b[0], b[3] - b[1])
        la, lb = math.hypot(*ua), math.hypot(*ub)
        if la < 1e-9 or lb < 1e-9:
            return False, None
        worst = max(worst, abs((ua[0] * ub[0] + ua[1] * ub[1]) / (la * lb)))
    return worst < 1e-6, worst


def match(got, want):
    """Largest distance from a wanted corner to the nearest drawn corner."""
    if not got:
        return None
    return max(min(math.dist(w, g) for g in got) for w in want)


def case(live, lane, label, action, mode, picks, gui_name, mcp_name):
    mm = live.mm
    ok = live.ex("CAD.SKETCH.CREATE", name=gui_name, plane="XY")[0] and \
        live.ex("CAD.SKETCH.CREATE", name=mcp_name, plane="XY")[0]
    if not lane.check(ok, "%s: fixture sketches %s and %s" % (label, gui_name, mcp_name)):
        return
    want = rectangle_corners(mode, [tuple(map(float, p)) for p in picks])
    lane.check(live.gui(armer(gui_name)), "%s: sketch %s is in edit" % (label, gui_name))
    undo0 = live.undo()
    out, err = live.open_tool(action, wait_ms=1200)
    lane.note("%s: ribbon %s -> %s" % (label, action, str(out)[:160]))
    for x, y in picks:
        live.ptr(action="move", point=[x + 0.5, y + 0.5, 0], wait_ms=150)
        live.ptr(action="move", point=[x, y, 0], wait_ms=150)
        live.ptr(action="click", point=[x, y, 0], wait_ms=600)
    live.shot("%s-drawn" % label.replace(" ", "_"))
    live.keys("Escape", wait_ms=600)  # the rectangle tool stays armed: one Esc disarms it, the sketch stays open
    undo1 = live.undo()
    lines, types = live.gui(read(gui_name))
    got = [(ln[0], ln[1]) for ln in lines]
    lane.note("%s: GUI corners %s constraints %s; wanted %s" % (
        label, [(round(a, 4), round(b, 4)) for a, b in got], types, [(round(a, 4), round(b, 4)) for a, b in want]))
    if not lane.check(len(lines) == 4, "%s: the picks draw four lines" % label, "%d lines" % len(lines)):
        live.gui(leave)
        return
    square, worst = square_corners(lines)
    lane.check(square, "%s: every corner is a right angle (a rectangle, not a parallelogram)" % label,
               "worst |cos| %s" % worst)
    off = match(got, want)
    lane.check(off is not None and off < TOL,
               "%s: the corners are the rectangle CAD.SKETCH.RECTANGLE %s makes from the picks" % (label, mode),
               "largest corner offset %.4f mm" % off)
    lane.check("Perpendicular" in types or {"Horizontal", "Vertical"} <= set(types),
               "%s: the rectangle is held square by constraints (Perpendicular, or Horizontal + Vertical)" % label,
               str(types))
    lane.check(undo1 == (undo0 or 0) + 1, "%s: one undo step (%s -> %s)" % (label, undo0, undo1))
    live.gui(leave)
    made, reply = live.ex("CAD.SKETCH.RECTANGLE", sketch=mcp_name, mode=mode,
                          points=[[mm(x), mm(y)] for x, y in picks])
    m_lines, m_types = live.gui(read(mcp_name))
    m_got = [(ln[0], ln[1]) for ln in m_lines]
    off2 = match(got, m_got) if m_got else None
    lane.check(made and off2 is not None and off2 < TOL,
               "%s: GUI and MCP (CAD.SKETCH.RECTANGLE) draw the same rectangle" % label,
               "largest corner offset %s mm; MCP corners %s" % (
                   None if off2 is None else round(off2, 4), [(round(a, 4), round(b, 4)) for a, b in m_got]))
    lane.check(("Perpendicular" in types) == ("Perpendicular" in m_types),
               "%s: GUI and MCP agree on the Perpendicular constraint" % label, "GUI %s MCP %s" % (types, m_types))


def scenario(live, lane):
    for args in CASES:
        try:
            case(live, lane, *args)
        except Exception as exc:  # noqa: BLE001 - one case's crash is its failure, the others still run
            lane.check(False, "%s ran to its end" % args[0], "%s: %s" % (type(exc).__name__, exc))
            live.esc_to_idle()
            live.gui(leave)


L.run(scenario, "bug2934_rectangle3_p24_gui_check")
