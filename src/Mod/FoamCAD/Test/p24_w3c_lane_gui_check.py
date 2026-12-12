# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 wave 3, lane 3-C live check: Sketch and Drafting option parity.

Every tool is opened from its ribbon button with the MCP input tools (input_pointer / input_keys); a panel's
fields are read with ``ui_state``, which names each options field's facade key. Commits are replayed over MCP in
a fresh document with the same fixture and compared with ``harness/route_diff``.

- BUG-2769 Import DXF: name, offset, position, extrude_name and sync_regions have controls (with every other
  SKETCH.IMPORT.DXF key); D9: Tab only accepts, a bad name is refused beside its field, Done is one undo step,
  Esc closes in one press with no undo step, a click on empty canvas commits; GUI and MCP give the same objects.
  The native file chooser is the one control the input tools cannot drive: ``choose_file`` answers the fixture
  path (harness stub, recorded); the panel's own file row and Browse button are checked.
- BUG-2769 Draft to Sketch: a Layer control (DRAFT.SKETCH.BRIDGE layer); the sketch lands on the layer.
- New Sketch (CAD.SKETCH.CREATE): name and position controls; a picked face sends support, support_face and
  support_ref; Sketch at Station sends station.
- BUG-2936 Sketcher Line tool settings in the Options dock: no field is reported as "Checkbox N" or with an empty
  label.
- BUG-2943 Draft Fillet: no console error at the default radius, the refusal is beside the Radius field, every
  field has an objectName.
