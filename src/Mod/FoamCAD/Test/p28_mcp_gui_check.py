# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 MCP lane: every scene and slider MCP tool, driven against a live FoamCAD through the MCP bridge.

    python Distribution/gui_evidence.py --script Test/p28_mcp_gui_check.py

The harness (`p24_live.run`) starts a private stdio MCP server, creates a throwaway document in this window,
attaches the server and runs `scenario` on a worker thread while the GUI thread serves events. Every step is one
MCP tool call; the GUI thread is read only (`on_gui`) to see that the call reached the document and the GUI:

- scene_set: shadows on (one undo step), reset=factory;
- scene_light: add a Sun and a Spot, set the Sun's sun_preset, rig Studio, delete a light (one undo step each);
- scene_grid: size and style, fit, remove (one undo step each);
- scene_preferences: get, set (GizmoSize, FloatingLightCard), use_current, factory; then the user's values back;
- scene_gui: turntable start / status / stop (no undo step), select_light (its light card shows), card_pin /
  card_unpin, card_state;
- param_slider: list, begin / set x3 / commit (ONE undo step), begin / set / cancel (none, the value back), set
  without a token (one step), preview with wait (the model and the undo stack unchanged), preview without wait,
  preview_status, preview_stop.

Prints [PASS] / [FAIL] per check, prefixed with the tool's name, and a SUMMARY line.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

NAME = "p28_mcp_gui_check"


