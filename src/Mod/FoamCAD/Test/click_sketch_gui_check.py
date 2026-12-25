# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, owner rule OD-1: a sketch tool started by a single click on its ribbon button works once and ends; started
by a double click it goes on until Esc or another tool. Each tool runs twice on real clicks in a sketch in edit: the
picks of one use, then the picks of a second use. Single click: only the first use lands. Double click: both land.
Run: Distribution/gui_evidence.py --script Test/click_sketch_gui_check.py --json <out>
"""
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)
try:
    import sketch_native_p24_gui_check as S  # noqa: E402
finally:
    L.run = _run

LINES = [((-14, -9), (12, -9)), ((-14, -5), (12, -5)), ((-14, 5), (12, 5)), ((-14, 9), (12, 9))]
CROSS = LINES + [((-7, -13), (-7, 13)), ((3, -13), (3, 13))]
UPRIGHT = [((-9, -12), (-9, 12)), ((9, -12), (9, 12))]
SLOPED = [((-14, -9), (12, -9)), ((-14, -4), (12, -6)), ((-14, 5), (12, 5)), ((-14, 9), (12, 11))]
#: tool: (fixture lines, first use, second use, wanted picks end with this key or None)
TOOLS = {
    "Sketcher_CreatePoint": ([], [(5, 7)], [(-6, -7)]),
    "Sketcher_CreateLine": ([], [(-13, -8), (-4, -6)], [(4, 6), (11, 9)]),
    "Sketcher_CreateRectangle": ([], [(-14, -9), (-5, -4)], [(4, 4), (11, 9)]),
    "Sketcher_CreateRectangle_Center": ([], [(-9, -7), (-5, -4)], [(6, 6), (11, 9)]),
    "Sketcher_CreateOblong": ([], [(-14, -9), (-4, -3), (-13, -8)], [(3, 3), (12, 10), (4, 4)]),
    "FoamCAD_SketchRectangle3": ([], [(-14, -9), (-5, -8), (-6, -3)], [(3, 3), (11, 4), (10, 9)]),
    "FoamCAD_SketchRectangle3Center": ([], [(-9, -6), (-5, -5), (-8, -2)], [(6, 5), (10, 6), (7, 9)]),
    "Sketcher_CreateCircle": ([], [(-8, -6), (-5, -6)], [(7, 6), (10, 6)]),
    "Sketcher_Create3PointCircle": ([], [(-13, -5), (-8, -2), (-4, -7)], [(3, 5), (8, 9), (12, 3)]),
    "Sketcher_CreateEllipseByCenter": ([], [(-8, -6), (-3, -6), (-8, -4)], [(6, 6), (11, 6), (6, 8)]),
    "Sketcher_CreateArc": ([], [(-8, -6), (-4, -6), (-8, -2)], [(6, 4), (10, 4), (6, 8)]),
    "Sketcher_Create3PointArc": ([], [(-14, -6), (-4, -6), (-9, -3)], [(3, 5), (12, 5), (8, 9)]),
    "Sketcher_CreateSlot": ([], [(-13, -6), (-5, -6), (-9, -4)], [(4, 6), (11, 6), (7, 8)]),
    "Sketcher_CreateRegularPolygon": ([], [(-8, -6), (-4, -6)], [(7, 6), (11, 6)]),
    "Sketcher_Trimming": (CROSS, [(-2, -9)], [(-2, 9)]),
    "Sketcher_Split": (LINES, [(-2, -9)], [(-2, 9)]),
    "Sketcher_Extend": (LINES, [(11.5, -9), (15, -9)], [(11.5, 9), (15, 9)]),
    "Sketcher_Dimension": (LINES, [(-3, -9), (-3, -12)], [(-3, 9), (-3, 12)]),
    "Sketcher_ConstrainHorizontal": ([((-14, -9), (12, -8)), ((-14, 8), (12, 9))], [(-1, -8.5)], [(-1, 8.5)]),
    "Sketcher_ConstrainVertical": ([((-9, -12), (-8, 12)), ((8, -12), (9, 12))], [(-8.5, 0.0)], [(8.5, 0.0)]),
    "Sketcher_ConstrainParallel": ([((-14, -9), (12, -8)), ((-14, -5), (12, -3)), ((-14, 4), (12, 5)), ((-14, 8), (12, 11))],
                                   [(-1, -8.5), (-1, -4)], [(-1, 4.5), (-1, 9.5)]),
    "Sketcher_ConstrainEqual": ([((-14, -9), (12, -9)), ((-14, -5), (6, -5)), ((-14, 5), (12, 5)), ((-14, 9), (6, 9))],
                                [(-3, -9), (-3, -5)], [(-3, 5), (-3, 9)]),
    "Sketcher_ConstrainPerpendicular": ([((-14, -9), (-4, -9)), ((-9, -7), (-8, 3)), ((3, 8), (12, 8)), ((7, 6), (8, -4))],
                                        [(-11, -9), (-8.5, -2)], [(5, 8), (7.5, 1)]),
    "Sketcher_ConstrainRadius": ("circles", [(-5, -6)], [(10, 6)]),
    "Sketcher_ConstrainDistance": (LINES, [(-3, -9)], [(-3, 9)]),
    "Sketcher_ConstrainDistanceX": (LINES, [(-3, -9)], [(-3, 9)]),
    "Sketcher_ConstrainDistanceY": (UPRIGHT, [(-9, 2)], [(9, 2)]),
    "Sketcher_ConstrainDiameter": ("circles", [(-5, -6)], [(10, 6)]),
    "Sketcher_ConstrainAngle": (SLOPED, [(-3, -9), (-3, -4.85)], [(-3, 5), (-3, 9.8)]),
    "Sketcher_ConstrainBlock": (LINES, [(-3, -9)], [(-3, 9)]),
    "Sketcher_ConstrainLock": (LINES, [(12, -9)], [(12, 9)]),
    "Sketcher_ConstrainCoincident": (LINES, [(12, -9), (12, -5)], [(12, 9), (12, 5)]),
    "Sketcher_ConstrainPointOnObject": (LINES, [(12, -9), (-3, -5)], [(12, 9), (-3, 5)]),
    "Sketcher_ConstrainTangent": ("circles", [(-5, -6), (4, 6)], None),
    "Sketcher_ConstrainSymmetric": (LINES + [((0, -12), (0, 12))], [(-14, -9), (12, -9), (0, 0)],
                                    [(-14, 9), (12, 9), (0, 0)]),
    "Sketcher_CreatePolyline": ([], [(-13, -8), (-4, -6), (-8, -2), "right"], [(4, 6), (11, 9), (12, 3), "right"]),
    "Sketcher_CreateArcOfEllipse": ([], [(-8, -6), (-3, -6), (-8, -4), (-10, -8)], [(6, 6), (11, 6), (6, 8), (4, 4)]),
    "Sketcher_CreateArcSlot": ([], [(-8, -6), (-4, -6), (-8, -2), (-3, -6)], [(6, 4), (10, 4), (6, 8), (11, 4)]),
    "Sketcher_CreateBSpline": ([], [(-13, -8), (-9, -3), (-4, -7), "right"], [(3, 6), (8, 10), (12, 4), "right"]),
    "Sketcher_CreateBSplineByInterpolation": ([], [(-13, -8), (-9, -3), (-4, -7), "right"],
                                              [(3, 6), (8, 10), (12, 4), "right"]),
    "Sketcher_CreatePeriodicBSpline": ([], [(-13, -8), (-9, -3), (-4, -7), "right"],
                                       [(3, 6), (8, 10), (12, 4), "right"]),
    "Sketcher_CreatePeriodicBSplineByInterpolation": ([], [(-13, -8), (-9, -3), (-4, -7), "right"],
                                                      [(3, 6), (8, 10), (12, 4), "right"]),
}


def state(name):
    def get(doc):
        import FoamGui
        from PySide6 import QtWidgets
        sk = doc.getObject(name)
        label = FoamGui.getMainWindow().findChild(QtWidgets.QLabel, "hintLabel")
        geo = [(type(g).__name__, tuple(round(v, 2) for p in ("StartPoint", "EndPoint", "Center") if hasattr(g, p)
                                        for v in tuple(getattr(g, p))[:2])) for g in sk.Geometry]
        return {"geo": geo, "cons": len([c for c in sk.Constraints]), "hint": label.text()[:60] if label else "",
                "undo": doc.UndoCount}
    return get


def second_click(_doc):
    """The second click of a double click, where the menu was: on the view, at the cursor."""
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets
    view = FoamGui.ActiveDocument.ActiveView.graphicsView().viewport()
    at = QtCore.QPointF(QtGui.QCursor.pos())
    local = QtCore.QPointF(view.mapFromGlobal(at.toPoint()))
    E, B = QtCore.QEvent, QtCore.Qt
    for kind, held in ((E.MouseButtonPress, B.LeftButton), (E.MouseButtonRelease, B.NoButton)):
        QtWidgets.QApplication.sendEvent(view, QtGui.QMouseEvent(kind, local, at, B.LeftButton, held, B.NoModifier))


def start(live, action, double):
    """A real single or double click on the tool's own place in the ribbon; from its drop-down when it is only there."""
    place = next((p for p in live.ribbon_all.get(action, [live.ribbon[action]]) if p[1] is None), None)
    if place is None:
        def click(doc):
            __import__("Gui.ribbon", fromlist=["x"])._trigger_menu_action(action)
            if double:
                second_click(doc)

        live.gui(lambda doc: __import__("PySide6.QtCore").QtCore.QTimer.singleShot(0, lambda: click(doc)))
        time.sleep(0.9)
        return None
    widget = "FoamCADRibbon_" + action.replace(":", "_")
    live._tab_shows(place[0], widget)
    return live.ptr(action="double_click" if double else "click", widget=widget, wait_ms=900)