- BUG-2944 Draft Line: "10,20" + Enter in X takes the point; Enter in Y takes the point.
- BUG-2945 Hatch opens on Diagonal4 / scale 1 (DRAFT.HATCH's defaults); BUG-3088 Scale opens uniform.
- The other wired Sketch tools: every key has a control or is on the lane's MCP-only list (recorded).

Run: python Distribution/gui_slot.py <token> --runtime <letter> --script Test/p24_w3c_lane_gui_check.py --json ...
``P24_W3C_CASES=0,3`` runs only those cases.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ["P24_W1C_IMPORT_ONLY"] = "1"  # test-hygiene-ok: only selects the import-only mode of the W1-C module
import p24_live  # noqa: E402
import p24_w1c_surface_gui_check as W1C  # noqa: E402
from harness import route_diff  # noqa: E402
from p24_live import Live, on_gui  # noqa: E402
import FoamApp as App  # noqa: E402

RECORDER = W1C.RECORDER
PLACEHOLDER = re.compile(r"^(Checkbox|Parameter) \d+$")


def Q(v, unit="mm"):
    from foamcad.facade import Quantity
    return Quantity(float(v), unit)


def P(x, y):
    return [Q(x), Q(y)]


LINES = [("DRAFT.DRAW", dict(kind="line", points=[P(0, 0), P(50, 0)])),
         ("DRAFT.DRAW", dict(kind="line", points=[P(50, 0), P(50, 50)]))]
LAYER = [("DRAFT.LAYER", dict(action="create", name="W3CLayer"))]
RECT = [("DRAFT.DRAW", dict(kind="rectangle", points=[P(0, 0)], width=Q(40), height=Q(20)))]
SKETCH = [("CAD.SKETCH.CREATE", dict(plane="XY", name="W3CBase")),
          ("CAD.SKETCH.CONSTRAIN", dict(target="W3CBase", width=Q(30), height=Q(20)))]
BOX = [("CAD.PRIMITIVE.CREATE", dict(kind="box", name="W3CBlk", length=Q(20), width=Q(20), height=Q(10)))]


class Run(W1C.Run):
    # ---- from the lane 3-H check (that module runs its scenario when imported)
    def fresh_ops(self, tag, steps):
        self.fresh(tag, [])
        self.live.made = dict(self.live.made, document=self.doc)
        for op, params in steps:
            ok, v = self.live.ex(op, **params)
            if not ok:
                raise RuntimeError("fixture %s: %s" % (op, json.dumps(v, default=str)[:300]))
        on_gui(lambda: App.getDocument(self.doc).recompute())
        self.steps = steps

    def route_ops(self, label, commits):
        if not commits:
            self.lane.check(False, "%s: GUI vs MCP (no commit recorded)" % label)
            return
        steps, gui_doc = self.steps, self.doc
        gui_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(gui_doc), undo_steps=1))
        # A sketch the GUI opened for drawing is hidden by its edit session, not by the operation: its visibility
        # is left out (and said so in the row); everything else is compared.
        editing = on_gui(lambda: getattr(getattr(__import__("FoamGui").getDocument(gui_doc).getInEdit(), "Object",
                                                 None), "Name", None))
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
        if editing:
            kept = [v for v in result["visibility"] if v.get("object") != editing]
            result["in_edit_visibility_not_compared"] = [v for v in result["visibility"] if v not in kept]
            result["visibility"] = kept
            if not kept and result["failed"] == ["visibility"]:
                result["failed"], result["verdict"] = [], "PASS"
        summary = route_diff.summary(result)
        self.lane.check(ok and summary.endswith("PASS"), "%s: GUI and MCP give the same objects (route_diff)" % label,
                        summary if ok else json.dumps(value, default=str)[:300])
        self.rows.append({"case": label + " route_diff", "summary": summary, "params": params, "diff": result})

    def close_forms(self):
        def close():
            from PySide6 import QtWidgets
            n = 0
            for top in _qt_live.top_level_widgets():
                if not isinstance(top, QtWidgets.QWidget):
                    continue  # a layout item handed out while a dialog is being torn down
                for w in [top] + top.findChildren(QtWidgets.QDialog):
                    if isinstance(w, QtWidgets.QDialog) and w.isVisible() and w.objectName().startswith("FoamCAD"):
                        w.reject()
                        n += 1
            return n
        return on_gui(close)

    def empty_point(self):
        view = self.c.tool("ui_state")[0].get("view") or {}
        w, h = view.get("width", 800), view.get("height", 600)
        for p in ([20, 20], [w - 30, 30], [30, h - 30], [w - 30, h - 30]):
            if not (self.c.tool("input_probe", point=p)[0].get("view") or {}).get("hit"):
                return p
        return None

    def choose(self, key, text):
        live = self.live
        name, f = live.scroll_to(key)
        if f is None:
            return False
        point = live.inside(f, live.geometry(name).get("width") or 270, dx=40)
        for _ in range(3):
            if str((live.field(key) or {}).get("value")) == text:
                return True
            live.ptr(action="click", widget=name, point=point, wait_ms=800)
            live.ptr(action="click", item=text, wait_ms=900)
        return str((live.field(key) or {}).get("value")) == text

    def controls(self, label, keys, aliases=None, panel=None):
        """Every facade key in *keys* has a control: its own field, or the field / objectName *aliases* names."""
        live = self.live
        panel = panel if panel is not None else live.panel()
        names = {str(f.get("objectName") or "") for f in panel.get("fields") or []}
        fields = sorted(live.field_keys(panel))
        self.lane.note("%s: panel %s fields %s" % (label, panel.get("objectName"), fields))
        missing = []
        for key in keys:
            alias = (aliases or {}).get(key)
            ok = live.has_key(key, panel) or (alias is not None and (alias in names or live.has_key(alias, panel)))
            if not ok:
                missing.append(key)
            self.lane.check(ok, "%s: the panel has a control for '%s'" % (label, key))
        self.rows.append({"case": label + " keys", "fields": fields, "missing": missing})
        return panel

    def field_error(self, name):
        """The text shown beside field *name* (options_host's FoamCADFieldError_<name>), '' when none shows."""
        def read():
            from PySide6 import QtWidgets
            import FoamGui
            w = FoamGui.getMainWindow().findChild(QtWidgets.QLabel, "FoamCADFieldError_" + name)
            return w.text() if w is not None and w.isVisible() else ""
        return on_gui(read)

    @staticmethod
    def live_dock_value(name):
        """The number in the open Options card's field *name*, None without one (call on the GUI thread)."""
        from PySide6 import QtWidgets
        import FoamGui
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        entry = (getattr(dock, "_foamcad_fields", None) or {}).get(name)
        return float(entry[0].value()) if entry else None

    def esc_one(self, label):
        """D9: one Esc closes the panel with no undo step."""
        undo0 = self.state()["undo"]
        self.live.keys("Escape", wait_ms=900)
        st = self.state()
        self.lane.check(not st["open"] and st["undo"] == undo0, "%s: one Esc closes the panel, no undo step" % label,
                        "open %s, undo %d -> %d" % (st["open"], undo0, st["undo"]))
        self.esc_presses()

    def done_one(self, label, button="Done"):
        before = self.state()
        mark = RECORDER.mark()
        self.live.commit(button)
        after = self.wait_undo(before["undo"], 25.0)
        delta = after["undo"] - before["undo"]
        self.lane.check(delta == 1, "%s: %s commits exactly one undo step" % (label, button),
                        "undo %d -> %d, status %r" % (before["undo"], after["undo"], after["status"]))
        self.rows.append({"case": label, "undo_delta": delta, "new": [o for o in after["objects"]
                                                                      if o not in before["objects"]]})
        return RECORDER.commits(mark), after

    def tab_only(self, label, key, text):
        undo0 = self.state()["undo"]
        self.live.set_field(key, text, then="Tab")
        st = self.state()
        self.lane.check(st["open"] and st["undo"] == undo0, "%s: Tab only accepts '%s' (no commit)" % (label, key))

    def refused(self, label, key, text):
        """D9: an invalid value in *key* is refused with a reason beside the field; nothing is committed."""
        undo0 = self.state()["undo"]
        self.live.set_field(key, text, then="Tab", verify=False)
        self.live.commit("Done")
        time.sleep(1.5)
        st, reason = self.state(), self.field_error(key)
        self.lane.check(st["open"] and st["undo"] == undo0 and bool(reason),
                        "%s: '%s' in %s is refused with a reason beside the field" % (label, text, key),
                        "reason %r, status %r, undo %d -> %d" % (reason, st["status"], undo0, st["undo"]))

    def canvas_commit(self, label):
        undo0 = self.state()["undo"]
        point = self.empty_point()
        if point:
            self.live.ptr(action="click", point=point, wait_ms=1500)
        after = self.wait_undo(undo0, 15.0)
        self.lane.check(point is not None and after["undo"] == undo0 + 1,
                        "%s: a click on empty canvas commits (one undo step)" % label,
                        "point %s, undo %d -> %d, open %s" % (point, undo0, after["undo"], after["open"]))
        return after

    def report_text(self):
        """The Report view's text (console messages and errors land there)."""
        def read():
            from PySide6 import QtWidgets
            import FoamGui
            for w in FoamGui.getMainWindow().findChildren(QtWidgets.QTextEdit):
                if w.inherits("Gui::DockWnd::ReportOutput"):
                    return w.toPlainText()
            return ""
        return on_gui(read)

    def task_field(self, object_name):
        """A field of the open task panel by objectName."""
        st = self.live.ui(panel="Tasks")
        return next((f for f in (st.get("panel") or {}).get("fields") or [] if f.get("objectName") == object_name),
                    None)

    def edit_sketch(self, name):
        def go():
            import FoamGui
            FoamGui.getDocument(self.doc).setEdit(name)
            return FoamGui.getDocument(self.doc).getInEdit() is not None
        ok = on_gui(go)
        time.sleep(1.5)
        return ok


