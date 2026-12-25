# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-B (live): focus, isolation of faces, section, selection and display rows, GUI vs MCP.

* BUG-2781 (T397/T398): the Section View panel's plane is read over MCP (ui_state view.section); view_section
  drives that same panel (plane, flip, cap), so the GUI and MCP routes leave the same section and the same image.
* BUG-2783 (T406-T410): the four Focus variants and Exit Focus from the ribbon, and view_focus over MCP, give the
  same focus state (mode, scope, faces) read over MCP.
* BUG-2858 / BUG-2961 (T411, T413): Select Visible and Select All from the ribbon equal view_select; Random Color
  from the ribbon equals view_style random_color (colours change, the same undo count).
* BUG-2825: QUERY.CURRENT_SELECTION over MCP answers the attached window's selection (Box.Face6).
* BUG-2964: CAD.VISIBILITY.SET on a Draft layer (by name and by label) hides the layer and its member.
* BUG-2952: CAD.DISPLAY.SET (deviation, display_mode, Selectable) commits on the attached session.
* BUG-2965: Surface Quality, kind draft, Done opens the Draft Analysis tool.
Run: python <gui_slot.py> <token> --runtime g --script Test/p24_w4b_view_mcp_gui_check.py --json <path>
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from foamcad.scene.model import is_scene_object  # noqa: E402

ROWS = {}


def view_state(live):
    return (live.ui().get("view") or {})


def section_dock(_doc):
    import FoamGui
    from PySide import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADSectionEdit")
    if dock is None or not hasattr(dock, "_foamcad_axis"):
        return None
    return {"visible": dock.isVisible(), "enabled": dock._foamcad_enabled.isChecked(),
            "axis": dock._foamcad_axis.currentText(), "offset": dock._foamcad_offset.value(),
            "flip": dock._foamcad_flip.isChecked(), "cap": dock._foamcad_cap.isChecked(),
            "clip": dock._foamcad_clip is not None, "caps": len(getattr(dock, "_foamcad_cap_nodes", []) or []),
            "native": bool(FoamGui.ActiveDocument.ActiveView.hasClippingPlane())}


def settled(live, seconds=8.0):
    """Wait until the section's caps have landed (the panel caps after a typing pause, sliced per body)."""
    end = time.time() + seconds
    while time.time() < end:
        dock = live.gui(section_dock) or {}
        if dock.get("caps", 0) >= 1 or not dock.get("cap"):
            break
        time.sleep(0.3)
    time.sleep(0.5)


def focus_now(_doc):
    from Gui import face_focus
    s = face_focus.state()
    return {"active": s.active(), "mode": s.mode if s.active() else None, "scope": s.scope if s.active() else None,
            "faces": {k: sorted(v) for k, v in s.faces.items() if v} if s.active() else {},
            "parts": sorted(s.faces) if s.active() else []}


def selection_now(doc):
    import FoamGui
    return sorted("%s%s" % (e.ObjectName, ("." + ",".join(e.SubElementNames)) if e.SubElementNames else "")
                  for e in FoamGui.Selection.getSelectionEx(doc.Name))


def colours(doc, *names):
    out = {}
    for name in names:
        vo = doc.getObject(name).ViewObject
        out[name] = [round(c, 4) for c in tuple(vo.ShapeColor)[:3]]
    return out


def image_diff(a, b):
    """Mean absolute grey difference (0..1) of two screenshots, sampled on a 64x48 grid."""
    def run(_doc):
        from PySide import QtGui
        ia, ib = QtGui.QImage(a), QtGui.QImage(b)
        if ia.isNull() or ib.isNull():
            return None
        ia, ib = ia.scaled(64, 48), ib.scaled(64, 48)
        total = 0.0
        for y in range(48):
            for x in range(64):
                total += abs(QtGui.qGray(ia.pixel(x, y)) - QtGui.qGray(ib.pixel(x, y))) / 255.0
        return total / (64 * 48)
    return run


def safe(lane, label, fn):
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - one part failing is recorded, the rest still runs
        import traceback
        traceback.print_exc()
        lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
    finally:
        try:
            live_ref[0].esc_to_idle()
        except Exception:  # noqa: BLE001
            pass


live_ref = [None]


