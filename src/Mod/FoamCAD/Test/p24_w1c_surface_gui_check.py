# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-C live check: Fill (BUG-2736), Boundary (BUG-2747) and Offset Curve (BUG-2748) through the GUI.

Every tool is opened from its ribbon button and given real picks through the MCP input tools: Boundary edges are
clicked in the 3D view (the point probed first, so the click lands on the edge), Fill and Offset Curve take the
whole object by a click on its row in the Structure dock. Enter commits. Each case runs on the fixture alone and on a
multi-body document (two more boxes; for Boundary the four top edges of one box). Every commit is replayed over MCP
in a fresh document with the same fixture and compared with ``harness/route_diff``. The interaction contract items
the panels support (Enter: one undo step; Esc: one press, no undo step; type + Tab: accepted, no commit; type +
empty canvas click: the owner's D9 "commits"; invalid text) are recorded for the three panels.

Run: python Distribution/gui_slot.py <token> --runtime <letter> --script Test/p24_w1c_surface_gui_check.py --json ...
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live  # noqa: E402
from p24_live import on_gui  # noqa: E402
from harness import panel_fields, route_diff  # noqa: E402
import FoamApp as App  # noqa: E402

RECORDER = panel_fields.Recorder()
UNITS = {"mm", "deg", "rad", "m", "cm", "in"}


def unplain(value):
    from foamcad.facade import Quantity
    if isinstance(value, list):
        if len(value) == 2 and isinstance(value[0], (int, float)) and not isinstance(value[0], bool) \
                and value[1] in UNITS:
            return Quantity(value[0], value[1])
        return [unplain(v) for v in value]
    if isinstance(value, dict):
        return {k: unplain(v) for k, v in value.items()}
    return value


# ------------------------------------------------------------------------------------------------- fixtures

def fx_plane(doc):
    import Part
    o = doc.addObject("Part::Feature", "P1")
    o.Shape = Part.makePlane(10, 10)


def fx_rect(doc):
    import Part
    V = App.Vector
    o = doc.addObject("Part::Feature", "Rect")
    o.Shape = Part.makePolygon([V(0, 0, 0), V(20, 0, 0), V(20, 5, 0), V(0, 5, 0), V(0, 0, 0)])


def fx_boxes(doc):
    import Part
    for name, at in (("BlkA", (40, 0, 0)), ("BlkB", (0, 40, 0))):
        o = doc.addObject("Part::Feature", name)
        o.Shape = Part.makeBox(10, 10, 10, App.Vector(*at))


def _panel_words():
    """Every label text of the options panel ('' when closed). GUI thread."""
    from PySide import QtWidgets
    from Gui.options_host import _find
    dock = _find()
    if dock is None or not dock.isVisible():
        return ""
    return " | ".join(w.text() for w in dock.findChildren(QtWidgets.QLabel) if w.isVisible())


class Run:
    def __init__(self, live, lane):
        self.live, self.lane, self.c = live, lane, live.c
        self.doc, self.n, self.rows = None, 0, []

    # ---- documents
    def fresh(self, tag, fixtures):
        self.close_doc()
        self.n += 1
        made, err = self.c.tool("document_create", name="W1C%s%d" % (tag, self.n), pid=os.getpid())
        if err:
            raise RuntimeError("document_create: %s" % made)
        self.doc = made["document"]
        self.c.tool("session_attach", session_id=made["session_id"])

        def build():
            import FoamGui
            App.setActiveDocument(self.doc)
            FoamGui.setActiveDocument(self.doc)
            doc = App.getDocument(self.doc)
            for f in fixtures:
                f(doc)
            doc.recompute()
            return [o.Name for o in doc.Objects]
        names = on_gui(build)
        self.c.tool("view_set", camera="top", fit="all")
        on_gui(self.activate)
        return names

    def activate(self):
        import FoamGui
        App.setActiveDocument(self.doc)
        FoamGui.setActiveDocument(self.doc)

    def close_doc(self):
        if self.doc:
            name = self.doc
            self.c.tool("session_detach")
            on_gui(lambda: App.closeDocument(name) if name in App.listDocuments() else None)
            self.doc = None

    # ---- reads
    def state(self):
        def read():
            from Gui.options_host import _find
            import FoamGui
            doc = App.getDocument(self.doc)
            dock = _find()
            dock = dock if dock is not None and dock.isVisible() else None
            rows = None
            if dock is not None and getattr(dock, "_foamcad_picks", None):
                rows = {k: [r["ref"] for r in v] for k, v in dock._foamcad_picks[0].rows.items()}
            status = dock._foamcad_status.text() if dock is not None and hasattr(dock, "_foamcad_status") else None
            values = panel_fields.form_values(dock) if dock is not None and callable(
                getattr(dock, "_foamcad_values", None)) else {}
            gate = getattr(dock, "_foamcad_can_commit", None) if dock is not None else None
            preview = getattr(dock, "_foamcad_preview_state", None) if dock is not None else None
            return {"undo": doc.UndoCount, "open": dock is not None, "rows": rows, "status": status,
                    "can_commit": bool(gate()) if callable(gate) else None,
                    "preview": preview() if callable(preview) else None,
                    "values": values, "objects": [o.Name for o in doc.Objects],
                    "selection": [s.FullName for s in FoamGui.Selection.getSelectionEx(self.doc)],
                    "task_dialog": bool(FoamGui.Control.activeDialog())}
        return on_gui(read)

    def shape(self, name):
        def read():
            s = App.getDocument(self.doc).getObject(name).Shape
            return {"faces": len(s.Faces), "solids": len(s.Solids), "edges": len(s.Edges), "area": round(s.Area, 6),
                    "volume": round(s.Volume, 6), "length": round(s.Length, 6),
                    "closed": bool(s.isClosed()) if hasattr(s, "isClosed") else None}
        return on_gui(read)

    def wait_undo(self, undo0, seconds=12.0):
        end = time.monotonic() + seconds
        st = self.state()
        while time.monotonic() < end and st["undo"] == undo0:
            time.sleep(0.25)
            st = self.state()
        time.sleep(0.6)
        return self.state()

    def esc_presses(self, limit=5):
        """Esc until no panel and no armed tool; the presses used (None: still open after *limit*)."""
        for n in range(limit + 1):
            st = self.state()
            armed = self.c.tool("ui_state")[0].get("active_tool", {}).get("armed")
            if not st["open"] and not armed and not st["task_dialog"]:
                return n
            if n < limit:
                self.c.tool("input_keys", keys=["Escape"], wait_ms=600)
        return None

    # ---- picks
    def click_edge(self, obj, point, outward):
        """Click the edge of *obj* through model *point*: probed first, nudged *outward* (mm) until the probe
        names an edge of *obj*. Returns the sub-element the probe named at the clicked point."""
        hit = None
        for k in range(0, 6):
            p = [point[i] + outward[i] * 0.02 * k for i in range(3)]
            probe = self.c.tool("input_probe", point=p)[0]
            hit = (probe.get("view") or {}).get("hit") or {}
            if hit.get("object") == obj and str(hit.get("sub_element", "")).startswith("Edge"):
                self.c.tool("input_pointer", action="click", point=p, wait_ms=500)
                return hit.get("sub_element")
        self.lane.note("no edge of %s under %s: last probe %s" % (obj, point, hit))
        return None

    def tree_pick(self, name):
        """Click the object's row in the Structure dock (retried while a fresh document's rows are still coming)."""
        for _ in range(8):
            out = self.c.tool("input_pointer", action="click", widget="FoamCADStructure", item=name, wait_ms=600)
            if (out[0] or {}).get("activated_window"):
                # The window was not active (another application in front): the click may only have activated it.
                time.sleep(0.6)
                st = self.state()
                landed = any(name in r for rows in (st["rows"] or {}).values() for r in rows) or any(
                    ".getObject('%s')" % name in s for s in st["selection"])
                self.lane.note("tree pick of %s activated the window first; landed %s%s"
                               % (name, landed, "" if landed else ", clicked again"))
                if not landed:
                    out = self.c.tool("input_pointer", action="click", widget="FoamCADStructure", item=name,
                                      wait_ms=600)
            if (out[0] or {}).get("code") != "MISSING_REFERENCE":
                return out
            time.sleep(0.5)
        self.lane.note("no row %s in the Structure dock: %s" % (name, out[0]))
        return out

    # ---- commit + route diff
    def enter_commit(self, label, result_check, button=None, tree_fallback=None):
        before = self.state()
        mark = RECORDER.mark()
        time.sleep(1.5)  # let the preview of the last pick settle
        end = time.monotonic() + 20.0
        ready = self.state()
        while time.monotonic() < end and ready["open"] and ready["can_commit"] is False:
            time.sleep(0.5)  # the exact preview still computes in the background: Done/Enter are gated until it is in
            ready = self.state()
        self.lane.note("%s: before the commit preview %s, can_commit %s" % (label, ready["preview"], ready["can_commit"]))
        if button:
            self.live.commit(button)
            after = self.wait_undo(before["undo"])
        else:
            sent = self.c.tool("input_keys", keys=["Return"], wait_ms=1500)[0] or {}
            asked = on_gui(_panel_words)
            after = self.wait_undo(before["undo"], 6.0 if "press Enter again" in asked or sent.get("activated_window")
                                   else 12.0)
            if after["undo"] == before["undo"] and "press Enter again" in asked:
                # Nothing typed in a form with a value field: the first Return only asks (D5, BUG-4221).
                self.lane.note("%s: the first Return with nothing typed asked once; pressed again" % label)
                self.c.tool("input_keys", keys=["Return"], wait_ms=1500)
                after = self.wait_undo(before["undo"])
            elif after["undo"] == before["undo"] and sent.get("activated_window"):
                # The window was not active (another application in front): the press went to activating it.
                self.lane.note("%s: Return reached %s only after activating the window; pressed again"
                               % (label, (sent.get("receiver") or {}).get("class")))
                self.c.tool("input_keys", keys=["Return"], wait_ms=1500)
                after = self.wait_undo(before["undo"])
            elif after["undo"] == before["undo"] and tree_fallback and (
                    (sent.get("receiver") or {}).get("class") == "Gui::TreeWidget"):
                # The focus stayed in the Structure tree after the row click: Return goes to the tree, not to
                # the panel (recorded, proposed for the shared host); the panel's own button commits.
                self.lane.note("%s: Return with the focus in the Structure tree does not commit (undo %d, status "
                               "%r); %s commits" % (label, after["undo"], after["status"], tree_fallback))
                self.rows.append({"case": label + " Return in tree", "undo_delta": 0, "status": after["status"]})
                button = tree_fallback
                self.live.commit(button)
                after = self.wait_undo(before["undo"])
        commits = RECORDER.commits(mark)
        new = [o for o in after["objects"] if o not in before["objects"]]
        delta = after["undo"] - before["undo"]
        self.lane.check(delta == 1, "%s: %s commits exactly one undo step" % (label, button or "Enter"),
                        "undo %d -> %d, status %r" % (before["undo"], after["undo"], after["status"]))
        geo = self.shape(new[-1]) if new else None
        if geo is not None:
            result_check(geo)
        else:
            self.lane.check(False, "%s: a result object was made" % label, after["status"])
        self.live.shot(label.replace(" ", "_") + "-after")
        self.rows.append({"case": label, "undo_delta": delta, "new": new, "geometry": geo,
                          "sent": commits[0]["params"] if commits else None,
                          "command": commits[0]["command_id"] if commits else None,
                          "tool_open_after": after["open"]})
        return commits, new

    def route(self, label, commits, fixtures):
        if not commits:
            self.lane.check(False, "%s: GUI vs MCP (no commit recorded)" % label)
            return
        gui_doc = self.doc
        gui_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(gui_doc), undo_steps=1))
        self.esc_presses()
        self.fresh("R", fixtures)
        from foamcad.agent.codec import encode
        params = {k: unplain(v) for k, v in commits[0]["params"].items()}
        rev = self.c.tool("session_status")[0]["revision"]
        value, err = self.c.tool("session_execute", operation_id=commits[0]["command_id"], expected_revision=rev,
                                 params=encode(params))
        ok = not err and value.get("ok", True) is not False and value.get("succeeded", True) is not False
        mcp_doc = self.doc
        mcp_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(mcp_doc), gui=True))
        result = route_diff.compare(gui_cap, mcp_cap)
        summary = route_diff.summary(result)
        self.lane.check(ok and summary.endswith("PASS"), "%s: GUI and MCP give the same objects (route_diff)" % label,
                        summary if ok else json.dumps(value, default=str)[:300])
        self.rows.append({"case": label + " route_diff", "summary": summary, "diff": result})

    def open_tool(self, action):
        self.esc_presses()
        out = self.live.open_tool(action)
        time.sleep(0.8)
        return out


