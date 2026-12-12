# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-I, BUG-2946: do the Angle, Special, Dimension and Working Plane snaps change anything?

The 23A recheck hovered fixtures where these snaps have nothing to act on (a circle's face, a plain box) and saw the
same snap point on and off. Each snap acts only on its own kind of target, so each is tried on one:
* Angle: the circular edge of a cylinder, a few pixels from its 45 degree point -> on: the 45 degree point;
* Special: a straight BIM wall, next to the end of its baseline -> on: the baseline end (the wall's axis);
* Working Plane: the top corner of a 20 mm box (z = 20) with the XY working plane -> on: the corner at z = 0;
* Dimension: a Draft line's second point over the box corner -> on: the two dimension trackers show
  (it draws distances, it moves no point, by design).
Each case runs with the snap off and on, set from Drafting > Snap Lock's menu (input_pointer); the Line tool is
opened from the ribbon and the pointer moved with input_pointer. The snapper's point and trackers are read on the GUI
thread.

Fixtures over MCP (facade): a cylinder, a box, a 50 mm wall on a sketched line. The camera is fixture set-up on the GUI thread.
Run: python <gui_slot.py> <token> --runtime j --script Test/draft_snaps_2946_p24_gui_check.py --json <out>
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

SNAP_LOCK = "FoamCADRibbon_Draft_Snap_Lock"
LABELS = {"Angle": "Angle Snap", "Special": "Special Snap", "WorkingPlane": "Working Plane Snap",
          "Dimensions": "Dimension Snap"}


def camera(cx, cy, height):
    def go(_doc):
        import FoamGui
        view = FoamGui.ActiveDocument.ActiveView
        animated = view.isAnimationEnabled()
        view.setAnimationEnabled(False)  # a turn still running moves the camera set below
        view.viewTop()
        view.setAnimationEnabled(animated)
        view.setCameraType("Orthographic")
        view.getCameraNode().height.setValue(height)
        view.getCameraNode().position.setValue(cx, cy, 10000)
        return True
    return go


def snapper_state(_doc):
    import FoamGui
    s = FoamGui.Snapper
    p = getattr(s, "spoint", None)  # set by the first snap() only
    dims = [bool(getattr(d, "Visible", False)) for d in (getattr(s, "dim1", None), getattr(s, "dim2", None))
            if d is not None]
    return {"point": None if p is None else [round(p.x, 3), round(p.y, 3), round(p.z, 3)],
            "active": list(s.active_snaps), "dims": dims}


def wall_base(doc):
    walls = [o for o in doc.Objects if getattr(o, "IfcType", "") == "Wall" or o.Name.startswith("Wall")]
    return [(o.Name, getattr(getattr(o, "Base", None), "Name", None)) for o in walls]


def snap_on(live, snap, on):
    """Set *snap* through Snap Lock's menu; returns whether it is now *on*."""
    for _ in range(2):
        if (snap in live.gui(snapper_state)["active"]) is on:
            return True
        live.esc_to_idle(limit=3)
        live.tab(live.ribbon["Draft_Snap_Lock"][0])
        live.pick(SNAP_LOCK, LABELS[snap])
    return (snap in live.gui(snapper_state)["active"]) is on


def hover(live, points):
    for p in points:
        live.ptr(action="move", point=list(p), wait_ms=200)
    return live.gui(snapper_state)


def close(a, b, tol=0.01):
    return a is not None and all(abs(x - y) <= tol for x, y in zip(a, b))


def scenario(live, lane):
    mm = live.mm
    live.esc_to_idle()
    ok = all([
        live.ex("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(10), height=mm(5))[0],
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Blk", length=mm(20), width=mm(20), height=mm(20),
                position=[mm(100), mm(0), mm(0)])[0],
        # Special acts on a wall's base line, so the wall follows a sketched line (a start/end wall has no base)
        live.ex("CAD.SKETCH.CREATE", name="WallLine", plane="XY")[0],
        live.ex("CAD.SKETCH.POLYLINE", sketch="WallLine", points=[[mm(0), mm(1000)], [mm(2000), mm(1000)]])[0],
        live.ex("CAD.BIM.WALL", base="WallLine", thickness=mm(200), height=mm(50))[0],  # low: the base end wins
    ])
    if not lane.check(ok, "fixtures: cylinder, box, wall"):
        return
    initial = live.gui(snapper_state)["active"]
    lane.note("wall base: %s" % live.gui(wall_base))
    corner45 = [10 * math.sin(math.radians(45)), 10 * math.cos(math.radians(45))]
    cases = (
        # snap, camera (cx, cy, height), approach points, target check
        ("Angle", (0, 0, 40),
         # just outside the circle, so the edge (not the top face) is under the cursor
         [(corner45[0] * 1.03 + 0.3, corner45[1] * 1.03 - 0.3, 5),
          (corner45[0] * 1.01 + 0.05, corner45[1] * 1.01 - 0.05, 5)],
         lambda st: close(st["point"][:2] if st["point"] else None, corner45)),
        ("Special", (0, 1000, 1200),
         [(12, 1006, 50), (4, 1003, 50)],
         lambda st: close(st["point"][:2] if st["point"] else None, [0, 1000], tol=0.5)),
        ("WorkingPlane", (110, 10, 60),
         [(119.0, 19.0, 20), (119.8, 19.8, 20)],
         lambda st: close(st["point"], [120, 20, 0])),
    )
    for snap, cam, approach, hit in cases:
        live.gui(camera(*cam))
        seen = {}
        for on in (False, True):
            if not lane.check(snap_on(live, snap, on), "%s snap set %s from the ribbon" % (snap, "on" if on else
                                                                                         "off")):
                continue
            live.gui(camera(*cam))
            live.open_tool("Draft_Line", wait_ms=1000)
            st = hover(live, approach)
            seen[on] = st["point"]
            lane.note("%s %s: snap point %s" % (snap, "on" if on else "off", st["point"]))
            lane.check(hit(st) is on, "%s snap %s: the point %s the %s target" % (
                snap, "on" if on else "off", "is" if on else "is not", snap), st["point"])
            live.esc_to_idle(limit=4)
        lane.check(seen.get(True) != seen.get(False), "%s: on and off give different snap points" % snap, seen)

    # Dimension: distances shown while the second point snaps, no point moved
    live.gui(camera(110, 10, 60))
    dims = {}
    for on in (False, True):
        if not lane.check(snap_on(live, "Dimensions", on), "Dimension snap set %s" % ("on" if on else "off")):
            continue
        live.gui(camera(110, 10, 60))
        live.open_tool("Draft_Line", wait_ms=1000)
        live.ptr(action="click", point=[95, -5, 0], wait_ms=400)
        st = hover(live, [(118.0, 18.0, 20), (119.8, 19.8, 20)])
        dims[on] = st["dims"]
        lane.note("Dimensions %s: trackers %s point %s" % ("on" if on else "off", st["dims"], st["point"]))
        lane.check(any(st["dims"]) is on, "Dimension snap %s: the dimension trackers %s" % (
            "on" if on else "off", "show" if on else "do not show"), st["dims"])
        live.esc_to_idle(limit=4)
    for snap in LABELS:  # leave the profile as it was
        snap_on(live, snap, snap in initial)
    live.shot("draft-snaps")


L.run(scenario, "draft_snaps_2946", timeout=700)
