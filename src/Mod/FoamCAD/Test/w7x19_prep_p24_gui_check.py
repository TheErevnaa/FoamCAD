# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W7-X19 live check: lane E prep / repair / analysis rows of the final re-audit (input over MCP only).

- BUG-3493 (D9-2): Blend Curve (T274), Composite Curve (T279) and Draft Analysis (T319) take a typed value on a
  click on empty canvas: one undo step for the two curve tools, the analysis run at the typed value for Draft;
- BUG-3492: Fix Inexact Edges (T333): a valid working tolerance commits on an empty click and on Enter (one undo
  step); a working tolerance above the maximum deviation is refused, on Enter and on an empty click, with the whole
  reason in the panel status (no truncated "ValueError: ..." text);
- BUG-3491: the facade keys the audit found without a panel control.

Run: bash W7/X19/run.sh <tag>
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402


def _inexact_file(folder):
    """A 30 x 20 x 10 box whose edges and vertices carry a tolerance of 0.05 mm, as a BREP file."""
    def write():
        import Part
        box = Part.makeBox(30, 20, 10)
        box.fixTolerance(0.05)
        path = Path(folder) / "Inexact.brep"
        box.exportBrep(str(path))
        return str(path)
    return L.on_gui(write)


def _status():
    def read():
        from Gui.options_host import _find
        dock = _find()
        status = getattr(dock, "_foamcad_status", None) if dock is not None else None
        return status.text() if status is not None else ""
    return L.on_gui(read)


def _field_error(name):
    """The text beside field *name* of the options dock (FieldError / typed refusal), "" when none."""
    def read():
        from PySide6 import QtWidgets
        from Gui.options_host import _find
        dock = _find()
        label = dock.findChild(QtWidgets.QLabel, "FoamCADFieldError_" + name) if dock is not None else None
        return label.text() if label is not None and label.isVisible() else ""
    return L.on_gui(read)


def _combo_items(key):
    """The entries of the options dock's combo box for facade key *key* ([] when it is not a combo)."""
    def read():
        from Gui.options_host import _find
        dock = _find()
        pair = (getattr(dock, "_foamcad_fields", None) or {}).get(key) if dock is not None else None
        widget = pair[0] if isinstance(pair, tuple) else pair  # (widget, unit box)
        if widget is None or not hasattr(widget, "count") or not hasattr(widget, "itemText"):
            return ["<no combo: dock %s fields %s widget %r>" % (
                dock is not None and dock.objectName(), sorted(getattr(dock, "_foamcad_fields", None) or {}), pair)]
        return [widget.itemText(i) for i in range(widget.count())]
    return L.on_gui(read)


def _check_dock_keys():
    """Facade keys the Check and Fix dock (PREP.ANALYZE) has a control for, with their objectNames."""
    def read():
        import FoamGui
        from PySide6 import QtWidgets
        from Gui import repair_check
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, repair_check.DOCK_NAME)
        fields = getattr(dock, "_foamcad_fields", None) or {}
        return {key: widget.objectName() for key, widget in fields.items()}
    return L.on_gui(read)


def _canvas_trace():
    def read():
        from Gui import options_host
        return list(options_host.CANVAS_TRACE[-4:])
    return L.on_gui(read)


def _record_invokes(module_name):
    """Wrap ``invoke`` of a command module so the check can read what a read-only analysis ran with."""
    def install():
        import importlib
        module = importlib.import_module(module_name)
        if getattr(module.invoke, "_w7x19", None) is None:
            original = module.invoke
            calls = []

            def recording(operation_id, *args, **params):
                calls.append((operation_id, dict(params)))
                return original(operation_id, *args, **params)
            recording._w7x19 = calls
            module.invoke = recording
        return True
    L.on_gui(install)

    def calls():
        import importlib
        return [(op, {k: str(v) for k, v in p.items() if k != "then"})
                for op, p in getattr(importlib.import_module(module_name).invoke, "_w7x19", [])]
    return lambda: L.on_gui(calls)