# ------------------------------------------------------------------------------------------------- cases

def fill_case(run, lane, multi):
    label = "Fill face%s" % (" (multi-body)" if multi else "")
    fixtures = [fx_plane] + ([fx_boxes] if multi else [])
    run.fresh("F", fixtures)
    run.open_tool("FoamCAD_SurfaceFill")
    run.tree_pick("P1")
    time.sleep(1.5)
    st = run.state()
    lane.check(st["rows"] and st["rows"].get("boundaries") == ["P1"], "%s: the tree pick lands as the boundary" % label,
               st["rows"])
    run.live.shot(label.replace(" ", "_") + "-picked")

    def geo_ok(g):
        lane.check(g["solids"] == 0 and g["faces"] == 1 and abs(g["area"] - 100.0) < 1e-6,
                   "%s: one face, no solid, area 100" % label, g)
    commits, _new = run.enter_commit(label, geo_ok, tree_fallback="Done")
    run.route(label, commits, fixtures)


def boundary_case(run, lane, edges, multi):
    label = "Boundary %d edges%s" % (len(edges), " (multi-body)" if multi else "")
    fixtures = [fx_plane] + ([fx_boxes] if multi else [])
    run.fresh("B", fixtures)
    run.open_tool("FoamCAD_SurfaceBoundary")
    owner = "P1"
    picked = []
    for point, outward in edges:
        sub = run.click_edge(owner, point, outward)
        picked.append(sub)
    time.sleep(1.5)
    st = run.state()
    listed = (st["rows"] or {}).get("edges") or []
    lane.check(len(listed) == len(edges) and all(r.startswith(owner + ".Edge") for r in listed),
               "%s: every clicked edge is listed" % label, {"listed": listed, "probed": picked})
    run.live.shot(label.replace(" ", "_") + "-picked")

    def geo_ok(g):
        lane.check(g["faces"] == 1 and abs(g["area"] - 100.0) < 1e-4, "%s: one face, area 100" % label, g)
    commits, _new = run.enter_commit(label, geo_ok)
    run.route(label, commits, fixtures)