def use(live, picks):
    for pick in picks:
        if pick == "right":  # ends a polyline or a spline
            live.ptr(action="click", point=[1, 1, 0], button="right", wait_ms=600)
            continue
        x, y = pick
        live.ptr(action="move", point=[x + 0.4, y + 0.4, 0], wait_ms=80)
        live.ptr(action="move", point=[x, y, 0], wait_ms=80)
        live.ptr(action="click", point=[x, y, 0], wait_ms=350)
    time.sleep(0.6)  # apart from the next click: never one double click


def changed(a, b):
    return a["geo"] != b["geo"] or a["cons"] != b["cons"]


def tool_case(live, lane, action, double, number):
    lines, first, second = TOOLS[action]
    name = "K%d" % number
    ok = live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")[0]
    if lines == "circles":
        for c in ((-8, -6), (7, 6)):
            ok = live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="circle", center=S.P(live, c),
                         radius=live.mm(3))[0] and ok
    else:
        for a, b in lines:
            ok = live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=S.P(live, a),
                         end=S.P(live, b))[0] and ok
    word = "%s %s" % (action, "double click" if double else "single click")
    if not lane.check(ok and live.gui(S.armer(name)), "%s: a sketch in edit" % word):
        return
    start(live, action, double)
    if action == "Sketcher_CreateRegularPolygon":
        time.sleep(1.0)  # it asks for the number of sides once the double-click time has passed
    modal = live.ui().get("modal")
    if modal:
        live.keys("Return", wait_ms=500)
    s0 = live.gui(state(name))
    use(live, first)
    if any(w in action for w in ("Dimension", "Radius", "Distance", "Diameter", "ConstrainAngle")):
        live.keys("Return", wait_ms=500)
    s1 = live.gui(state(name))
    if second is None:  # one fixture is enough for one use: the tool's own hint tells whether it goes on
        lane.check(changed(s0, s1) and bool(s1["hint"]) == double,
                   "%s: %s" % (word, "goes on" if double else "ends after one use"), [s0, s1])
        live.gui(S.leave)
        return
    # with no tool left, a right click opens the view's own menu: only the picks are repeated then
    use(live, second if double else [p for p in second if p != "right"])
    if any(w in action for w in ("Dimension", "Radius", "Distance", "Diameter", "ConstrainAngle")):
        live.keys("Return", wait_ms=500)
    s2 = live.gui(state(name))
    one, two = changed(s0, s1), changed(s1, s2)
    lane.note("%s: first use %s, second use %s; hint before/after first/after second: %r | %r | %r" % (
        word, one, two, s0["hint"], s1["hint"], s2["hint"]))
    lane.check(one, "%s: the first use lands" % word, [s0, s1])
    lane.check(two == double, "%s: %s" % (word, "goes on to a second use" if double else "ends after one use"),
               "second use %s" % ("landed" if two else "did nothing"))
    if double:
        for _ in range(3):
            live.keys("Escape", wait_ms=250)
        in_edit = live.gui(lambda doc: __import__("FoamGui").getDocument(doc.Name).getInEdit() is not None)
        if in_edit:
            use(live, [(-1, 1), (1, 2)])
            lane.check(not changed(s2, live.gui(state(name))), "%s: Esc ends it" % word)
    live.gui(S.leave)


