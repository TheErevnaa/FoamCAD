# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: the right-click menu, how a tool started from it ends, disabled tooltips, and one Paste (PLAN-037 d2).

BUG-4749: on the Surface tab a right-click on a face offers the usable surface tools of the minibar table.
BUG-4782: after a double click on Zoom Extents, Round from the menu or from the minibar closes after Done.
BUG-4783: with a drawing page in front, Turntable and Dynamic Grid say their own reason.
BUG-4750: an occurrence copied by any route is what every Paste (ribbon, tree menu, Ctrl+V) pastes.
Run: Distribution/gui_evidence.py --script Test/bug4749_menu_start_paste_gui_check.py --json <out>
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

NEED_3D = "3D view first"


def box(doc, name, x=0, size=20):
    obj = doc.addObject("Part::Box", name)
    obj.Length = obj.Width = obj.Height = size
    obj.Placement.Base = App.Vector(x, 0, 0)
    return obj


def scenario(live, lane):
    run = R.Run(live, lane)

    def ask(fn):
        return L.on_gui(lambda: fn(App.getDocument(run.doc)))

    def case(label, fn):
        try:
            live.esc_to_idle()
            fn()
        except Exception as exc:  # noqa: BLE001 - one case must not hide the next
            lane.check(False, "%s ran" % label, repr(exc)[:400])
        live.shot(label)

    def right_click(**where):
        for _attempt in range(4):
            live.ptr(action="click", button="right", wait_ms=900, **where)
            entries = live.menu_entries()
            if entries:
                return entries
            time.sleep(0.5)
        return []

    def menu_click(entry, **where):
        """Click *entry* of the open right-click menu. Another window coming to the front closes a menu: open it again."""
        for _attempt in range(5):
            reply, err = live.ptr(action="click", item=entry["text"], wait_ms=1500)
            if not err and reply.get("triggered") is not False:
                return
            right_click(**where)

    def surface_menu():
        def sheet(doc):
            obj = doc.addObject("Part::Plane", "Sheet")
            obj.Length = obj.Width = 30
        run.fresh("Surface", sheet)
        live.tab("Surface")
        time.sleep(1)
        entries = right_click(point=[15, 15, 0])

        def usable():
            import FoamGui
            from Gui.minibar import SURFACE_ACTIONS
            return [label for label, name, _icon in SURFACE_ACTIONS["Face"]
                    if FoamGui.Command.get(name) and FoamGui.Command.get(name).isActive()]
        wanted = L.on_gui(usable)
        shown = [str(e.get("text", "")).replace("&", "") for e in entries]
        lane.check(len(wanted) > 1 and all(label in shown for label in wanted),
                   "BUG-4749: the Surface tab's right-click offers the surface tools", {"usable": wanted, "menu": shown})
        extend = live.entry(entries, "Extend")
        if lane.check(extend is not None, "BUG-4749: Extend is in the menu"):
            menu_click(extend, point=[15, 15, 0])
            lane.check("Extend" in str(live.active().get("options_tool")), "BUG-4749: Extend opens from the menu",
                       live.active())
        else:
            live.keys("Escape", wait_ms=400)
        live.esc_to_idle()

    def one_use(route):
        def work():
            run.fresh("Once", lambda doc: box(doc, "Block"))
            live.tab(live.ribbon["Std_ViewFitAll"][0])
            live.ptr(action="double_click", widget="FoamCADRibbon_Std_ViewFitAll", wait_ms=900)
            live.tab("Design")
            live.ptr(action="click", point=[10, 0, 20], wait_ms=1200)
            if route == "menu":
                entry = live.entry(right_click(point=[10, 0, 20]), "Round")
                if not lane.check(entry is not None, "BUG-4782: Round is in the edge's menu"):
                    return
                menu_click(entry, point=[10, 0, 20])
            else:
                def find():
                    import FoamGui
                    from PySide6 import QtWidgets
                    from Gui.minibar import TOOLBAR_NAME
                    bar = FoamGui.getMainWindow().findChild(QtWidgets.QToolBar, TOOLBAR_NAME)
                    if bar is None or not bar.isVisible():
                        return None
                    action = next((a for a in bar.actions() if a.text() == "Round"), None)
                    at = bar.actionGeometry(action).center() if action is not None else None
                    return (TOOLBAR_NAME, [at.x(), at.y()]) if at is not None else None
                end = time.monotonic() + 5
                at = L.on_gui(find)
                while at is None and time.monotonic() < end:  # it follows the pick after a moment
                    time.sleep(0.2)
                    at = L.on_gui(find)
                if not lane.check(at is not None, "BUG-4782: the minibar shows Round for the edge"):
                    return
                live.ptr(action="click", widget=at[0], point=at[1], wait_ms=1500)
            lane.check(bool(live.active().get("options_tool")), "BUG-4782 %s: Round opened" % route, live.active())
            undo0 = run.undo()
            live.commit()
            undo1 = run.wait_undo(undo0)
            time.sleep(1.5)
            tool = live.active()
            lane.check(undo1 == undo0 + 1 and not tool.get("options_tool") and not tool.get("armed"),
                       "BUG-4782 %s: Round closes after Done" % route, [undo0, undo1, tool])
        return work

    def reasons():
        run.fresh("Page", lambda doc: box(doc, "Block"))
        ok, reply = live.ex("DRAWING.MAKE", source=["Block"], iso=False)
        lane.check(ok, "BUG-4783: a drawing is made", "" if ok else reply)

        def front():
            import FoamGui
            page = next(o for o in App.getDocument(run.doc).Objects if o.TypeId == "TechDraw::DrawPage")
            page.ViewObject.doubleClicked()
            return type(FoamGui.activeView()).__name__
        lane.note("view in front: %s" % L.on_gui(front))
        time.sleep(2)
        for command in ("FoamCAD_TurntableLive", "FoamCAD_DynamicGrid"):
            live._tab_shows(live.ribbon[command][0], "FoamCADRibbon_" + command)
            live.ptr(action="move", widget="FoamCADRibbon_" + command, wait_ms=1200)

            def tip():
                import FoamGui
                from PySide6 import QtWidgets
                button = FoamGui.getMainWindow().findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + command)
                return button.isEnabled(), button.toolTip()
            enabled, text = L.on_gui(tip)
            lane.check(not enabled and NEED_3D in text, "BUG-4783: %s says its own reason" % command, [enabled, text])

    def paste(copy_by, paste_by, older=True):
        def work():
            def fixture(doc):
                box(doc, "Loose", 60)
                box(doc, "Def", 120)
                asm = doc.addObject("Assembly::AssemblyObject", "Asm")
                link = doc.addObject("App::Link", "Comp")
                link.LinkedObject = doc.Def
                asm.addObject(link)
            run.fresh("Paste", fixture)

            def count(doc):
                return {"links": len([o for o in doc.Asm.Group if o.TypeId == "App::Link"]),
                        "bodies": len([o for o in doc.Objects if o.TypeId.startswith("Part::")])}
            for _attempt in range(6):  # the tree is still filling after the document opened
                if not live.tree_select("Loose")[0][1]:
                    break
                time.sleep(0.5)
            if older:
                live.keys("Ctrl+C", wait_ms=800)  # an older copy: must not come back
            live.tree_select("Comp")
            if copy_by == "tree":
                live.pick("FoamCADAssemblyTreeActions", "Copy occurrences")
            else:
                live.open_tool("FoamCAD_Copy")
            before, undo0 = ask(count), run.undo()
            if paste_by == "ribbon":
                live.open_tool("FoamCAD_Paste")
            elif paste_by == "tree":
                entry = live.entry(right_click(widget="FoamCADStructure", item="Asm"), "Paste")
                if not lane.check(entry is not None and entry.get("enabled") is not False,
                                  "BUG-4750: the tree menu offers Paste", entry):
                    live.keys("Escape", wait_ms=300)
                    return
                menu_click(entry, widget="FoamCADStructure", item="Asm")
            else:
                live.keys("Ctrl+V", wait_ms=1500)
            undo1 = run.wait_undo(undo0)
            after = ask(count)
            lane.check(after == dict(before, links=before["links"] + 1) and undo1 == undo0 + 1,
                       "BUG-4750: copied by %s, pasted by %s: one more linked occurrence" % (copy_by, paste_by),
                       {"before": before, "after": after, "undo": [undo0, undo1]})
            live.esc_to_idle()
            ask(lambda doc: doc.undo())
            lane.check(ask(count) == before, "BUG-4750: one Undo takes the %s paste back" % paste_by, ask(count))
        return work

    try:
        for label, fn in (("surface", surface_menu), ("menu", one_use("menu")), ("minibar", one_use("minibar")),
                          ("reasons", reasons), ("paste-first", paste("ribbon", "ribbon", older=False)),
                          ("paste-ribbon", paste("ribbon", "ribbon")),
                          ("paste-key", paste("tree", "key")), ("paste-tree", paste("tree", "tree"))):
            case(label, fn)
    finally:
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "bug4749_menu_start_paste_gui_check", timeout=600)