def boundary_box_case(run, lane):
    label = "Boundary 4 top edges of a box (multi-body)"
    fixtures = [fx_plane, fx_boxes]
    run.fresh("BB", fixtures)
    run.c.tool("view_set", camera="iso", fit="all")
    run.open_tool("FoamCAD_SurfaceBoundary")
    edges = [((45, 0, 10), (0, -1, 0)), ((50, 5, 10), (1, 0, 0)), ((45, 10, 10), (0, 1, 0)), ((40, 5, 10), (-1, 0, 0))]
    picked = [run.click_edge("BlkA", p, o) for p, o in edges]
    time.sleep(1.5)
    st = run.state()
    listed = (st["rows"] or {}).get("edges") or []
    lane.check(len(listed) == 4 and all(r.startswith("BlkA.Edge") for r in listed),
               "%s: the four top edges are listed" % label, {"listed": listed, "probed": picked})

    def geo_ok(g):
        lane.check(g["faces"] == 1 and abs(g["area"] - 100.0) < 1e-4, "%s: one face, area 100" % label, g)
    commits, _new = run.enter_commit(label, geo_ok)
    run.route(label, commits, fixtures)


def offset_case(run, lane, multi):
    label = "Offset rectangle%s" % (" (multi-body)" if multi else "")
    fixtures = [fx_rect] + ([fx_boxes] if multi else [])
    run.fresh("O", fixtures)
    run.tree_pick("Rect")
    run.live.open_tool("FoamCAD_CurveOffset")
    time.sleep(1.0)
    st = run.state()
    if not lane.check(st["open"], "%s: the options panel opens on the picked rectangle" % label, st):
        return
    run.live.set_field("distance", "-1", then="Tab")
    time.sleep(1.2)
    st2 = run.state()
    lane.check(st2["undo"] == st["undo"], "%s: typing -1 and Tab accepts without a commit" % label,
               {"undo": [st["undo"], st2["undo"]], "values": st2["values"].get("distance")})
    run.live.shot(label.replace(" ", "_") + "-typed")

    def geo_ok(g):
        lane.check(abs(g["length"] - 58.0) < 1e-6 and g["closed"],
                   "%s: -1 (outside) gives a closed 22 x 7 rectangle, length 58 as stock makeOffset2D" % label, g)
    commits, _new = run.enter_commit(label, geo_ok)
    run.route(label, commits, fixtures)


