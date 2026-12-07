# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X12 live check: BUG-3328 / BUG-3330, the uniform Pull-like response on real fixtures.

Lane B (W7-B-004/006) failed Pad, Pattern, Circular Pattern, Hole, Fillet, Chamfer, Sweep, Split Line, Driven Pattern,
Thread, Boundary Boss and Pull Up To on contract items with fixtures the tools cannot work on (a thread on a plane
face, Split Line without a sketch, Boundary Boss without sections, Driven Pattern without a reference, 12 mm fillets
and chamfers on a 10 mm box) and on fields the harness could not type into (a pick field, a collapsed group, the
canvas label of a pattern's spacing compared with its count). Here every tool gets a fixture it accepts and, through
the ribbon and the MCP input tools only:

- a value typed into its main field, then a click on another field of the panel: the typed value stays (accepted);
- Esc on a typed value: no undo step and no new object;
- Done: one undo step, and the tool's result is in the document.

Run: python Distribution/gui_slot.py <lane> --script Test/w7x12_tools_p24_gui_check.py --json <out>
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p24_live as L  # noqa: E402

#: label, action, selection, typed fields [(key, text)], the other field clicked after typing (None: none to click)
TOOLS = (
    ("Pad", "FoamCAD_Pad", ["SkP"], [("length", "12")], "start_offset"),
    ("Pattern", "FoamCAD_PatternLinear", ["F6"], [("count", "4")], "spacing"),
    ("Circular Pattern", "FoamCAD_PatternCircular", ["F7"], [("count", "4")], "angle"),
    ("Fillet", "FoamCAD_Fillet", ["F1.Edge1"], [("radius", "2")], "setback"),
    ("Chamfer", "FoamCAD_Chamfer", ["F2.Edge1"], [("distance", "1.5")], None),
    ("Hole", "FoamCAD_Hole", ["F3.Face6"], [("diameter", "4")], None),
    ("Thread", "FoamCAD_Thread", ["TC.Face1"], [("size", "M10"), ("length", "10")], None),
    ("Sweep", "FoamCAD_Sweep", ["SkW1", "SkW2"], [], None),
    ("Split Line", "FoamCAD_SplitLine", ["SBox.Face6", "SkS"], [], None),
    ("Boundary Boss", "FoamCAD_BoundaryBoss", ["SkB1", "SkB2"], [], None),
    ("Driven Pattern", "FoamCAD_PatternDriven", ["F4"], [("@reference", "F8.Edge1"), ("count", "3")], None),
    ("Pull Up To", "FoamCAD_DirectPullUpTo", ["F5.Face6", "UBox.Face6"], [("offset", "1")], None),
)


def fixtures(live, lane):
    mm = live.mm
    for i, x in enumerate((0, 30, 60, 90, 120, 150, 180), 1):
        live.feature("F%d" % i, lambda P, V, x=x: P.makeBox(20, 20, 10, V(x, -60, 0)))
    live.feature("F8", lambda P, V: P.makeBox(60, 4, 4, V(90, -100, 0)))
    live.feature("UBox", lambda P, V: P.makeBox(20, 20, 20, V(120, -30, 0)))
    live.feature("TC", lambda P, V: P.makeCylinder(5, 20, V(60, 0, 0)))
    live.feature("PBox", lambda P, V: P.makeBox(20, 20, 10, V(120, 0, 0)))
    live.feature("SBox", lambda P, V: P.makeBox(20, 20, 20, V(180, 0, 0)))
    steps = [("CAD.SKETCH.CREATE", dict(name="SkP", support="PBox", support_face=6)),
             ("CAD.SKETCH.GEOMETRY.CREATE", dict(sketch="SkP", geometry="circle", center=[mm(130), mm(10)],
                                                 radius=mm(4))),
             ("CAD.SKETCH.CREATE", dict(name="SkS", support="SBox", support_face=6)),
             ("CAD.SKETCH.GEOMETRY.CREATE", dict(sketch="SkS", geometry="line", start=[mm(175), mm(10)],
                                                 end=[mm(205), mm(10)])),
             ("CAD.SKETCH.CREATE", dict(name="SkW1", plane="XZ")),
             ("CAD.SKETCH.GEOMETRY.CREATE", dict(sketch="SkW1", geometry="circle", center=[mm(300), mm(0)],
                                                 radius=mm(2))),
             ("CAD.SKETCH.CREATE", dict(name="SkW2", plane="XY")),
             ("CAD.SKETCH.GEOMETRY.CREATE", dict(sketch="SkW2", geometry="line", start=[mm(300), mm(0)],
                                                 end=[mm(300), mm(40)])),
             ("CAD.SKETCH.CREATE", dict(name="SkB1", plane="XY")),
             ("CAD.SKETCH.GEOMETRY.CREATE", dict(sketch="SkB1", geometry="circle", center=[mm(400), mm(0)],
                                                 radius=mm(5))),
             ("CAD.SKETCH.CREATE", dict(name="SkB2", plane="XY", offset=mm(15))),
             ("CAD.SKETCH.GEOMETRY.CREATE", dict(sketch="SkB2", geometry="circle", center=[mm(400), mm(0)],
                                                 radius=mm(3)))]
    bad = []
    for op, params in steps:
        ok, reply = live.ex(op, **params)
        if not ok:
            bad.append((op, params.get("name") or params.get("sketch"), str(reply)[:200]))
    lane.check(not bad, "fixtures: boxes, a cylinder and the sketches the tools take", bad)


def names(live):
    return set(live.gui(lambda doc: [o.Name for o in doc.Objects]))


def type_all(live, typed):
    errors = []
    for key, text in typed:
        if key.startswith("@"):  # a pick field: its Pick button, then a pick (the field takes no typing)
            errors.extend(pick_into(live, key[1:], text))
            continue
        out, err = live.set_field(key, text, then=None)
        if err:
            errors.append((key, out))
    return errors


def pick_into(live, key, sub):
    p = live.panel()
    fields = p.get("fields") or []
    index = next((i for i, f in enumerate(fields) if f.get("field") == key), None)
    button = next((f for f in fields[index + 1:] if f.get("label") == "Pick"), None) if index is not None else None
    if button is None:
        return [(key, "no Pick button")]
    name = p.get("objectName") or L.DOCK_NAME
    live.ptr(action="click", widget=name, point=live.inside(button, live.geometry(name).get("width") or 270, dx=8),
             wait_ms=500)
    live.select(sub)
    shown = None
    end = time.monotonic() + 5
    while time.monotonic() < end:
        shown = (live.field(key) or {}).get("value")
        if sub in str(shown):
            return []
        time.sleep(0.3)
    return [(key, "shows %r after the pick" % shown)]


def open_tool(live, action, sel):
    live.esc_to_idle()
    live.select(*sel)
    live.open_tool(action)
    end = time.monotonic() + 10
    while time.monotonic() < end and live.active().get("options_tool") is None:
        time.sleep(0.3)
    return live.active().get("options_tool")


def one_tool(live, lane, label, action, sel, typed, other):
    # Esc on a typed value: nothing changes
    before, undo0 = names(live), live.undo() or 0
    tool = open_tool(live, action, sel)
    errors = type_all(live, typed)
    esc = live.esc_to_idle()
    lane.check(tool and not errors and esc is not None and (live.undo() or 0) == undo0 and names(live) == before,
               "%s: Esc on typed values adds no undo step and no object" % label,
               "tool %s, errors %s, esc %s, undo %s -> %s" % (tool, errors, esc, undo0, live.undo()))
    # typed, a click on another field keeps it, Done is one undo step
    tool = open_tool(live, action, sel)
    errors = type_all(live, typed)
    kept = None
    if typed and other:
        key, text = typed[-1]
        name, field = live.scroll_to(other)
        if field is not None:
            live.ptr(action="click", widget=name, point=live.inside(field, live.geometry(name).get("width") or 270),
                     wait_ms=800)
            time.sleep(1.0)
            kept = (live.field(key) or {}).get("value")
            lane.check(live.shows(kept, text) and live.active().get("options_tool"),
                       "%s: %s typed %s stays after a click on %s; the tool stays open" % (label, key, text, other),
                       "shows %r" % kept)
        else:
            lane.check(False, "%s: the other field %s exists" % (label, other))
    elif typed:
        live.keys("Tab", wait_ms=800)  # C04: Tab accepts
        key, text = typed[-1]
        kept = (live.field(key) or {}).get("value")
        lane.check(live.shows(kept, text), "%s: %s typed %s stays after Tab" % (label, key, text), "shows %r" % kept)
    time.sleep(1.5)
    status = json.dumps(live.panel().get("status"), ensure_ascii=False, default=str)[:300]
    undo0 = live.undo() or 0
    out = live.done(undo0)
    new = sorted(names(live) - before)
    live.shot("tool_" + action)
    lane.check(tool and not errors and out["undo"] == undo0 + 1 and out["undo_esc"] == out["undo"] and new,
               "%s: Done commits one undo step with the result in the document; Esc after it adds none" % label,
               "tool %s, errors %s, %s, new %s, status before Done %s" % (tool, errors, out, new, status))


def scenario(live, lane):
    fixtures(live, lane)
    live.c.tool("view_set", camera="iso", fit="all")
    for label, action, sel, typed, other in TOOLS:
        try:
            one_tool(live, lane, label, action, sel, typed, other)
        except Exception as exc:  # noqa: BLE001 - one tool's crash is its failed check
            lane.check(False, "%s ran" % label, "%s: %s" % (type(exc).__name__, exc))
    lane.note("input retries: %s; missed: %s" % (getattr(live, "retries", [])[:10], getattr(live, "missed", [])))


L.run(scenario, "w7x12_tools", timeout=1200)