def scenario(live, lane):
    live_ref[0] = live
    mm = live.mm
    # centred on the origin, so the panel's opening plane (X 0) and the Z 10 plane both cut it
    ok, out = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="SBox", length=mm(40), width=mm(40), height=mm(40),
                      position=[mm(-20), mm(-20), mm(-20)])
    lane.check(ok, "fixture: SBox", out)
    ok, out = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="TBox", length=mm(20), width=mm(20), height=mm(20),
                      position=[mm(60), mm(0), mm(0)])
    lane.check(ok, "fixture: TBox", out)
    live.c.tool("view_set", camera="iso", fit="all")

    def section():
        live.select()
        live.open_tool("FoamCAD_SectionPanel", wait_ms=2500)
        settled(live)
        gui = live.gui(section_dock)
        st = view_state(live).get("section")
        ROWS["section_gui"] = {"dock": gui, "mcp_read": st}
        lane.check(gui and gui["clip"] and gui["caps"] >= 1, "BUG-2781 GUI: Section View clips and caps SBox", gui)
        lane.check(isinstance(st, dict) and st.get("enabled") and st.get("source") == "panel",
                   "BUG-2781 MCP reads the Section View panel's plane (ui_state view.section)", st)
        live.shot("section-gui")
        gui_shot = str(live.folder / "section-gui.png")
        # the same plane from MCP: the panel at +X 0 keeps x > 0, which view_section states as normal -X at 0
        normal = (st or {}).get("normal") or [-1, 0, 0]
        point = (st or {}).get("point") or [0, 0, 0]
        live.c.tool("view_section", enabled=False)
        gone = live.gui(section_dock)
        lane.check(gone is None or not gone["clip"], "BUG-2781 view_section enabled=false clears the panel's clip",
                   gone)
        reply, err = live.c.tool("view_section", enabled=True, point=point, normal=normal, cap=True)
        settled(live)
        mcp = live.gui(section_dock)
        st2 = view_state(live).get("section")
        live.shot("section-mcp")
        diff = live.gui(image_diff(gui_shot, str(live.folder / "section-mcp.png")))
        ROWS["section_mcp"] = {"reply": reply, "err": err, "dock": mcp, "mcp_read": st2, "image_diff": diff}
        lane.check(not err and mcp and mcp["clip"] and not mcp["native"] and mcp["axis"] == "X"
                   and abs(mcp["offset"]) < 1e-6 and not mcp["flip"] and gui and mcp["caps"] == gui["caps"],
                   "BUG-2781 view_section drives the Section View panel (X, 0, no flip)", (err, mcp, reply))
        lane.check(st2 == st, "BUG-2781 route diff: the section read back is the same after GUI and MCP",
                   (st, st2))
        lane.check(diff is not None and diff < 0.02, "BUG-2781 route diff: GUI and MCP section images match",
                   diff)
        reply, err = live.c.tool("view_section", enabled=True, point=[20, 0, 0], normal=[-1, 0, 0], flip=True,
                                 cap=False)
        time.sleep(0.6)
        flipped = live.gui(section_dock)
        st3 = view_state(live).get("section")
        ROWS["section_flip"] = {"reply": reply, "err": err, "dock": flipped, "mcp_read": st3}
        lane.check(not err and flipped and flipped["flip"] and flipped["axis"] == "X"
                   and abs(flipped["offset"] - 20.0) < 1e-6 and not flipped["cap"] and flipped["caps"] == 0,
                   "BUG-2781 view_section flip and cap=false reach the panel (X 20, Flip on, no cap)",
                   (err, flipped))
        lane.check(st3 and st3.get("normal") == [1.0, 0.0, 0.0] and st3.get("cap") is False,
                   "BUG-2781 MCP reads flip and cap back", st3)
        reply, err = live.c.tool("view_section", enabled=True, point=[0, 0, 10], normal=[0, 0, -1], cap=True)
        time.sleep(0.6)
        capped = live.gui(section_dock)
        lane.check(not err and capped and capped["axis"] == "Z" and abs(capped["offset"] - 10) < 1e-6
                   and capped["cap"] and capped["caps"] >= 1,
                   "BUG-2781 view_section cap=true fills the cut faces (Z 10)", (err, capped))
        live.c.tool("view_section", enabled=False)
        lane.check(not (live.gui(section_dock) or {}).get("clip"), "BUG-2781 view_section enabled=false clears it")

    def focus():
        for action, mode, scope in (("FoamCAD_FocusFaces", "hidden", "all"),
                                    ("FoamCAD_FocusFacesWireframe", "wireframe", "all"),
                                    ("FoamCAD_FocusFacesTransparent", "transparent", "all"),
                                    ("FoamCAD_FocusOtherFaces", "hidden", "part")):
            live.select("SBox.Face6")
            live.open_tool(action, wait_ms=1200)
            gui = live.gui(focus_now)
            read = view_state(live).get("focus")
            live.open_tool("FoamCAD_ExitFocus", wait_ms=1200)
            after_exit = live.gui(focus_now)
            live.select()
            reply, err = live.c.tool("view_focus", faces=["SBox.Face6"], mode=mode, scope=scope)
            mcp = live.gui(focus_now)
            read2 = view_state(live).get("focus")
            reply2, err2 = live.c.tool("view_focus", exit=True)
            mcp_exit = live.gui(focus_now)
            ROWS["focus_" + mode + "_" + scope] = {"gui": gui, "gui_read": read, "after_exit": after_exit,
                                                  "mcp": mcp, "mcp_read": read2, "reply": reply, "err": err,
                                                  "exit": reply2, "exit_err": err2}
            lane.check(gui["active"] and gui["mode"] == mode and gui["scope"] == scope,
                       "BUG-2783 GUI %s focuses (%s, %s)" % (action, mode, scope), gui)
            lane.check(not after_exit["active"], "BUG-2783 GUI Exit Focus leaves focus", after_exit)
            lane.check(not err and mcp == gui, "BUG-2783 view_focus mode=%s scope=%s equals the GUI focus"
                       % (mode, scope), (err, reply, mcp, gui))
            lane.check(read == read2 and isinstance(read, dict) and read.get("active"),
                       "BUG-2783 MCP reads the focus state (ui_state view.focus) the same after both routes",
                       (read, read2))
            lane.check(not err2 and not mcp_exit["active"], "BUG-2783 view_focus exit=true leaves focus",
                       (err2, reply2))

    def selection():
        live.ex("CAD.VISIBILITY.SET", objects=["TBox"], visible=False)
        live.select()
        live.open_tool("Std_SelectVisibleObjects", wait_ms=1200)
        gui = live.gui(selection_now)
        live.select()
        reply, err = live.c.tool("view_select", select="visible")
        mcp = live.gui(selection_now)
        ROWS["select_visible"] = {"gui": gui, "mcp": mcp, "reply": reply, "err": err}
        # PLAN-028 SC19: a new document has a scene (lights, grid); Select Visible takes it too, Hide then leaves it out
        scene = live.gui(lambda d: [o.Name for o in d.Objects if is_scene_object(o)])
        lane.check([n for n in gui if n not in scene] == ["SBox"],
                   "BUG-2858 GUI Select Visible selects the shown body, no hidden one", gui)
        lane.check(not err and mcp == gui, "BUG-2858 view_select visible equals Select Visible", (err, reply, mcp))
        live.ex("CAD.VISIBILITY.SET", objects=["TBox"], visible=True)
        live.select()
        live.open_tool("FoamCAD_SelectAll", wait_ms=1200)
        gui = live.gui(selection_now)
        live.select()
        reply, err = live.c.tool("view_select", select="all")
        mcp = live.gui(selection_now)
        ROWS["select_all"] = {"gui": gui, "mcp": mcp, "reply": reply, "err": err}
        lane.check(not err and mcp == gui and "SBox" in mcp and "TBox" in mcp,
                   "BUG-2961 view_select all equals Select All", (err, reply, gui, mcp))
        reply, err = live.c.tool("view_select", select="none")
        lane.check(not err and live.gui(selection_now) == [], "view_select none clears the selection", reply)

        # Random Color: GUI on SBox, MCP on TBox; colours change, the undo count moves the same way.
        live.select("SBox")
        before = live.gui(lambda d: colours(d, "SBox", "TBox"))
        undo0 = live.undo()
        live.open_tool("Std_RandomColor", wait_ms=1200)
        mid = live.gui(lambda d: colours(d, "SBox", "TBox"))
        undo1 = live.undo()
        live.select()
        reply, err = live.c.tool("view_style", random_color=True, objects=["TBox"])
        after = live.gui(lambda d: colours(d, "SBox", "TBox"))
        undo2 = live.undo()
        ROWS["random_color"] = {"before": before, "gui": mid, "mcp": after, "undo": [undo0, undo1, undo2],
                                "reply": reply, "err": err, "selection_after": live.gui(selection_now)}
        lane.check(mid["SBox"] != before["SBox"] and mid["TBox"] == before["TBox"],
                   "BUG-2858 GUI Random Color recolours the selected body", (before, mid))
        lane.check(not err and after["TBox"] != mid["TBox"] and after["SBox"] == mid["SBox"]
                   and (undo2 - undo1) == (undo1 - undo0),
                   "BUG-2858 view_style random_color recolours the named body, same undo delta as the GUI",
                   (err, reply, mid, after, [undo0, undo1, undo2]))

    def query():
        live.select("SBox.Face6")
        value, err = live.c.tool("query", query_id="QUERY.CURRENT_SELECTION", params={})
        ROWS["current_selection"] = {"value": value, "err": err}
        text = json.dumps(value, default=str)
        lane.check(not err and (value or {}).get("status") == "ANSWERED" and "SBox" in text and "Face6" in text,
                   "BUG-2825 MCP QUERY.CURRENT_SELECTION answers the window's selection (SBox Face6)", text[:400])
        live.select()

    def layers():
        ok, out = live.ex("DRAFT.LAYER", action="create", name="LayerOne")
        ok2, out2 = live.ex("DRAFT.LAYER", action="add", layer="LayerOne", objects=["TBox"])
        lane.check(ok and ok2, "fixture: TBox on LayerOne", (out, out2))
        layer = live.gui(lambda d: d.getObjectsByLabel("LayerOne")[0].Name)
        ok, out = live.ex("CAD.VISIBILITY.SET", objects=["LayerOne"], visible=False)
        seen = live.gui(lambda d: {n: bool(d.getObject(n).ViewObject.Visibility) for n in (layer, "TBox")})
        ROWS["layer_label"] = {"ok": ok, "out": out, "seen": seen}
        lane.check(ok and seen == {layer: False, "TBox": False},
                   "BUG-2964 CAD.VISIBILITY.SET on a layer by label hides it and its member", (out, seen))
        ok, out = live.ex("CAD.VISIBILITY.SET", objects=[layer], visible=True)
        seen = live.gui(lambda d: {n: bool(d.getObject(n).ViewObject.Visibility) for n in (layer, "TBox")})
        ROWS["layer_name"] = {"ok": ok, "out": out, "seen": seen}
        lane.check(ok and seen == {layer: True, "TBox": True},
                   "BUG-2964 CAD.VISIBILITY.SET on a layer by name shows it and its member", (out, seen))

    def display():
        out = {}
        for key, params in (("deviation", {"deviation": 0.05}), ("display_mode", {"display_mode": "Shaded"}),
                            ("properties", {"properties": {"Selectable": False}})):
            ok, reply = live.ex("CAD.DISPLAY.SET", objects=["SBox"], **params)
            out[key] = {"ok": ok, "reply": json.dumps(reply, default=str)[:400]}
            lane.check(ok, "BUG-2952 attached CAD.DISPLAY.SET %s commits" % key, out[key]["reply"])
        read = live.gui(lambda d: {"Deviation": round(d.SBox.ViewObject.Deviation, 4),
                                   "DisplayMode": d.SBox.ViewObject.DisplayMode,
                                   "Selectable": d.SBox.ViewObject.Selectable})
        out["read"] = read
        ROWS["display_set"] = out
        lane.check(read == {"Deviation": 0.05, "DisplayMode": "Shaded", "Selectable": False},
                   "BUG-2952 the view properties read back", read)
        live.ex("CAD.DISPLAY.SET", objects=["SBox"], properties={"Selectable": True})

    def draft_quality():
        live.select("SBox")
        live.open_tool("FoamCAD_SurfaceQuality", wait_ms=1500)
        # The combo's popup sometimes is not open yet when the item click lands (input timing, final run 3 of
        # 2026-11-20): pick again, up to 3 tries, and record how many it took.
        chosen, panel, tries = None, None, 0
        while chosen != "draft" and tries < 3:
            tries += 1
            name, f = live.scroll_to("surface_quality")
            if f is not None:
                live.ptr(action="click", widget=name, point=live.inside(f, live.geometry(name).get("width") or 270),
                         wait_ms=800)
                live.ptr(action="click", item="draft", wait_ms=800)
            panel = live.panel()
            chosen = (live.field("surface_quality", panel) or {}).get("value")
        ROWS["draft_quality_tries"] = tries
        live.shot("draft-quality-panel")
        live.commit("Done", wait_ms=2500)
        live.wait_closed(20)
        time.sleep(1.5)
        after = live.ui()
        ROWS["draft_quality"] = {"chosen": chosen, "fields": sorted(live.field_keys(panel)),
                                 "after_panel": (after.get("panel") or {}).get("objectName"),
                                 "tool": after.get("active_tool"), "docks": after.get("docks")}
        live.shot("draft-quality-after")
        tool = json.dumps(after.get("active_tool"), default=str) + json.dumps(after.get("panel"), default=str)[:2000]
        lane.check(chosen == "draft", "BUG-2965 Surface Quality: the Analysis is set to draft", chosen)
        lane.check("Draft" in tool, "BUG-2965 Surface Quality draft + Done opens the Draft Analysis tool",
                   ROWS["draft_quality"])
        live.esc_to_idle()

    for label, fn in (("section", section), ("focus", focus), ("selection", selection), ("query", query),
                      ("layers", layers), ("display", display), ("draft quality", draft_quality)):
        safe(lane, label, fn)
    (live.folder / "rows.json").write_text(json.dumps(ROWS, indent=1, default=str), encoding="utf-8")


L.run(scenario, "p24_w4b_view_mcp_gui_check", timeout=900)
