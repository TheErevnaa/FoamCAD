# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3590 (reopened 2026-11-27): sketch dimension labels on real profiles, drawn through real input.

    python Distribution/gui_evidence.py --script Test/bug3590_dimension_layout_gui_check.py --timeout 900
    (FOAMCAD_B3590_PART=a, then =b)

Profiles, each in its own sketch, drawn as a user draws them (input events only; the sketch itself is made over MCP):

* the owner's L (screenshot 2026-11-27): Line tool, each line typed (start X / Y, then length / angle);
* the owner's stepped shaft (screenshot 2026-11-23): Line tool with typed values;
* a rectangle with a hole: Rectangle and Circle with typed values;
* the L again, drawn with clicks and then dimensioned edge by edge (click the edge, ribbon Horizontal /
  Vertical Dist., type the value, Enter) in an order unlike the drawing order.

For each, at the drawing zoom, zoomed in and zoomed out, the label texts are read from the scene (every
SoDatumLabel's points, offsets, string and font, measured with Qt's font metrics) and checked: no two texts
overlap, no text crosses a profile edge, no constraint icon sits on a text, and no dimension is shown twice.
A label dragged with the mouse keeps its place when a later dimension is added. Screenshots go to the evidence
folder for the owner.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import math
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # that module runs its scenario at import: not here
try:
    from sketch_corner_gui_check import open_to_stay  # noqa: E402
finally:
    L.run = _run

NAME = "bug3590_dimension_layout_gui_check"
LINEAR = ("Distance", "DistanceX", "DistanceY")


# ------------------------------------------------------------------------------------------------ GUI-thread probes

def arm(name, centre, height):
    def f(doc):
        import FoamGui
        FoamGui.Selection.clearSelection()
        g = FoamGui.getDocument(doc.Name)
        if g.getInEdit() is not None:
            g.resetEdit()
        g.setEdit(name)
        v = g.ActiveView
        animated = v.isAnimationEnabled()
        v.setAnimationEnabled(False)  # the turn onto the sketch, still running, moves the camera after it is set below
        v.viewTop()
        v.setAnimationEnabled(animated)
        v.setCameraType("Orthographic")
        v.getCameraNode().orientation.setValue(0, 0, 0, 1)  # looking down -Z, Y up (sketch on XY)
        v.getCameraNode().height.setValue(height)
        v.getCameraNode().position.setValue(centre[0], centre[1], 100)
        return g.getInEdit() is not None
    return f


def zoom(centre, height):
    def f(doc):
        import FoamGui
        v = FoamGui.getDocument(doc.Name).ActiveView
        v.getCameraNode().height.setValue(height)
        v.getCameraNode().position.setValue(centre[0], centre[1], 100)
        return True
    return f


def tidy(name):
    """Close the notices pop-up the draw tools open over the view, and show only sketch *name* (and the axes)."""
    def f(doc):
        from PySide6 import QtWidgets
        for _ in range(3):
            popup = QtWidgets.QApplication.activePopupWidget()
            if popup is None:
                break
            popup.close()
        for w in _qt_live.top_level_widgets():
            if w.isVisible() and "Notification" in type(w).__name__ + w.metaObject().className():
                w.hide()
        for obj in doc.Objects:
            if obj.Name != name and hasattr(obj, "ViewObject") and obj.ViewObject is not None                     and obj.TypeId not in ("App::Origin", "App::Line", "App::Plane", "App::Point"):
                obj.Visibility = False
        return True
    return f


def leave(doc):
    import FoamGui
    g = FoamGui.getDocument(doc.Name)
    if g.getInEdit() is not None:
        g.resetEdit()
    return True