def scenario(live, lane):
    from foamcad.agent import param_tools
    from foamcad.scene import model as m
    from foamcad.scene import objects as so

    def call(tool, **args):
        value, err = live.c.tool(tool, **args)
        return value if isinstance(value, dict) else {"reply": value}, err

    def undo():
        return live.gui(lambda doc: doc.UndoCount)

    def lights():
        return live.gui(lambda doc: [o.Name for o in so.lights_of(doc)])

    def scene_value(key):
        field = next(f for f in m.SCENE_FIELDS if f.key == key)
        return live.gui(lambda doc: so.read_value(so.scene_of(doc), field) if so.scene_of(doc) else None)

    def light_value(name, key):
        field = next(f for f in m.LIGHT_FIELDS if f.key == key)
        return live.gui(lambda doc: so.read_value(doc.getObject(name), field))

    def grid_value(key):
        field = next(f for f in m.GRID_FIELDS if f.key == key)
        return live.gui(lambda doc: so.read_value(so.grid_of(doc), field) if so.grid_of(doc) else None)

    ok, made = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="P28Box", length=live.mm(40), width=live.mm(30),
                       height=live.mm(20))
    if not lane.check(ok, "fixture: a box over session_execute", made):
        return
    box = live.gui(lambda doc: next(o.Name for o in doc.Objects if o.Label == "P28Box"))

    # ---- scene_set
    u = undo()
    v, err = call("scene_set", shadows=True)
    lane.check(not err and scene_value("shadows") is True and undo() == u + 1,
               "scene_set shadows=true: the scene casts shadows, one undo step", v)
    # PLAN-028 PB (SC18/PF09): the factory scene has shadows on; reset brings back a changed field and the switch
    call("scene_set", shadows=False, shadow_darkness=0.8)
    factory = m.defaults(m.SCENE_FIELDS)
    v, err = call("scene_set", reset="factory")
    lane.check(not err and scene_value("shadows") is factory["Shadows"]
               and abs(scene_value("shadow_darkness") - factory["ShadowDarkness"]) < 1e-9,
               "scene_set reset=factory: shadows and darkness back to the factory values", v)

    # ---- scene_light
    before, u = lights(), undo()
    v, err = call("scene_light", action="add", kind="Directional", label="P28Sun")
    added = [n for n in lights() if n not in before]
    lane.check(not err and len(added) == 1 and undo() == u + 1, "scene_light add Directional: one light, one step",
               v)
    sun = added[0] if added else None
    if sun:
        v, err = call("scene_light", action="set", light=sun, sun_preset="Noon")
        want = m.SUN_PRESETS["Noon"]
        got = (light_value(sun, "azimuth"), light_value(sun, "elevation"))
        lane.check(not err and all(abs(a - b) < 1e-6 for a, b in zip(got, want)),
                   "scene_light set sun_preset=Noon: azimuth / elevation %s" % (want,), got)
    before = lights()
    v, err = call("scene_light", action="add", kind="Spot", label="P28Spot")
    spot = next((n for n in lights() if n not in before), None)
    lane.check(not err and spot is not None, "scene_light add Spot", v)
    if spot:
        u = undo()
        v, err = call("scene_light", action="delete", light=spot)
        lane.check(not err and spot not in lights() and undo() == u + 1, "scene_light delete: gone, one step", v)
    # BUG-4638 (owner 2026-12-08): a rig replaces the lights of the scene, here with the three of Studio
    v, err = call("scene_light", action="add", kind="Spot", label="P28Spot")
    u = undo()
    v, err = call("scene_light", action="rig", rig="Studio")
    lane.check(not err and len(lights()) == 3 and undo() == u + 1, "scene_light rig Studio: its three lights, one step", v)

    # ---- scene_grid
    u = undo()
    v, err = call("scene_grid", size=500.0, style="Compass rose")
    lane.check(not err and grid_value("size") == 500.0 and grid_value("style") == "Compass rose"
               and undo() == u + 1, "scene_grid size / style: the grid has them, one step", v)
    v, err = call("scene_grid", fit=True)
    lane.check(not err and grid_value("size") not in (None, 500.0), "scene_grid fit: size from the model",
               grid_value("size"))
    v, err = call("scene_grid", remove=True)
    lane.check(not err and live.gui(lambda doc: so.grid_of(doc)) is None, "scene_grid remove: no grid", v)

    # ---- scene_preferences
    original, err = call("scene_preferences", action="get")
    # the PB keys (AutoScene ...) are scene_pb_preferences' rows, not this tool's (test_p28_mcp_tools)
    if lane.check(not err and set(m.GUI_PREFERENCES) - set(m.PB_PREFERENCES) <= set(original.get("gui", {}))
                  and original.get("default_scene"), "scene_preferences get: GUI rows and the default scene",
                  original):
        try:
            other = "L" if original["gui"]["GizmoSize"] != "L" else "S"
            v, err = call("scene_preferences", action="set", values={"GizmoSize": other, "FloatingLightCard": True})
            lane.check(not err and v.get("gui", {}).get("GizmoSize") == other
                       and v["gui"].get("FloatingLightCard") is True,
                       "scene_preferences set GizmoSize=%s, FloatingLightCard=true" % other, v.get("gui"))
            call("scene_set", shadow_darkness=0.25)
            v, err = call("scene_preferences", action="use_current")
            lane.check(not err and abs(v.get("default_scene", {}).get("ShadowDarkness", -1) - 0.25) < 1e-6,
                       "scene_preferences use_current: the default scene from this document",
                       v.get("default_scene"))
            v, err = call("scene_preferences", action="factory")
            factory = m.defaults(m.SCENE_FIELDS)
            lane.check(not err and v.get("default_scene", {}).get("ShadowDarkness") == factory["ShadowDarkness"],
                       "scene_preferences factory: FoamCAD's defaults", v.get("default_scene"))
            # the light card needs FloatingLightCard (on now): the scene_gui steps below use it
            gui_steps(live, lane, call, undo, sun)
        finally:
            restore = {**original["default_scene"], **original["gui"]}
            v, err = call("scene_preferences", action="set", values=restore)
            back, _err = call("scene_preferences", action="get")
            lane.check(not err and back.get("gui") == original["gui"]
                       and back.get("default_scene") == original["default_scene"],
                       "scene_preferences set: the user's preferences back as they were", v if err else "")
    else:
        gui_steps(live, lane, call, undo, sun)

    # ---- param_slider
    ok, reg = live.ex("PARAM.REGISTER", name="P28Span", value=live.mm(40), minimum=live.mm(10),
                      maximum=live.mm(100))
    rows, err = call("param_slider", action="list")
    row = next((r for r in rows.get("parameters", []) if r.get("display_name") == "P28Span"), None)
    if not lane.check(ok and row is not None, "fixture: P28Span registered (param_slider list shows it)", reg):
        return
    span = row["export_name"]
    ok, bound = live.ex("PARAM.BIND.PROPERTY", parameter=span, object=box, property="Length")
    lane.check(ok, "fixture: P28Span bound to the box's Length", bound)

    def length():
        return live.gui(lambda doc: float(doc.getObject(box).Length.Value))

    lane.check(row.get("control") == "slider" and row.get("positions", 0) > 1 and row.get("unit") == "mm",
               "param_slider list: a slider with stops, in mm", row)
    u = undo()
    begun, err = call("param_slider", action="begin", parameters=[span])
    token = begun.get("token")
    if lane.check(not err and token, "param_slider begin: a token", begun):
        ticks = [call("param_slider", action="set", token=token, values={span: x}) for x in (50.0, 60.0, 72.3)]
        want = param_tools.snapped(row, 72.3)  # set snaps to the slider's stops (row['step'])
        lane.check(all(not e and t.get("accepted") for t, e in ticks) and abs(length() - want) < 1e-6,
                   "param_slider set x3 with token: the box follows each tick, snapped to %s" % want, length())
        v, err = call("param_slider", action="commit", token=token)
        lane.check(not err and undo() == u + 1, "param_slider commit: the whole drag is ONE undo step",
                   "%d -> %d" % (u, undo()))
    at, u = length(), undo()
    begun, err = call("param_slider", action="begin", parameters=[span])
    token = begun.get("token")
    if token:
        call("param_slider", action="set", token=token, values={span: 20.0})
        moved = length()
        v, err = call("param_slider", action="cancel", token=token)
        lane.check(not err and abs(moved - 20.0) < 0.051 and abs(length() - at) < 1e-6 and undo() == u,
                   "param_slider cancel: the value back, no undo step", "%s -> %s -> %s" % (at, moved, length()))
    u = undo()
    v, err = call("param_slider", action="set", values={span: 30.0})
    lane.check(not err and v.get("undo_step") and abs(length() - 30.0) < 0.051 and undo() == u + 1,
               "param_slider set without token: one PARAM.REGENERATE, one undo step", v)
    at, u = length(), undo()
    v, err = call("param_slider", action="preview", parameters=[span], steps=3, timeout_s=120)
    lane.check(not err and v.get("done") and v.get("frames", 0) >= 3 and abs(length() - at) < 1e-6
               and undo() == u, "param_slider preview (wait): frames drawn, the model and undo stack unchanged", v)
    v, err = call("param_slider", action="preview", parameters=[span], steps=200, wait=False)
    lane.check(not err, "param_slider preview wait=false: started", v)
    v, err = call("param_slider", action="preview_status")
    lane.check(not err and "running" in v, "param_slider preview_status", v)
    v, err = call("param_slider", action="preview_stop")
    lane.check(not err and v.get("running") is False, "param_slider preview_stop: stopped, as Esc", v)
    lane.check(abs(length() - at) < 1e-6 and undo() == u, "param_slider: after the previews the model is as it was",
               length())


