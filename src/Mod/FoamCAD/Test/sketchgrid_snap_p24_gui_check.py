# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-I, BUG-2884 / BUG-2885: sketch grid snap at a constant screen radius, with a cursor cue.

BUG-2884: the capture distance was a fifth of a grid cell in model units, so on screen it grew and shrank with the
zoom (4 px at 1.8 px/mm, 12 px at 6.1 px/mm on a 10 mm grid). The fix captures within 8 screen pixels per axis at
every zoom. The check places points with the stock Point tool (opened from the ribbon, clicked with
input_pointer) at d px off a grid node on both axes, at two zooms 3.3x apart: d = 4 and 6 px are captured (the
point lands on the node), d = 11 and 15 px are not, at both zooms.
BUG-2885: there was no cue that the cursor is held by a grid crossing. The fix appends the grid snap mark to the
cursor (16 px wider per mark); the check reads the 3D view's cursor at a node and at a cell centre.

Fixture over MCP (facade): a sketch on XY with ShowGrid on, GridAuto off, GridSize 10 mm (CAD.DISPLAY.SET).
Entering edit, the camera and the snap preferences are fixture set-up on the GUI thread; geometry, the view scale
and the cursor are read on the GUI thread.
Needs the SnapManager / DrawSketchHandler core change (patches/01-sketch-grid-snap-pixel-radius-and-cue.diff)
in the build; without it this check fails by design.
Run: python <gui_slot.py> <token> --runtime j --script Test/sketchgrid_snap_p24_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

SNAP = "User parameter:BaseApp/Preferences/Mod/Sketcher/Snap"
RADIUS_PX = 8
CAPTURED = (4, 6)
FREE = (11, 15)
#: camera height (mm) -> grid nodes used there (one per trial, apart from each other and off the sketch axes)
ZOOMS = ((60, ((10, 10), (20, 10), (10, 20), (20, 20))),
         (200, ((30, 30), (50, 30), (30, 50), (50, 50))))


def arm(name, height):
    def go(doc):
        import FoamApp
        import FoamGui
        group = FoamApp.ParamGet(SNAP)
        group.SetBool("Snap", True)
        group.SetBool("SnapToGrid", True)
        group.SetBool("SnapToObjects", True)
        FoamGui.Selection.clearSelection()
        gdoc = FoamGui.getDocument(doc.Name)
        if gdoc.getInEdit() is None:
            gdoc.setEdit(name)
        view = gdoc.ActiveView
        animated = view.isAnimationEnabled()
        view.setAnimationEnabled(False)  # a turn still running moves the camera set below
        view.viewTop()
        view.setAnimationEnabled(animated)
        view.setCameraType("Orthographic")
        view.getCameraNode().height.setValue(height)
        view.getCameraNode().position.setValue(0, 0, 100)
        a = view.getPointOnViewport(FoamApp.Vector(0, 0, 0))
        b = view.getPointOnViewport(FoamApp.Vector(10, 0, 0))
        px_per_mm = abs(b[0] - a[0]) / 10.0
        from PySide6 import QtWidgets
        ratio = QtWidgets.QApplication.instance().devicePixelRatio()
        return {"edit": gdoc.getInEdit() is not None, "px_per_mm": px_per_mm, "dpr": ratio}
    return go


def grid_is_fixed(doc):
    vobj = doc.getObject("GS").ViewObject
    return (vobj.ShowGrid, vobj.GridAuto, round(float(vobj.GridSize.Value), 6)) == (True, False, 10.0)



def points(name):
    def read(doc):
        sketch = doc.getObject(name)
        return [(round(g.X, 6), round(g.Y, 6)) for g in sketch.Geometry if type(g).__name__ == "Point"]
    return read


