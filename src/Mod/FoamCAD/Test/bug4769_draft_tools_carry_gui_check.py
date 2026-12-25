# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI, PLAN-037 guard G4 (BUG-4769, 4754, 4797, 4820): what the Drafting panel and tray show arrives on the object,
for every draw tool. Each tool is drawn with real clicks twice:

- with a Name typed and a Layer chosen in its panel and Draft's "Make face" setting on: the object has that label, is
  on that layer, has Make face on and Draft's own view provider (a double click opens Draft Edit);
- in Construction Mode with "Make face" off: it is in the construction group, in its colour, with Make face off.

Line is also drawn with "Use Part primitives" on, where the tool keeps the stock commit. One Undo takes the object, its
name and its layer back; Esc in a started tool makes nothing.
Run: Distribution/gui_evidence.py --script Test/bug4769_draft_tools_carry_gui_check.py --json <out>
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

NAME = "bug4769_draft_tools_carry_gui_check"
FINISH = "finish"
#: tool -> (clicks, or drags (from x, y, to x, y), relative to its own 20 mm cell, the view provider stock Draft gives the object)
TOOLS = {
    "Draft_Line": ([(0, 0), (9, 4)], "ViewProviderWire"),
    "Draft_Wire": ([(0, 0), (9, 0), (9, 7), FINISH], "ViewProviderWire"),
    "Draft_Rectangle": ([(0, 0), (9, 6)], "ViewProviderRectangle"),
    "Draft_Circle": ([(5, 4), (9, 4)], "ViewProviderDraft"),
    "Draft_Arc": ([(5, 4), (9, 4), (9, 5), (5, 8)], "ViewProviderDraft"),
    "Draft_Arc_3Points": ([(0, 0), (4, 5), (9, 1)], "ViewProviderDraft"),
    "Draft_Polygon": ([(5, 4), (9, 4)], "ViewProviderDraft"),
    "Draft_Ellipse": ([(0, 0), (9, 5)], "ViewProviderDraft"),
    "Draft_BSpline": ([(0, 0), (4, 6), (9, 1), FINISH], "ViewProviderBSpline"),
    "Draft_BezCurve": ([(0, 0), (4, 6), (9, 1), FINISH], "ViewProviderBezCurve"),
    "Draft_CubicBezCurve": ([(0, 0, 3, 6), (9, 1, 9, 6), FINISH], "ViewProviderBezCurve"),
    "Draft_Point": ([(4, 4)], "ViewProviderPoint"),
}
PANEL = "FoamCADDraftPlacement_"


def objects(doc):
    return [o.Name for o in doc.Objects]


def setting(**values):
    def put(_doc):
        from draftutils import params
        old = {key: params.get_param(key) for key in values}
        for key, value in values.items():
            params.set_param(key, value)
        return old
    return put


def ready(doc):
    """A Draft layer and the Top plane; grid and snaps off, so a click is where it points."""
    import Draft
    import FoamGui
    import WorkingPlane
    layer = Draft.make_layer("G4Layer")
    doc.recompute()
    WorkingPlane.get_working_plane().set_to_top()
    if FoamGui.Snapper.isEnabled("Lock"):
        FoamGui.runCommand("Draft_Snap_Lock")
    return layer.Name


def look(_doc):
    """The still Top view over all the cells; set again for every tool, as drawing can refit the view."""
    import FoamGui
    view = FoamGui.ActiveDocument.ActiveView
    view.setAnimationEnabled(False)
    view.viewTop()
    view.setCameraType("Orthographic")
    view.getCameraNode().height.setValue(110)
    view.getCameraNode().position.setValue(45, 30, 100)


def running(_doc):
    import FoamApp
    return getattr(getattr(FoamApp, "activeDraftCommand", None), "featureName", None)


