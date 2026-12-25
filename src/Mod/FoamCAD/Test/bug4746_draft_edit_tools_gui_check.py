# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, PLAN-037 lane d3: the Drafting edit tools do what was picked and set.

- BUG-4746: Stretch of an upright wire (XZ) moves only the picked top points, one undo step.
- BUG-4790: Fillet and Path Array put their result on the Draft tray's current layer.
- BUG-4791: Path Array follows only the picked edges of the path, not the whole body.
- BUG-4805: Path Link Array opens the card with "Link array" on and makes links.
- BUG-4754: Clone keeps the source's colour; an Array made with links draws all its copies.
- BUG-4889: Downgrade gives the pieces the colour and lines of their source.
- BUG-4888: a wire moved whole has every point right after Undo and Redo.
Run: Distribution/gui_evidence.py --script Test/bug4746_draft_edit_tools_gui_check.py --json <out>
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

NAME = "bug4746_draft_edit_tools_gui_check"
RED = (0.8, 0.1, 0.1)


def fresh(live, view="viewTop", height=70, at=(15, 10, 100)):
    live.esc_to_idle()

    def empty(doc):
        import FoamGui
        import WorkingPlane
        for name in [o.Name for o in doc.Objects]:
            if doc.getObject(name) is not None:
                doc.removeObject(name)
        FoamGui.draftToolBar.setAutoGroup(None)
        v = FoamGui.ActiveDocument.ActiveView
        v.setAnimationEnabled(False)
        getattr(v, view)()
        v.setCameraType("Orthographic")
        v.getCameraNode().height.setValue(height)
        v.getCameraNode().position.setValue(*at)
        plane = WorkingPlane.get_working_plane()
        plane.set_to_front() if view == "viewFront" else plane.set_to_top()
        if FoamGui.Snapper.isEnabled("Lock"):
            FoamGui.runCommand("Draft_Snap_Lock")
    live.gui(empty)


def objects(doc):
    return [o.Name for o in doc.Objects]


def running(_doc):
    import FoamApp
    return getattr(getattr(FoamApp, "activeDraftCommand", None), "featureName", None)


