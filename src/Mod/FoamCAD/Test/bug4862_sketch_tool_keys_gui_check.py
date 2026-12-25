# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, BUG-4862 and BUG-4839: a sketch tool started by its key or from a menu works once, like a single click on
its ribbon button, also while a double-clicked tool is running; a view key leaves the double-clicked tool going on.
Real key events go through Qt's shortcut map; the menu holds the stock command's own action.
Run: Distribution/gui_evidence.py --script Test/bug4862_sketch_tool_keys_gui_check.py --json <out>
"""
import re
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)
try:
    import click_sketch_gui_check as C  # noqa: E402
    import sketch_native_p24_gui_check as S  # noqa: E402
finally:
    L.run = _run

SPLINES = ("Sketcher_CreateBSpline", "Sketcher_CreateBSplineByInterpolation", "Sketcher_CreatePeriodicBSpline",
           "Sketcher_CreatePeriodicBSplineByInterpolation")
BY_KEY = ("Sketcher_ConstrainHorizontal", "Sketcher_ConstrainVertical", "Sketcher_ConstrainEqual",
          "Sketcher_ConstrainParallel", "Sketcher_ConstrainRadius", "Sketcher_Dimension", "Sketcher_Trimming",
          "Sketcher_Split", "Sketcher_Extend", "Sketcher_CreateLine", "Sketcher_CreatePolyline") + SPLINES
BY_MENU = ("Sketcher_Trimming", "Sketcher_Split", "Sketcher_ConstrainHorizontal", "Sketcher_ConstrainPerpendicular",
           "Sketcher_CreateBSpline")


def shortcut(name):
    return lambda _doc: __import__("FoamGui").Command.get(name).getInfo().get("shortcut", "")


def running(_doc):
    import SketcherGui
    return SketcherGui.activeTool()


def where(doc):
    """What had the keys, for a tool that did not start."""
    import FoamGui
    from PySide6 import QtWidgets
    focus, window = QtWidgets.QApplication.focusWidget(), QtWidgets.QApplication.activeWindow()
    popup = QtWidgets.QApplication.activePopupWidget()
    return {"focus": focus and (focus.metaObject().className(), focus.objectName()), "window": window and window.objectName(),
            "popup": popup and popup.objectName(), "hint": C.state(FoamGui.ActiveDocument.getInEdit().Object.Name)(doc)["hint"]
            if FoamGui.ActiveDocument.getInEdit() else "not in edit"}


def press(live, keys):
    """The keys of a shortcut ("G, T"), one after the other, into the 3D view."""
    for key in [k.strip() for k in keys.split(",")]:
        def send(_doc, k=key):
            import FoamGui
            from PySide6 import QtCore, QtTest
            view = FoamGui.ActiveDocument.ActiveView.graphicsView().viewport()
            __import__("Gui.input_tools", fromlist=["x"])._activate(view)  # keys match only in the active window
            view.setFocus()
            QtCore.QTimer.singleShot(0, lambda: QtTest.QTest.keyClick(view, getattr(QtCore.Qt, "Key_" + k)))
        live.gui(send)
        time.sleep(0.25)
    time.sleep(0.5)


def by_menu(live, name):
    """Open a menu holding the command's own action and click it."""
    def popup(_doc):
        import FoamGui
        from PySide6 import QtCore, QtTest, QtWidgets
        window = FoamGui.getMainWindow()
        action = FoamGui.Command.get(name).getAction()[0]
        menu = QtWidgets.QMenu(window)
        menu.addAction(action)
        menu.popup(window.mapToGlobal(QtCore.QPoint(300, 300)))
        QtCore.QTimer.singleShot(300, lambda: QtTest.QTest.mouseClick(
            menu, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, menu.actionGeometry(action).center()))
    live.gui(popup)
    time.sleep(1.2)


def begin(live, lines, name):
    live.gui(S.leave)
    ok = live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")[0]
    if lines == "circles":
        for c in ((-8, -6), (7, 6)):
            ok = live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="circle", center=S.P(live, c),
                         radius=live.mm(3))[0] and ok
    else:
        for a, b in lines:
            ok = live.ex("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=S.P(live, a),
                         end=S.P(live, b))[0] and ok
    live.gui(S.armer(name))
    time.sleep(0.4)
    return ok


def uses(live, tool, name, second=True):
    """(first use landed, second use landed, hint after it) of the running *tool*."""
    _lines, first, again = C.TOOLS[tool]
    values = any(w in tool for w in ("Dimension", "Radius"))
    s0 = live.gui(C.state(name))
    C.use(live, first)
    if values:
        live.keys("Return", wait_ms=500)
    s1 = live.gui(C.state(name))
    if not second:
        return C.changed(s0, s1), None, s1["hint"]
    C.use(live, [p for p in again if p != "right"])
    if values:
        live.keys("Return", wait_ms=500)
    s2 = live.gui(C.state(name))
    return C.changed(s0, s1), C.changed(s1, s2), s2["hint"]


def once(live, lane, tool, starter, word, number):
    name = "N%d" % number
    begin(live, C.TOOLS[tool][0], name)
    starter(live, tool)
    if not lane.check(bool(live.gui(running)), "%s: starts" % word, [live.gui(shortcut(tool)), live.gui(where)]):
        return
    one, two, after = uses(live, tool, name)
    lane.check(one, "%s: the first use lands" % word)
    lane.check(not two and not after, "%s: ends after one use" % word, "second %s, hint %r" % (two, after))
    lane.check(live.gui(lambda doc: __import__("FoamGui").getDocument(doc.Name).getInEdit() is not None),
               "%s: the sketch is still in edit" % word)