# ------------------------------------------------------------------------------------------------- cases

DXF_KEYS = ("anchor", "extrude", "extrude_direction", "extrude_distance", "extrude_name", "extrude_operation",
            "extrude_regions", "extrude_symmetric", "extrude_target", "file", "layers", "name", "offset",
            "open_chains", "origin", "plane", "position", "scale", "sync_regions", "tolerance", "units")
DXF_ALIASES = {"extrude_direction": "direction", "extrude_distance": "distance", "extrude_operation": "operation",
               "extrude_symmetric": "symmetric", "extrude_target": "target", "origin": "origin_x",
               "file": "FoamCADDxfFile", "layers": "FoamCADDxfLayers", "extrude_regions": "FoamCADDxfRegions"}


def dxf_fixture():
    for candidate in (Path(__file__).resolve().parent, Path(App.getHomePath()) / "Mod" / "FoamCAD" / "Test"):
        if (candidate / "dxf_corpus.py").exists():
            sys.path.insert(0, str(candidate))
            break
    import dxf_corpus
    return str(dxf_corpus.write_all(Path(tempfile.mkdtemp(prefix="w3c_dxf_")))["plate_hole"])


def stub_chooser(path):
    def install():
        from Gui import dxf_import_dialog
        original = dxf_import_dialog.__dict__.get("_w3c_original", dxf_import_dialog.choose_file)
        dxf_import_dialog._w3c_original = original
        dxf_import_dialog.choose_file = lambda parent=None: path
    on_gui(install)


