# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 1-I: Align to Selection (BUG-2778), Exit Isolation after an MCP isolate (BUG-2782) and Measure with two
bodies (BUG-2787), each compared with its MCP route (live).

Steps (input tools for the tool under test; fixtures, selections of faces and the MCP routes over MCP):
1. BoxA 40 mm. With nothing selected Display > Align to Selection is disabled. For BoxA.Face1, Face3, Face6: select
   the face, click Align to Selection, read the view orientation; reset; MCP view_set align_to=BoxA.FaceN; the two
   orientations are the same rotation.
2. BoxA, BoxB. MCP CAD.VISIBILITY.SET isolate BoxA (BoxB hidden). With nothing selected Display > Isolate (whose
   drop-down carries it) stays enabled and Isolate > Exit Isolation is enabled;
   clicking it shows BoxB again in one undo step. Route diff (harness/route_diff) of the document after the GUI exit
   vs after an MCP isolate + MCP show: same visibility.
3. Select BoxA and BoxB in the Structure tree; Measure > Done: the full report measures both bodies, and equals MCP
   CAD.MEASURE entities=[BoxA, BoxB]. One body (BoxA) still gives the body report MCP target=BoxA gives.
The GUI measure report is read by wrapping Gui.commands.show_result_in_inspect (it still shows the report), as the
PLAN-023 L4 measure check did.
Run: python <gui_slot.py> <token> --runtime a --script Test/p24_w1i_align_isolate_measure_gui_check.py --json <path>
"""
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from harness import route_diff  # noqa: E402

ALIGN = "FoamCAD_AlignToSelection"
QUANTITIES = ["distance", "angle", "radius", "area"]
CAPTURED = []


def same_rotation(a, b, tol=1e-4):
    if not a or not b:
        return False, None
    dot = abs(sum(x * y for x, y in zip(a, b)))
    return abs(dot - 1.0) < tol, round(dot, 6)


def enabled(live, action):
    """Is the ribbon control of *action* enabled (its tab shown first; the command poll given time to run)."""
    live.tab(live.ribbon[action][0])
    for _ in range(3):
        live.ui()
    probe = live.c.tool("input_probe", widget="FoamCADRibbon_" + action)[0]
    return (probe.get("widget") or {}).get("enabled")


def menu_entry(live, parent, label):
    """Open the drop-down of ribbon control *parent* and return its *label* entry (text, enabled); None when the
    drop-down does not open (a disabled button: its arrow is disabled with it)."""
    live.tab(live.ribbon[parent][0])
    for _attempt in range(3):
        probe = live.c.tool("input_probe", widget="FoamCADRibbon_" + parent)[0]
        widget = probe.get("widget") or {}
        if widget.get("enabled") is False:
            return None
        geo = widget.get("geometry") or {}
        live.ptr(action="click", widget="FoamCADRibbon_" + parent,
                 point=[geo.get("width", 60) - 8, geo.get("height", 60) // 2], wait_ms=500)
        for menu in live.ui().get("menus") or []:
            for entry in menu.get("entries") or menu.get("actions") or []:
                if str(entry.get("text", "")).replace("&", "") == label:
                    return entry
    return None


def settled_orientation(live, limit=8.0):
    """The view orientation once it stops changing: the GUI command turns the view with the navigation animation
    (MCP view_set turns it off), so the end of the turn is what the user sees."""
    end = time.time() + limit
    last = (live.ui().get("view") or {}).get("orientation")
    while time.time() < end:
        live.c.tool("input_probe", widget="FoamCADRibbonTabs")  # a round trip: the event loop runs the animation
        now = (live.ui().get("view") or {}).get("orientation")
        if now and last and max(abs(a - b) for a, b in zip(now, last)) < 1e-7:
            return now
        last = now
    return last


def visibility(live, *names):
    return live.gui(lambda d: {n: bool(d.getObject(n).Visibility) for n in names})


def install_spy(_doc):
    from Gui import commands

    original = commands.show_result_in_inspect

    def spy(title, result, summary=""):
        CAPTURED.append((title, receipt(result)))
        return original(title, result, summary)

    commands._p24_w1i_show = original
    commands.show_result_in_inspect = spy


def remove_spy(_doc):
    from Gui import commands
    if hasattr(commands, "_p24_w1i_show"):
        commands.show_result_in_inspect = commands._p24_w1i_show


def plain(value):
    value = getattr(value, "value", value)
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, (int, float, str, bool)) or value is None:
        return value
    return str(value)


def receipt(result):
    if result is None:
        return None
    return {"status": str(getattr(result, "status", "")),
            "artifacts": {a.kind: plain(a.payload) for a in getattr(result, "artifacts", ())}}


def numbers_differ(a, b, path=""):
    out = []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            out += numbers_differ(a.get(k), b.get(k), path + "." + k)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            out += numbers_differ(x, y, "%s[%d]" % (path, i))
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        if not math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6):
            out.append("%s: %s vs %s" % (path, a, b))
    elif a != b:
        out.append("%s: %s vs %s" % (path, a, b))
    return out


def gui_measure(live, *names):
    live.esc_to_idle()
    live.select()  # clear
    live.tree_select(*names)
    live.open_tool("FoamCAD_Measure", wait_ms=1500)
    count = len(CAPTURED)
    live.commit("Done", wait_ms=2500)
    end = time.time() + 30
    while time.time() < end and len(CAPTURED) <= count:
        live.ui()
    live.esc_to_idle()
    return CAPTURED[count][1] if len(CAPTURED) > count else None


def mcp_measurement(live, **params):
    ok, v = live.ex("CAD.MEASURE", quantities=QUANTITIES, **params)
    found = [a.get("payload") for a in (v or {}).get("artifacts") or [] if a.get("kind") == "measurement"]
    return ok, (found or [None])[0], v


def scenario(live, lane):
    mm = live.mm
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="BoxA", length=mm(40), width=mm(40), height=mm(40))
    live.esc_to_idle()

    # 1. Align to Selection == view_set align_to (BUG-2778)
    live.select()
    lane.check(enabled(live, ALIGN) is False, "Align to Selection is disabled with nothing selected",
               "enabled=%s" % enabled(live, ALIGN))
    for sub in ("Face1", "Face3", "Face6"):
        live.c.tool("view_set", camera="iso")
        live.select("BoxA." + sub)
        out, err = live.open_tool(ALIGN, wait_ms=1000)
        gui = settled_orientation(live)
        live.c.tool("view_set", camera="iso")
        value, error = live.c.tool("view_set", align_to="BoxA." + sub)
        mcp = (live.ui().get("view") or {}).get("orientation")
        same, dot = same_rotation(gui, mcp)
        lane.check(not err and same, "Align to Selection on BoxA.%s (GUI) == view_set align_to (MCP)" % sub,
                   "gui %s mcp %s |q.q|=%s click=%s" % (gui, mcp, dot, str(out)[:120]))
    live.select()

    # 2. Exit Isolation after an MCP isolate (BUG-2782)
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="BoxB", length=mm(20), width=mm(20), height=mm(20),
            position=[mm(80), mm(0), mm(0)])
    live.esc_to_idle()
    ok, v = live.ex("CAD.VISIBILITY.SET", objects=["BoxA"], visible=True, isolate=True)
    lane.check(ok and visibility(live, "BoxA", "BoxB") == {"BoxA": True, "BoxB": False},
               "fixture: MCP isolate BoxA hides BoxB", str(visibility(live, "BoxA", "BoxB")))
    entry = menu_entry(live, "FoamCAD_IsolateSelection", "Exit Isolation")
    live.shot("2-isolate-menu")
    lane.check(entry is not None and entry.get("enabled") is True,
               "after an MCP isolate Display > Isolate > Exit Isolation is enabled", str(entry))
    undo0 = live.undo() or 0
    if entry is not None:
        live.ptr(action="click", item="Exit Isolation", wait_ms=1500)
    else:
        live.keys("Escape", wait_ms=300)
    shown = visibility(live, "BoxA", "BoxB")
    lane.check(shown == {"BoxA": True, "BoxB": True}, "Exit Isolation shows BoxB again", str(shown))
    lane.check((live.undo() or 0) == undo0 + 1, "Exit Isolation is one undo step (%s -> %s)" % (undo0, live.undo()))
    gui_cap = live.gui(lambda d: route_diff.capture_document(d, undo_steps=1))
    live.ex("CAD.VISIBILITY.SET", objects=["BoxA"], visible=True, isolate=True)
    live.ex("CAD.VISIBILITY.SET", objects=["BoxB"], visible=True)
    mcp_cap = live.gui(lambda d: route_diff.capture_document(d))
    mcp_cap["history_steps"] = 1
    result = route_diff.compare(gui_cap, mcp_cap)
    lane.check(result["checks"]["visibility"] is True and not result["failed"],
               "route diff: GUI Exit Isolation == MCP show (visibility)", route_diff.summary(result))
    entry = menu_entry(live, "FoamCAD_IsolateSelection", "Exit Isolation")
    lane.check(entry is None or entry.get("enabled") is False,
               "with everything shown again Exit Isolation is disabled (or Isolate, which carries it, is)",
               str(entry))
    live.keys("Escape", wait_ms=300)
    live.esc_to_idle()

    # 3. Measure with two bodies (BUG-2787)
    live.gui(install_spy)
    try:
        gui = gui_measure(live, "BoxA", "BoxB")
        ok, mcp, raw = mcp_measurement(live, entities=["BoxA", "BoxB"])
        g = ((gui or {}).get("artifacts") or {}).get("measurement") or {}
        lane.note("two bodies: gui=%s mcp=%s" % (g, mcp))
        lane.check(g.get("entities") == ["BoxA", "BoxB"] and "second" in g,
                   "Measure with BoxA and BoxB selected reports both bodies", str(g)[:400])
        d = numbers_differ(g, mcp or {})
        lane.check(ok and bool(g) and not d, "route diff: the GUI two-body report equals MCP CAD.MEASURE "
                                             "entities=[BoxA, BoxB]", d or str(raw)[:200])
        gui = gui_measure(live, "BoxA")
        ok, mcp, raw = mcp_measurement(live, target="BoxA")
        g = ((gui or {}).get("artifacts") or {}).get("measurement") or {}
        d = numbers_differ(g, mcp or {})
        lane.check(ok and g.get("object") == "BoxA" and not d,
                   "one body: the GUI body report equals MCP CAD.MEASURE target=BoxA", d or str(g)[:300])
    finally:
        live.gui(remove_spy)


L.run(scenario, "p24_w1i_align_isolate_measure_gui_check")
