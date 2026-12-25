# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 3, lane 3-H live check: Parameters, Master Layout, Measure and Publish option parity.

Every tool is opened from its ribbon button with the MCP input tools (input_pointer / input_keys); a form's fields
are read with ``ui_state(panel=<form objectName>)``, which names each field's facade key. Commits are replayed over
MCP in a fresh document with the same fixture and compared with ``harness/route_diff``.

- BUG-2758 / 2973 Register: every PARAM.REGISTER key (impact flags in the Advanced rows, marked "(changed)" when one
  is off); D9: Tab only accepts, an empty name is refused with the reason, Done is one undo step, Esc closes in one
  press with no undo step, a click on empty canvas commits.
- BUG-2974 Bind Property / Constraint / Alias / Direct Edit: parameter, object, target and replace on the form.
- BUG-2982 Configurations: Add has name, from_config, values, suppressed and the properties; Done is one undo step;
  Edit has the configuration, new_name, values, suppressed and properties. Study: objects, points, export_path.
- BUG-2980 / 2981 Master Layout: Publish (name, kind, source, description, replace; one undo step), Where Used
  (search; a missing folder is refused with its name), Repair (name, action, source, interface, search).
- BUG-2785 / 2786 / 2860 Measure, Check Geometry and Surface Quality: material and density; min_feature and the
  surface-quality keys. BUG-2759 CFD Geometry: combined_name and require_fluid_volume. BUG-2873 IFC Import: path and
  group_by_storey.

Run: python Distribution/gui_slot.py <token> --runtime <letter> --script Test/p24_w3h_lane_gui_check.py --json ...
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["P24_W1C_IMPORT_ONLY"] = "1"  # test-hygiene-ok: only selects the import-only mode of the W1-C module
import p24_live  # noqa: E402
import p24_w1c_surface_gui_check as W1C  # noqa: E402
from p24_live import Live, keys_case, on_gui  # noqa: E402
from harness import route_diff  # noqa: E402
import FoamApp as App  # noqa: E402

RECORDER = W1C.RECORDER
FORM = "FoamCADParamForm"


def Q(v, unit="mm"):
    from foamcad.facade import Quantity
    return Quantity(float(v), unit)


BOX = [("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Mast", length=Q(10), width=Q(10), height=Q(10)))]
PARAM = BOX + [("PARAM.REGISTER", dict(name="width", value=Q(10), unit="mm", dimension="length"))]