def scenario(live, lane):
    mm = live.mm

    def reset():
        live.esc_to_idle()

        def drop(doc):
            import FoamGui
            FoamGui.Selection.clearSelection()
            for obj in list(doc.Objects):
                try:
                    doc.removeObject(obj.Name)
                except Exception:  # noqa: BLE001 - removed with its owner
                    pass
            doc.recompute()
        live.gui(drop)

    def names():
        return live.gui(lambda d: sorted(o.Name for o in d.Objects))

    def empty_point():
        view = live.ui().get("view") or {}
        w, h = view.get("width", 800), view.get("height", 450)
        for point in ([40, h - 40], [w - 60, h - 40], [40, 60], [w // 2, h - 30]):
            probe = live.c.tool("input_probe", point=point)[0]
            if not ((probe or {}).get("view") or {}).get("hit"):
                return point
        return [40, h - 40]

    def canvas_click():
        live.ptr(action="click", point=empty_point(), wait_ms=2500)
        time.sleep(1.5)

    def settled(u0, seconds=15.0):
        end = time.time() + seconds
        while live.undo() == u0 and time.time() < end:
            time.sleep(0.5)
        time.sleep(0.5)
        return live.undo()

    def opened(action, *select):
        live.esc_to_idle()
        live.select(*select)
        live.open_tool(action, wait_ms=2500)
        for _ in range(16):
            panel = live.panel()
            if panel.get("fields"):
                return panel
            time.sleep(0.5)
        return live.panel()

    def case(label, fn):
        try:
            reset()
            fn()
        except Exception as exc:  # noqa: BLE001 - a crash is a failed check, not a pass
            import traceback
            lane.check(False, "%s ran to its end" % label, "%s: %s" % (exc, traceback.format_exc()[-600:]))
        live.shot(label)

    def curves():
        live.ex("CAD.CURVE.CREATE", kind="polyline", name="Cu1", points=[[mm(0), mm(0), mm(0)], [mm(20), mm(0), mm(0)]])
        live.ex("CAD.CURVE.CREATE", kind="polyline", name="Cu2",
                points=[[mm(30), mm(10), mm(0)], [mm(50), mm(10), mm(0)]])
        live.c.tool("view_set", camera="top", fit="all")

    # ---- BUG-3493: T274 Blend Curve
    def blend():
        curves()
        opened("FoamCAD_CurveBlend", "Cu1.Edge1", "Cu2.Edge1")
        before, u0 = set(names()), live.undo()
        out = live.set_field("start_tension", "2", then=None)
        canvas_click()
        u1 = settled(u0)
        made = sorted(set(names()) - before)
        lane.check(u1 - u0 == 1 and bool(made), "BUG-3493 Blend Curve: typed tension 2 + empty click commits one undo "
                   "step", "set %s undo %s->%s new %s status %r trace %s" % (
                       out, u0, u1, made, _status()[:160], _canvas_trace()))
        tension = live.gui(lambda d: [{p: str(getattr(d.getObject(n), p)) for p in d.getObject(n).PropertiesList
                                       if "ension" in p or "Param" in p} for n in made])
        lane.note("Blend made %s StartTension %s" % (made, tension))

    # ---- BUG-3493: T279 Composite Curve
    def composite():
        live.ex("CAD.CURVE.CREATE", kind="polyline", name="Ca", points=[[mm(0), mm(-60), mm(0)], [mm(20), mm(-60), mm(0)]])
        live.ex("CAD.CURVE.CREATE", kind="polyline", name="Cb",
                points=[[mm(20), mm(-60), mm(0)], [mm(40), mm(-60), mm(10)]])
        live.c.tool("view_set", camera="iso", fit="all")
        opened("FoamCAD_CompositeCurve", "Ca.Edge1", "Cb.Edge1")
        before, u0 = set(names()), live.undo()
        out = live.set_field("tolerance", "0.01", then=None)
        canvas_click()
        u1 = settled(u0)
        made = sorted(set(names()) - before)
        lane.check(u1 - u0 == 1 and bool(made), "BUG-3493 Composite Curve: typed tolerance + empty click commits one "
                   "undo step", "set %s undo %s->%s new %s status %r trace %s" % (
                       out, u0, u1, made, _status()[:160], _canvas_trace()))

    # ---- BUG-3493: T319 Draft Analysis
    def draft_analysis():
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Bx", length=mm(40), width=mm(20), height=mm(10))
        live.c.tool("view_set", camera="iso", fit="all")
        calls = _record_invokes("Gui.commands_datum_analysis")
        opened("FoamCAD_DraftAnalysis", "Bx.Face6")
        n0 = len(calls())
        out = live.set_field("min_draft", "4", then=None)
        canvas_click()
        time.sleep(2.0)
        ran = [p for op, p in calls()[n0:] if op == "CAD.ANALYZE.DRAFT"]
        lane.check(any("4" in p.get("min_draft", "") and not p.get("min_draft", "").startswith("1") for p in ran),
                   "BUG-3493 Draft Analysis: typed minimum draft 4 + empty click runs the analysis at 4 deg",
                   "set %s ran %s status %r trace %s" % (out, ran[-3:], _status()[:160], _canvas_trace()))
        lane.check(bool(live.active().get("options_tool")), "Draft Analysis stays open after the empty click",
                   str(live.active()))

    # ---- BUG-3492: T333 Fix Inexact Edges
    def inexact(tolerance, commit):
        ok, value = live.ex("DOC.IMPORT.BREP", path=_inexact_file(live.folder))
        body = next((n for n in names() if n.startswith("Inexact")), "")
        lane.check(ok and bool(body), "fixture: the body with inexact edges is imported", str(value)[:300])
        live.c.tool("view_set", camera="iso", fit="all")
        opened("FoamCAD_PrepFixInexactEdges", body)
        before, u0 = set(names()), live.undo()
        out = live.set_field("tolerance", tolerance, then=None)
        if commit == "enter":
            live.keys("Return", wait_ms=2500)
        else:
            canvas_click()
        u1 = settled(u0)
        return out, u0, u1, sorted(set(names()) - before), _status(), body

    def inexact_valid_click():
        out, u0, u1, made, status, _body = inexact("0.005", "canvas")
        lane.check(u1 - u0 == 1 and bool(made), "BUG-3492 Fix Inexact Edges: a valid tolerance (0.005) + empty click "
                   "commits one undo step", "set %s undo %s->%s new %s status %r trace %s" % (
                       out, u0, u1, made, status[:200], _canvas_trace()))

    def inexact_valid_enter():
        out, u0, u1, made, status, _body = inexact("0.008", "enter")
        lane.check(u1 - u0 == 1 and bool(made), "BUG-3492 Fix Inexact Edges: a valid tolerance (0.008) + Enter "
                   "commits one undo step", "set %s undo %s->%s new %s status %r" % (out, u0, u1, made, status[:200]))

    def inexact_refused(commit):
        out, u0, u1, made, status, _body = inexact("0.02", commit)
        beside = _field_error("tolerance")
        reason = " | ".join(t for t in (beside, status) if t)
        said = [t for t in (beside, status) if "exceeds" in t or "maximum" in t.lower()]
        readable = bool(said) and "ValueError" not in reason and not said[0].rstrip().endswith("\u2026")
        lane.check(u1 == u0 and not made and readable,
                   "BUG-3492 Fix Inexact Edges: tolerance 0.02 above the 0.01 maximum + %s is refused with a readable "
                   "reason" % commit, "set %s undo %s->%s new %s beside %r status %r" % (
                       out, u0, u1, made, beside[:300], status[:300]))
        lane.check(bool(live.active().get("options_tool")), "Fix Inexact Edges stays open after the refusal (%s)"
                   % commit, str(live.active()))

    # ---- BUG-3491: the keys the audit found without a panel control
    def keys_network():  # T287 max_degree
        curves()
        L.keys_case(live, lane, "T287 Surface from Curves", "FoamCAD_SurfaceFromCurves", ["max_degree"],
                    select=("Cu1.Edge1", "Cu2.Edge1"))

    def keys_trim():  # T276 point: the click on the curve, keep "Nearest the picked point"
        curves()
        panel = opened("FoamCAD_CurveTrim", "Cu1.Edge1", "Cu2.Edge1")
        lane.check(live.has_key("keep", panel), "T276 Trim Curve: the panel has a control for 'keep'")
        items = _combo_items("keep")
        lane.check("Nearest the picked point" in items, "T276 Trim Curve: Keep offers the picked point (the click "
                   "position is sent as point)", items)

    def keys_untrim():  # T306 loop: the picked edge, Remove "Loop"
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Bx", length=mm(40), width=mm(20), height=mm(10))
        live.c.tool("view_set", camera="iso", fit="all")
        panel = opened("FoamCAD_SurfaceUntrim", "Bx.Face6")
        lane.check(live.has_key("mode", panel), "T306 Untrim: the panel has a control for 'mode'")
        items = _combo_items("mode")
        lane.check(any(t.startswith("Loop") for t in items), "T306 Untrim: the mode offers Loop (the picked edge is "
                   "sent as loop)", items)

    def keys_check():  # T321 PREP.ANALYZE keys in the Check and Fix dock
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Bx", length=mm(40), width=mm(20), height=mm(10))
        live.esc_to_idle()
        live.select("Bx")
        live.open_tool("FoamCAD_RepairCheck", wait_ms=2500)
        keys = {}
        for _ in range(16):
            keys = _check_dock_keys()
            if keys:
                break
            time.sleep(0.5)
        lane.check(all(k in keys for k in ("min_feature", "samples", "target_size", "gap")),
                   "T321 Check: the Check and Fix dock has min_feature, samples, target_size and gap", keys)

    # ---- T288 Boundary Surface: GUI vs MCP (route_diff), as p24_w4e_route_gui_check does
    def boundary_route():
        import json
        import os
        import FoamApp as App
        from harness import panel_fields, route_diff
        from foamcad.agent.codec import encode

        def unplain(value):
            from foamcad.facade import Quantity
            if isinstance(value, list):
                if len(value) == 2 and isinstance(value[0], (int, float)) and not isinstance(value[0], bool) \
                        and value[1] in ("mm", "deg"):
                    return Quantity(value[0], value[1])
                return [unplain(v) for v in value]
            if isinstance(value, dict):
                return {k: unplain(v) for k, v in value.items()}
            return value

        state = {"doc": None, "n": 0}

        def close_doc():
            name = state["doc"]
            if name:
                live.c.tool("session_detach")
                L.on_gui(lambda: App.closeDocument(name) if name in App.listDocuments() else None)
                state["doc"] = None

        def fresh(tag):
            close_doc()
            state["n"] += 1
            made, err = live.c.tool("document_create", name="W7X19%s%d" % (tag, state["n"]), pid=os.getpid())
            if err:
                raise RuntimeError("document_create: %s" % made)
            state["doc"] = made["document"]
            live.c.tool("session_attach", session_id=made["session_id"])

            def build():
                import FoamGui
                import Part
                App.setActiveDocument(state["doc"])
                FoamGui.setActiveDocument(state["doc"])
                doc = App.getDocument(state["doc"])
                pts = [App.Vector(0, 0, 0), App.Vector(30, 0, 2), App.Vector(30, 20, 0), App.Vector(0, 20, 3)]
                doc.addObject("Part::Feature", "S1").Shape = Part.makePolygon(pts + [pts[0]])
                doc.recompute()
            L.on_gui(build)
            live.c.tool("view_set", camera="iso", fit="all")

        def undo():
            return L.on_gui(lambda: App.getDocument(state["doc"]).UndoCount)

        recorder = panel_fields.Recorder().install()
        rows = []
        try:
            live.esc_to_idle()
            fresh("G")

            def pick():
                import FoamGui
                FoamGui.Selection.clearSelection()
                for i in range(1, 5):
                    FoamGui.Selection.addSelection(state["doc"], "S1", "Edge%d" % i)
            L.on_gui(pick)
            live.open_tool("FoamCAD_SurfaceBoundary", wait_ms=2500)
            time.sleep(1.0)
            if not lane.check(bool(live.panel().get("fields")), "T288 Boundary Surface opens its panel"):
                return
            time.sleep(2.0)  # the live preview lands before the mark
            u0, mark = undo(), recorder.mark()
            live.commit("Done", wait_ms=2500)
            end = time.monotonic() + 20
            while undo() == u0 and time.monotonic() < end:
                time.sleep(0.25)
            time.sleep(0.6)
            u1 = undo()
            live.wait_closed(20)
            previews = {c["seq"] for c in recorder.since(mark, via="preview")}
            commits = [c for c in recorder.commits(mark) if c["seq"] - 1 not in previews]
            lane.check(u1 - u0 == 1 and len(commits) == 1, "T288 Boundary Surface: Done commits one undo step",
                       {"undo": [u0, u1], "commits": [(c["command_id"], c["params"]) for c in commits]})
            if not commits:
                return
            sent = commits[0]["params"]
            lane.note("T288: GUI sent %s %s" % (commits[0]["command_id"], json.dumps(sent, default=str)))
            gui_doc = state["doc"]
            gui_cap = L.on_gui(lambda: route_diff.capture_document(App.getDocument(gui_doc), undo_steps=1))
            live.esc_to_idle()
            fresh("M")
            params = {k: unplain(v) for k, v in sent.items()}
            rev = live.c.tool("session_status")[0]["revision"]
            value, err = live.c.tool("session_execute", operation_id=commits[0]["command_id"], expected_revision=rev,
                                     params=encode(params))
            ok = not err and value.get("ok", True) is not False and value.get("succeeded", True) is not False
            mcp_doc = state["doc"]
            mcp_cap = L.on_gui(lambda: route_diff.capture_document(App.getDocument(mcp_doc), gui=True))
            result = route_diff.compare(gui_cap, mcp_cap)
            summary = route_diff.summary(result)
            lane.check(ok and summary.endswith("PASS"), "T288 Boundary Surface: GUI and MCP give the same objects "
                       "(route_diff)", summary if ok else json.dumps(value, default=str)[:300])
            rows.append({"case": "T288 Boundary Surface", "command": commits[0]["command_id"], "params": sent,
                         "summary": summary, "diff": result})
        finally:
            recorder.uninstall()
            try:
                live.esc_to_idle()
                close_doc()
            except Exception:  # noqa: BLE001
                pass
            (Path(live.folder) / "rows.json").write_text(json.dumps(rows, indent=1, default=str), encoding="utf-8")

    for label, fn in (("T274-blend", blend), ("T279-composite", composite), ("T319-draft", draft_analysis),
                      ("T333-valid-click", inexact_valid_click), ("T333-valid-enter", inexact_valid_enter),
                      ("T333-refused-enter", lambda: inexact_refused("enter")),
                      ("T333-refused-click", lambda: inexact_refused("empty click")),
                      ("T287-keys", keys_network), ("T276-keys", keys_trim), ("T306-keys", keys_untrim),
                      ("T321-keys", keys_check)):
        case(label, fn)
    try:  # last: it works in documents of its own
        boundary_route()
    except Exception as exc:  # noqa: BLE001
        import traceback
        lane.check(False, "T288 route_diff ran to its end", "%s: %s" % (exc, traceback.format_exc()[-600:]))
    lane.note("input retries: %s; missed fields: %s" % (live.__dict__.get("retries", [])[:12],
                                                         live.__dict__.get("missed", [])))


L.run(scenario, "w7x19_prep", timeout=880)
