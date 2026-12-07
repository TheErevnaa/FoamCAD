# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 1-I round 2: a ribbon drop-down stays usable while only a variant in it is (BUG-3071), and Exit Isolation
leaves a boolean's consumed operands hidden (BUG-3073) (live).

Steps (input tools for the tools under test; fixtures and face selections over MCP / on the GUI thread):
1. BUG-3071. BoxA. Select BoxA.Face1, click Display > Focus on faces: focus is on. Clear the selection: Focus on faces
   itself is off (it needs a face), but its drop-down carries Exit Focus, which is on. The ribbon button stays enabled;
   a click on its face opens the drop-down (it does not run the disabled primary); Exit Focus in it is enabled and
   clicking it ends the focus.
2. BUG-3073. Cut = Part::Cut(Base, Tool) with both operands left visible, and a separate body Other. Select Cut,
   click Display > Isolate: Base, Tool and Other are hidden. Clear the selection, Display > Isolate > Exit Isolation:
   Other is shown again, Base and Tool stay hidden, Cut stays shown; one undo step. MCP route: the same isolate and a
   show of what MCP's isolate hid, minus consumed operands, gives the same visibility.
Run: python <gui_slot.py> <token> --runtime a --script Test/p24_w1i2_menu_isolate_gui_check.py --json <path>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

FOCUS = "FoamCAD_FocusFaces"
ISOLATE = "FoamCAD_IsolateSelection"


def probe(live, action):
    live.tab(live.ribbon[action][0])
    for _ in range(3):
        live.ui()  # the command poll and the ribbon refresh get time to run
    return live.c.tool("input_probe", widget="FoamCADRibbon_" + action)[0].get("widget") or {}


def open_menu(live, parent, point=None, want=None):
    """Click the ribbon control *parent* (its arrow, or *point*) and return the open menus' entries. BUG-3097: a
    menu another window closed (the reply says so) is opened again by the shared helper."""
    probe(live, parent)
    entries, open_menu.last = live.open_menu("FoamCADRibbon_" + parent, point=point, want=want)
    return entries


def click_entry(live, parent, label, point=None, wait_ms=1500):
    """Click entry *label* of the open drop-down of *parent*; a menu closed before the click is opened again."""
    out, err = live.ptr(action="click", item=label, wait_ms=wait_ms)
    if L.Live.entry_missed(out, err):
        return live.pick("FoamCADRibbon_" + parent, label, point=point, wait_ms=wait_ms)[1]
    return out, err