def restore_chooser():
    def undo():
        from Gui import dxf_import_dialog
        original = dxf_import_dialog.__dict__.pop("_w3c_original", None)
        if original is not None:
            dxf_import_dialog.choose_file = original
    on_gui(undo)


def dxf_case(run, lane):  # BUG-2769
    live = run.live
    path = dxf_fixture()
    stub_chooser(path)
    lane.note("Import DXF: the native file chooser answers %s (harness stub; the input tools cannot drive a native "
              "dialog)" % path)
    try:
        run.fresh_ops("D", [])
        run.open_tool("FoamCAD_ImportDxf")
        time.sleep(1.0)
        run.controls("Import DXF", DXF_KEYS, DXF_ALIASES)
        run.tab_only("Import DXF", "name", "W3CDxf")
        run.refused("Import DXF", "name", "bad name")
        live.set_field("name", "W3CDxf", then="Tab")
        live.set_field("extrude_name", "W3CPlate", then="Tab")
        live.tick("extrude", True)
        commits, after = run.done_one("Import DXF")
        sent = commits[-1]["params"] if commits else {}
        lane.check(sent.get("name") == "W3CDxf" and sent.get("extrude_name") == "W3CPlate",
                   "Import DXF: the GUI sends name and extrude_name", str(sent)[:400])
        lane.check("W3CDxf" in after["objects"] and "W3CPlate" in after["objects"],
                   "Import DXF: the sketch and the extrusion carry the typed names", str(after["objects"]))
        run.route_ops("Import DXF", commits)
        # Esc: one press, nothing made
        run.fresh_ops("DE", [])
        run.open_tool("FoamCAD_ImportDxf")
        live.set_field("name", "W3CEsc", then=None)
        run.esc_one("Import DXF")
        # a click on empty canvas commits the panel at its values (a typed value is pending: the offset)
        run.open_tool("FoamCAD_ImportDxf")
        live.set_field("name", "W3CCanvas", then="Tab")
        live.set_field("offset", "2", then="Tab")
        after = run.canvas_commit("Import DXF")
        lane.check("W3CCanvas" in after["objects"], "Import DXF: the canvas commit used the typed name",
                   str(after["objects"]))
        run.esc_presses()
    finally:
        restore_chooser()


CREATE_KEYS = ("plane", "offset", "name", "position", "support")
CREATE_ALIASES = {"support": "face"}


def create_case(run, lane):  # CAD.SKETCH.CREATE
    live = run.live
    run.fresh_ops("S", [])
    run.open_tool("FoamCAD_CreateSketch")
    run.controls("New Sketch", CREATE_KEYS, CREATE_ALIASES)
    run.tab_only("New Sketch", "name", "W3CSk")
    run.refused("New Sketch", "name", "1 bad")
    live.set_field("name", "W3CSk", then="Tab")
    live.set_field("offset", "5", then="Tab")
    commits, after = run.done_one("New Sketch")
    sent = commits[-1]["params"] if commits else {}
    lane.check(sent.get("name") == "W3CSk" and "W3CSk" in after["objects"],
               "New Sketch: the GUI sends the typed name", str(sent)[:300])
    run.esc_presses()
    run.route_ops("New Sketch", commits)
    run.fresh_ops("SE", [])
    run.open_tool("FoamCAD_CreateSketch")
    live.set_field("name", "W3CEsc", then=None)
    run.esc_one("New Sketch")
    # a click on empty canvas commits the form at its values (a typed value is pending: the offset)
    run.fresh_ops("SC", [])
    run.open_tool("FoamCAD_CreateSketch")
    live.set_field("name", "W3CSkC", then="Tab")
    live.set_field("offset", "3", then="Tab")
    after = run.canvas_commit("New Sketch")
    lane.check("W3CSkC" in after["objects"], "New Sketch: the canvas commit used the typed name",
               str(after["objects"]))
    run.esc_presses()
    # a face picked first: support, support_face and support_ref are sent
    run.fresh_ops("SF", BOX)
    run.esc_presses()
    live.select("W3CBlk.Face6")
    mark = RECORDER.mark()
    undo0 = run.state()["undo"]
    live.open_tool("FoamCAD_CreateSketch")
    run.wait_undo(undo0, 15.0)
    sent = next((c["params"] for c in RECORDER.commits(mark) if c["command_id"] == "CAD.SKETCH.CREATE"), {})
    lane.check(all(k in sent for k in ("support", "support_face", "support_ref")),
               "New Sketch on a picked face: support, support_face and support_ref are sent", str(sent)[:300])
    run.esc_presses()
    # Sketch at Station: the station key
    run.fresh_ops("ST", [])
    run.open_tool("FoamCAD_SketchAtStation")
    run.controls("Sketch at Station", ("axis", "offset"))
    live.set_field("offset", "7", then="Tab")
    commits, _after = run.done_one("Sketch at Station")
    sent = commits[-1]["params"] if commits else {}
    lane.check("station" in sent, "Sketch at Station: the GUI sends station", str(sent)[:300])
    run.esc_presses()


