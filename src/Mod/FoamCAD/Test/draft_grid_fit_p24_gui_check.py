# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-I, BUG-2886: one grid concept -- the Drafting grid follows the model, and gives way to a sketch.

* A 100 m box: View > Show > Grid (input_pointer on the ribbon) shows a Drafting grid whose lines span at least
  1.5 x the model (it was a fixed 100 mm square: 1 mm spacing, 100 lines).
* The same box moved 10 km along X: the grid is centred on the model's nearest main line, not on the origin.
* A sketch opened for editing hides the Drafting grid (the sketch shows its own); leaving it shows the grid again.
* A new document's view (File > New Project) starts without a Drafting grid while the first view's stays on: the
  grid state is per view, not carried across documents.

Fixtures over MCP (facade): the box and its move, a sketch. Entering and leaving edit is fixture set-up on the GUI
thread; the grid trackers (spacing, line count, centre, visibility) are read on the GUI thread.
Run: python <gui_slot.py> <token> --runtime j --script Test/draft_grid_fit_p24_gui_check.py --json <out>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

SIZE = 100_000.0  # mm
OFFSET = 10_000_000.0  # mm


def grid(_doc):
    """The active view's Drafting grid: spacing, lines, centre, visibility; plus every view's visibility."""
    import FoamGui
    snapper = getattr(FoamGui, "Snapper", None)
    if snapper is None:
        return {"snapper": False}
    snapper.setTrackers(update_grid=False)
    g = snapper.grid
    t = g.trans.translation.getValue()
    views = [bool(tracker.Visible) for tracker in snapper.trackers[1]]
    import FoamApp
    rot = FoamApp.Rotation(*g.trans.rotation.getValue().getValue())
    shift = FoamApp.Vector(float(t[0]), float(t[1]), float(t[2]))
    axes = [rot.multVec(FoamApp.Vector(*map(float, p.getValue()))) + shift for p in g.coords3.point.getValues()]
    return {"snapper": True, "space": float(g.space), "lines": int(g.numlines), "visible": bool(g.Visible),
            "centre": [round(float(t[0]), 3), round(float(t[1]), 3), round(float(t[2]), 3)], "views": views,
            "axes": [[round(a.x, 3), round(a.y, 3), round(a.z, 3)] for a in axes],
            "doc": FoamGui.ActiveDocument.Document.Name if FoamGui.ActiveDocument else None}


def fit_view(_doc):
    import FoamGui
    FoamGui.ActiveDocument.ActiveView.viewIsometric()
    FoamGui.SendMsgToActiveView("ViewFit")


def edit(name):
    def go(doc):
        import FoamGui
        gdoc = FoamGui.getDocument(doc.Name)
        if name is None:
            if gdoc.getInEdit() is not None:
                gdoc.resetEdit()
        else:
            gdoc.setEdit(name)
        return gdoc.getInEdit() is not None
    return go


def documents(_doc):
    import FoamApp
    return sorted(FoamApp.listDocuments())


def back_to(name):
    def go(_doc):
        import FoamApp
        import FoamGui
        FoamApp.setActiveDocument(name)
        FoamGui.getDocument(name).ActiveView  # noqa: B018 - activates the view's window
        mdi = FoamGui.getMainWindow()
        from PySide6 import QtWidgets
        area = mdi.findChild(QtWidgets.QMdiArea)
        for sub in area.subWindowList():
            if name in sub.windowTitle():
                area.setActiveSubWindow(sub)
        return FoamApp.ActiveDocument.Name
    return go


def close_doc(name):
    def go(_doc):
        import FoamApp
        if name in FoamApp.listDocuments():
            FoamApp.closeDocument(name)
    return go


def toggle_grid(live):
    live.tab(live.ribbon["Draft_ToggleGrid"][0])
    return live.ptr(action="click", widget="FoamCADRibbon_Draft_ToggleGrid", wait_ms=1500)


