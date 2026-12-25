# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 1, lane 1-J: framing on open and on a new document's first feature (live).

Rows: BUG-2816 (House_Model.FCStd opens off-screen and marked modified), BUG-2894 (a camera that misses the model is
restored with no fallback fit: script-saved files F1b), BUG-2895 (a new document's first feature is not framed),
BUG-2896 (Pusher_Drone.foamcad almost empty after the open). BUG-2760 (imports) is
``bug2760_import_framing_p24_gui_check.py``.

Rule (L7 R-001): an open is fitted when there is no saved camera (or only the camera nothing framed), or when the
restored camera shows under about half of the visible model; a genuine saved camera that shows the model is kept
(F1d). Measured with V1's 125-point grid: 5 x 5 x 5 points of the visible bounding box projected into the viewport,
once every display mesh is drawn (big shapes are meshed on a pool and drawn later).

Routes: File > Open is ``open_router.open_paths`` (what the command calls after its native dialog, which agents
cannot drive) and the MCP route is ``document_open`` of the same file. The owner's models are opened from temp copies
only (W1/J/fixtures, copied again per run). The F1b/F1d files are written here as the audit wrote them.
First feature: a box through the facade over MCP (``session_execute``) in this run's new document, and a box added in
a document made with Std_New.
Run: python <gui_slot.py> <token> --runtime f --script Test/bug2816_open_framing_p24_gui_check.py --json ...
"""
import os
import re
import shutil
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

OWNER_COPIES = Path(os.environ.get("P24_J_FIXTURES", r"N:\FoamCAD\Plan\artifacts\plan-024-20261117\W1\J\fixtures"))
AIDS = ("App::Part", "App::Origin", "App::Line", "App::Plane", "App::Point")
SAVED = {"height": 30.0, "x": 90.0, "y": 90.0}  # F1d: top view, 30 mm high, at (90, 90)
IDLE = {}


def _no_first_feature_framing(name):
    try:  # a fixture file keeps the camera a script leaves (the audit's F1b files carry the untouched default)
        from Gui import onboarding
        getattr(onboarding, "_AWAITING_FIRST", set()).discard(name)
    except Exception:  # noqa: BLE001
        pass


def write_fixtures(folder):
    def make(_doc):
        import FoamApp
        import FoamGui
        import Part
        V = FoamApp.Vector
        specs = {"tiny": lambda: Part.makeBox(1, 1, 1),
                 "large": lambda: Part.makeBox(100000, 60000, 20000),
                 "offset10km": lambda: Part.makeBox(50, 50, 50, V(1.0e7, 0, 0)),
                 "longthin": lambda: Part.makeCylinder(5, 5000, V(0, 0, 0), V(1, 0, 0))}
        paths = {}

        def save(d, key):
            view = FoamGui.getDocument(d.Name).activeView()
            if key != "savedcam":  # the camera every new view starts with (F1b)
                cam = view.getCameraNode()
                cam.position.setValue(0, 0, 1)
                cam.orientation.setValue(0, 0, 0, 1)
                cam.height.setValue(4.1421356)
            paths[key] = str(folder / ("%s.FCStd" % key))
            d.saveAs(paths[key])
            FoamApp.closeDocument(d.Name)

        for key, shape in specs.items():
            d = FoamApp.newDocument("j_" + key)
            _no_first_feature_framing(d.Name)
            d.addObject("Part::Feature", key.capitalize()).Shape = shape()
            d.recompute()
            save(d, key)
        d = FoamApp.newDocument("j_assembly")
        _no_first_feature_framing(d.Name)
        a = d.addObject("Part::Feature", "PartA")
        a.Shape = Part.makeBox(200, 100, 50)
        b = d.addObject("Part::Feature", "PartB")
        b.Shape = Part.makeBox(200, 100, 50, V(2000, 0, 0))
        asm = d.addObject("App::Part", "Asm")
        asm.addObject(a)
        asm.addObject(b)
        d.recompute()
        save(d, "assembly")
        d = FoamApp.newDocument("j_savedcam")
        _no_first_feature_framing(d.Name)
        d.addObject("Part::Feature", "Cam").Shape = Part.makeBox(100, 100, 100)
        d.recompute()
        FoamGui.setActiveDocument(d.Name)
        view = FoamGui.getDocument(d.Name).activeView()
        view.viewTop()
        cam = view.getCameraNode()
        cam.height.setValue(SAVED["height"])
        cam.position.setValue(SAVED["x"], SAVED["y"], cam.position.getValue()[2])
        save(d, "savedcam")
        return paths
    return make


def doc_for(path):
    import FoamApp
    for n, d in FoamApp.listDocuments().items():
        if d.FileName and os.path.normcase(d.FileName) == os.path.normcase(path):
            return d
    return None


def measure_doc(doc):
    """V1's grid on ``doc``'s active view: (inside of 125, bbox, camera height, camera xy, modified, pending)."""
    import FoamApp
    import FoamGui
    import PartGui
    gd = FoamGui.getDocument(doc.Name)
    view = gd.activeView()
    bb = None
    for o in doc.Objects:
        vo = getattr(o, "ViewObject", None)
        if vo is None or not vo.Visibility or o.TypeId in AIDS:
            continue
        shape = getattr(o, "Shape", None)
        mesh = getattr(o, "Mesh", None)
        b = shape.BoundBox if shape is not None and not shape.isNull() else (
            mesh.BoundBox if mesh is not None and mesh.CountPoints else None)
        if b is None or not b.isValid():
            continue
        if bb is None:
            bb = FoamApp.BoundBox(b)
        else:
            bb.add(b)
    if bb is None:
        return None
    w, h = view.getSize()
    inside = 0
    for i in range(5):
        for j in range(5):
            for k in range(5):
                p = FoamApp.Vector(bb.XMin + bb.XLength * i / 4, bb.YMin + bb.YLength * j / 4,
                                   bb.ZMin + bb.ZLength * k / 4)
                x, y = view.getPointOnViewport(p)
                inside += 0 <= x <= w and 0 <= y <= h
    cam = view.getCameraNode()
    pos = cam.position.getValue()
    return {"inside": inside, "bbox": [round(v, 1) for v in (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)],
            "height": round(cam.height.getValue(), 3) if hasattr(cam, "height") else None,
            "xy": [round(pos[0], 2), round(pos[1], 2)], "modified": bool(gd.Modified),
            "pending": PartGui.displayStats()["pending"]}


def measure(path):
    def go(_doc):
        doc = doc_for(path)
        return None if doc is None else measure_doc(doc)
    return go


def gui_open(path):
    def go(_doc):
        from Gui import open_router
        open_router.open_paths([path])
    return go


def request(path):
    def go(_doc):
        from Gui import open_session
        return open_session.request_state(path)
    return go


def watch_idle(key):
    def go(_doc):
        import PartGui
        IDLE.pop(key, None)
        PartGui.whenDisplayIdle(lambda: IDLE.__setitem__(key, time.monotonic()))
    return go


def close_others(_doc):
    import FoamApp
    for n in list(FoamApp.listDocuments()):
        if n != _doc.Name:
            FoamApp.closeDocument(n)


def settle(live, key, probe, want_full, limit=120):
    """Wait for the display queue to drain, then for the framing that follows it; returns the last measurement."""
    t0 = time.monotonic()
    live.gui(watch_idle(key))
    while key not in IDLE and time.monotonic() - t0 < limit:
        time.sleep(0.2)
    idle_after = round(time.monotonic() - t0, 1) if key in IDLE else None
    got, end = None, time.monotonic() + 6.0
    while time.monotonic() < end:
        time.sleep(0.5)
        got = live.gui(probe)
        if got is not None and want_full and got["inside"] == 125 and not got["pending"]:
            break
    if got is not None and not want_full:
        time.sleep(1.0)
        got = live.gui(probe)
    return got, idle_after


def saved_camera(path):
    """(height, x, y) of the camera saved in the file."""
    with zipfile.ZipFile(path) as z:
        text = z.read("GuiDocument.xml").decode("utf-8", "replace")
    settings = text[text.index("<Camera settings"):]
    x, y = re.search(r"position (\S+) (\S+)", settings).groups()
    return tuple(float(v) for v in (re.search(r"\bheight ([0-9.e+-]+)", settings).group(1), x, y))


def open_case(live, lane, route, key, path, kind):
    t0 = time.monotonic()
    if route == "File > Open":
        live.gui(gui_open(path))
        while live.gui(request(path)) == "pending" and time.monotonic() - t0 < 180:
            time.sleep(0.2)
    else:
        v, err = live.c.tool("document_open", path=path, pid=os.getpid())
        if not lane.check(not err, "%s %s: document_open succeeds" % (route, key), str(v)[:300]):
            return
    opened = round(time.monotonic() - t0, 1)
    got, idle = settle(live, route + key, measure(path), want_full=(kind == "fit"))
    label = "%s %s" % (route, key)
    live.shot(("open-%s-%s" % ("gui" if route == "File > Open" else "mcp", key)).replace(".", "_"))
    if not lane.check(got is not None, "%s: the opened document shows a model" % label):
        return
    detail = "%d/125 inside; bbox %s; camera height %s at %s; opened after %.1f s, drawn after %s s" % (
        got["inside"], got["bbox"], got["height"], got["xy"], opened, idle)
    if kind == "fit":
        lane.check(got["inside"] == 125, "%s: the model is fully in view (125/125)" % label, detail)
    elif kind == "kept":  # F1d: the genuine close-up is restored, not refitted
        lane.check(got["height"] is not None and abs(got["height"] - SAVED["height"]) < 0.5
                   and abs(got["xy"][0] - SAVED["x"]) < 0.5 and abs(got["xy"][1] - SAVED["y"]) < 0.5,
                   "%s: the saved camera is restored (height 30 at (90, 90))" % label, detail)
    else:  # "rule": a genuine saved camera is kept when it shows half the model or, since BUG-3763, is a close-up
        # aimed at it (CLOSE_UP_MIN, 2 % of its screen box: 3 of the 125 points); any other open is fitted
        saved = saved_camera(path)
        kept = got["height"] is not None and all(
            abs(a - b) < 0.5 for a, b in zip(saved, (got["height"], *got["xy"])))
        lane.check(got["inside"] >= (3 if kept else 63),
                   "%s: at least half of the model is in view once drawn, or the file's own close-up of it (R-001)"
                   % label, "%s; saved camera %s" % (detail, saved))
    lane.check(not got["modified"], "%s: opening does not mark the document modified" % label, detail)
    live.gui(close_others)
    time.sleep(1.0)


def new_doc_with_box(_doc):
    import FoamApp
    import FoamGui
    import Part
    FoamGui.runCommand("Std_New", 0)
    d = FoamApp.ActiveDocument
    o = d.addObject("Part::Feature", "First")
    o.Shape = Part.makeBox(50, 50, 50, FoamApp.Vector(500, 500, 0))
    d.recompute()
    return d.Name


def measure_named(name):
    def go(_doc):
        import FoamApp
        return measure_doc(FoamApp.getDocument(name))
    return go


def scenario(live, lane):
    # BUG-2895 over MCP: the first solid of this run's new document (made by document_create) is framed
    ok, v = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="FirstBox", length=live.mm(50), width=live.mm(50),
                    height=live.mm(50))
    if lane.check(ok, "MCP: a box is the first feature of a new document", str(v)[:300]):
        got, _idle = settle(live, "first-mcp", measure_named(live.gui(lambda d: d.Name)), want_full=True)
        live.shot("first-feature-mcp")
        lane.check(got is not None and got["inside"] == 125, "MCP: the first feature is framed (125/125)",
                   got and "%d/125 inside; bbox %s; camera height %s" % (got["inside"], got["bbox"], got["height"]))
    # BUG-2895 in the window: Std_New, then a first solid away from the origin
    name = live.gui(new_doc_with_box)
    got, _idle = settle(live, "first-gui", measure_named(name), want_full=True)
    live.shot("first-feature-gui")
    lane.check(got is not None and got["inside"] == 125, "Std_New + box: the first feature is framed (125/125)",
               got and "%d/125 inside; bbox %s; camera height %s" % (got["inside"], got["bbox"], got["height"]))
    live.gui(close_others)

    models = live.folder / "models"
    models.mkdir(exist_ok=True)
    paths = live.gui(write_fixtures(models))
    copies = live.folder / "copies"
    copies.mkdir(exist_ok=True)
    cases = [(k, paths[k], "fit") for k in ("tiny", "large", "offset10km", "longthin", "assembly")]
    cases.append(("savedcam", paths["savedcam"], "kept"))
    cases += [("House_Model.FCStd", "House_Model.FCStd", "fit"), ("Pusher_Drone.foamcad", "Pusher_Drone.foamcad",
                                                                    "rule")]
    for route, tag in (("File > Open", "gui"), ("MCP document_open", "mcp")):
        for key, src, kind in cases:
            # every open reads its own fresh copy: the owner's originals are never opened
            source = OWNER_COPIES / src if src in ("House_Model.FCStd", "Pusher_Drone.foamcad") else Path(src)
            dst = copies / ("%s_%s" % (tag, source.name))
            shutil.copy2(source, dst)
            open_case(live, lane, route, key, str(dst), kind)


L.run(scenario, "bug2816_open_framing_p24_gui_check", timeout=1500)