def bridge_case(run, lane):  # BUG-2769
    live = run.live
    run.fresh_ops("B", LINES + LAYER)
    layer = on_gui(lambda: next(o.Name for o in App.getDocument(run.doc).Objects if o.Label == "W3CLayer"))
    live.select("Line", "Line001")
    run.open_tool("FoamCAD_DraftToSketch")
    run.controls("Draft to Sketch", ("objects", "autoconstraints", "name", "delete", "layer"))
    run.tab_only("Draft to Sketch", "name", "W3CBridge")
    run.refused("Draft to Sketch", "name", "bad name")
    live.set_field("name", "W3CBridge", then="Tab")
    lane.check(run.choose("layer", "W3CLayer"), "Draft to Sketch: the layer W3CLayer is chosen")
    commits, after = run.done_one("Draft to Sketch", button="Done")
    sent = commits[-1]["params"] if commits else {}
    lane.check(sent.get("layer") == layer, "Draft to Sketch: the GUI sends the layer", str(sent)[:300])
    on_layer = on_gui(lambda: [o.Name for o in App.getDocument(run.doc).getObject(layer).Group])
    lane.check("W3CBridge" in on_layer, "Draft to Sketch: the sketch is on the layer", str(on_layer))
    run.esc_presses()
    run.route_ops("Draft to Sketch", commits)
    run.fresh_ops("BE", LINES)
    live.select("Line")
    run.open_tool("FoamCAD_DraftToSketch")
    live.set_field("name", "W3CEsc", then=None)
    run.esc_one("Draft to Sketch")
    run.fresh_ops("BC", LINES)
    live.select("Line")
    run.open_tool("FoamCAD_DraftToSketch")
    live.set_field("name", "W3CBridgeC", then="Tab")
    after = run.canvas_commit("Draft to Sketch")
    lane.check("W3CBridgeC" in after["objects"], "Draft to Sketch: the canvas commit used the typed name",
               str(after["objects"]))
    run.esc_presses()
    run.fresh_ops("BD", SKETCH)
    run.esc_presses()
    live.select("W3CBase")
    run.open_tool("FoamCAD_SketchToDraft")
    run.controls("Sketch to Draft", ("objects", "delete"))
    run.esc_presses()


def line_a11y_case(run, lane):  # BUG-2936
    live = run.live
    run.fresh_ops("A", SKETCH)
    lane.check(run.edit_sketch("W3CBase"), "Line settings: the sketch is in edit")
    live.open_tool("Sketcher_CreateLine")
    time.sleep(1.5)
    panel = live.panel()
    fields = panel.get("fields") or []
    lane.note("Line settings: panel %s fields %s" % (panel.get("objectName"), [
        (f.get("objectName"), f.get("label"), f.get("visible")) for f in fields]))
    placeholders = [f.get("objectName") for f in fields if PLACEHOLDER.match(str(f.get("label") or ""))]
    # the dock's own float/close buttons count too: the recorder reads their accessibleName (BUG-3194)
    unnamed = [f.get("objectName") for f in fields if f.get("visible") and not str(f.get("label") or "").strip()]
    shown = [f for f in fields if f.get("visible")]
    lane.check(bool(shown), "Line settings: the tool's settings show in the Options dock", panel.get("objectName"))
    lane.check(not placeholders, "Line settings: no field is reported as a placeholder ('Checkbox N')",
               str(placeholders))
    lane.check(not unnamed, "Line settings: every shown field has a label", str(unnamed))
    run.rows.append({"case": "Line settings", "fields": [(f.get("objectName"), f.get("label"), f.get("visible"))
                                                         for f in fields]})
    for _ in range(3):
        live.keys("Escape", wait_ms=600)
    on_gui(lambda: __import__("FoamGui").getDocument(run.doc).resetEdit())