def contract_offset(run, lane):
    """Offset Curve's panel against the owner's D9 table (recorded; the shared host is wave 2-A's)."""
    label = "Offset contract"
    run.fresh("C", [fx_rect])
    run.tree_pick("Rect")
    run.live.open_tool("FoamCAD_CurveOffset")
    time.sleep(1.0)
    st = run.state()
    # C11 invalid text
    run.live.set_field("distance", "abc", then="Tab", verify=False)  # BUG-3116: an invalid value never reads back
    time.sleep(0.8)
    st11 = run.state()
    run.rows.append({"case": "C11_invalid", "status": st11["status"], "value": st11["values"].get("distance"),
                     "undo_delta": st11["undo"] - st["undo"]})
    lane.note("C11 invalid: status %r value %r" % (st11["status"], st11["values"].get("distance")))
    # C03 type then empty canvas click
    run.live.set_field("distance", "2", then=None)
    view = run.c.tool("ui_state")[0].get("view") or {}
    w, h = view.get("width", 800), view.get("height", 600)
    empty = None
    for p in ([20, 20], [w - 30, 30], [30, h - 30], [w - 30, h - 30]):
        hit = (run.c.tool("input_probe", point=p)[0].get("view") or {}).get("hit")
        if not hit:
            empty = p
            break
    undo0 = run.state()["undo"]
    if empty:
        run.c.tool("input_pointer", action="click", point=empty, wait_ms=1500)
    st03 = run.wait_undo(undo0, 4.0)
    run.rows.append({"case": "C03_click_canvas", "point": empty, "undo_delta": st03["undo"] - undo0,
                     "open_after": st03["open"]})
    lane.note("C03 canvas click after typing 2: undo delta %d, panel open %s" % (st03["undo"] - undo0,
                                                                                 st03["open"]))
    # C10 Esc
    undo0 = run.state()["undo"]
    presses = run.esc_presses()
    run.rows.append({"case": "C10_esc", "presses": presses, "undo_delta": run.state()["undo"] - undo0})
    lane.note("C10 Esc: %s press(es), undo delta %d" % (presses, run.state()["undo"] - undo0))
    lane.check(run.state()["undo"] == undo0, "%s: Esc leaves no undo step" % label)