def click_face(live, action, wait_ms=1500):
    """Click the face of ribbon button *action* (left of its drop-down arrow), once the ribbon refresh has seen the
    selection just made (the button follows it on the next refresh tick)."""
    widget = probe(live, action)
    for _ in range(10):
        if widget.get("enabled"):
            break
        live.ui()
        widget = probe(live, action)
    geo = widget.get("geometry") or {}
    return live.ptr(action="click", widget="FoamCADRibbon_" + action,
                    point=[min(20, geo.get("width", 60) // 3), geo.get("height", 60) // 2], wait_ms=wait_ms)


def entry(entries, label):
    return L.Live.entry(entries, label)


def focus_on(live):
    return live.gui(lambda d: __import__("Gui.face_focus", fromlist=["active"]).active())


def button_state(live, action):
    """The ribbon button's state on the GUI thread: the command's own IsActive, the stored primary, the button."""
    def read(_doc):
        import FoamGui
        from PySide6 import QtWidgets
        from Gui import ribbon
        out = {"is_active": FoamGui.Command.get(action).isActive(),
               "registered": ribbon._registered_enabled(action), "draft": ribbon._draft_selection_reason(action),
               "buttons": len(FoamGui.getMainWindow().findChildren(QtWidgets.QToolButton, "FoamCADRibbon_" + action)),
               "selection": [x.ObjectName for x in FoamGui.Selection.getSelectionEx()]}
        for b in FoamGui.getMainWindow().findChildren(QtWidgets.QToolButton, "FoamCADRibbon_" + action):
            out.update(now=ribbon._primary_now(b, action), primary_on=getattr(b, "_foamcad_primary_on", None),
                       enabled=b.isEnabled(),
                       popup=int(b.popupMode().value) if hasattr(b.popupMode(), "value") else str(b.popupMode()),
                       menu=b.menu() is not None)
        return out
    return live.gui(read)


def visibility(live, *names):
    return live.gui(lambda d: {n: bool(d.getObject(n).Visibility) for n in names})


def make_cut(doc, prefix):
    import FoamApp as App
    import Part
    base = doc.addObject("Part::Feature", prefix + "Base")
    base.Shape = Part.makeBox(30, 30, 30)
    tool = doc.addObject("Part::Feature", prefix + "Tool")
    tool.Shape = Part.makeCylinder(8, 40, App.Vector(15, 15, -5))
    cut = doc.addObject("Part::Cut", prefix + "Cut")
    cut.Base, cut.Tool = base, tool
    other = doc.addObject("Part::Feature", prefix + "Other")
    other.Shape = Part.makeBox(10, 10, 10, App.Vector(60, 0, 0))
    doc.recompute()
    for obj in (base, tool, cut, other):
        obj.Visibility = True  # the operands are left visible, as a script or an import leaves them
    return [o.Name for o in (base, tool, cut, other)]


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="BoxA", length=mm(40), width=mm(40), height=mm(40))
    live.esc_to_idle()

    # 1. BUG-3071: Focus on faces off, Exit focus on
    live.select("BoxA.Face1")
    out = click_face(live, FOCUS, wait_ms=1000)
    lane.check(focus_on(live), "fixture: Focus on faces with BoxA.Face1 selected turns focus on", str(out)[:300])
    live.select()
    state = button_state(live, FOCUS)
    for _ in range(20):  # the ribbon refresh tick sees the empty selection: the primary goes off
        if state.get("primary_on") is False:
            break
        live.ui()
        state = button_state(live, FOCUS)
    lane.check(state.get("primary_on") is False and state.get("is_active") is False,
               "with nothing selected Focus on faces itself is off", str(state))
    widget = probe(live, FOCUS)
    lane.check(widget.get("enabled") is True, "with nothing selected the Focus on faces button stays enabled: "
               "Exit focus in its drop-down is live", str(widget.get("enabled")))
    geo = widget.get("geometry") or {}
    face = [min(20, geo.get("width", 60) // 3), geo.get("height", 60) // 2]
    entries = open_menu(live, FOCUS, point=face, want="Exit Focus")
    live.shot("1-focus-face-click")
    exit_entry = entry(entries, "Exit Focus")
    lane.check(exit_entry is not None, "a click on the button face opens the drop-down (the primary is off)",
               "%s click=%s" % ([e.get("text") for e in entries], str(getattr(open_menu, "last", ""))[:600]))
    lane.check(exit_entry is not None and exit_entry.get("enabled") is True, "Exit focus in it is enabled",
               str(exit_entry))
    if exit_entry is not None:
        click_entry(live, FOCUS, exit_entry.get("text"), point=face, wait_ms=1000)
    else:
        live.keys("Escape", wait_ms=300)
    lane.check(not focus_on(live), "Exit focus from the drop-down ends the focus")
    live.esc_to_idle()

    # 2. BUG-3073: Exit Isolation keeps consumed operands hidden
    base, tool, cut, other = live.gui(lambda d: make_cut(d, "G"))
    live.select(cut)
    out = click_face(live, ISOLATE, wait_ms=1500)
    after = visibility(live, base, tool, cut, other)
    lane.check(after == {base: False, tool: False, cut: True, other: False},
               "Isolate on the Cut hides its operands and the other body", "%s click=%s" % (after, str(out)[:300]))
    live.select()
    undo0 = live.undo() or 0
    entries = open_menu(live, ISOLATE, want="Exit Isolation")
    exit_entry = entry(entries, "Exit Isolation")
    lane.check(exit_entry is not None and exit_entry.get("enabled") is True,
               "Display > Isolate > Exit Isolation is enabled", str(exit_entry))
    if exit_entry is not None:
        click_entry(live, ISOLATE, "Exit Isolation")
    else:
        live.keys("Escape", wait_ms=300)
    gui = visibility(live, base, tool, cut, other)
    live.shot("2-exit-isolation")
    lane.check(gui == {base: False, tool: False, cut: True, other: True},
               "Exit Isolation shows the other body again and leaves Base and Tool hidden", str(gui))
    lane.check((live.undo() or 0) == undo0 + 1, "Exit Isolation is one undo step (%s -> %s)" % (undo0, live.undo()))

    # MCP route on a fresh copy of the fixture
    mbase, mtool, mcut, mother = live.gui(lambda d: make_cut(d, "M"))
    live.gui(lambda d: [setattr(d.getObject(n), "Visibility", False) for n in (base, tool, cut, other)])
    ok, v = live.ex("CAD.VISIBILITY.SET", objects=[mcut], visible=True, isolate=True)
    hidden = [n for n, shown in visibility(live, mbase, mtool, mother).items() if not shown]
    ok2, _v = live.ex("CAD.VISIBILITY.SET", objects=[mother], visible=True)
    mcp = visibility(live, mbase, mtool, mcut, mother)
    lane.note("MCP isolate hid %s" % hidden)
    lane.check(ok and ok2 and [mcp[n] for n in (mbase, mtool, mcut, mother)]
               == [gui[n] for n in (base, tool, cut, other)],
               "route diff: the GUI exit leaves the visibility MCP isolate + show of the other body leaves",
               "gui %s mcp %s" % (gui, mcp))
    live.esc_to_idle()
    lane.note("input retries under load: %s" % getattr(live, "retries", []))


L.run(scenario, "p24_w1i2_menu_isolate_gui_check")