def fillet_case(run, lane):  # BUG-2943
    live = run.live
    run.fresh_ops("F", LINES)

    def stock_radius():
        from draftutils import params
        params.set_param("FilletRadius", 100.0)
    on_gui(stock_radius)
    run.esc_presses()
    run.open_tool("Draft_Fillet")
    before = run.report_text()
    live.select("Line.Edge1", "Line001.Edge1", clear=True)
    time.sleep(2.5)
    added = run.report_text()[len(before):]
    lane.note("Fillet: Report view text while previewing radius 100: %r" % added[-400:])
    lane.check("too high" not in added and "Error" not in added,
               "Fillet: no console error while the card opens on two short lines", added[-300:])
    panel = live.panel()
    unnamed = [f.get("field") or f.get("label") for f in panel.get("fields") or []
               if (f.get("field") in ("radius", "chamfer", "delete")) and not f.get("objectName")]
    lane.check(not unnamed, "Fillet: every field has an objectName", str(unnamed))
    # BUG-3355: the card fits its own radius to the picked lines; only a typed one can be too large
    fitted = on_gui(lambda: run.live_dock_value("radius"))
    lane.check(fitted is not None and 0 < fitted < 50, "Fillet: the radius fits the two 50 mm lines", str(fitted))
    live.set_field("radius", "100", then="Tab")
    time.sleep(1.5)
    reason = run.field_error("radius")
    lane.check(bool(reason), "Fillet: the refusal is shown beside the Radius field", reason)
    live.set_field("radius", "5", then="Tab")
    commits, _after = run.done_one("Fillet")
    run.route_ops("Fillet", commits)


def draft_point(run, key, text):
    live = run.live
    live.ptr(action="click", widget=key, wait_ms=400)
    live.keys("Ctrl+A", wait_ms=100)
    live.typ(text, wait_ms=200)
    live.keys("Return", wait_ms=1200)


def draft_line_case(run, lane):  # BUG-2944
    live = run.live
    run.fresh_ops("L", [])
    run.esc_presses()
    live.open_tool("Draft_Line")
    time.sleep(1.2)
    relative = on_gui(lambda: bool(getattr(__import__("FoamGui"), "draftToolBar").relativeMode))
    undo0 = run.state()["undo"]

    draft_point(run, "xValue", "10,20")
    nodes = on_gui(lambda: [tuple(round(c, 6) for c in v) for v in
                            getattr(getattr(App, "activeDraftCommand", None), "node", []) or []])
    lane.check(nodes[:1] == [(10.0, 20.0, 0.0)], "Draft Line: '10,20' + Enter in X takes the point (10, 20)",
               str(nodes))
    x_text = (run.task_field("xValue") or {}).get("value")
    lane.check(x_text is not None and "," not in str(x_text), "Draft Line: X no longer holds the compound text",
               str(x_text))
    draft_point(run, "xValue", "50")
    draft_point(run, "yValue", "0")
    after = run.wait_undo(undo0, 10.0)
    end = (60.0, 20.0, 0.0) if relative else (50.0, 0.0, 0.0)
    made = [o for o in after["objects"]]
    pts = on_gui(lambda: [[tuple(round(c, 6) for c in (v.X, v.Y, v.Z)) for v in o.Shape.Vertexes]
                          for o in App.getDocument(run.doc).Objects if hasattr(o, "Shape")])
    lane.check(after["undo"] == undo0 + 1 and [(10.0, 20.0, 0.0), end] in pts,
               "Draft Line: Enter in Y takes the second point; the line is made (one undo step)",
               "relative %s, undo %d -> %d, objects %s, vertices %s" % (relative, undo0, after["undo"], made, pts))
    run.esc_presses()
    live.esc_to_idle()


