# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-E, BUG-2737 + BUG-2738 (Critical) live: walls drawn by picks, a window and a door through the BIM
tools, GUI and MCP identical, save and reopen clean.

Driven only through the MCP input tools (``p24_live``): the Wall tool takes three clicks in a top view (two chained
walls), the Window and Door tools take the host wall as a click in the view and the distance along it as typed text,
Done commits. ``on_gui`` only sets the camera and reads geometry. The four GUI commits are replayed over MCP in a
fresh document and compared object by object (``harness/route_diff``); the GUI document is saved and reopened over
MCP and compared again.

Run: python <gui_slot.py> <token> --runtime <letter> --script Test/bug2737_2738_bim_live_p24_gui_check.py --json <path>
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from harness import route_diff  # noqa: E402

import FoamApp as App  # noqa: E402

T = 200.0  # default wall thickness of the Wall panel
CLICKS = [(0.0, 0.0, 0.0), (6000.0, 0.0, 0.0)]  # the third click is a pixel: see run_scenario
#: (operation, params) of every facade operation the BIM panels hand to ``invoke``: what the GUI commits
CALLS = []


def install_invoke():
    """Log what the BIM panels commit: ``bim_panel`` takes ``commands.invoke`` when a panel opens."""
    mods = list({id(m): m for n, m in list(sys.modules.items())
                 if n.split(".")[-1] == "commands" and hasattr(m, "discover_family_commands")}.values())
    undo = []
    for mod in mods:
        def invoke(op, *args, _original=mod.invoke, **params):
            if op.startswith("CAD.BIM."):
                CALLS.append((op, {k: v for k, v in params.items() if k != "then"}))
            return _original(op, *args, **params)
        undo.append((mod, mod.invoke))
        mod.invoke = invoke
    return lambda: [setattr(mod, "invoke", original) for mod, original in undo]


def since(mark, op):
    return [params for name, params in CALLS[mark:] if name == op]


def point(params, key):
    return tuple(float(c) for c in params[key])


def top_view(doc):
    import FoamGui
    view = FoamGui.getDocument(doc.Name).activeView()
    view.setCameraType("Orthographic")
    cam = view.getCameraNode()
    cam.orientation.setValue(0.0, 0.0, 0.0, 1.0)  # looking down -Z, Y up; set directly: viewTop() animates
    cam.height.setValue(11000.0)
    cam.position.setValue(3000.0, 2000.0, 20000.0)
    return True


def camera(doc):
    import FoamGui
    view = FoamGui.getDocument(doc.Name).activeView()
    c = view.getCameraNode()
    return (view.getCameraType(), tuple(round(v, 3) for v in c.position.getValue().getValue()),
            tuple(round(v, 6) for v in c.orientation.getValue().getValue()), round(c.focalDistance.getValue(), 3),
            round(c.height.getValue(), 3) if hasattr(c, "height") else round(c.heightAngle.getValue(), 6),
            tuple(view.getSize()))


def settle(live, quiet=1.6, seconds=20.0):
    """The camera once it has not changed for *quiet* seconds (a fit after a commit is deferred and animated)."""
    last, since_change, end = live.gui(camera), time.monotonic(), time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(0.4)
        now = live.gui(camera)
        if now != last:
            last, since_change = now, time.monotonic()
        elif time.monotonic() - since_change >= quiet:
            break
    return last


def pixel_of(doc, p):
    """Model point *p* as viewport pixels (origin top-left, logical px), as ``input_pointer`` maps it."""
    import FoamGui
    view = FoamGui.getDocument(doc.Name).activeView()
    x, y = view.getPointOnScreen(App.Vector(*p))
    ratio = view.graphicsView().viewport().devicePixelRatioF()
    return x / ratio, (view.getSize()[1] - y - 1) / ratio, view.getSize()[1] / ratio