def new_since(live, before, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        new = [n for n in live.gui(objects) if n not in before]
        if new:
            time.sleep(0.8)
            return [n for n in live.gui(objects) if n not in before]
        time.sleep(0.3)
    return []


def current_layer(doc):
    """A Draft layer, made the tray's current one (its Autogroup button)."""
    import Draft
    import FoamGui
    layer = Draft.make_layer("Current")
    doc.recompute()
    FoamGui.draftToolBar.setAutoGroup(layer.Name)
    return layer.Name


def on_layer(layer, name):
    return lambda doc: doc.getObject(name) in doc.getObject(layer).Group


def drawn_box(name):
    """What the view draws of the object: its scene node's bounding box, or None when it draws nothing."""
    def read(doc):
        import FoamGui
        from pivy import coin
        view = FoamGui.ActiveDocument.ActiveView
        action = coin.SoGetBoundingBoxAction(view.getViewer().getSoRenderManager().getViewportRegion())
        action.apply(doc.getObject(name).ViewObject.RootNode)
        box = action.getBoundingBox()
        if box.isEmpty():
            return None
        return [round(c, 2) for c in (*box.getMin().getValue(), *box.getMax().getValue())]
    return read


def stretch(live, lane):
    fresh(live, "viewFront", 60, (15, -100, 10))

    def wire(doc):
        import Draft
        from FoamApp import Vector as V
        w = Draft.make_wire([V(0, 0, 0), V(10, 0, 0), V(10, 0, 20), V(0, 0, 20)], closed=False, face=False)
        doc.recompute()
        return w.Name
    name = live.gui(wire)
    points = lambda d: [tuple(round(c, 3) for c in d.getObject(name).Placement.multVec(p))  # noqa: E731
                        for p in d.getObject(name).Points]
    start = live.gui(points)
    live.select(name)
    undo = live.undo()
    live.open_tool("Draft_Stretch", wait_ms=900)
    lane.check(live.gui(running) == "Stretch", "Stretch: starts", live.gui(running))
    for p in ([-4, 0, 16], [14, 0, 24], [20, 0, 10], [20, 0, 15]):  # the rectangle, then 5 mm up
        live.ptr(action="move", point=p, wait_ms=150)
        live.ptr(action="click", point=p, wait_ms=500)
    end = time.monotonic() + 15
    while live.gui(points) == start and time.monotonic() < end:
        time.sleep(0.3)
    time.sleep(0.5)
    now = live.gui(points)
    live.shot("stretch")
    lift = [round(b[2] - a[2], 1) for a, b in zip(start, now)]
    lane.check(lift[:2] == [0, 0], "BUG-4746: the two bottom points stay", [start, now])
    lane.check(abs(lift[2] - 5) < 0.6 and lift[2] == lift[3], "BUG-4746: the two picked top points move up", lift)
    lane.check(live.undo() == undo + 1, "Stretch: one undo step", [undo, live.undo()])
    live.esc_to_idle()
    live.gui(lambda d: d.undo())
    time.sleep(0.4)
    lane.check(live.gui(points) == start, "Stretch: one Undo puts the points back", live.gui(points))


def fillet(live, lane):
    fresh(live)

    def lines(doc):
        import Draft
        from FoamApp import Vector as V
        a, b = Draft.make_line(V(0, 0, 0), V(20, 0, 0)), Draft.make_line(V(20, 0, 0), V(20, 20, 0))
        doc.recompute()
        return a.Name, b.Name
    a, b = live.gui(lines)
    layer = live.gui(current_layer)
    live.select(a + ".Edge1", b + ".Edge1")
    before = live.gui(objects)
    live.open_tool("Draft_Fillet")
    live.commit("Done", wait_ms=2500)
    new = new_since(live, before)
    if lane.check(len(new) == 1, "Fillet: one object made", new):
        lane.check(live.gui(on_layer(layer, new[0])), "BUG-4790: the fillet is on the current layer")
        provider = live.gui(lambda d: type(d.getObject(new[0]).ViewObject.Proxy).__name__)
        lane.check(provider == "ViewProviderFillet", "BUG-4754: the fillet has Draft's own view provider", provider)
    live.esc_to_idle()


def path_fixture(doc):
    """A small base and a 30 x 20 x 10 box; the names of two box edges that meet: along x and along y at z = 0."""
    base = doc.addObject("Part::Box", "Base")
    base.Length = base.Width = base.Height = 1
    body = doc.addObject("Part::Box", "Body")
    body.Length, body.Width, body.Height = 30, 20, 10
    doc.recompute()
    wanted = {((0, 0, 0), (30, 0, 0)): None, ((30, 0, 0), (30, 20, 0)): None}
    for i, edge in enumerate(body.Shape.Edges, 1):
        ends = tuple(sorted(tuple(round(c) for c in v.Point) for v in edge.Vertexes))
        if ends in wanted:
            wanted[ends] = "Body.Edge%d" % i
    return list(wanted.values())


def path_array(live, lane):
    for action in ("Draft_PathArray", "Draft_PathLinkArray"):
        fresh(live)
        edges = live.gui(path_fixture)
        layer = live.gui(current_layer)
        live.select("Base", *edges)
        before = live.gui(objects)
        if action == "Draft_PathArray":
            live.open_tool(action)
        else:  # on no ribbon tab: the stock Draft menu runs it
            live.gui(lambda _d: __import__("FoamGui").runCommand("Draft_PathLinkArray"))
            time.sleep(1.2)
        links = action == "Draft_PathLinkArray"
        field = live.field("link") or {}
        lane.check(bool(field.get("value")) == links, "BUG-4805: %s opens with Link array %s"
                   % (action, "on" if links else "off"), field.get("value"))
        live.commit("Done", wait_ms=2500)
        new = new_since(live, before)
        if not lane.check(len(new) == 1, "%s: one object made" % action, new):
            continue
        name = new[0]
        lane.check(live.gui(on_layer(layer, name)), "BUG-4790: %s is on the current layer" % action)
        got = live.gui(lambda d: ([round(c, 2) for p in d.getObject(name).PlacementList for c in p.Base],
                                  [list(s) for _o, s in d.getObject(name).PathSubelements]))
        spots = [tuple(got[0][i:i + 3]) for i in range(0, len(got[0]), 3)]
        lane.check(sorted(e for s in got[1] for e in s) == sorted(e.split(".")[1] for e in edges),
                   "BUG-4791: %s keeps the two picked edges" % action, got[1])
        lane.check(len(spots) == 4 and all(z == 0 and (y == 0 or x == 30) for x, y, z in spots)
                   and {spots[0], spots[-1]} == {(0, 0, 0), (30, 20, 0)},
                   "BUG-4791: %s: the copies run along the two picked edges" % action, spots)
        linked = live.gui(lambda d: d.getObject(name).hasExtension("App::LinkExtensionPython"))
        lane.check(bool(linked) == links, "BUG-4805: %s makes %s" % (action, "links" if links else "one shape"), linked)
        box = live.gui(drawn_box(name))
        lane.check(box is not None and box[3] - box[0] > 29 and box[4] - box[1] > 19,
                   "BUG-4754: %s: every copy is drawn" % action, box)
        live.shot(action)
        live.esc_to_idle()
        live.gui(lambda d: d.undo())
        time.sleep(0.5)
        lane.check(live.gui(objects) == before, "%s: one Undo takes it back" % action, live.gui(objects))


def face_colours(value=None):
    """Draft's setting "Keep face colors during downgrade/upgrade" (off by default); sets it when *value* is given."""
    from draftutils import params
    if value is not None:
        params.set_param("preserveFaceColor", value)
    return params.get_param("preserveFaceColor")


def looks(live, lane):
    def red_box(doc):
        import FoamGui
        box = doc.addObject("Part::Box", "Red")
        box.Length, box.Width, box.Height = 10, 8, 6
        doc.recompute()
        box.ViewObject.ShapeColor = RED
        FoamGui.Selection.clearSelection()
        return box.Name
    colour = lambda n: lambda d: tuple(round(c, 2) for c in d.getObject(n).ViewObject.ShapeColor[:3])  # noqa: E731
    fresh(live)
    name = live.gui(red_box)
    live.select(name)
    before = live.gui(objects)
    live.open_tool("Draft_Clone")
    new = new_since(live, before)
    if lane.check(len(new) == 1, "Clone: one object made", new):
        lane.check(live.gui(colour(new[0])) == RED, "BUG-4754: the clone has its source's colour", live.gui(colour(new[0])))
        provider = live.gui(lambda d: type(d.getObject(new[0]).ViewObject.Proxy).__name__)
        lane.check(provider == "ViewProviderClone", "BUG-4754: the clone has Draft's own view provider", provider)
    live.esc_to_idle()

    fresh(live)
    name = live.gui(red_box)
    live.select(name)
    before = live.gui(objects)
    live.open_tool("Draft_Downgrade")
    new = new_since(live, before)
    faces = {n: live.gui(colour(n)) for n in new}
    if lane.check(len(new) == 6, "Downgrade: the box became its six faces", new):
        lane.check(set(faces.values()) == {RED}, "BUG-4889: the faces have the box's colour", faces)
    live.esc_to_idle()
    live.gui(lambda d: d.undo())
    time.sleep(0.5)
    lane.check(live.gui(objects) == before and live.gui(colour(name)) == RED, "Downgrade: one Undo gives the red box back",
               live.gui(objects))
    live.gui(lambda d: d.redo())
    time.sleep(0.5)
    again = {n: live.gui(colour(n)) for n in new if n in live.gui(objects)}
    lane.check(again == faces and len(again) == 6, "BUG-4889: Redo gives the coloured faces", again)

    def painted(doc):  # each face its own colour, thick lines
        box = doc.getObject(red_box(doc))
        box.ViewObject.LineWidth = 5
        box.ViewObject.DiffuseColor = [(0.1 * i, 0.5, 0.2, 1.0) for i in range(6)]
        return box.Name
    kept = live.gui(lambda d: face_colours())
    try:
        for keep in (False, True):
            fresh(live)
            live.gui(lambda d, keep=keep: face_colours(keep))
            name = live.gui(painted)
            live.select(name)
            before = live.gui(objects)
            live.open_tool("Draft_Downgrade")
            new = new_since(live, before)
            seen = [live.gui(colour(n)) for n in new]
            want = [(round(0.1 * i, 2) if keep else 0.0, 0.5, 0.2) for i in range(6)]
            lane.check(seen == want, "BUG-4889: Draft's setting Keep face colors %s: %s" % (
                ("on", "each face keeps its own") if keep else ("off", "all have the first one")), seen)
            width = {live.gui(lambda d, n=n: d.getObject(n).ViewObject.LineWidth) for n in new}
            lane.check(width == {5.0}, "BUG-4889: and the line width", width)
            live.esc_to_idle()
    finally:
        live.gui(lambda d: face_colours(kept))

    fresh(live)

    def two_wires(doc):
        import Draft
        import FoamGui
        from FoamApp import Vector as V
        made = [Draft.make_wire([V(0, y, 0), V(10, y, 0), V(10, y + 5, 0)], face=False) for y in (0, 10)]
        doc.recompute()
        made[0].ViewObject.LineColor, made[1].ViewObject.LineColor = RED, (0.0, 0.0, 1.0)
        FoamGui.Selection.clearSelection()
        third = Draft.make_line(V(20, 0, 0), V(25, 0, 0))  # two objects are cut from each other, three are split
        doc.recompute()
        return [o.Name for o in made + [third]]
    names = live.gui(two_wires)
    live.select(*names)
    before = live.gui(objects)
    live.open_tool("Draft_Downgrade")
    new = new_since(live, before)
    seen = [live.gui(lambda d, n=n: tuple(round(c, 2) for c in d.getObject(n).ViewObject.LineColor[:3])) for n in new]
    lane.check(seen[:4] == [RED, RED, (0.0, 0.0, 1.0), (0.0, 0.0, 1.0)], "BUG-4889: the edges of two wires have the colour "
               "of their own wire", seen)
    live.esc_to_idle()

    fresh(live)
    name = live.gui(red_box)
    live.select(name)
    before = live.gui(objects)
    live.open_tool("Draft_OrthoArray")
    time.sleep(0.8)
    panel = live.gui(lambda _d: __import__("FoamGui").getMainWindow().findChild(
        __import__("PySide6.QtWidgets").QtWidgets.QDockWidget, "Tasks") is not None)
    live.ptr(action="click", widget="Tasks" if panel else "FoamCADOptions", item="OK", wait_ms=2500)
    new = new_since(live, before)
    if lane.check(len(new) == 1, "Array: one object made", new):
        got = live.gui(lambda d: (d.getObject(new[0]).hasExtension("App::LinkExtensionPython"),
                                  len(d.getObject(new[0]).PlacementList), d.getObject(name).Visibility,
                                  type(d.getObject(new[0]).ViewObject.Proxy).__name__))
        box = live.gui(drawn_box(new[0]))
        lane.check(got[0] and got[3] == "ViewProviderDraftLink", "BUG-4754: Array with links has its view provider", got)
        lane.check(box is not None and box[3] - box[0] > 100, "BUG-4754: every linked copy is drawn", [box, got])
        lane.check(got[2] is False, "BUG-4754: the array's base is hidden, as Draft does", got)
    live.shot("array")
    live.esc_to_idle()
    live.gui(lambda d: d.undo())
    time.sleep(0.5)
    lane.check(live.gui(lambda d: (objects(d), d.getObject(name).Visibility)) == (before, True),
               "Array: one Undo takes it back and shows the base", live.gui(objects))


def whole(live, lane):
    """BUG-4888: a wire moved whole in the window (Move, and Stretch around all of it), then Undo and Redo."""
    def wire(doc):
        import Draft
        from FoamApp import Vector as V
        w = Draft.make_wire([V(0, 0, 0), V(10, 0, 0), V(10, 10, 0)], closed=False, face=False)
        doc.recompute()
        return w.Name
    for action, clicks in (("Draft_Move", ([0, 0, 0], [7, 5, 0])),
                           ("Draft_Stretch", ([-4, -4, 0], [14, 14, 0], [20, 0, 0], [20, 5, 0]))):
        fresh(live)
        name = live.gui(wire)
        points = lambda d, n=name: [tuple(round(c, 3) for c in d.getObject(n).Placement.multVec(p))  # noqa: E731
                                    for p in d.getObject(n).Points]
        start, undo = live.gui(points), live.undo()
        live.select(name)
        live.open_tool(action, wait_ms=900)
        for p in clicks:
            live.ptr(action="move", point=p, wait_ms=150)
            live.ptr(action="click", point=p, wait_ms=500)
        end = time.monotonic() + 15
        while live.gui(points) == start and time.monotonic() < end:
            time.sleep(0.3)
        time.sleep(0.6)
        live.esc_to_idle()
        moved = live.gui(points)
        steps = {tuple(round(b - a, 2) for a, b in zip(p, q)) for p, q in zip(start, moved)}
        lane.check(len(steps) == 1 and steps != {(0, 0, 0)}, "%s: every point moved the same way" % action, [start, moved])
        lane.check(live.undo() == undo + 1, "%s: one undo step" % action, [undo, live.undo()])
        for turn in (1, 2):
            live.gui(lambda d: d.undo())
            time.sleep(0.4)
            lane.check(live.gui(points) == start, "BUG-4888: %s: Undo %d puts every point back" % (action, turn),
                       live.gui(points))
            live.gui(lambda d: d.redo())
            time.sleep(0.4)
            lane.check(live.gui(points) == moved, "BUG-4888: %s: Redo %d moves every point again" % (action, turn),
                       live.gui(points))



def scenario(live, lane):
    tag = os.environ.get("P24_CHECK_EVIDENCE", "")  # a folder ending in -stretch runs that part alone
    parts = (stretch, fillet, path_array, looks, whole)
    for part in [p for p in parts if tag.endswith("-" + p.__name__)] or parts:
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - the next part still runs
            lane.check(False, "%s ran" % part.__name__, "%s: %s" % (type(exc).__name__, exc))


L.run(scenario, NAME, timeout=600)