def cursor_width(_doc):
    """The widest cursor pixmap on the active 3D view's widgets (logical px), or 0 for a shape cursor."""
    import FoamGui
    from PySide6 import QtWidgets
    mdi = FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea).activeSubWindow()
    widest = 0
    for widget in [mdi] + mdi.findChildren(QtWidgets.QWidget):
        pixmap = widget.cursor().pixmap()
        if not pixmap.isNull():
            widest = max(widest, round(pixmap.width() / pixmap.devicePixelRatio()))
    return widest


def leave(doc):
    import FoamGui
    gdoc = FoamGui.getDocument(doc.Name)
    if gdoc.getInEdit() is not None:
        gdoc.resetEdit()


def scenario(live, lane):
    live.esc_to_idle()
    if not lane.check(live.ex("CAD.SKETCH.CREATE", name="GS", plane="XY")[0], "fixture GS"):
        return
    ok, reply = live.ex("CAD.DISPLAY.SET", objects=["GS"],
                        properties={"ShowGrid": True, "GridAuto": False, "GridSize": live.mm(10)})
    if not lane.check(ok and live.gui(grid_is_fixed), "fixture: a fixed 10 mm grid on GS (CAD.DISPLAY.SET)",
                      str(reply)[:300]):
        return
    scales = []
    for height, nodes in ZOOMS:
        scale = live.gui(arm("GS", height))
        scales.append(scale["px_per_mm"])
        lane.note("camera height %s mm: %.3f px/mm, device pixel ratio %s" % (height, scale["px_per_mm"],
                                                                              scale["dpr"]))
        live.open_tool("Sketcher_CreatePoint", wait_ms=1000)
        live.gui(lambda _doc: __import__("Gui.ribbon", fromlist=["x"])._launch("Sketcher_CreatePoint", True))
        time.sleep(1.0)  # OD-1 (owner 2026-12-19): as a double click starts it, for one point after another
        for (nx, ny), d in zip(nodes, CAPTURED + FREE):
            off = d / scale["px_per_mm"]
            at = [nx + off, ny + off, 0]
            before = live.gui(points("GS"))
            live.ptr(action="move", point=[at[0] + 0.3 * off, at[1] + 0.3 * off, 0], wait_ms=100)
            live.ptr(action="move", point=at, wait_ms=150)
            live.ptr(action="click", point=at, wait_ms=500)
            made = [p for p in live.gui(points("GS")) if p not in before]
            if not lane.check(len(made) == 1, "zoom %.1f px/mm, %d px off (%s, %s): one point placed"
                              % (scale["px_per_mm"], d, nx, ny), made):
                continue
            on_node = made[0] == (float(nx), float(ny))
            want = d < RADIUS_PX
            lane.check(on_node is want, "zoom %.1f px/mm: a click %d px off a node %s" % (
                scale["px_per_mm"], d, "lands on the node" if want else "stays where it was clicked"),
                "placed at %s, node (%s, %s)" % (made[0], nx, ny))
        if height == ZOOMS[0][0]:
            # BUG-2885: the cursor carries the grid mark at a node, not in the middle of a cell
            live.ptr(action="move", point=[-14.6, 14.6, 0], wait_ms=200)
            live.ptr(action="move", point=[-15, 15, 0], wait_ms=400)
            plain = live.gui(cursor_width)
            live.ptr(action="move", point=[-19.7, 10.3, 0], wait_ms=200)
            live.ptr(action="move", point=[-20, 10, 0], wait_ms=400)
            at_node = live.gui(cursor_width)
            live.shot("cursor-at-node")
            lane.note("cursor width: cell centre %s px, node %s px" % (plain, at_node))
            lane.check(plain > 0 and at_node >= plain + 16,
                       "the cursor shows the grid mark at a grid node (%s px vs %s px in a cell)" % (at_node, plain))
        live.esc_to_idle(limit=3)
    lane.check(len(scales) == 2 and scales[0] > 3 * scales[1], "the two zooms are more than 3x apart", scales)
    live.gui(leave)


L.run(scenario, "sketchgrid_snap", timeout=600)