def wait_undo(live, target, seconds=60.0):
    """A GUI commit runs in a worker: wait until the undo stack reaches *target* (an Esc or a click meanwhile cancels
    it)."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        n = live.undo()
        if isinstance(n, int) and n >= target:
            return n
        time.sleep(0.5)
    return live.undo()


def walls_of(doc):
    return [o.Name for o in doc.Objects if o.TypeId == "Part::FeaturePython" and getattr(o, "IfcType", "") == "Wall"]


def scenario(live, lane):
    restore = L.on_gui(install_invoke)
    try:
        run_scenario(live, lane)
    finally:
        L.on_gui(restore)


def run_scenario(live, lane):
    live.gui(top_view)
    undo0 = live.undo() or 0
    # ---- BUG-2737: two walls by three clicks (the second chains from the first one's end)
    mark = len(CALLS)
    live.open_tool("FoamCAD_BimWall")
    panel = live.panel()
    if not panel.get("fields"):  # a busy machine: the BIM tab was still switching when its Wall button was clicked
        time.sleep(1.0)
        live.open_tool("FoamCAD_BimWall")
        panel = live.panel()
    lane.check(panel.get("fields"), "the Wall tool opens its panel", panel.get("objectName"))
    pixels = []
    for i, p in enumerate(CLICKS):
        settle(live)
        v, _err = live.ptr(action="click", point=list(p), wait_ms=600)
        pixels.append(tuple((v or {}).get("view_pixels", [[None, None]])[0]))
        if i:
            wait_undo(live, undo0 + i)  # the end click commits that wall; the next one chains from it
    # BUG-3100: the first wall's preview frames the empty document (preview.display) and moves the camera after the
    # second click; the check used to aim its third click at model (6000, 4000) projected through a camera still
    # moving, and that point lies above the reframed view. The third click is now a pixel on screen at the screen x
    # of the chained start under the settled camera, and the product point is compared with the cursor's model point.
    cam_before = live.gui(camera)
    cam_after = settle(live)
    lane.note("camera before / after the first wall: %s / %s" % (cam_before, cam_after))
    x2, _y2, height = live.gui(lambda doc: pixel_of(doc, CLICKS[1]))
    third = (round(x2), round(0.2 * height))
    v, _err = live.ptr(action="click", point=list(third), wait_ms=600)
    pixels.append(tuple((v or {}).get("view_pixels", [[None, None]])[0]))
    wait_undo(live, undo0 + 2)
    live.shot("walls")
    live.esc_to_idle()
    walls = live.gui(walls_of)
    commits = since(mark, "CAD.BIM.WALL")
    lane.note("wall commits: %s" % [{k: str(c.get(k)) for k in ("start", "end", "align")} for c in commits])
    if not lane.check(len(walls) == 2 and len(commits) == 2, "three clicks commit two walls through CAD.BIM.WALL",
                      "walls %s, commits %d" % (walls, len(commits))):
        return
    undo1 = live.undo() or 0
    lane.check(undo1 == undo0 + 2, "one undo step per wall", "undo %s -> %s" % (undo0, undo1))
    s1, e1 = point(commits[0], "start"), point(commits[0], "end")
    s2, e2 = point(commits[1], "start"), point(commits[1], "end")
    lane.check(max(abs(a - b) for a, b in zip(e1, s2)) < 1e-6, "the second wall starts at the first one's end",
               "%s vs %s" % (e1, s2))
    # the product point is the model point under the cursor (to within the pixel rounding of the event position)
    mm_px = abs(CLICKS[1][0] - CLICKS[0][0]) / max(1e-9, abs(pixels[1][0] - pixels[0][0]))
    for name, got, want in (("start", s1, CLICKS[0]), ("end", e1, CLICKS[1])):
        err = max(abs(a - b) for a, b in zip(got, want))
        lane.check(err <= 1.5 * mm_px, "the first wall's %s click lands on the model point under the cursor" % name,
                   "%s for %s, %.1f mm (%.1f mm/px)" % (got, want, err, mm_px))
    back = live.gui(lambda doc: pixel_of(doc, e2))
    off = max(abs(back[0] - pixels[2][0]), abs(back[1] - pixels[2][1]))
    lane.check(off <= 1.5, "the third click's model point projects back onto the clicked pixel",
               "clicked %s, product %s -> px (%.1f, %.1f), %.2f px" % (pixels[2], e2, back[0], back[1], off))
    lane.check(abs(e2[0] - s2[0]) <= 1.5 * mm_px and abs(e2[1] - s2[1]) > 1000.0,
               "two clicks at the same screen x on a top view give a wall parallel to the model Y axis",
               "%s -> %s, dx %.2f mm (%.1f mm/px)" % (s2, e2, e2[0] - s2[0], mm_px))

    def geometry(doc):
        out = []
        for name in walls:
            box = doc.getObject(name).Shape.BoundBox
            out.append((box.XMin, box.XMax, box.YMin, box.YMax))
        w1, w2 = (doc.getObject(n).Shape for n in walls)
        corner = App.Vector(e1[0], e1[1], 1500)
        mid1 = App.Vector((s1[0] + e1[0]) / 2, (s1[1] + e1[1]) / 2, 1500)
        return {"boxes": out, "gap": w1.distToShape(w2)[0],
                "corner": w1.isInside(corner, 1e-6, True) and w2.isInside(corner, 1e-6, True),
                "mid1": w1.isInside(mid1, 1e-6, True), "volume1": w1.Volume, "valid": w1.isValid() and w2.isValid()}
    g = live.gui(geometry)
    lane.note("wall boxes %s" % [tuple(round(v, 1) for v in b) for b in g["boxes"]])
    for (x0, x1, y0, y1), (s, e) in zip(g["boxes"], ((s1, e1), (s2, e2))):
        # the wall is the clicked segment, the thickness centred on it (align Center): its box is the box of that
        # rectangle's corners (any direction; a wall one rounded pixel off the axis is still checked exactly)
        d = ((e[0] - s[0]) ** 2 + (e[1] - s[1]) ** 2) ** 0.5
        n = (-(e[1] - s[1]) / d * T / 2, (e[0] - s[0]) / d * T / 2)
        corners = [(q[0] + k * n[0], q[1] + k * n[1]) for q in (s, e) for k in (-1, 1)]
        want = (min(c[0] for c in corners), max(c[0] for c in corners), min(c[1] for c in corners),
                max(c[1] for c in corners))
        ok = max(abs(g - w) for g, w in zip((x0, x1, y0, y1), want)) < 1e-3
        lane.check(ok, "a wall spans its clicked start to end exactly",
                   "box x %.1f..%.1f y %.1f..%.1f for %s -> %s" % (x0, x1, y0, y1, s, e))
    lane.check(g["corner"] and g["gap"] < 1e-6, "the two walls share the corner point",
               "gap %.3f mm, corner in both %s" % (g["gap"], g["corner"]))
    lane.check(g["mid1"] and g["valid"], "the first wall is solid at its middle and both are valid")

    # ---- BUG-2738: a window and a door through their tools, the host wall picked in the view
    wall = walls[0]
    v_wall = g["volume1"]
    length = ((e1[0] - s1[0]) ** 2 + (e1[1] - s1[1]) ** 2) ** 0.5
    u = ((e1[0] - s1[0]) / length, (e1[1] - s1[1]) / length)
    cases = [("Window", "FoamCAD_BimWindow", 1000.0, 1200.0, 1200.0, 900.0),
             ("Door", "FoamCAD_BimDoor", 4000.0, 900.0, 2100.0, 0.0)]
    made = {}
    for label, action, offset, width, height, sill in cases:
        live.esc_to_idle()
        live.gui(lambda doc: __import__("FoamGui").Selection.clearSelection())
        mark = len(CALLS)
        before = set(live.gui(lambda doc: [o.Name for o in doc.Objects]))
        live.open_tool(action)
        # the host wall: a click on its top face, away from any opening
        live.ptr(action="click", point=[s1[0] + u[0] * (length - 300), s1[1] + u[1] * (length - 300), 3000.0],
                 wait_ms=800)
        live.set_field("offset", "%g mm" % offset)
        live.shot(label.lower() + "-panel")
        panel = live.panel()
        lane.note("%s panel values: %s" % (label, {f.get("field"): f.get("value") for f in panel.get("fields") or []}))
        undo_before = live.undo() or 0
        live.commit("Done", wait_ms=1000)
        lane.check(wait_undo(live, undo_before + 1) == undo_before + 1, "%s: Done is one undo step" % label)
        live.esc_to_idle()
        commit = since(mark, "CAD.BIM.OPENING")
        lane.note("%s commit: %s" % (label, {k: str(v) for k, v in commit[0].items()} if commit else None))
        new = [n for n in live.gui(lambda doc: [o.Name for o in doc.Objects]) if n not in before]
        opening = next((n for n in new if live.gui(lambda doc, n=n: getattr(doc.getObject(n), "Hosts", None))), None)
        if not lane.check(len(commit) == 1 and opening, "%s: Done commits one CAD.BIM.OPENING with the picked wall"
                          % label, "commits %d, new %s" % (len(commit), new)):
            continue
        lane.check(commit[0].get("wall") == wall, "%s: the picked wall is the host" % label, commit[0].get("wall"))
        made[label] = opening

        def state(doc, opening=opening, offset=offset, width=width, height=height, sill=sill):
            o, w = doc.getObject(opening), doc.getObject(wall)
            mid = App.Vector(s1[0] + u[0] * (offset + width / 2), s1[1] + u[1] * (offset + width / 2),
                             sill + height / 2)
            before_edge = App.Vector(s1[0] + u[0] * (offset - 100), s1[1] + u[1] * (offset - 100), sill + height / 2)
            after_edge = App.Vector(s1[0] + u[0] * (offset + width + 100), s1[1] + u[1] * (offset + width + 100),
                                    sill + height / 2)
            return {"name": o.Name, "label": o.Label, "ifc": o.IfcType, "null": o.Shape.isNull(),
                    "volume": w.Shape.Volume, "open": not w.Shape.isInside(mid, 1e-6, True),
                    "edges": w.Shape.isInside(before_edge, 1e-6, True) and w.Shape.isInside(after_edge, 1e-6, True),
                    "wall_valid": w.Shape.isValid() and "Invalid" not in w.State}
        st = live.gui(state)
        lane.note("%s: %s" % (label, st))
        lane.check(not st["null"], "%s: it has a shape" % label)
        cut = v_wall - st["volume"]
        lane.check(abs(cut - width * height * T) <= 0.02 * width * height * T,
                   "%s: the wall loses the opening volume" % label, "removed %.6g, expected %.6g" % (cut, width * height * T))
        lane.check(st["open"] and st["edges"], "%s: the opening sits at %g mm from the wall start" % (label, offset))
        lane.check(st["wall_valid"], "%s: the host wall stays valid" % label)
        v_wall = st["volume"]
        if label == "Door":
            lane.check(st["name"].startswith("Door") and st["label"].startswith("Door") and st["ifc"] == "Door",
                       "the door is named Door", "Name=%s Label=%s IfcType=%s" % (st["name"], st["label"], st["ifc"]))
    live.shot("openings")
    lane.note("view providers: %s" % live.gui(
        lambda doc: {o.Name: type(getattr(o.ViewObject, "Proxy", None)).__name__ for o in doc.Objects}))

    # ---- GUI and MCP identical: replay the four GUI commits over MCP in a fresh document
    gui_doc = live.made["document"]
    commits = list(CALLS)
    lane.note("GUI commits: %s" % [op for op, _ in commits])
    gui_cap = L.on_gui(lambda: route_diff.capture_document(App.getDocument(gui_doc)))
    folder = live.folder
    saved = str(folder / "bim_live.FCStd")
    v, err = live.c.tool("document_save", path=saved)
    lane.check(not err, "document_save of the GUI document", v if err else "")
    replay, err = live.c.tool("document_create", name="P24Replay", pid=os.getpid())
    if lane.check(not err, "a fresh document for the MCP replay", replay if err else ""):
        live.c.tool("session_attach", session_id=replay["session_id"])
        results = [live.ex(op, **params) for op, params in commits]
        lane.check(all(ok for ok, _ in results) and len(results) == 4, "the four commits replay over MCP",
                   [r for ok, r in results if not ok][:1])
        mcp_cap = L.on_gui(lambda: route_diff.capture_document(App.getDocument(replay["document"])))
        diff = route_diff.compare(gui_cap, mcp_cap)
        (folder / "route_diff.json").write_text(__import__("json").dumps(diff, indent=1, default=str), "utf-8")
        lane.check(diff["verdict"] == "PASS", "route_diff GUI vs MCP", route_diff.summary(diff))
        live.c.tool("document_close", discard_unsaved=True)

    # ---- save and reopen recomputes clean
    L.on_gui(lambda: App.closeDocument(gui_doc) if gui_doc in App.listDocuments() else None)
    opened, err = live.c.tool("document_open", path=saved, pid=os.getpid())
    if lane.check(not err, "document_open of the saved document", opened if err else ""):
        def reopen(name=opened.get("document")):
            doc = App.getDocument(name) if name else App.ActiveDocument
            for o in doc.Objects:
                o.touch()
            doc.recompute()
            bad = [o.Name for o in doc.Objects if "Invalid" in o.State or "Error" in o.State]
            return doc.Name, bad, route_diff.capture_document(doc)
        name, bad, cap = L.on_gui(reopen)
        lane.check(not bad, "no object is invalid after reopen and a full recompute", bad)
        trip = route_diff.round_trip(gui_cap, cap)
        (folder / "round_trip.json").write_text(__import__("json").dumps(trip, indent=1, default=str), "utf-8")
        lane.check(trip["verdict"] == "PASS", "the reopened document equals the saved one", route_diff.summary(trip))
        L.on_gui(lambda: App.closeDocument(name) if name in App.listDocuments() else None)


L.run(scenario, "bug2737_2738_bim_live_p24_gui_check", timeout=850)