def gui_steps(live, lane, call, undo, sun):
    """scene_gui: the turntable and the light card."""
    u = undo()
    v, err = call("scene_gui", action="turntable_start")
    lane.check(not err and v.get("turntable", {}).get("running") is True, "scene_gui turntable_start: running", v)
    time.sleep(1.0)
    v, err = call("scene_gui", action="turntable_status")
    lane.check(not err and v.get("turntable", {}).get("frames", 0) > 0, "scene_gui turntable_status: frames drawn",
               v.get("turntable"))
    v, err = call("scene_gui", action="turntable_stop")
    lane.check(not err and v.get("turntable", {}).get("running") is False and undo() == u,
               "scene_gui turntable_stop: stopped, nothing stored", v.get("turntable"))
    if sun is None:
        lane.check(False, "scene_gui light card: no light to select (scene_light add failed)")
        return
    v, err = call("scene_gui", action="select_light", light=sun)
    lane.check(not err and v.get("selected_light") == sun and v.get("light_card", {}).get("shown"),
               "scene_gui select_light: selected, the light card shows", v)
    v, err = call("scene_gui", action="card_pin", light=sun)
    lane.check(not err and v.get("light_card", {}).get("pinned") == sun, "scene_gui card_pin: pinned to it",
               v.get("light_card"))
    v, err = call("scene_gui", action="card_unpin")
    lane.check(not err and not v.get("light_card", {}).get("pinned"), "scene_gui card_unpin", v.get("light_card"))
    v, err = call("scene_gui", action="card_state")
    lane.check(not err and "light_card" in v and undo() == u, "scene_gui card_state: no undo step", v)


# PLAN-028 PB (SC19): AutoScene would give the harness's new document a lit scene with shadows on; the steps
# above start from a document without one, so this session turns it off and puts the user's value back after.
import FoamApp  # noqa: E402

from foamcad.scene import model as _m  # noqa: E402

_PREFS = FoamApp.ParamGet(_m.PREFERENCES_PATH)
_HAD = "AutoScene" in _PREFS.GetBools()
_WAS = _PREFS.GetBool("AutoScene", True)
_PREFS.SetBool("AutoScene", False)
try:
    L.run(scenario, NAME)
finally:
    if _HAD:
        _PREFS.SetBool("AutoScene", _WAS)
    else:
        _PREFS.RemBool("AutoScene")