def scenario(live, lane):
    mm = live.mm
    live.esc_to_idle()
    if not lane.check(live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Big", length=mm(SIZE), width=mm(SIZE),
                              height=mm(SIZE / 10))[0], "fixture: a 100 m box"):
        return
    live.gui(fit_view)
    g0 = live.gui(grid)
    if g0.get("visible"):
        toggle_grid(live)  # start from no grid
    toggle_grid(live)
    g1 = live.gui(grid)
    lane.note("100 m box: %s" % g1)
    lane.check(g1.get("visible"), "View > Show > Grid shows the Drafting grid", g1)
    lane.check(g1.get("space", 0) * g1.get("lines", 0) >= 1.5 * SIZE,
               "the grid spans at least 1.5 x the 100 m model (%s mm x %s lines)" % (g1.get("space"),
                                                                                    g1.get("lines")))
    lane.check(g1.get("space", 0) * g1.get("lines", 0) <= 5 * 1.5 * SIZE,
               "and not more than one 1-2-5 step beyond it", g1)
    axes = g1.get("axes") or []
    lane.check(len(axes) == 4 and axes[0] != axes[1] and axes[2] != axes[3]
               and all(abs(p[1]) < 1e-3 for p in axes[:2]) and all(abs(p[0]) < 1e-3 for p in axes[2:]),
               "BUG-3184: the coloured axes run through the global origin (world y=0 and x=0), not the grid centre "
               "%s" % g1.get("centre"), axes)
    live.shot("grid-100m")

    # 10 km away: the grid follows the model
    ok, reply = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Far", length=mm(SIZE), width=mm(SIZE),
                        height=mm(SIZE / 10), position=[mm(OFFSET), mm(0), mm(0)])
    lane.check(ok, "fixture: the same box 10 km along X", str(reply)[:200])
    live.ex("CAD.VISIBILITY.SET", objects=["Big"], visible=False)
    live.gui(fit_view)
    toggle_grid(live)
    toggle_grid(live)
    g2 = live.gui(grid)
    lane.note("10 km offset: %s" % g2)
    centre_x = g2.get("centre", [0])[0]
    half = g2.get("space", 0) * g2.get("lines", 0) / 2
    lane.check(g2.get("visible") and abs(centre_x - (OFFSET + SIZE / 2)) <= half / 2,
               "the grid is centred on the model 10 km away (centre x %s mm, model centre %s mm)"
               % (centre_x, OFFSET + SIZE / 2), g2)
    axes = g2.get("axes") or []
    lane.check(len(axes) == 4 and axes[0] != axes[1] and all(abs(p[1]) < 1e-3 for p in axes[:2])
               and axes[2] == axes[3] and abs(axes[2][0]) < 1e-3,
               "BUG-3184: 10 km out, the X axis is drawn on world y=0 and the Y axis (world x=0, outside the grid) "
               "is not drawn", axes)
    live.shot("grid-10km")
    live.ex("CAD.VISIBILITY.SET", objects=["Big"], visible=True)

    # a sketch in edit hides the Drafting grid; leaving shows it again
    lane.check(live.ex("CAD.SKETCH.CREATE", name="GSK", plane="XY")[0], "fixture: a sketch")
    before = live.gui(grid)
    live.gui(edit("GSK"))
    during = live.gui(grid)
    live.shot("grid-in-sketch")
    live.gui(edit(None))
    after = live.gui(grid)
    lane.note("sketch edit: before %s during %s after %s" % (before.get("views"), during.get("views"),
                                                            after.get("views")))
    lane.check(before.get("visible"), "the Drafting grid shows before the sketch is edited", before)
    lane.check(not any(during.get("views") or [True]), "no Drafting grid shows while the sketch is in edit",
               during.get("views"))
    lane.check(after.get("visible"), "leaving the sketch shows the Drafting grid again", after)

    # per view, not carried across documents
    home = live.gui(lambda d: d.Name)
    first = live.gui(documents)
    live.tab(live.ribbon["FoamCAD_DocCreate"][0])
    reply = live.ptr(action="click", widget="FoamCADRibbon_FoamCAD_DocCreate", wait_ms=2500)
    if "New FoamCAD project" in str(reply):  # the name dialog
        live.typ("GridFresh", wait_ms=200)
        live.keys("Return", wait_ms=2500)
    new = [d for d in live.gui(documents) if d not in first]
    lane.check(len(new) == 1, "File > New Project opens one new document", new)
    fresh = live.gui(grid)
    lane.note("new document: %s" % fresh)
    lane.check(fresh.get("doc") in new and not fresh.get("visible"),
               "the new document's view starts without a Drafting grid", fresh)
    lane.check(any(fresh.get("views") or []), "the first document's grid is still on in its own view",
               fresh.get("views"))
    for name in new:
        live.gui(close_doc(name))
    live.gui(back_to(home))
    toggle_grid(live)  # leave the grid off


L.run(scenario, "draft_grid_fit", timeout=600)
