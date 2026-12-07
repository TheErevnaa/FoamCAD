# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X13: the GUI paths of the MCP / semantic residue rows, driven through the MCP input tools in the
live window (run with Distribution/gui_slot.py; the session record is the result).

BUG-3462: a surface region named on a body that is also inserted into an assembly became unmapped at the next
reconciliation (the App::Link counted as consuming its source). Name Surface on the body and on the occurrence,
then an unrelated edit: both regions stay mapped; Find Unassigned sees both bodies; showing the occurrence leaves
the body shown; Delete with operands keeps the body.
BUG-3377 (W7-E-008, closed by W7-X1 BUG-3425): ui_state lists the open tool's in-canvas handles; checked here on
Offset Surface, the lane E row (T298) the finding was raised on.
BUG-3422: keys that changed nothing now act or are refused in words, on the window's own facade (session_execute).
BUG-3448 (lane B judge) is a harness row: Test/harness/contract.py, checked by the unit suite and the contract run.
"""

import json
import time

import p24_live as L

NAME = "w7x13_mcp_p24_gui_check"


def _notices(doc=None):
    from Gui.notices import NOTICES
    return [(n.level, n.text) for n in NOTICES.items]


def _inspect_dock():
    import FoamGui
    from PySide6 import QtWidgets
    return FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADInspect")


def _clear_inspect():
    dock = _inspect_dock()
    if dock is not None:
        dock._foamcad_payload = None


def _inspect_payload():
    dock = _inspect_dock()
    return getattr(dock, "_foamcad_payload", None) if dock is not None else None


def scenario(live, lane):
    def section(label, fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - one broken section is a failed check, the rest still run
            import traceback
            lane.check(False, "%s ran to its end" % label,
                       "%s: %s" % (type(exc).__name__, traceback.format_exc()[-500:]))
        try:
            live.esc_to_idle()
        except Exception:  # noqa: BLE001
            pass

    def names():
        return live.gui(lambda doc: {o.Name for o in doc.Objects})

    def regions():
        value, err = live.c.tool("query", query_id="QUERY.SEMANTIC_REGIONS")
        rows = (value.get("payload") or {}).get("regions") or [] if not err else []
        return rows, value

    def name_surface(face, label):
        live.esc_to_idle()
        live.select(face)
        u0 = live.undo() or 0
        mark = len(live.gui(_notices))
        live.open_tool("FoamCAD_NameSurface", wait_ms=2500)
        panel = live.panel()
        keys = sorted(live.field_keys(panel))
        lane.note("Name Surface fields: %s" % keys)
        if "name" in keys:
            live.set_field("name", label, then="Tab")
        r = live.done(u0)
        texts = [t for _lvl, t in (live.gui(_notices) or [])[mark:]]
        lane.check(r["undo"] == u0 + 1, "BUG-3462: Name Surface on %s commits one undo step" % face,
                   "%s %s" % (r, texts[-2:]))
        return r

    def occurrence():
        steps = [("CAD.PRIMITIVE.CREATE", dict(kind="box", name="XBox", length=live.mm(10), width=live.mm(10),
                                               height=live.mm(10))),
                 ("CAD.ASSEMBLY.CREATE", dict(name="XAsm")),
                 ("CAD.ASSEMBLY.INSERT", dict(assembly="XAsm", source="XBox", name="XBoxLink"))]
        for op, params in steps:
            ok, v = live.ex(op, **params)
            lane.check(ok, "fixture %s" % op, str(v)[:200])
        have = names()
        lane.check({"XBox", "XBoxLink"} <= have, "BUG-3462 fixture: the box and its assembly occurrence",
                   sorted(have)[:20])
        live.c.tool("view_set", camera="iso", fit="all")
        name_surface("XBox.Face1", "XInlet")
        name_surface("XBoxLink.Face2", "XOutlet")
        rows, raw = regions()
        lane.note("regions after naming: %s" % json.dumps(rows)[:800])
        ok, v = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="XOther", length=live.mm(5), width=live.mm(5),
                        height=live.mm(5), position=[live.mm(40), live.mm(0), live.mm(0)])
        text = json.dumps(v)
        lane.check(ok and "could not be mapped" not in text,
                   "BUG-3462: the next edit's reconciliation maps both regions (no 'could not be mapped')",
                   "%s %s" % ((v or {}).get("status"), (v or {}).get("warnings")))
        rows, raw = regions()
        bad = [r for r in rows if str(r.get("status", "")).lower() in ("unmapped", "invalidated", "stale")]
        lane.check(rows and not bad, "BUG-3462: no region is unmapped after the edit",
                   json.dumps([{k: r.get(k) for k in ("display_name", "status", "members")} for r in rows])[:500])
        ok, v = live.ex("SEM.FIND_UNASSIGNED")
        text = json.dumps(v)
        lane.check(ok and "#XBox.Face" in text and "#XBoxLink.Face" in text,
                   "BUG-3462: Find Unassigned counts the body and its occurrence", text[:300])

    def visibility_and_delete():
        live.esc_to_idle()
        live.gui(lambda doc: setattr(doc.getObject("XBox").ViewObject, "Visibility", True))
        ok, v = live.ex("CAD.VISIBILITY.SET", objects=["XBoxLink"], visible=True)
        shown = live.gui(lambda doc: bool(doc.getObject("XBox").ViewObject.Visibility))
        lane.check(ok and shown, "BUG-3462: showing the occurrence leaves its body shown", "%s %s" % (ok, shown))
        u0 = live.undo() or 0
        ok, v = live.ex("CAD.DELETE", objects=["XBoxLink"], operands=True)
        have = names()
        lane.check(ok and "XBox" in have and "XBoxLink" not in have,
                   "BUG-3462: Delete of the occurrence with operands keeps its body", sorted(have)[:20])
        lane.check((live.undo() or 0) == u0 + 1, "the delete is one undo step", "%s -> %s" % (u0, live.undo()))

    def offset_surface_handles():
        live.esc_to_idle()
        ok, v = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="XOff", length=live.mm(20), width=live.mm(20),
                        height=live.mm(4), position=[live.mm(0), live.mm(60), live.mm(0)])
        top = live.gui(lambda doc: "Face%d" % next(i for i, f in enumerate(doc.getObject("XOff").Shape.Faces, 1)
                                                   if f.normalAt(0, 0).z > .9))
        live.c.tool("view_set", camera="iso", fit="all")
        live.select("XOff." + top)
        live.open_tool("FoamCAD_SurfaceOffset", wait_ms=2500)
        time.sleep(1.0)
        state = live.ui()
        handles = state.get("handles")
        lane.note("Offset Surface handles: %s" % json.dumps(handles)[:1200])
        live.shot("offset_surface_handles")
        lane.check(isinstance(handles, list), "BUG-3377: ui_state reports a handles list with Offset Surface open",
                   type(handles).__name__)
        row = next((h for h in handles or [] if h.get("pixel")), None)
        lane.check(row is not None, "BUG-3377: Offset Surface's in-canvas handle is listed with its pixel",
                   json.dumps(handles)[:300])
        if row is not None:
            probe, err = live.c.tool("input_probe", point=row["pixel"])
            lane.check(not err and (probe.get("view") or {}).get("handle") == row.get("id"),
                       "BUG-3377: input_probe at that pixel names the handle", (probe.get("view") or {}))
        presses = live.esc_to_idle()
        lane.check(presses is not None, "Esc leaves Offset Surface", presses)

    def keys_on_window_facade():
        ok, v = live.ex("CAD.BIM.AXIS", ifc_type="Grid")
        text = json.dumps(v)
        lane.check(not ok and "IFC class" in text and "AttributeError" not in text and "FeaturePython" not in text,
                   "BUG-3422: CAD.BIM.AXIS ifc_type is refused in words", text[:300])
        ok, v = live.ex("CAD.BIM.AXIS", origin=[live.mm(5), live.mm(200), live.mm(0)], yaw=live.deg(10))
        made = [(c.get("id") or c.get("identifier") or c.get("name")) if isinstance(c, dict) else str(c).split(":")[-1]
                for c in (v or {}).get("created") or []] if ok else []
        lane.note("CAD.BIM.AXIS created: %s" % ((v or {}).get("created"),))
        place = live.gui(lambda doc: [round(x, 6) for x in doc.getObject(made[0]).Placement.Base] if made else None)
        lane.check(ok and place == [5.0, 200.0, 0.0], "BUG-3422: CAD.BIM.AXIS origin places the axis set", place)
        ok, v = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="XSel", length=live.mm(20), width=live.mm(10),
                        height=live.mm(5), position=[live.mm(0), live.mm(-60), live.mm(0)])
        ok, v = live.ex("CAD.FILLET", base="XSel", edges=[1], radius=live.mm(1))
        target = live.gui(lambda doc: doc.Objects[-1].Name)
        best = None
        for edge in range(1, 13):
            ok, v = live.ex("DIRECT.SELECT", target=target, seed_edge=edge)
            sel = next((a.get("payload") for a in (v or {}).get("artifacts") or [] if a.get("kind") == "selection"),
                       {}) or {}
            if ok and sel.get("count", 0) > (best or {}).get("count", 0):
                best = sel
        lane.check(best and best.get("count", 0) > 1 and best.get("edges"),
                   "BUG-3422: DIRECT.SELECT seed_edge answers a tangent edge chain", best)
        ok, v = live.ex("CAD.SKETCH.CREATE", name="XSkA", plane="XY")
        ok, v = live.ex("CAD.SKETCH.ATTACH", sketch="XSkA", mode="ObjectXY")
        lane.check(not ok and "give support" in json.dumps(v), "BUG-3422: CAD.SKETCH.ATTACH mode alone is refused",
                   json.dumps(v)[:200])

    def analysis_report_vs_mcp():
        """BUG-3378: a read-only analysis row's report (the Inspect dock) is the same payload MCP answers."""
        live.esc_to_idle()
        pts = [[live.mm(x), live.mm(y), live.mm(0)] for x, y in ((0, 120), (20, 140), (40, 115), (60, 135))]
        ok, v = live.ex("CAD.CURVE.CREATE", kind="spline", name="XCurve", points=pts)
        lane.check(ok, "fixture spline curve", str(v)[:200])
        curve = live.gui(lambda doc: doc.Objects[-1].Name)
        live.c.tool("view_set", camera="iso", fit="all")
        live.select(curve)
        live.gui(lambda doc: _clear_inspect())
        u0 = live.undo() or 0
        live.open_tool("FoamCAD_CurveAnalysis", wait_ms=2500)
        live.commit("Done", wait_ms=3000)
        shown, end = None, time.monotonic() + 30
        while shown is None and time.monotonic() < end:
            shown = live.gui(lambda doc: _inspect_payload())
            time.sleep(0.4)
        lane.check((live.undo() or 0) == u0, "BUG-3378: Curve Analysis (read-only) adds no undo step",
                   "%s -> %s" % (u0, live.undo()))
        ok, v = live.ex("CAD.CURVE.ANALYZE", target=curve, samples=64)
        mcp = [{"kind": a.get("kind"), "payload": a.get("payload")} for a in (v or {}).get("artifacts") or []]
        gui = json.loads(json.dumps((shown or {}).get("artifacts") or [], default=str))
        lane.note("Inspect: %s" % json.dumps(gui)[:600])
        lane.note("MCP: %s" % json.dumps(mcp)[:600])
        lane.check(ok and gui and gui == json.loads(json.dumps(mcp, default=str)),
                   "BUG-3378: the Inspect dock shows the same analysis payload as CAD.CURVE.ANALYZE over MCP",
                   "gui %d artifact(s), mcp %d" % (len(gui), len(mcp)))
        live.esc_to_idle()

    section("assembly occurrence regions", occurrence)
    section("visibility and delete", visibility_and_delete)
    section("offset surface handles", offset_surface_handles)
    section("keys on the window facade", keys_on_window_facade)
    section("analysis report vs MCP", analysis_report_vs_mcp)


L.run(scenario, NAME, timeout=600)