class Run(W1C.Run):
    def fresh_ops(self, tag, steps):
        self.fresh(tag, [])
        self.live.made = dict(self.live.made, document=self.doc)
        for op, params in steps:
            ok, v = self.live.ex(op, **params)
            if not ok:
                raise RuntimeError("fixture %s: %s" % (op, json.dumps(v, default=str)[:300]))
        on_gui(lambda: App.getDocument(self.doc).recompute())
        self.steps = steps

    def capture(self):
        gui_doc = self.doc
        return on_gui(lambda: route_diff.capture_document(App.getDocument(gui_doc), undo_steps=1))

    def route_ops(self, label, commits, gui_cap=None):
        if not commits:
            self.lane.check(False, "%s: GUI vs MCP (no commit recorded)" % label)
            return
        steps = self.steps
        gui_cap = gui_cap or self.capture()
        self.close_forms()
        self.esc_presses()
        self.fresh_ops("R", steps)
        from foamcad.agent.codec import encode
        params = {k: W1C.unplain(v) for k, v in commits[-1]["params"].items()}
        rev = self.c.tool("session_status")[0]["revision"]
        value, err = self.c.tool("session_execute", operation_id=commits[-1]["command_id"], expected_revision=rev,
                                 params=encode(params))
        ok = not err and value.get("ok", True) is not False and value.get("succeeded", True) is not False
        mcp_doc = self.doc
        mcp_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(mcp_doc), gui=True))
        result = route_diff.compare(gui_cap, mcp_cap)
        summary = route_diff.summary(result)
        self.lane.check(ok and summary.endswith("PASS"), "%s: GUI and MCP give the same objects (route_diff)" % label,
                        summary if ok else json.dumps(value, default=str)[:300])
        self.rows.append({"case": label + " route_diff", "summary": summary, "params": params, "diff": result})

    # ---- forms (a widget other than the options dock) read through ui_state(panel=name)
    def use(self, name):
        """Point the Live driver's panel reads (set_field, tick, commit) at form *name*."""
        live = self.live
        live.panel = lambda n=None: Live.panel(live, n or name)
        live.typ = lambda text, **kw: self.typ_in_form(name, text, **kw)
        return name

    def typ_in_form(self, name, text, **kw):
        """Type only while an editor holds the keyboard focus. Live run clean2 lost the focus to the main window
        between Ctrl+A and the text (P24-W3H-003) and the space hid the selected body; a field that then shows no
        text is clicked and typed again by Live.set_field."""
        focus = (self.c.tool("ui_state")[0] or {}).get("focus") or {}
        if not any(str(focus.get("class") or "").endswith(e) for e in Live.EDITORS):
            self.live.__dict__.setdefault("retries", []).append("focus left form %s: %s" % (name, focus))
            return {}, False
        return Live.typ(self.live, text, **kw)

    def release(self):
        self.live.__dict__.pop("panel", None)
        self.live.__dict__.pop("typ", None)

    def form_open(self, name, seconds=8.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.visible(name):
                return True
            time.sleep(0.3)
        return False

    @staticmethod
    def visible(name):
        def find():
            from PySide6 import QtWidgets
            for top in _qt_live.top_level_widgets():
                if top.objectName() == name and top.isVisible():
                    return True
                w = top.findChild(QtWidgets.QWidget, name)
                if w is not None and w.isVisible():
                    return True
            return False
        return on_gui(find)

    def close_forms(self):
        self.release()

        def close():
            from PySide6 import QtWidgets
            n = 0
            for top in _qt_live.top_level_widgets():
                for w in [top] + top.findChildren(QtWidgets.QDialog):
                    if isinstance(w, QtWidgets.QDialog) and w.isVisible() and w.objectName().startswith("FoamCAD"):
                        w.reject()
                        n += 1
            return n
        return on_gui(close)

    @staticmethod
    def status_text(name):
        """The text of form *name*'s status line (``assembly_card_host.adopt``'s, where a refusal is shown)."""
        def read():
            from PySide6 import QtWidgets
            for top in _qt_live.top_level_widgets():
                w = top if top.objectName() == name else top.findChild(QtWidgets.QWidget, name)
                if w is not None and w.isVisible():
                    w = getattr(w, "_foamcad_card", w)  # the Parameters form scrolls inside FORM
                    status = getattr(w, "_foamcad_status", None)
                    return status.text() if status is not None else ""
            return ""
        return on_gui(read)

    def form_keys(self, label, name, keys):
        panel = Live.panel(self.live, name)
        self.lane.note("%s: form %s fields %s" % (label, name, sorted(self.live.field_keys(panel))))
        for key in keys:
            self.lane.check(self.live.has_key(key, panel), "%s: the form has a control for '%s'" % (label, key))
        return panel

    def esc_form(self, label, name, field):
        """D9: one Esc (focus in text field *field*, else on the form) closes form *name*; no undo step."""
        undo0 = self.state()["undo"]
        self.use(name)
        _name, f = self.live.scroll_to(field) if field else (None, None)
        self.live.ptr(action="click", widget=name, point=Live.inside(f, 260) if f is not None else [3, 3],
                      wait_ms=300)
        self.live.keys("Escape", wait_ms=800)
        self.release()
        closed = not self.visible(name)
        self.lane.check(closed and self.state()["undo"] == undo0,
                        "%s: one Esc closes the form with no undo step" % label,
                        "closed %s, undo %d -> %d" % (closed, undo0, self.state()["undo"]))
        if not closed:
            self.close_forms()

    def done(self, label, name):
        """Done on form *name*: exactly one undo step. Returns the commits recorded."""
        before = self.state()
        mark = RECORDER.mark()
        self.use(name)
        self.live.commit("Done")
        self.release()
        after = self.wait_undo(before["undo"], 20.0)
        delta = after["undo"] - before["undo"]
        self.lane.check(delta == 1, "%s: Done commits exactly one undo step" % label,
                        "undo %d -> %d" % (before["undo"], after["undo"]))
        self.rows.append({"case": label, "undo_delta": delta})
        return RECORDER.commits(mark)

    def empty_point(self):
        view = self.c.tool("ui_state")[0].get("view") or {}
        w, h = view.get("width", 800), view.get("height", 600)
        for p in ([20, 20], [w - 30, 30], [30, h - 30], [w - 30, h - 30]):
            if not (self.c.tool("input_probe", point=p)[0].get("view") or {}).get("hit"):
                return p
        return None


# ------------------------------------------------------------------------------------------------- cases

REGISTER_KEYS = ("name", "value", "unit", "dimension", "type", "description", "choices", "minimum", "maximum",
                 "formula", "constraints", "may_change_topology", "may_invalidate_names", "requires_remeshing",
                 "impact.authoring_recompute", "impact.exact_geometry", "impact.semantic_membership",
                 "impact.geometry_validation", "impact.publication", "impact.tessellation", "impact.mesh_generation",
                 "impact.solver_setup", "impact.solver_execution", "impact.result_extraction",
                 "impact.report_generation")


def register_case(run, lane):  # BUG-2758 / 2973
    live = run.live
    run.fresh_ops("G", BOX)
    live.open_tool("FoamCAD_ParamRegister")
    lane.check(run.form_open(FORM), "Register: the form opens in the Parameters panel")
    run.form_keys("Register", FORM, REGISTER_KEYS)
    run.use(FORM)
    undo0 = run.state()["undo"]
    live.set_field("name", "w3h_a", then="Tab")
    lane.check(run.state()["undo"] == undo0 and run.visible(FORM), "Register: Tab only accepts the name (no commit)")
    live.set_field("name", " ", then="Tab", verify=False)
    live.commit("Done")
    time.sleep(1.2)
    text = run.status_text(FORM)
    lane.check(run.state()["undo"] == undo0 and run.visible(FORM) and "needs a name" in text,
               "Register: an empty name is refused with the reason beside the form", text[-300:])
    live.set_field("name", "w3h_a", then="Tab")
    live.tick("advanced", True)
    lane.note("impact.tessellation before the tick: %s; form %s" % (live.field("impact.tessellation"),
                                                                     live.geometry(FORM)))
    ticked = live.tick("impact.tessellation", False)
    lane.note("impact.tessellation after the tick: %s" % live.field("impact.tessellation"))
    adv = live.field("advanced") or {}
    lane.check(ticked and "changed" in str(adv.get("label") or adv.get("text") or adv.get("value")),
               "Register: an impact flag turned off marks the Advanced toggle '(changed)'", str(adv)[:200])
    run.release()
    commits = run.done("Register", FORM)
    sent = (commits[-1]["params"] if commits else {}).get("impact") or {}
    lane.check(sent.get("tessellation") is False and len(sent) == 11,
               "Register: the GUI sends the impact mapping (tessellation off)", str(sent))
    run.route_ops("Register", commits)
    # Esc: one press, nothing committed
    run.fresh_ops("GE", BOX)
    live.open_tool("FoamCAD_ParamRegister")
    run.form_open(FORM)
    run.use(FORM)
    live.set_field("name", "w3h_esc", then=None)
    run.release()
    run.esc_form("Register", FORM, "name")
    # a click on empty canvas commits the form at its values
    live.open_tool("FoamCAD_ParamRegister")
    run.form_open(FORM)
    run.use(FORM)
    live.set_field("name", "w3h_c", then="Tab")
    run.release()
    undo0 = run.state()["undo"]
    point = run.empty_point()
    if point:
        live.ptr(action="click", point=point, wait_ms=1500)
    after = run.wait_undo(undo0, 8.0)
    lane.check(point is not None and after["undo"] == undo0 + 1 and not run.visible(FORM),
               "Register: a click on empty canvas commits the form (one undo step)",
               "point %s, undo %d -> %d" % (point, undo0, after["undo"]))
    run.close_forms()


def bind_case(run, lane):  # BUG-2974
    live = run.live
    run.fresh_ops("B", PARAM)
    for label, action, target in (("Bind Property", "FoamCAD_ParamBindProperty", "property"),
                                  ("Bind Constraint", "FoamCAD_ParamBindSketch", "constraint"),
                                  ("Bind Alias", "FoamCAD_ParamBindSpreadsheet", "alias"),
                                  ("Bind Direct Edit", "FoamCAD_ParamBindDirectEdit", "property")):
        live.esc_to_idle()
        live.open_tool(action)
        opened = run.form_open(FORM)
        lane.check(opened, "%s: the form opens (no dead end with one parameter registered)" % label)
        panel = run.form_keys(label, FORM, ("parameter", "object", target, "replace"))
        objects = str(next((f.get("value") for f in panel.get("fields") or [] if f.get("field") == "object"), ""))
        lane.check("FoamCADSemantics" not in objects and "FoamCADCameras" not in objects,
                   "%s: internal objects are not offered" % label, objects[:200])
        run.esc_form(label, FORM, None)


def config_case(run, lane):  # BUG-2982
    live = run.live
    run.fresh_ops("C", PARAM)
    live.open_tool("FoamCAD_ParamConfigAdd")
    lane.check(run.form_open(FORM), "Config Add: the form opens (no input box)")
    run.form_keys("Config Add", FORM, ("name", "from_config", "values", "suppressed", "part_number", "description",
                                       "material"))
    run.use(FORM)
    live.set_field("name", "Cfg1", then="Tab")
    live.set_field("values", "width = 12 mm", then="Tab")
    live.set_field("properties.part_number", "P-9", then="Tab")
    run.release()
    commits = run.done("Config Add", FORM)
    sent = commits[-1]["params"] if commits else {}
    lane.check(sent.get("name") == "Cfg1" and "width" in str(sent.get("values")) and
               (sent.get("properties") or {}).get("part_number") == "P-9",
               "Config Add: name, values and part number are sent", str(sent)[:300])
    run.route_ops("Config Add", commits)
    live.esc_to_idle()
    live.open_tool("FoamCAD_ParamConfigEdit")
    lane.check(run.form_open(FORM), "Config Edit: the form opens (not modal)")
    run.form_keys("Config Edit", FORM, ("name", "new_name", "values", "suppressed", "part_number", "description",
                                        "material"))
    run.esc_form("Config Edit", FORM, "new_name")
    live.open_tool("FoamCAD_ParametersPanel")
    time.sleep(1.0)
    run.form_keys("Run Study", "FoamCADParamStudy", ("objects", "points", "export_path", "max_points"))


def layout_case(run, lane):  # BUG-2980 / 2981
    live = run.live
    run.fresh_ops("L", BOX)
    live.esc_to_idle()
    live.select("Mast")
    live.open_tool("FoamCAD_LayoutPublish")
    name = "FoamCADLayoutPublishDialog"
    lane.check(run.form_open(name), "Publish: the form opens (non-modal)")
    run.form_keys("Publish", name, ("name", "kind", "source", "description", "replace"))
    run.use(name)
    live.set_field("name", "Top", then="Tab")
    live.set_field("description", "w3h interface", then="Tab")
    run.release()
    commits = run.done("Publish", name)
    lane.check((commits[-1]["params"] if commits else {}).get("description") == "w3h interface",
               "Publish: the description is sent", str(commits[-1]["params"] if commits else None))
    run.route_ops("Publish", commits)
    live.esc_to_idle()
    live.open_tool("FoamCAD_LayoutWhereUsed")
    name = "FoamCADLayoutWhereUsedDialog"
    lane.check(run.form_open(name), "Where Used: the form asks for the folders")
    run.form_keys("Where Used", name, ("search",))
    run.use(name)
    missing = "C:/no/such/w3h_folder"
    live.set_field("search", missing, then="Tab")
    undo0 = run.state()["undo"]
    live.commit("Find users")  # D-B061-5: this form's button keeps its verb
    time.sleep(1.2)
    text = run.status_text(name)
    run.release()
    lane.check(run.visible(name) and "no such folder" in text and run.state()["undo"] == undo0,
               "Where Used: a folder that does not exist is refused with its name", text[-300:])
    run.esc_form("Where Used", name, "search")
    live.open_tool("FoamCAD_LayoutRepair")
    name = "FoamCADLayoutRepairDialog"
    lane.check(run.form_open(name), "Repair: the form opens (non-modal)")
    run.form_keys("Repair", name, ("name", "action", "source", "interface", "search"))
    run.esc_form("Repair", name, "interface")


def option_cases(run, lane):  # BUG-2785 / 2786 / 2860 / 2759 / 2873
    live = run.live
    run.fresh_ops("O", BOX)
    keys_case(live, lane, "Measure", "FoamCAD_Measure", ("material", "density"), select=("Mast",))
    keys_case(live, lane, "Check Geometry", "FoamCAD_PrepAnalyze",
              ("min_feature", "surface_quality", "samples", "min_draft", "pull_direction", "reference"),
              select=("Mast",))
    keys_case(live, lane, "Surface Quality", "FoamCAD_SurfaceQuality",
              ("surface_quality", "samples", "min_draft", "pull_direction", "reference", "show_in_view"),
              select=("Mast",))
    panel = keys_case(live, lane, "CFD Geometry", "FoamCAD_PublishCfdGeometry",
                      ("preset", "format", "units", "deviation_mm", "combined", "combined_name",
                       "require_fluid_volume"))
    adv = next((f for f in panel.get("fields") or [] if f.get("field") == "combined_name"), {})
    lane.note("CFD Geometry combined_name field: %s" % str(adv)[:200])
    keys_case(live, lane, "IFC Import", "FoamCAD_ImportIfc", ("path", "group_by_storey"))
    # Check Geometry: min_feature is sent and equals the MCP call
    live.esc_to_idle()
    live.select("Mast")
    run.open_tool("FoamCAD_PrepAnalyze")
    live.set_field("min_feature", "0.5", then="Tab")
    mark = RECORDER.mark()
    live.commit("Done")
    live.wait_closed(20.0)
    sent = [c for c in RECORDER.commits(mark) if c["command_id"] == "PREP.ANALYZE"]
    params = sent[-1]["params"] if sent else {}
    lane.check("min_feature" in params, "Check Geometry: the GUI sends min_feature", str(params)[:300])
    ok, reply = live.ex("PREP.ANALYZE", **{k: W1C.unplain(v) for k, v in params.items()}) if params else (False, None)
    lane.check(ok, "Check Geometry: MCP PREP.ANALYZE with the GUI's params answers", str(reply)[:200])
    run.rows.append({"case": "Check Geometry params", "params": params})
    live.esc_to_idle()


def scenario(live, lane):
    RECORDER.install()
    run = Run(live, lane)
    cases = [lambda: register_case(run, lane), lambda: bind_case(run, lane), lambda: config_case(run, lane),
             lambda: layout_case(run, lane), lambda: option_cases(run, lane)]
    only = [c for c in os.environ.get("P24_W3H_CASES", "").split(",") if c]
    try:
        for index, step in enumerate(cases):
            if only and str(index) not in only:
                continue
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - one case failing must not hide the others
                import traceback
                traceback.print_exc()
                lane.check(False, "case %d ran to its end" % index, "%s: %s" % (type(exc).__name__, exc))
                try:
                    run.close_forms()
                    run.esc_presses()
                except Exception:  # noqa: BLE001
                    pass
    finally:
        RECORDER.uninstall()
        try:
            run.close_forms()
            run.esc_presses()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        retries = live.__dict__.get("retries", [])
        (Path(live.folder) / "rows.json").write_text(json.dumps({"rows": run.rows, "retries": retries}, indent=1,
                                                                default=str), encoding="utf-8")


p24_live.run(scenario, "p24_w3h_lane_gui_check", timeout=850)
