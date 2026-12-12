# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X15: Esc in every Draft drawing tool after 0, 1 and N canvas clicks, driven through the MCP input
tools in the live window (run with Distribution/gui_slot.py; the session record is the result).

BUG-3466: Draft Arc, 3 clicks then Esc crashed FoamCAD (Tracker._removeSwitch TypeError from ToDo.doTasks, then
SEH in Coin4.dll). BUG-3467: B-spline / Bezier, Esc after points crashed (ReferenceError at gui_splines finish).
Each case: one Esc (to the view, and to the panel's first field) must end the tool, leave 0 undo steps and no new
object, and print no traceback. W7X15_ONLY=<substring> runs only the matching cases (baseline repro).
"""

import os
import sys
import time

import FoamApp as App
import p24_live as L

NAME = "w7x15_draft_esc_p24_gui_check"

CAUGHT = []


class _Tee:
    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        CAUGHT.append(str(text))
        return self.stream.write(text)

    def __getattr__(self, name):
        return getattr(self.stream, name)


def _install(doc=None):
    if getattr(sys, "_w7x15_tee", False):
        return True
    hook = sys.excepthook

    def excepthook(kind, value, tb):
        import traceback
        CAUGHT.append("".join(traceback.format_exception(kind, value, tb)))
        hook(kind, value, tb)
    sys.excepthook = excepthook
    sys.stderr = _Tee(sys.stderr)
    sys._w7x15_tee = True
    return True


def _report(doc=None):
    import FoamGui
    from PySide6 import QtWidgets
    view = FoamGui.getMainWindow().findChild(QtWidgets.QTextEdit, "Report view")
    return view.toPlainText() if view is not None else ""


def _setup(doc):
    from draftutils import params
    params.set_param("RelativeMode", False)
    import FoamGui
    v = FoamGui.ActiveDocument.ActiveView
    animated = v.isAnimationEnabled()
    v.setAnimationEnabled(False)  # a turn still running moves the camera set below
    v.viewTop()
    v.setAnimationEnabled(animated)
    v.setCameraType("Orthographic")
    v.getCameraNode().height.setValue(100)
    v.getCameraNode().position.setValue(0, 0, 100)
    return True


def _lines(doc):
    import Draft
    V = App.Vector
    a = Draft.make_line(V(-40, 30, 0), V(-10, 30, 0))
    b = Draft.make_line(V(-10, 30, 0), V(-10, 45, 0))
    doc.recompute()
    return [a.Name, b.Name]


def _draft_cmd(doc=None):
    cmd = getattr(App, "activeDraftCommand", None)
    return type(cmd).__name__ if cmd is not None else None


def _focus_view(doc=None):
    import FoamGui
    from PySide6 import QtCore
    FoamGui.ActiveDocument.ActiveView.graphicsView().setFocus(QtCore.Qt.MouseFocusReason)
    return True


def _count(doc):
    return len(doc.Objects)


def _run_command(name):
    def f(doc=None):
        import FoamGui
        FoamGui.runCommand(name)
        return True
    return f


#: (action, label, click counts to try): N is the most clicks that do not yet complete the shape.
TOOLS = (
    ("Draft_Line", "Line", (0, 1)),
    ("Draft_Wire", "Polyline", (0, 1, 3)),
    ("Draft_Circle", "Circle", (0, 1)),
    ("Draft_Ellipse", "Ellipse", (0, 1)),
    ("Draft_Rectangle", "Rectangle", (0, 1)),
    ("Draft_Polygon", "Polygon", (0, 1)),
    ("Draft_Arc", "Arc", (0, 1, 2, 3)),
    ("Draft_Arc_3Points", "Arc by 3 points", (0, 1, 2)),
    ("Draft_BSpline", "B-spline", (0, 1, 2, 3)),
    ("Draft_BezCurve", "Bezier", (0, 1, 2, 3)),
    ("Draft_CubicBezCurve", "Cubic Bezier", (0, 1, 3)),
    ("Draft_Point", "Point", (0,)),
    ("Draft_Fillet", "Fillet", (0,)),
)
CLICKS = ((-30, -30), (-10, -25), (5, -5), (20, -20))


def scenario(live, lane):
    only = os.environ.get("W7X15_ONLY", "")
    live.gui(_install)
    live.gui(_setup)
    fillet_lines = live.gui(_lines)
    mark = {"report": len(live.gui(_report)), "caught": len(CAUGHT)}

    def new_tracebacks():
        report = live.gui(_report)
        text = "".join(CAUGHT[mark["caught"]:]) + "\n" + report[mark["report"]:]
        mark.update(report=len(report), caught=len(CAUGHT))
        return [b for b in text.split("Traceback (most recent call last):")[1:]] + (
            ["ToDo error"] if "ToDo.doTasks, Unexpected error" in text else [])

    def case(action, label, clicks, where):
        tag = "%s %d click(s), Esc to the %s" % (label, clicks, where)
        if only and only.lower() not in tag.lower():
            return
        live.esc_to_idle()
        new_tracebacks()
        if action == "Draft_Fillet":
            live.select(*fillet_lines)
        u, n = live.undo(), live.gui(_count)
        if action in live.ribbon:
            live.open_tool(action, wait_ms=1500)
        else:  # not on the ribbon (Cubic Bezier): the stock command, as its menu entry would run it
            live.gui(_run_command(action))
        time.sleep(0.7)
        started = live.gui(_draft_cmd) or (live.active().get("options_tool") or live.active().get("task_dialog"))
        lane.check(bool(started), "%s: the tool runs" % tag, str(live.active())[:200])
        for x, y in CLICKS[:clicks]:
            live.ptr(action="move", point=[x, y, 0], wait_ms=150)
            live.ptr(action="click", point=[x, y, 0], wait_ms=700)
        if clicks:
            live.ptr(action="move", point=[0, 10, 0], wait_ms=300)
        focus = {}
        if where == "panel":
            fields = [f.get("objectName") for f in (live.panel() or {}).get("fields") or []
                      if f.get("objectName") and f.get("visible") is not False]
            live.keys("Escape", widget=fields[0], wait_ms=800) if fields else live.keys("Escape", wait_ms=800)
        else:
            live.ptr(action="move", point=[0, 12, 0], wait_ms=200)
            live.gui(_focus_view)  # the view has the keyboard focus, as after a person clicks into it
            focus = live.ui().get("focus") or {}
            live.keys("Escape", wait_ms=800)
        time.sleep(1.0)
        a = live.active()
        lane.check(live.gui(_draft_cmd) is None and not a.get("task_dialog") and not a.get("options_tool"),
                   "%s: one Esc ends the tool" % tag, "cmd=%s active=%s focus=%s" % (
                       live.gui(_draft_cmd), str(a)[:200], focus.get("class") or focus.get("objectName")))
        du, dn = live.undo() - u, live.gui(_count) - n
        lane.check(du == 0 and dn == 0, "%s: 0 undo steps and no new object" % tag,
                   "undo+%s objects+%s" % (du, dn))
        tbs = new_tracebacks()
        lane.check(not tbs, "%s: no exception in the report view" % tag, ("".join(tbs))[-600:])

    for action, label, counts in TOOLS:
        for clicks in counts:
            for where in (("view", "panel") if clicks else ("panel",)):
                try:
                    case(action, label, clicks, where)
                except Exception as exc:  # noqa: BLE001 - one broken case is a failed check, the rest still run
                    lane.check(False, "%s %d %s ran to its end" % (label, clicks, where),
                               "%s: %s" % (type(exc).__name__, exc))
    live.esc_to_idle()
    lane.check(live.gui(lambda d: True), "FoamCAD still answers after the sweep")


L.run(scenario, NAME, timeout=1200)