def cancel_case(live, lane, action, number):
    """One pick, then Esc: a tool that works once leaves nothing behind either."""
    lines, first, _second = TOOLS[action]
    if lines or len(first) < 2:  # nothing half done to cancel
        return
    name = "K%d" % number
    live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")
    live.gui(S.armer(name))
    start(live, action, False)
    if action == "Sketcher_CreateRegularPolygon":
        time.sleep(1.0)
        live.keys("Return", wait_ms=500)
    s0 = live.gui(state(name))
    use(live, first[:1])
    live.keys("Escape", wait_ms=500)
    s1 = live.gui(state(name))
    pending = live.gui(lambda doc: bool(doc.HasPendingTransaction))
    lane.check(not changed(s0, s1) and s1["undo"] == s0["undo"] and not pending,
               "%s: Esc after the first pick leaves nothing" % action, [s0, s1, "pending %s" % pending])
    live.gui(S.leave)


def scenario(live, lane):
    only = [t for t in os.environ.get("CLICK_TOOLS", "").split(",") if t] or list(TOOLS)
    part = re.search(r"-(\d)of(\d+)$", Path(os.environ.get("P24_CHECK_EVIDENCE", "")).name)  # ...-1of4: that quarter
    if part:
        only = only[int(part[1])::int(part[2])]
    number = 0
    for action in only:
        number += 1
        try:
            cancel_case(live, lane, action, number)
        except Exception as exc:  # noqa: BLE001 - the next tool still runs
            lane.check(False, "%s: cancelled" % action, "%s: %s" % (type(exc).__name__, exc))
            live.esc_to_idle()
            live.gui(S.leave)
        for double in (False, True):
            number += 1
            try:
                tool_case(live, lane, action, double, number)
            except Exception as exc:  # noqa: BLE001 - the next tool still runs
                lane.check(False, "%s: ran" % action, "%s: %s" % (type(exc).__name__, exc))
                live.esc_to_idle()
                live.gui(S.leave)


L.run(scenario, "click_sketch_gui_check", timeout=1700)