def hatch_case(run, lane):  # BUG-2945
    live = run.live
    run.fresh_ops("H", RECT)
    run.esc_presses()
    live.select("Rectangle")
    live.open_tool("Draft_Hatch")
    time.sleep(1.5)
    pattern, scale = run.task_field("Pattern"), run.task_field("Scale")
    lane.note("Hatch panel: pattern %s scale %s" % (pattern, scale))
    lane.check((pattern or {}).get("value") == "Diagonal4", "Hatch: the pattern starts on Diagonal4 (DRAFT.HATCH's)",
               str(pattern))
    lane.check(Live.shows((scale or {}).get("value"), "1"), "Hatch: the scale starts at 1 (DRAFT.HATCH's)", str(scale))
    run.esc_presses()
    live.esc_to_idle()


def scale_case(run, lane):  # BUG-3088
    live = run.live
    run.fresh_ops("C", LINES[:1])
    run.esc_presses()
    live.select("Line")
    live.open_tool("Draft_Scale")
    time.sleep(1.0)
    draft_point(run, "xValue", "0,0")
    time.sleep(1.2)
    st = live.ui(panel="Tasks")
    boxes = [f for f in (st.get("panel") or {}).get("fields") or [] if f.get("kind") == "checkbox"]
    uniform = next((f for f in boxes if "uniform" in str(f.get("label") or "").lower()), None)
    lane.note("Scale panel check boxes: %s" % [(f.get("label"), f.get("value")) for f in boxes])
    lane.check(uniform is not None and uniform.get("value") is True, "Scale: Uniform scaling starts ticked",
               str(uniform))
    run.esc_presses()
    live.esc_to_idle()


#: (label, action, panel objectName or None for the options dock, keys with a field, {key: objectName}, keys given
#: by picks in the view (the pick is their control; listed in the coverage table)).
SKETCH_TOOLS = (
    ("Sketch Fillet", "FoamCAD_SketchFillet", "FoamCADSketchFillet", ("radius",),
     {"radius": "FoamCADSketchFilletRadius"}, ("corners", "edges", "points", "sketch")),
    ("Sketch Chamfer", "FoamCAD_SketchChamfer", "FoamCADSketchChamfer", ("distance", "distance2", "angle"),
     {"distance": "FoamCADSketchChamferDistance", "distance2": "FoamCADSketchChamferDistance2",
      "angle": "FoamCADSketchChamferAngle"}, ("edges", "sketch")),
    ("Offset Entities", "FoamCAD_SketchOffsetEntities", None, ("distance", "both", "cap"), {},
     ("geometry", "sketch")),
    ("Convert Entities", "FoamCAD_SketchConvertEntities", None, ("mode", "link"), {}, ("source", "sketch")),
    ("Sized Rectangle", "FoamCAD_SketchConstrain", None, ("width", "height", "plane", "offset", "support", "name",
                                                          "target", "position", "support_face", "support_ref",
                                                          "station"), {}, ()),
    ("Text", "FoamCAD_SketchText", "FoamCADSketchTextDialog", ("text", "font", "height", "angle", "position",
                                                               "tracking", "edit"),
     {"text": "FoamCADSketchTextString", "edit": "FoamCADSketchTextEdit", "font": "FoamCADSketchTextFont", "height": "FoamCADSketchTextHeight",
      "angle": "FoamCADSketchTextAngle", "position": "FoamCADSketchTextX",
      "tracking": "FoamCADSketchTextTracking"}, ("sketch",)),
    ("Edit Dimension", "FoamCAD_SketchEditDimension", None, ("value",), {}, ("constraint", "sketch")),
    ("Export DXF", "FoamCAD_ExportDxf", "FoamCADExportDxfDialog", ("file", "units", "construction",
                                                                   "curve_tolerance", "version", "overwrite"),
     {"file": "FoamCADExportDxfFile", "units": "FoamCADExportDxfUnits",
      "construction": "FoamCADExportDxfConstruction", "curve_tolerance": "FoamCADExportDxfTolerance",
      "version": "FoamCADExportDxfVersion", "overwrite": "FoamCADExportDxfOverwrite"}, ("sketch",)),
)