def key(live, tool):
    press(live, live.gui(shortcut(tool)))


def external(live, lane):
    def box(doc):
        import FoamGui
        b = doc.addObject("Part::Box", "Box")
        b.Length, b.Width, b.Height = 12, 10, 1
        b.Placement.Base.x, b.Placement.Base.y = -14, -5
        doc.recompute()
        FoamGui.Selection.clearSelection()
    live.gui(box)
    begin(live, [], "EXT")
    count = lambda doc: len(doc.getObject("EXT").ExternalGeometry) and sum(  # noqa: E731
        len(subs) for _o, subs in doc.getObject("EXT").ExternalGeometry)
    for number, starter in enumerate((key, by_menu)):
        word = "Projection %s" % ("by key" if starter is key else "from a menu")
        starter(live, "Sketcher_Projection")
        lane.check(bool(live.gui(running)), "%s: starts" % word, live.gui(shortcut("Sketcher_Projection")))
        before = live.gui(count)
        C.use(live, [((-8, -5), (-14, 0))[number]])
        first = live.gui(count)
        C.use(live, [((-8, 5), (-2, 0))[number]])
        lane.check(first == before + 1 and live.gui(count) == first and not live.gui(running),
                   "%s: one edge, then it ends" % word, [before, first, live.gui(count), live.gui(running)])
        live.esc_to_idle() if live.gui(running) else None
        live.gui(S.armer("EXT"))
        time.sleep(0.4)
    live.gui(S.leave)
    live.gui(lambda doc: (doc.removeObject("EXT"), doc.removeObject("Box")) and None)


def beside_double(live, lane):
    """A second tool started while a double-clicked one runs works once; a view key does not end the first."""
    def ribbon(live, tool):
        C.start(live, tool, False)

    cases = (("Sketcher_CreateCircle", "FoamCAD_SketchRectangle3", ribbon, "a click on 3-Point Rectangle"),
             ("Sketcher_CreateCircle", "Sketcher_CreateLine", key, "the Line key"),
             ("Sketcher_CreateCircle", "Sketcher_CreateLine", by_menu, "Line from a menu"),
             ("Sketcher_CreateCircle", "Sketcher_CreateBSpline", key, "the B-spline key"),
             ("Sketcher_Dimension", "Sketcher_CreateLine", key, "the Line key"),
             ("Sketcher_ConstrainEqual", "Sketcher_Split", key, "the Split key"))
    for number, (held, tool, starter, how) in enumerate(cases):
        word = "%s double-clicked, then %s" % (held[9:], how)
        name = "D%d" % number
        begin(live, C.TOOLS[held][0], name)
        C.start(live, held, True)
        one, _none, hint = uses(live, held, name, second=False)
        lane.check(one and bool(hint), "%s: the first tool goes on" % word, hint)
        starter(live, tool)
        first, second, after = uses(live, tool, name)
        lane.check(first and not second and not after, "%s: it works once" % word,
                   "first %s, second %s, hint %r" % (first, second, after))
    for held in ("Sketcher_CreateLine", "Sketcher_Dimension", "Sketcher_Trimming"):
        name = "V" + held[9:]
        begin(live, C.TOOLS[held][0], name)
        C.start(live, held, True)
        keys = live.gui(shortcut("Std_ViewTop"))
        press(live, keys)
        live.gui(lambda doc: view(doc))
        one, two, hint = uses(live, held, name)
        lane.check(one and two and bool(hint), "%s double-clicked, then the Top view key %r: it goes on" % (held[9:], keys),
                   [one, two, hint])
        for _ in range(2):
            live.keys("Escape", wait_ms=300)
        time.sleep(0.5)
        in_edit = live.gui(lambda doc: __import__("FoamGui").getDocument(doc.Name).getInEdit() is not None)
        if in_edit:
            begin2 = live.gui(C.state(name))
            lane.check(not begin2["hint"], "%s: Esc ends it" % held[9:], begin2["hint"])
    live.gui(S.leave)


def view(doc):
    import FoamGui
    camera = FoamGui.getDocument(doc.Name).ActiveView.getCameraNode()
    camera.height.setValue(60)
    camera.position.setValue(-4, 0, 100)


def keys(live, lane):
    for number, tool in enumerate(BY_KEY):
        once(live, lane, tool, key, "%s by key" % tool[9:], number)
    live.gui(S.leave)


def menu(live, lane):
    for number, tool in enumerate(BY_MENU):
        once(live, lane, tool, by_menu, "%s from a menu" % tool[9:], 50 + number)
    live.gui(S.leave)


def scenario(live, lane):
    tag = os.environ.get("P24_CHECK_EVIDENCE", "")  # a folder ending in -menu runs that part alone
    parts = (external, keys, menu, beside_double)
    for part in [p for p in parts if re.search(r"-%s$" % p.__name__, tag)] or parts:
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - the next part still runs
            lane.check(False, "%s ran" % part.__name__, "%s: %s" % (type(exc).__name__, exc))
            live.esc_to_idle()


L.run(scenario, "bug4862_sketch_tool_keys_gui_check", timeout=1500)