def esc_cases(run, lane):
    """Fill and Boundary: Esc closes in one press, no undo step, nothing left behind."""
    for action, name in (("FoamCAD_SurfaceFill", "Fill"), ("FoamCAD_SurfaceBoundary", "Boundary")):
        run.fresh("E", [fx_plane])
        run.open_tool(action)
        if action == "FoamCAD_SurfaceFill":
            run.tree_pick("P1")
        else:
            run.click_edge("P1", (5, 0, 0), (0, -1, 0))
            run.click_edge("P1", (5, 10, 0), (0, 1, 0))
        time.sleep(1.2)
        st = run.state()
        presses = run.esc_presses()
        after = run.state()
        lane.check(presses == 1 and after["undo"] == st["undo"] and after["objects"] == st["objects"],
                   "%s: Esc closes in one press, no undo step, no object left" % name,
                   {"presses": presses, "undo": [st["undo"], after["undo"]], "objects": after["objects"]})


def scenario(live, lane):
    RECORDER.install()
    run = Run(live, lane)
    try:
        for step in (lambda: fill_case(run, lane, False), lambda: fill_case(run, lane, True),
                     lambda: boundary_case(run, lane, [((5, 0, 0), (0, -1, 0)), ((10, 5, 0), (1, 0, 0)),
                                                       ((5, 10, 0), (0, 1, 0)), ((0, 5, 0), (-1, 0, 0))], False),
                     lambda: boundary_case(run, lane, [((5, 0, 0), (0, -1, 0)), ((5, 10, 0), (0, 1, 0))], False),
                     lambda: boundary_case(run, lane, [((5, 0, 0), (0, -1, 0)), ((10, 5, 0), (1, 0, 0)),
                                                       ((5, 10, 0), (0, 1, 0)), ((0, 5, 0), (-1, 0, 0))], True),
                     lambda: boundary_box_case(run, lane),
                     lambda: offset_case(run, lane, False), lambda: offset_case(run, lane, True),
                     lambda: contract_offset(run, lane), lambda: esc_cases(run, lane)):
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - one case failing must not hide the others
                import traceback
                traceback.print_exc()
                lane.check(False, "case ran to its end", "%s: %s" % (type(exc).__name__, exc))
                try:
                    run.esc_presses()
                except Exception:  # noqa: BLE001
                    pass
    finally:
        RECORDER.uninstall()
        try:
            run.esc_presses()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        (Path(live.folder) / "rows.json").write_text(json.dumps(run.rows, indent=1, default=str), encoding="utf-8")


if not os.environ.get("P24_W1C_IMPORT_ONLY"):  # the W1-D live check imports Run and the fixtures from here
    p24_live.run(scenario, "p24_w1c_surface_gui_check", timeout=880)
