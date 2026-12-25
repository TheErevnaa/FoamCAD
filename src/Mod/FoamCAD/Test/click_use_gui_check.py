# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, owner rule OD-1 over a whole use: a tool started by a single click applies once and ends, whether Enter,
Done or a pick on another face applies it; started by a double click it goes on until Esc. Forms, tools with no form
(Shell), a loop form (Name Surface), a Draft tool, a key start after a double click, a view command beside an open
tool, and the double click on a drop-down entry (Line in a sketch).
Run: Distribution/gui_evidence.py --script Test/click_use_gui_check.py --json <out>
"""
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

#: tool: (picks, field to change and its text or None)
FORMS = {
    "FoamCAD_Pull": (["Box.Face6"], ("distance", "3 mm")),
    "FoamCAD_OffsetFace": (["Box.Face6"], ("distance", "2 mm")),
    "FoamCAD_Shell": (["Box.Face6"], None),
    "FoamCAD_Fillet": (["Box.Edge1"], None),
    "FoamCAD_Chamfer": (["Box.Edge1"], None),
    "FoamCAD_NameSurface": (["Box.Face6"], ("name", "Top")),
    "FoamCAD_NameVolume": (["Box"], None),
}


def box(doc):
    while doc.Objects:
        doc.removeObject(doc.Objects[0].Name)
    b = doc.addObject("Part::Box", "Box")
    b.Length, b.Width, b.Height = 30, 20, 10
    doc.recompute()
    import FoamGui
    from Gui import native_calls
    FoamGui.ActiveDocument.ActiveView.viewIsometric()
    native_calls.fit_all(FoamGui.ActiveDocument.ActiveView)  # no animation: BUG-4740


def wait_undo(live, before, seconds=12):
    end = time.monotonic() + seconds
    while time.monotonic() < end and (live.undo() or 0) <= before:
        time.sleep(0.3)
    time.sleep(0.8)
    return (live.undo() or 0) - before


def on(live):
    a = live.active()
    return bool(a.get("armed") or a.get("options_tool") or a.get("task_dialog"))


def notes_away(_doc):
    """Close the notification pop-up, as a user would: a click on it closes it and does not reach the view below."""
    import re
    import _qt_live
    said = []
    for w in _qt_live.top_level_widgets():
        if w.isVisible() and "NotificationLabel" in w.metaObject().className():
            said.append(" ".join(re.sub("<style.*?</style>|<[^>]+>", " ", w.text(), flags=re.S).split()))
            w.close()
    return said


def fresh(live):
    live.esc_to_idle()
    live.gui(box)


def forms(live, lane):
    for action, (picks, value) in FORMS.items():
        for double in (False, True):
            word = "%s %s" % (action, "double click" if double else "single click")
            fresh(live)
            live.select(*picks)
            if C.start(live, action, double) == "menu":
                lane.note("%s: only in a menu" % word)
                continue
            lane.check(on(live), "%s: the tool opens" % word, live.active())
            if live.active().get("options_tool"):
                lane.check(live.keep_open() is double, "%s: Keep tool open is %s" % (word, "on" if double else "off"),
                           live.keep_open())
            if value:
                live.set_field(value[0], value[1] + ("2" if double and value[0] == "name" else ""))  # names are unique
            undo = live.undo() or 0
            live.keys("Return", wait_ms=1200)
            if (live.undo() or 0) == undo and wait_undo(live, undo, 3) == 0:
                live.commit("Done")
            steps = wait_undo(live, undo)
            lane.check(steps == 1, "%s: one undo step" % word, "%s; %s" % (steps, str(live.panel().get("messages"))[:300]))
            lane.check(on(live) == double, "%s: %s" % (word, "still open after it" if double else "ended after it"),
                       live.active())
            live.shot(word.replace(" ", "_"))
            if double:
                live.esc_to_idle()
                lane.check(not on(live), "%s: Esc ends it" % word)


def pick_commit(live, lane):
    for double in (False, True):
        word = "Pull %s, applied by a pick on another face" % ("double click" if double else "single click")
        fresh(live)
        live.select("Box.Face6")
        C.start(live, "FoamCAD_Pull", double)
        typed = live.set_field("distance", "3 mm")
        live.gui(lambda _d: __import__("Gui.ribbon", fromlist=["x"])._launch("Std_ViewFitAll", False))  # the panel took room
        time.sleep(0.5)
        undo = live.undo() or 0
        hit = live.ptr(action="click", point=[15, 0, 4], wait_ms=1500)
        lane.check(wait_undo(live, undo) == 1, "%s: one undo step" % word,
                   "%s; %s; %s" % (str(typed)[:200], str(hit)[:700], str(live.panel().get("messages"))[:400]))
        lane.check(on(live) == double, "%s: %s" % (word, "goes on" if double else "ended"), live.active())
    live.esc_to_idle()


def stale(live, lane):
    fresh(live)
    live.select("Box.Face6")
    C.start(live, "FoamCAD_Pull", True)
    live.keys("Escape", wait_ms=500)
    live.select("Box.Face6")
    live.gui(lambda _d: __import__("Gui.options_host", fromlist=["x"]).run_once("FoamCAD_Pull")
             if hasattr(__import__("Gui.options_host", fromlist=["x"]), "run_once")
             else __import__("FoamGui").runCommand("FoamCAD_Pull"))
    time.sleep(1)
    lane.check(live.keep_open() is False, "a tool started by its key after a double click works once", live.keep_open())
    fresh(live)
    live.select("Box.Face6")
    C.start(live, "FoamCAD_Pull", True)
    live.gui(lambda _d: __import__("Gui.ribbon", fromlist=["x"])._launch("Std_ViewFitAll", False))
    time.sleep(0.5)
    lane.check(live.keep_open() is True, "Fit View beside a double-clicked tool leaves it staying open", live.keep_open())
    live.esc_to_idle()


def draft(live, lane):
    cases = [("Draft_Line", d, 2) for d in (False, False, False, True)] + [
        (a, d, n) for a, n in (("Draft_Rectangle", 2), ("Draft_Circle", 2), ("Draft_Point", 1)) for d in (False, True)]
    for action, double, clicks in cases:
        word = "%s %s" % (action, "double click" if double else "single click")
        fresh(live)
        C.start(live, action, double)
        said = live.gui(notes_away)
        if said:
            lane.note("%s: notification closed: %s" % (word, said))
        running = lambda _d: getattr(__import__("FoamApp"), "activeDraftCommand", None) is not None
        lane.check(live.gui(running), "%s: starts" % word)
        for p in ([36, 0, 0], [42, 9, 0])[:clicks]:
            live.ptr(action="move", point=p, wait_ms=150)
            live.ptr(action="click", point=p, wait_ms=500)
        time.sleep(1.5)
        # the line in the making of a second use is a Part::Feature
        made = live.gui(lambda d: [(o.Name, o.TypeId) for o in d.Objects if o.Name != "Box"])
        kinds = ("Part::FeaturePython", "Part::Part2DObjectPython")
        said = live.gui(lambda _d: __import__("FoamGui").getMainWindow().statusBar().currentMessage())
        lane.check(len([m for m in made if m[1] in kinds]) == 1, "%s: one object made" % word, [made, said])
        live.shot(word.replace(" ", "_"))
        lane.check(live.gui(running) == double, "%s: %s" % (word, "goes on" if double else "ended"))
        live.esc_to_idle()


def value_boxes(_doc):
    import FoamGui
    from PySide6 import QtWidgets
    return [w.accessibleName() for w in FoamGui.getMainWindow().findChildren(QtWidgets.QAbstractSpinBox)
            if w.isVisible() and w.accessibleName().startswith("ovp:")]


def menu_double(live, lane):
    for number, double in enumerate((False, True)):
        word = "Line in the drop-down, %s" % ("double click" if double else "single click")
        live.esc_to_idle()
        name = "M%d" % number
        live.ex("CAD.SKETCH.CREATE", name=name, plane="XY")
        live.gui(S.armer(name))

        def click(doc, twice=double):
            __import__("Gui.ribbon", fromlist=["x"])._trigger_menu_action("Sketcher_CreateLine")
            if twice:
                C.second_click(doc)

        live.gui(lambda doc: __import__("PySide6.QtCore").QtCore.QTimer.singleShot(0, lambda: click(doc)))
        time.sleep(0.8)
        live.ptr(action="move", point=[-13.4, -8.4, 0], wait_ms=400)
        boxes = live.gui(value_boxes)
        lane.check(sorted(boxes) == ["ovp:x", "ovp:y"], "%s: one X and one Y box in the view" % word, boxes)
        s0 = live.gui(C.state(name))
        C.use(live, [(-13, -8), (-4, -6)])
        s1 = live.gui(C.state(name))
        C.use(live, [(4, 6), (11, 9)])
        s2 = live.gui(C.state(name))
        lane.check(len(s0["geo"]) == 0 and C.changed(s0, s1), "%s: the first line lands" % word, [s0, s1])
        lane.check(C.changed(s1, s2) == double, "%s: %s" % (word, "goes on" if double else "ended"))
        live.gui(S.leave)


def scenario(live, lane):
    tag = os.environ.get("P24_CHECK_EVIDENCE", "")  # a folder ending in -draft runs that part alone
    parts = (forms, pick_commit, stale, draft, menu_double)
    for part in [p for p in parts if tag.endswith("-" + p.__name__)] or parts:
        try:
            part(live, lane)
        except Exception as exc:  # noqa: BLE001 - the next part still runs
            lane.check(False, "%s ran" % part.__name__, "%s: %s" % (type(exc).__name__, exc))


L.run(scenario, "click_use_gui_check", timeout=1500)