def _floats(text):
    return [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", text)]


def scene(name):
    """Label texts, constraint icons and profile edges of sketch *name* in edit, in sketch mm (top view)."""
    def f(doc):
        import FoamApp
        import FoamGui
        from pivy import coin
        from PySide6 import QtGui
        sketch = doc.getObject(name)
        view = FoamGui.getDocument(doc.Name).ActiveView
        manager = view.getViewer().getSoRenderManager()
        root = manager.getSceneGraph()
        region = manager.getViewportRegion()

        def px(x, y):
            return (x, y)  # everything is compared in sketch mm

        o = view.getPointOnViewport(FoamApp.Vector(0, 0, 0))
        e = view.getPointOnViewport(FoamApp.Vector(100, 0, 0))
        mm_px = 100.0 / max(1e-9, math.hypot(e[0] - o[0], e[1] - o[1]))  # sketch mm per device pixel
        out = {"labels": [], "icons": [], "edges": [], "mm_per_px": mm_px}

        search = coin.SoSearchAction()
        search.setType(coin.SoType.fromName("SoDatumLabel"))
        search.setInterest(coin.SoSearchAction.ALL)
        search.setSearchingAll(True)
        search.apply(root)
        paths = search.getPaths()
        def shown(path):
            """Drawn, and part of the sketch in edit (scene lights and other markers are images too)."""
            names = [str(path.getNode(k).getName().getString()) for k in range(path.getLength())]
            if "Sketch_EditRoot" not in names:
                return False
            for k in range(path.getLength() - 1):
                n = path.getNode(k)
                if n.isOfType(coin.SoSwitch.getClassTypeId()):
                    which = n.whichChild.getValue()
                    if which == -1 or (which >= 0 and which != path.getIndex(k + 1)):
                        return False
            return True

        for i in range(paths.getLength()):
            if not shown(paths[i]):
                continue
            node = paths[i].getTail()

            def get(field):
                value = node.getField(field).get()
                return value.getString() if hasattr(value, "getString") else str(value)
            kind_name = get("datumtype").strip()
            pts = _floats(get("pnts"))
            if len(pts) < 6:
                continue
            p1, p2 = (pts[0], pts[1]), (pts[3], pts[4])
            p1_param = _floats(get("param1"))[0]
            p2_param = _floats(get("param2"))[0]
            text = get("string").strip().strip('"')
            font = QtGui.QFont(get("name").strip().strip('"'), max(1, int(round(_floats(get("size"))[0]))))
            metrics = QtGui.QFontMetrics(font)
            # the text image is font-metrics sized and drawn at one viewport pixel per pixel (SoDatumLabel divides
            # its supersampling back out)
            w = metrics.horizontalAdvance(text) * mm_px
            h = metrics.height() * mm_px
            if kind_name in ("DISTANCE", "DISTANCEX", "DISTANCEY"):
                if kind_name == "DISTANCEX":
                    d = (1.0 if p2[0] - p1[0] >= 1.2e-7 else -1.0, 0.0)
                elif kind_name == "DISTANCEY":
                    d = (0.0, 1.0 if p2[1] - p1[1] >= 1.2e-7 else -1.0)
                else:
                    length = math.hypot(p2[0] - p1[0], p2[1] - p1[1]) or 1.0
                    d = ((p2[0] - p1[0]) / length, (p2[1] - p1[1]) / length)
                n = (-d[1], d[0])
                proj = (p2[0] - p1[0]) * n[0] + (p2[1] - p1[1]) * n[1]
                p1_ = (p1[0] + proj * n[0], p1[1] + proj * n[1])
                mid = ((p1_[0] + p2[0]) / 2, (p1_[1] + p2[1]) / 2)
                c = (mid[0] + n[0] * p1_param + d[0] * p2_param, mid[1] + n[1] * p1_param + d[1] * p2_param)
            elif kind_name in ("RADIUS", "DIAMETER"):
                length = math.hypot(p2[0] - p1[0], p2[1] - p1[1]) or 1.0
                d = ((p2[0] - p1[0]) / length, (p2[1] - p1[1]) / length)
                c = (p2[0] + d[0] * p1_param, p2[1] + d[1] * p1_param)
            else:
                continue  # angles: not part of this report
            n = (-d[1], d[0])
            corners = [(c[0] + d[0] * su * w / 2 + n[0] * sv * h / 2, c[1] + d[1] * su * w / 2 + n[1] * sv * h / 2)
                       for su, sv in ((1, 1), (-1, 1), (-1, -1), (1, -1))]
            out["labels"].append({"text": text, "kind": kind_name, "corners": [px(*q) for q in corners],
                                  "centre": px(*c), "span": tuple(sorted([(round(p1[0], 3), round(p1[1], 3)),
                                                                          (round(p2[0], 3), round(p2[1], 3))]))})

        search = coin.SoSearchAction()
        search.setType(coin.SoImage.getClassTypeId())
        search.setInterest(coin.SoSearchAction.ALL)
        search.setSearchingAll(True)
        search.apply(root)
        paths = search.getPaths()
        for i in range(paths.getLength()):
            if not shown(paths[i]):
                continue
            box = coin.SoGetBoundingBoxAction(region)
            box.apply(paths[i])
            b = box.getBoundingBox()
            if b.isEmpty():
                continue
            lo, hi = b.getMin().getValue(), b.getMax().getValue()
            a, z = px(lo[0], lo[1]), px(hi[0], hi[1])
            out["icons"].append([min(a[0], z[0]), min(a[1], z[1]), max(a[0], z[0]), max(a[1], z[1])])

        for index, geo in enumerate(sketch.Geometry):
            if sketch.getConstruction(index) or geo.TypeId == "Part::GeomPoint":
                continue
            if geo.TypeId == "Part::GeomLineSegment":
                pts = [geo.StartPoint, geo.EndPoint]
            else:
                pts = geo.discretize(48)
            pts = [px(p.x, p.y) for p in pts]
            out["edges"].extend(list(map(list, zip(pts, pts[1:]))))

        out["constraints"] = [(c.Type, c.First, int(c.FirstPos), c.Second, int(c.SecondPos), round(c.Value, 6),
                               round(c.LabelDistance, 4), round(c.LabelPosition, 4)) for c in sketch.Constraints]
        return out
    return f


# ---------------------------------------------------------------------------------------------- overlap geometry

def _axes(poly):
    out = []
    for a, b in zip(poly, poly[1:] + poly[:1]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length > 1e-9:
            out.append((-dy / length, dx / length))
    return out


def _apart(pa, pb, margin=0.0):
    for ax in _axes(pa) + _axes(pb):
        va = [p[0] * ax[0] + p[1] * ax[1] for p in pa]
        vb = [p[0] * ax[0] + p[1] * ax[1] for p in pb]
        if max(va) + margin <= min(vb) or max(vb) + margin <= min(va):
            return True
    return False


def _rect(r):
    return [(r[0], r[1]), (r[2], r[1]), (r[2], r[3]), (r[0], r[3])]


def problems(got):
    """Every overlap the owner reported, as text."""
    out = []
    labels = got["labels"]
    for i, a in enumerate(labels):
        for j in range(i + 1, len(labels)):
            if not _apart(a["corners"], labels[j]["corners"]):
                out.append("texts overlap: %r and %r" % (a["text"], labels[j]["text"]))
        for e in got["edges"]:
            if not _apart(a["corners"], [tuple(e[0]), tuple(e[1])]):
                out.append("text %r on a profile edge" % a["text"])
                break
        for icon in got["icons"]:
            if not _apart(a["corners"], _rect(icon)):
                out.append("a constraint icon on text %r" % a["text"])
    return out


def duplicates(got):
    """Dimensions shown twice: the same kind and value between the same two points."""
    seen = {}
    for label in got["labels"]:
        key = (label["kind"], label["text"], label["span"])
        seen[key] = seen.get(key, 0) + 1
    return ["%s %r over %s shown %d times" % (k[0], k[1], k[2], n) for k, n in seen.items() if n > 1]


# ------------------------------------------------------------------------------------------------------ scenario

def scenario(live, lane):
    def section(label, fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - one broken section is a failed check, the rest still run
            import traceback
            traceback.print_exc()
            lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
        try:
            live.esc_to_idle()
            live.gui(leave)
        except Exception:  # noqa: BLE001
            pass

    def values():
        return [f for f in (live.panel().get("fields") or [])
                if str(f.get("objectName") or "").startswith("FoamCADSketchValue") and f.get("visible") is not False]

    def type_into(n, text, then):
        live.ptr(action="click", widget="FoamCADSketchValue%d" % n, wait_ms=250)
        live.keys("End", wait_ms=150)
        live.keys("shift+Home", wait_ms=150)
        live.typ(text, wait_ms=250)
        if then:
            live.keys(then, wait_ms=500)

    def boxes_for(*labels):
        """Value box numbers labelled *labels* (prefixes, in that order), once the tool shows them: the Options
        panel is rebuilt after each committed step, and its box order is not the order of the typed values."""
        fields = []
        for _ in range(16):
            fields = values()
            named = {str(f.get("label") or "").strip().lower(): int(str(f.get("objectName"))[len("FoamCADSketchValue"):])
                     for f in fields}
            found = [next((n for k, n in named.items() if k.startswith(want)), None) for want in labels]
            if all(n is not None for n in found):
                return found
            time.sleep(0.25)
        lane.note("value boxes %s not shown: %s" % (labels, [(f.get("objectName"), f.get("label")) for f in fields]))
        return [1, 2][:len(labels)]

    def pair(a, b, labels=None):
        n = boxes_for(*labels) if labels else [1, 2]
        type_into(n[0], a, "Tab")
        type_into(n[1], b, "Return")
        time.sleep(0.6)

    def click(x, y, wait=600):
        live.ptr(action="move", point=[x, y, 0], wait_ms=150)
        live.ptr(action="click", point=[x, y, 0], wait_ms=wait)

    def new_sketch(name):
        ok, reply = live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")
        lane.check(ok, "fixture sketch %s is made over MCP" % name, "" if ok else str(reply)[:300])

    def start(name, tool, centre, height, stay=False):
        live.esc_to_idle()
        live.gui(arm(name, centre, height))
        time.sleep(0.4)
        if stay:
            open_to_stay(live, tool)  # OD-1: a single click draws one line
        else:
            live.open_tool(tool, wait_ms=1500)
        time.sleep(0.5)
        live.ptr(action="move", point=[centre[0] - height * 0.4, centre[1] - height * 0.4, 0], wait_ms=300)
        time.sleep(0.4)

    def judge(tag, name, centre, height, shots=True):
        """Labels clear at the drawing zoom, zoomed in and zoomed out; no duplicates."""
        for factor, label in ((1.0, "drawing zoom"), (0.6, "zoomed in"), (1.6, "zoomed out")):
            live.gui(zoom(centre, height * factor))
            live.gui(tidy(name))
            time.sleep(0.8)
            got = live.gui(scene(name))
            if shots:
                live.shot("%s-%s" % (tag, label.replace(" ", "-")))
            bad = problems(got)
            lane.note("%s %s: %d labels, %d icons, %.3f mm/px; constraints %s" % (
                tag, label, len(got["labels"]), len(got["icons"]), got["mm_per_px"],
                [c[:6] for c in got["constraints"]] if factor == 1.0 else "-"))
            lane.check(bool(got["labels"]) and not bad,
                       "BUG-3590 %s, %s: no two label texts overlap, none sits on a profile edge or under an icon"
                       % (tag, label), "; ".join(bad[:12]) + (" (+%d more)" % (len(bad) - 12) if len(bad) > 12 else ""))
            if factor == 1.0:
                dup = duplicates(got)
                lane.check(not dup, "BUG-3590 %s: no dimension is shown twice" % tag, "; ".join(dup))
        live.gui(zoom(centre, height))
        time.sleep(0.4)
        return live.gui(scene(name))

    def lines(start_point, segments, typed_starts=True):
        """The Line tool, each line typed: start X / Y (or, with *typed_starts* False, a click on the last end
        after the first line), then length / angle; the tool stays on for the next line."""
        x, y = start_point
        for k, (length, angle) in enumerate(segments):
            if typed_starts or k == 0:
                pair("%g" % x, "%g" % y, ("x", "y"))
            else:
                boxes_for("x", "y")
                click(x, y, wait=700)
            pair("%g" % length, "%g" % angle, ("length", "angle"))
            x += length * math.cos(math.radians(angle))
            y += length * math.sin(math.radians(angle))
            x, y = round(x, 6), round(y, 6)
        time.sleep(0.6)
        live.esc_to_idle()

    def edges(name, count, what):
        got = live.gui(lambda doc: len([g for g in doc.getObject(name).Geometry if hasattr(g, "StartPoint")]))
        lane.check(got == count, "%s has %d edges" % (what, count), got)

    def constraints(name):
        got = live.gui(lambda doc: [(c.Type, c.First, int(c.FirstPos), c.Second, int(c.SecondPos), round(c.Value, 4))
                                    for c in doc.getObject(name).Constraints if c.Type in LINEAR + ("Radius",
                                                                                                   "Diameter")])
        lane.note("%s dimensions: %s" % (name, got))

    # ---------------- the owner's L, typed values (Line tool)
    def l_typed():
        new_sketch("B3590L")
        start("B3590L", "Sketcher_CreateLine", (35, 18), 110, stay=True)
        lines((20, 0), ((40, 0), (10, 90), (25, 180), (30, 90), (15, 180), (40, 270)))
        edges("B3590L", 6, "the typed L")
        constraints("B3590L")
        judge("L-typed", "B3590L", (35, 18), 110)

    # ---------------- the owner's stepped shaft, typed values
    def shaft_typed():
        new_sketch("B3590Shaft")
        start("B3590Shaft", "Sketcher_CreateLine", (75, 8), 230, stay=True)
        lines((0, 0), ((10, 90), (30, 0), (5, 90), (55, 0), (2.5, 270), (50, 0), (2.5, 270), (15, 0), (10, 270),
                       (150, 180)))
        edges("B3590Shaft", 10, "the typed shaft")
        constraints("B3590Shaft")
        judge("shaft-typed", "B3590Shaft", (75, 8), 230)

    # ---------------- rectangle with a hole, typed values
    def plate_typed():
        new_sketch("B3590Plate")
        start("B3590Plate", "Sketcher_CreateRectangle", (40, 25), 130)
        pair("0", "0")
        pair("80", "50")
        time.sleep(0.6)
        live.esc_to_idle()
        live.open_tool("Sketcher_CreateCircle", wait_ms=1500)
        time.sleep(0.5)
        live.ptr(action="move", point=[30, 10, 0], wait_ms=300)
        pair("55", "25")
        b = values()
        lane.note("Circle value boxes after the centre: %s" % [(f.get("objectName"), f.get("label")) for f in b])
        type_into(1, "16" if any("iam" in str(f.get("label") or "") for f in b[:1]) else "8", "Return")
        time.sleep(0.8)
        live.esc_to_idle()
        constraints("B3590Plate")
        judge("plate-typed", "B3590Plate", (40, 25), 130)

    # ---------------- the L drawn with clicks, then dimensioned edge by edge; a dragged label stays
    def l_drawn_then_dimensioned():
        new_sketch("B3590Ld")
        start("B3590Ld", "Sketcher_CreatePolyline", (35, 18), 110)
        pts = [(20, 0), (60, 0), (60, 10), (35, 10), (35, 40), (20, 40)]
        for p in pts:
            click(*p, wait=500)
        click(*pts[0], wait=1000)
        live.esc_to_idle()
        geo = live.gui(lambda doc: [(round(g.StartPoint.x, 3), round(g.StartPoint.y, 3), round(g.EndPoint.x, 3),
                                     round(g.EndPoint.y, 3)) for g in doc.getObject("B3590Ld").Geometry
                                    if hasattr(g, "StartPoint")])
        lane.check(len(geo) == 6, "the clicked L has six edges", str(geo))
        # dimension in an order unlike the drawing order (polyline edge index, tool, value): short edges first
        # (the 25 and the left 40 would be redundant once these four are set, so the tool would refuse them)
        plan = [(1, "Sketcher_ConstrainDistanceY", "10"), (4, "Sketcher_ConstrainDistanceX", "15"),
                (0, "Sketcher_ConstrainDistanceX", "40"), (3, "Sketcher_ConstrainDistanceY", "30")]
        mids = [((g[0] + g[2]) / 2, (g[1] + g[3]) / 2) for g in geo]
        dragged = None
        for step, (edge, command, value) in enumerate(plan):
            live.esc_to_idle()
            live.gui(lambda doc: __import__("FoamGui").Selection.clearSelection() or True)
            click(*mids[edge], wait=500)
            live.open_tool(command, wait_ms=1200)
            time.sleep(0.6)
            live.keys("ctrl+a", wait_ms=150)
            live.typ(value, wait_ms=200)
            live.keys("Return", wait_ms=900)
            time.sleep(0.5)
            if step == 2:
                # drag the newest label (the bottom 40) away with the mouse; it must stay where it is put
                live.esc_to_idle()
                live.gui(zoom((35, 18), 110))
                live.gui(tidy("B3590Ld"))
                got = live.gui(scene("B3590Ld"))
                live.shot("L-drawn-before-drag")
                texts = [x for x in got["labels"] if x["kind"] == "DISTANCEX" and x["text"].startswith("40")]
                before = live.gui(lambda doc: [(c.LabelDistance, c.LabelPosition)
                                               for c in doc.getObject("B3590Ld").Constraints])
                if texts:
                    cx, cy = texts[0]["centre"]
                    live.ptr(action="move", point=[cx, cy, 0], wait_ms=400)  # preselect the label first
                    pre = live.gui(lambda doc: str(__import__("FoamGui").Selection.getPreselection().SubElementNames))
                    reply = live.ptr(action="drag", path=[[cx, cy, 0], [cx + 6, cy - 9, 0]], steps=10, wait_ms=900)
                    lane.note("drag from %s: preselection %s, reply %s" % ((round(cx, 2), round(cy, 2)), pre,
                                                                         str(reply)[:300]))
                    live.shot("L-drawn-after-drag")
                after = live.gui(lambda doc: [(c.LabelDistance, c.LabelPosition)
                                              for c in doc.getObject("B3590Ld").Constraints])
                moved = [i for i, (x, y) in enumerate(zip(before, after)) if x != y]
                lane.note("drag: labels %s, 40 found %s, moved constraints %s"
                          % ([x["text"] for x in got["labels"]], bool(texts), moved))
                if len(moved) == 1:
                    dragged = (moved[0], after[moved[0]])
        if dragged is not None:
            now = live.gui(lambda doc: [(c.LabelDistance, c.LabelPosition)
                                        for c in doc.getObject("B3590Ld").Constraints])
            lane.check(now[dragged[0]] == dragged[1], "BUG-3590: a label dragged with the mouse keeps its place "
                       "after later dimensions are added", "%s -> %s" % (dragged[1], now[dragged[0]]))
        else:
            lane.check(False, "BUG-3590: one label was dragged with the mouse", "no single label moved")
        constraints("B3590Ld")
        judge("L-drawn-then-dimensioned", "B3590Ld", (35, 18), 110)

    # one GUI session may hold the machine-wide GUI lock for at most 900 s (BUG-2402): two parts, picked by
    # FOAMCAD_B3590_PART (a: the typed L and shaft, b: the plate and the drawn-then-dimensioned L; unset: all)
    part = os.environ.get("FOAMCAD_B3590_PART", "")
    lane.note("part %r" % (part or "all"))
    if part in ("", "a"):
        section("L typed", l_typed)
        section("stepped shaft typed", shaft_typed)
    if part in ("", "b"):
        section("plate with hole typed", plate_typed)
        section("L drawn then dimensioned", l_drawn_then_dimensioned)
    if getattr(live, "retries", None):
        lane.note("input retries: %s" % live.retries)


L.run(scenario, NAME, timeout=850)