def facts(name):
    def read(doc):
        import FoamGui
        from draftutils import params
        o = doc.getObject(name)
        v = o.ViewObject
        colour = params.get_param("constructioncolor")
        return {"label": o.Label, "type": o.TypeId, "provider": type(getattr(v, "Proxy", None)).__name__,
                "layers": [p.Name for p in doc.Objects if hasattr(getattr(p, "Proxy", None), "addObject")
                           and o in (getattr(p, "Group", None) or ())],
                "face": getattr(o, "MakeFace", None),
                "groups": [p.Name for p in doc.Objects if p.TypeId == "App::DocumentObjectGroup" and o in p.Group],
                "line": tuple(round(c, 2) for c in v.LineColor[:3]) if hasattr(v, "LineColor") else None,
                "want_line": tuple(round(((colour >> s) & 255) / 255.0, 2) for s in (24, 16, 8)),
                "transparency": getattr(v, "Transparency", None), "undo": list(doc.UndoNames[:2]),
                "construction": FoamGui.draftToolBar.isConstructionMode()}
    return read


def combo_text(name):
    def read(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        found = [w for w in FoamGui.getMainWindow().findChildren(QtWidgets.QComboBox, name) if w.isVisible()]
        return found[0].currentText() if found else None
    return read


def fill(live, name):
    """Type the Name and choose the Layer in the open Draft panel, as a user does; what the layer box then shows
    (None in a panel without them)."""
    if live.gui(combo_text(PANEL + "layer")) is None:
        return None
    live.ptr(action="click", widget=PANEL + "name", wait_ms=300)
    live.typ(name, wait_ms=300)
    for _try in range(4):  # a popup another window closed under the click is opened again
        live.ptr(action="click", widget=PANEL + "layer", wait_ms=400)
        live.ptr(action="click", item="G4Layer", wait_ms=600)
        if live.gui(combo_text(PANEL + "layer")) == "G4Layer":
            break
    return live.gui(combo_text(PANEL + "layer"))


def start(live, action):
    if action in live.ribbon:
        return live.open_tool(action, wait_ms=900)
    live.gui(lambda _d: __import__("FoamGui").runCommand(action))  # Cubic Bezier has no ribbon button
    return time.sleep(0.9)


def draw(live, action, cell, clicks):
    for spot in clicks:
        if spot == FINISH:
            live.ptr(action="click", widget="finishButton", wait_ms=500)
            continue
        point = [cell[0] + spot[0], cell[1] + spot[1], 0]
        if len(spot) == 4:
            live.ptr(action="drag", path=[point, [cell[0] + spot[2], cell[1] + spot[3], 0]], steps=6, wait_ms=500)
            continue
        live.ptr(action="move", point=point, wait_ms=120)
        live.ptr(action="click", point=point, wait_ms=350)


def made_since(live, before, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        new = [n for n in live.gui(objects) if n not in before]
        new = [n for n in new if live.gui(lambda d, n=n: d.getObject(n).TypeId) != "App::DocumentObjectGroup"]
        if new and live.gui(running) is None:
            time.sleep(0.6)  # the finished drawing replaced the one in the making
            return [n for n in live.gui(objects) if n not in before
                    and live.gui(lambda d, n=n: d.getObject(n).TypeId) != "App::DocumentObjectGroup"]
        time.sleep(0.3)
    return []


def one(live, lane, action, cell, name):
    """Draw with *action*; the facts of the one object it made, or None."""
    live.esc_to_idle()
    live.gui(look)
    before = live.gui(objects)
    start(live, action)
    if not lane.check(live.gui(running) is not None, "%s: starts" % action):
        return None, before
    if name:
        shown = fill(live, name)
        lane.check(shown == "G4Layer", "%s: the panel has Name and Layer" % action, shown)
    draw(live, action, cell, TOOLS[action][0])
    new = made_since(live, before)
    if not lane.check(len(new) == 1, "%s: one object made" % action, new):
        live.shot("none_" + action)
        return None, before
    return dict(live.gui(facts(new[0])), name=new[0]), before


def cells():
    return {action: (20 * (i % 4), 20 * (i // 4)) for i, action in enumerate(TOOLS)}


def carried(live, lane, layer):
    live.gui(setting(MakeFaceMode=True))
    for action, cell in cells().items():
        name = "G4" + action[6:]
        got, _before = one(live, lane, action, cell, name)
        if got is None:
            continue
        lane.check(got["label"] == name, "%s: the typed Name" % action, got)
        lane.check(got["layers"] == [layer], "%s: the chosen Layer" % action, got["layers"])
        if got["face"] is not None:
            lane.check(got["face"] is True, "%s: Make face on" % action, got["face"])
        lane.check(got["provider"] == TOOLS[action][1], "%s: Draft's own view provider" % action, got["provider"])
    live.shot("carried")


def ends(live, lane, layer):
    """Undo, Esc, the double click, and the stock commit."""
    got, before = one(live, lane, "Draft_Line", (80, 0), "G4Undo")
    if got:
        live.ptr(action="double_click", widget="FoamCADStructure", item="G4Undo", wait_ms=1500)
        lane.check(live.gui(running) == "Edit", "a double click on the line in the tree opens Draft Edit", live.gui(running))
        live.esc_to_idle()
        live.gui(lambda d: d.undo())
        time.sleep(0.5)
        lane.check(live.gui(objects) == before, "one Undo takes the line, its name and its layer back",
                   [n for n in live.gui(objects) if n not in before])
    live.gui(look)
    before, undo = live.gui(objects), live.undo()
    start(live, "Draft_Line")
    live.ptr(action="click", point=[80, 40, 0], wait_ms=400)
    live.esc_to_idle()
    time.sleep(0.8)
    lane.check(live.gui(objects) == before and live.undo() == undo, "Esc after the first point makes nothing",
               live.gui(objects))
    live.gui(setting(UsePartPrimitives=True))
    got, _before = one(live, lane, "Draft_Line", (80, 20), "G4Primitive")
    live.gui(setting(UsePartPrimitives=False))
    if got:
        lane.check(got["type"] == "Part::Line", "Use Part primitives: a Part line (stock commit)", got["type"])
        lane.check(got["label"] == "G4Primitive" and got["layers"] == [layer],
                   "Use Part primitives: the typed Name and the chosen Layer", got)


def construction(live, lane, _layer):
    live.gui(setting(MakeFaceMode=False))
    live.esc_to_idle()
    live.open_tool("Draft_ToggleConstructionMode", wait_ms=800)
    on = lambda _d: __import__("FoamGui").draftToolBar.isConstructionMode()  # noqa: E731
    lane.check(live.gui(on), "Construction Mode is on")
    for action, cell in cells().items():
        got, _before = one(live, lane, action, (cell[0] + 4, cell[1] + 8), None)
        if got is None:
            continue
        lane.check(got["groups"] == ["Draft_Construction"], "%s: in the construction group" % action, got["groups"])
        lane.check(got["line"] == got["want_line"] and got["transparency"] == 80,
                   "%s: in the construction colour" % action, got)
        if got["face"] is not None:
            lane.check(got["face"] is False, "%s: Make face off" % action, got["face"])
    live.shot("construction")
    live.open_tool("Draft_ToggleConstructionMode", wait_ms=800)
    lane.check(not live.gui(on), "Construction Mode is off again")


def scenario(live, lane):
    tag = os.environ.get("P24_CHECK_EVIDENCE", "")  # a folder ending in -ends runs that part alone
    old = live.gui(setting(MakeFaceMode=True, UsePartPrimitives=False))
    layer = live.gui(ready)
    parts = (carried, ends, construction)
    try:
        for part in [p for p in parts if tag.endswith("-" + p.__name__)] or parts:
            try:
                part(live, lane, layer)
            except Exception as exc:  # noqa: BLE001 - the next part still runs
                lane.check(False, "%s ran" % part.__name__, "%s: %s" % (type(exc).__name__, exc))
    finally:
        live.gui(setting(**old))


L.run(scenario, NAME, timeout=900)