def sketch_tools_case(run, lane):
    live = run.live
    for label, action, name, keys, aliases, picked in SKETCH_TOOLS:
        run.fresh_ops("K", SKETCH)
        run.edit_sketch("W3CBase")
        if label == "Edit Dimension":  # the tool edits the picked dimension: the sketch's first one
            def pick_dimension():
                import FoamGui
                sketch = App.getDocument(run.doc).getObject("W3CBase")
                index = next(i for i, c in enumerate(sketch.Constraints)
                             if c.Type in ("Distance", "DistanceX", "DistanceY", "Radius", "Diameter"))
                FoamGui.Selection.clearSelection()
                FoamGui.Selection.addSelection(run.doc, "W3CBase", "Constraint%d" % (index + 1))
                return index, [s.SubElementNames for s in FoamGui.Selection.getSelectionEx("", 1)]
            lane.note("Edit Dimension: picked %s" % (on_gui(pick_dimension),))
            time.sleep(0.5)
        live.open_tool(action)
        time.sleep(1.5)
        panel = live.panel(name)
        for _ in range(8):  # a dialog can take a moment to show on a busy machine
            if panel.get("fields"):
                break
            time.sleep(0.5)
            panel = live.panel(name)
        if not panel.get("fields"):
            def state():
                import FoamGui
                gui = FoamGui.getDocument(run.doc)
                return {"in_edit": getattr(getattr(gui.getInEdit(), "Object", None), "Name", None),
                        "selection": [(s.ObjectName, s.SubElementNames) for s in FoamGui.Selection.getSelectionEx("", 1)]}
            lane.note("%s: no panel %s; state %s; report %r" % (label, name, on_gui(state), run.report_text()[-300:]))
            run.rows.append({"case": label + " retried", "reason": "no panel on the first open"})
            if label == "Edit Dimension":
                lane.note("Edit Dimension: picked again %s" % (on_gui(pick_dimension),))
            live.open_tool(action)
            time.sleep(2.0)
            panel = live.panel(name)
        run.controls(label, keys, aliases, panel=panel)
        run.rows.append({"case": label + " picked keys", "picked_in_view": list(picked)})
        run.close_forms()
        for _ in range(3):
            live.keys("Escape", wait_ms=500)
        on_gui(lambda: __import__("FoamGui").getDocument(run.doc).resetEdit())


PULL_KEYS = ("distance", "direction", "end_condition", "symmetric", "taper", "thickness", "through_all",
             "up_to_face", "result_policy", "target_body", "component_name", "reversed")
#: The Pull panel's names for facade keys: the Up to box sets end_condition='up_to_face' and up_to_face; Draft
#: angle is taper; Reverse direction flips the side (the distance's sign).
PULL_ALIASES = {"end_condition": "up_to", "up_to_face": "up_to", "taper": "draft", "reversed": "direction_flip"}
#: Keys with no control in the Pull panel, which lane 4-E owns (Gui/commands.py Pull): recorded, not checked here.
PULL_NOT_IN_LANE = ("length2", "name")


def extrude_region_case(run, lane):
    live = run.live
    run.fresh_ops("R", SKETCH)
    run.edit_sketch("W3CBase")
    live.open_tool("FoamCAD_SketchExtrudeRegion")
    time.sleep(2.5)
    panel = run.controls("Extrude Region (Pull)", PULL_KEYS, PULL_ALIASES)
    run.rows.append({"case": "Extrude Region (Pull) keys owned by lane 4-E",
                     "missing": [k for k in PULL_NOT_IN_LANE if not live.has_key(k, panel)]})
    run.esc_presses()


def scenario(live, lane):
    RECORDER.install()
    run = Run(live, lane)
    printed = lane.note

    def note(text):  # the notes also go in rows.json: stdout does not reach the evidence folder
        run.rows.append({"note": str(text)[:1500]})
        printed(text)

    lane.note = note
    cases = [dxf_case, create_case, bridge_case, line_a11y_case, fillet_case, draft_line_case, hatch_case,
             scale_case, sketch_tools_case, extrude_region_case]
    only = [c for c in os.environ.get("P24_W3C_CASES", "").split(",") if c]
    try:
        for index, step in enumerate(cases):
            if only and str(index) not in only:
                continue
            try:
                step(run, lane)
            except Exception as exc:  # noqa: BLE001 - one case failing must not hide the others
                import traceback
                traceback.print_exc()
                lane.check(False, "case %d (%s) ran to its end" % (index, step.__name__),
                           "%s: %s" % (type(exc).__name__, exc))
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


p24_live.run(scenario, "p24_w3c_lane_gui_check", timeout=1500)
