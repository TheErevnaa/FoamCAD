# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: the Appearance form sends only what the user set (PLAN-037 d2).

BUG-4755: a new edge width on a red and a blue body leaves both colours and transparencies as they were, in the
preview too; a colour chosen in the form still goes to both.
BUG-4794: Default look, then red: the body is red (and has the other default values).
Run: Distribution/gui_evidence.py --script Test/bug4755_appearance_untouched_gui_check.py --json <out>
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

_run, L.run = L.run, (lambda *a, **k: None)  # that module runs its scenario at import: not here
try:
    import p24_w3a_route_gui_check as R  # noqa: E402
finally:
    L.run = _run
import FoamApp as App  # noqa: E402

RED, BLUE = (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)
SWATCH_RED = "FoamCADAppearanceSwatch3"  # #c94a3d
FORM = "FoamCADAppearanceDialog"


def scenario(live, lane):
    run = R.Run(live, lane)

    def ask(fn):
        return L.on_gui(lambda: fn(App.getDocument(run.doc)))

    def two(doc):
        for name, x, rgb, clear in (("Red", 0, RED, 0), ("Blue", 40, BLUE, 50)):
            obj = doc.addObject("Part::Box", name)
            obj.Length = obj.Width = obj.Height = 20
            obj.Placement.Base = App.Vector(x, 0, 0)
            obj.ViewObject.ShapeColor, obj.ViewObject.Transparency = rgb, clear

    def look(doc):
        out = {}
        for obj in (doc.Red, doc.Blue):
            view = obj.ViewObject
            out[obj.Name] = ("#%02x%02x%02x" % tuple(int(round(c * 255)) for c in tuple(view.ShapeColor)[:3]),
                             int(view.Transparency), round(float(view.LineWidth), 1))
        return out

    def picked():
        def read():
            import FoamGui
            return sorted(o.Name for o in FoamGui.Selection.getSelection())
        return L.on_gui(read)

    def open_form(*names):
        for _attempt in range(5):  # a tree still rebuilding after the document opened may miss a click
            live.tree_select(*names)
            if picked() == sorted(names):
                break
            time.sleep(0.5)
        live.open_tool("FoamCAD_Appearance")
        time.sleep(0.8)
        return FORM in str(live.ui().get("dialogs"))

    def width(text):
        live.ptr(action="click", widget="FoamCADAppearanceLineWidth", point=[20, 8], wait_ms=300)
        live.keys("Ctrl+A", widget="FoamCADAppearanceLineWidth", wait_ms=150)
        live.typ(text, widget="FoamCADAppearanceLineWidth", wait_ms=300)
        live.keys("Tab", widget="FoamCADAppearanceLineWidth", wait_ms=500)

    def ok():
        undo0 = run.undo()
        live.ptr(action="click", widget="FoamCADAppearanceButtons", item="OK", wait_ms=1500)
        return undo0, run.wait_undo(undo0)

    def case(label, fn):
        try:
            live.esc_to_idle()
            fn()
        except Exception as exc:  # noqa: BLE001 - one case must not hide the next
            lane.check(False, "%s ran" % label, repr(exc)[:400])
        live.shot(label)

    def untouched():
        run.fresh("Two", two)
        start = ask(look)
        lane.check(open_form("Red", "Blue"), "BUG-4755: the form opens for two bodies")
        width("4")
        undo = ok()
        after = ask(look)
        lane.check(undo[1] == undo[0] + 1 and after == {k: v[:2] + (4.0,) for k, v in start.items()},
                   "BUG-4755: only the edge width changed", {"before": start, "after": after, "undo": undo})
        ask(lambda doc: doc.undo())
        time.sleep(0.5)
        lane.check({k: v[:2] for k, v in ask(look).items()} == {k: v[:2] for k, v in start.items()},
                   "BUG-4755: one Undo leaves the colours", ask(look))

    def preview():
        run.fresh("Preview", two)
        start = ask(look)
        open_form("Red", "Blue")
        live.ptr(action="click", widget="FoamCADAppearanceTransparency", point=[15, 8], wait_ms=300)
        live.keys("Ctrl+A", widget="FoamCADAppearanceTransparency", wait_ms=150)
        live.typ("20", widget="FoamCADAppearanceTransparency", wait_ms=500)
        seen = ask(look)
        lane.check({k: v[:2] for k, v in seen.items()} == {k: (v[0], 20) for k, v in start.items()},
                   "BUG-4755: the preview of a transparency keeps each colour", seen)
        live.keys("Escape", wait_ms=800)
        live.keys("Escape", wait_ms=800) if FORM in str(live.ui().get("dialogs")) else None
        lane.check(ask(look) == start, "BUG-4755: Esc puts every body back", ask(look))

    def chosen():
        run.fresh("Chosen", two)
        open_form("Red", "Blue")
        live.ptr(action="click", widget=SWATCH_RED, wait_ms=600)
        undo = ok()
        after = ask(look)
        lane.check(undo[1] == undo[0] + 1 and {v[0] for v in after.values()} == {"#c94a3d"},
                   "BUG-4755: a colour chosen in the form goes to both bodies", after)
        lane.check([after["Red"][1], after["Blue"][1]] == [0, 50],
                   "BUG-4755: ... and leaves their transparency", after)

    def default_then_red():
        run.fresh("Default", two)
        open_form("Blue")
        live.ptr(action="click", widget="FoamCADAppearanceDefaultLook", wait_ms=600)
        live.ptr(action="click", widget=SWATCH_RED, wait_ms=600)
        seen = ask(look)["Blue"]
        undo = ok()
        after = ask(look)["Blue"]
        lane.check(seen[:2] == ("#c94a3d", 0), "BUG-4794: the preview is red", seen)
        lane.check(undo[1] == undo[0] + 1 and after[:2] == ("#c94a3d", 0),
                   "BUG-4794: Default look, then red, applied: red and opaque", {"after": after, "undo": undo})

    def default_alone():
        run.fresh("Plain", two)
        open_form("Blue")
        live.ptr(action="click", widget="FoamCADAppearanceDefaultLook", wait_ms=600)
        ok()

        def default(_doc):
            from foamcad.cad.assembly_operations import _default_shape_color
            return "#%02x%02x%02x" % tuple(int(round(c * 255)) for c in _default_shape_color()[:3])
        lane.check(ask(look)["Blue"][:2] == (ask(default), 0), "BUG-4794: Default look alone still works", ask(look))

    try:
        for label, fn in (("untouched", untouched), ("preview", preview), ("chosen", chosen),
                          ("default-red", default_then_red), ("default", default_alone)):
            case(label, fn)
    finally:
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "bug4755_appearance_untouched_gui_check", timeout=400)
