# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W3 lane 3-G (live): BIM / CFD / Prepare option parity.

Keys (a panel control for every key, Advanced groups included):
- Volume Extract (BUG-2805): caps_accepted, max_deviation, name, openings, outside, policy, port_names, port_roles,
  region_name, seeds.
- Remove Selected Holes with a hole face picked: similar, similar_by and the result name / repair budget.
- Defeature Rule (its own dock): tolerance.  BIM Level / Project: ifc_type; Space: base;
  Grid: level; Grid and Section Plane: no ifc_type, which they do not have (BUG-4799, BUG-4996).
route_diff (each committed from the GUI alone with non-default values of the new fields, Done in a fresh document;
then the command the GUI sent replayed through MCP ``session_execute`` in a second fresh document):
- Enclosure panel as a sphere by radius with a name; Spherical and Cylindrical Enclosure with name and the cut;
  Subtract Obstacle names; Rotating Region box zone; Refinement flow-named margins with an up axis; Overset
  flow-relative cushion with a target size and name; Remove Fillets (size filter) name and deviation; Remove Holes
  (picked) name and similar; Cap All Openings leak gap and name; Volume Extract names and seed points.
D9 cells on new fields: invalid text refused with a reason at the field (Volume Extract seeds, Overset up axis
equal to the flow axis), Esc closes in one press with no undo step.
Run: python <gui_slot.py> p24-w3-g --runtime c --script Test/p24_w3g_options_p24_gui_check.py --json <out.json>
A session is held to 900 s (BUG-2402), so W3G_PART splits it: ``keys`` (keys and the D9 refusals), ``routes1``
(the first six route_diff cases), ``routes2`` (the rest); unset runs everything.
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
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


# ---- fixtures (built on the GUI thread)
def _feature(doc, name, shape):
    doc.addObject("Part::Feature", name).Shape = shape


def fx_car(doc):
    import Part
    _feature(doc, "Car", Part.makeBox(40, 20, 10))


def fx_domain(doc):
    import Part
    _feature(doc, "Domain", Part.makeBox(100, 50, 50, App.Vector(100, 0, 0)))
    _feature(doc, "Ob1", Part.makeBox(10, 10, 10, App.Vector(120, 20, 20)))


def fx_air(doc):
    import Part
    _feature(doc, "Air", Part.makeBox(100, 100, 100, App.Vector(-50, -50, -50)))
    _feature(doc, "Shaft", Part.makeCylinder(10, 30, App.Vector(5, 5, 0), App.Vector(0, 1, 0)))


def fx_skin(doc):
    import Part
    _feature(doc, "Skin", Part.makeCylinder(5, 40, App.Vector(0, 0, 0), App.Vector(0, 0, 1)).Faces[0])


def _featured():
    import Part
    box = Part.makeBox(40, 40, 10)
    vertical = [e for e in box.Edges if abs(e.Vertexes[0].Point.z - e.Vertexes[1].Point.z) > 1]
    return box.makeFillet(2.0, vertical).cut(Part.makeCylinder(2, 12, App.Vector(20, 20, -1))).removeSplitter()


def fx_body(doc):
    _feature(doc, "Body", _featured())


def hole_face():
    shape = _featured()
    return "Face%d" % next(i for i, f in enumerate(shape.Faces, 1) if f.Surface.__class__.__name__ == "Cylinder"
                           and abs(f.Surface.Radius - 2) < 1e-6 and abs(f.Surface.Center.x - 20) < 1e-6)


class Run:
    def __init__(self, live, lane):
        self.live, self.lane, self.c = live, lane, live.c
        self.doc, self.n, self.rows = None, 0, []

    def fresh(self, tag, fixture):
        self.close_doc()
        self.n += 1
        made, err = self.c.tool("document_create", name="W3G%s%d" % (tag, self.n), pid=os.getpid())
        if err:
            raise RuntimeError("document_create: %s" % made)
        self.doc = made["document"]
        self.c.tool("session_attach", session_id=made["session_id"])

        def build():
            import FoamGui
            App.setActiveDocument(self.doc)
            FoamGui.setActiveDocument(self.doc)
            doc = App.getDocument(self.doc)
            fixture(doc)
            doc.recompute()
            return [o.Name for o in doc.Objects]
        names = on_gui(build)
        self.c.tool("view_set", camera="iso", fit="all")
        return names

    def close_doc(self):
        if self.doc:
            name = self.doc
            self.c.tool("session_detach")
            on_gui(lambda: App.closeDocument(name) if name in App.listDocuments() else None)
            self.doc = None

    def select(self, *picks):
        def sel():
            import FoamGui
            FoamGui.Selection.clearSelection()
            for pick in picks:
                obj, _, sub = pick.partition(".")
                FoamGui.Selection.addSelection(self.doc, obj, sub)
        on_gui(sel)

    def undo(self):
        return on_gui(lambda: App.getDocument(self.doc).UndoCount)

    def objects(self):
        return on_gui(lambda: [o.Name for o in App.getDocument(self.doc).Objects])

    def wait_undo(self, undo0, seconds=30.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end and self.undo() == undo0:
            time.sleep(0.25)
        time.sleep(0.6)
        return self.undo()

    @staticmethod
    def settle(quiet=1.5, seconds=20.0):
        end = time.monotonic() + seconds
        count, since = len(RECORDER.calls), time.monotonic()
        while time.monotonic() < end:
            time.sleep(0.25)
            if len(RECORDER.calls) != count:
                count, since = len(RECORDER.calls), time.monotonic()
            elif time.monotonic() - since >= quiet:
                return

    def choose(self, key, text, group=None):
        """Pick *text* in the choice field *key*: click the box, then the entry in its list (input tools only)."""
        live = self.live
        for _ in range(3):
            name, f = live.scroll_to(key, group)
            if f is None:
                return False
            if str(f.get("value")) == text:
                return True
            live.ptr(action="click", widget=name, point=live.inside(f, live.geometry(name).get("width") or 270, dx=40),
                     wait_ms=800)
            live.ptr(action="click", item=text, wait_ms=900)
            if str((live.field(key) or {}).get("value")) == text:
                return True
            live.keys("Escape", wait_ms=200) if live.ui().get("menus") else None
        return False

    def route(self, label, fixture, picks, action, setup, expect=None):
        self.live.esc_to_idle()
        self.fresh("G", fixture)
        self.select(*picks)
        self.live.open_tool(action, wait_ms=2000)
        time.sleep(1.0)
        if not self.lane.check(self.live.panel().get("fields"), "%s: the tool opens its panel" % label):
            return
        setup(self)
        self.live.shot(label.replace(" ", "_") + "-set")
        self.settle()
        undo0, objects0 = self.undo(), self.objects()
        mark = RECORDER.mark()
        self.live.commit("Done", wait_ms=2500)
        undo1 = self.wait_undo(undo0, 60.0)
        self.live.wait_closed(30)
        self.live.shot(label.replace(" ", "_") + "-after")
        previews = {c["seq"] for c in RECORDER.since(mark, via="preview")}
        commits = [c for c in RECORDER.commits(mark) if c["seq"] - 1 not in previews]
        # A facade op may run others inside it (subtract_obstacles runs CFD.SUBTRACT_OBSTACLE in the same
        # transaction): one undo step and one command from the panel is the contract.
        self.lane.check(undo1 - undo0 == 1 and len(commits) >= 1, "%s: Done commits one undo step" % label,
                        {"undo": [undo0, undo1], "commits": [(c["seq"], c["command_id"], c["params"]) for c in commits],
                         "calls": [(c["seq"], c["via"], c["mode"]) for c in RECORDER.since(mark)],
                         "new": [o for o in self.objects() if o not in objects0],
                         "status": self.live.panel().get("status")})
        if not commits:
            return
        sent = commits[0]["params"]
        self.lane.note("%s: GUI sent %s %s" % (label, commits[0]["command_id"], json.dumps(sent, default=str)))
        if expect is not None:
            self.lane.check(expect(sent), "%s: the GUI sends the new keys" % label, sent)
        gui_doc = self.doc
        gui_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(gui_doc), undo_steps=1))
        self.live.esc_to_idle()
        self.fresh("M", fixture)
        from foamcad.agent.codec import encode
        params = {k: unplain(v) for k, v in sent.items()}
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
        self.rows.append({"case": label, "command": commits[0]["command_id"], "params": sent, "summary": summary,
                          "diff": result})

    # ---- D9 cells on new fields
    def refused(self, label, fixture, picks, action, setup, field):
        """An invalid value of a new field: Done refuses it with a reason at the field, nothing commits; then Esc
        closes the tool in one press with no undo step."""
        self.live.esc_to_idle()
        self.fresh("R", fixture)
        self.select(*picks)
        self.live.open_tool(action, wait_ms=2000)
        time.sleep(1.0)
        if not self.lane.check(self.live.panel().get("fields"), "%s: the tool opens its panel" % label):
            return
        setup(self)
        self.settle()
        undo0 = self.undo()
        self.live.commit("Done", wait_ms=2500)
        time.sleep(2.0)
        panel = self.live.panel()
        status = str(panel.get("status") or "")
        f = self.live.field(field, panel) or {}

        def note():
            import FoamGui
            from PySide6 import QtWidgets
            shown = FoamGui.getMainWindow().findChild(QtWidgets.QLabel, "FoamCADFieldError_" + field)
            return shown.text() if shown is not None and shown.isVisible() else ""
        reason = on_gui(note)
        self.lane.check(self.undo() == undo0 and bool(panel.get("fields")) and reason.strip() != "",
                        "%s: refused with a reason under the field, nothing commits, the tool stays open (D9)" % label,
                        {"undo": [undo0, self.undo()], "reason": reason, "status": status, "field": f.get("value")})
        self.live.shot(label.replace(" ", "_") + "-refused")
        presses = self.live.esc_to_idle()
        self.lane.check(presses == 1 and self.undo() == undo0, "%s: Esc closes in one press, 0 undo steps (D9)" % label,
                        {"presses": presses, "undo": [undo0, self.undo()]})


def keys(run, lane):
    live = run.live  # the keys cases run in the check's own document (keys_case selects there)
    live.feature("Skin", lambda P, V: P.makeCylinder(5, 40, V(0, 0, 0), V(0, 0, 1)).Faces[0])
    live.feature("Body", lambda P, V: _featured())
    live.feature("Slab", lambda P, V: P.makeBox(1000, 1000, 200, V(0, 0, 500)))
    live.c.tool("view_set", camera="iso", fit="all")
    L.keys_case(live, lane, "Volume Extract", "FoamCAD_VolumeExtract",
                ["caps_accepted", "max_deviation", "name", "openings", "outside", "policy", "port_names",
                 "port_roles", "region_name", "seeds"], select=["Skin"])
    L.keys_case(live, lane, "Remove Selected Holes (hole picked)", "FoamCAD_PrepDefeatureHole",
                ["similar", "similar_by", "name", "policy", "tolerance", "max_deviation"],
                select=["Body." + hole_face()])
    live.esc_to_idle()
    live.select("Body")
    live.open_tool("FoamCAD_DefeatureRule")
    time.sleep(1.0)
    rule = live.panel("FoamCADDefeatureRule")
    lane.note("Defeature Rule dock fields: %s" % sorted(live.field_keys(rule)))
    lane.check(live.has_key("tolerance", rule), "Defeature Rule: the dock has a control for 'tolerance'")
    live.esc_to_idle()

    def close_rule():
        import FoamGui
        from PySide6 import QtWidgets
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADDefeatureRule")
        if dock is not None:
            dock.close()
    on_gui(close_rule)
    for label, action, wanted in (("BIM Level", "FoamCAD_BimLevel", ["ifc_type"]),
                                  ("BIM Grid", "FoamCAD_BimGrid", ["level"]),
                                  ("BIM Section Plane", "FoamCAD_BimSectionPlane", []),
                                  ("BIM Project", "FoamCAD_BimProject", ["ifc_type"]),
                                  ("BIM Space", "FoamCAD_BimSpace", ["base", "ifc_type"])):
        panel = L.keys_case(live, lane, label, action, wanted, select=["Slab"])
        if label in ("BIM Grid", "BIM Section Plane"):
            lane.check(not live.has_key("ifc_type", panel), "%s: no IFC class (BUG-4799, BUG-4996)" % label)


def has(*wanted):
    return lambda sent: all(k in sent for k in wanted)


def routes(run):
    def enclosure_sphere(r):
        r.choose("shape", "Sphere")
        r.choose("sphere_size", "Radius")
        r.live.set_field("radius", "60")
        r.live.set_field("name", "DomSphere", group="Name faces")

    def sphere_button(r):
        r.choose("size_by", "Radius")
        r.live.set_field("radius", "55")
        r.live.tick("subtract_obstacles")
        r.live.set_field("name", "Ball", group="Names")

    def cylinder_button(r):
        r.live.tick("subtract_obstacles")
        r.live.set_field("name", "Tube", group="Names")

    def subtract(r):
        r.live.set_field("name", "AirBody", group="Names")
        r.live.set_field("region_name", "Air zone", group="Names")

    def rotating_box(r):
        r.choose("zone", "box")
        r.live.set_field("lengths_x", "30")

    def refinement_flow(r):
        r.live.tick("margins", group="Flow-named margins")
        r.live.set_field("margin_upstream", "7", group="Flow-named margins")
        r.choose("up_axis", "+y", group="Flow-named margins")

    def overset_flow(r):
        r.choose("cushion", "Flow-relative")
        r.live.set_field("downstream", "12")
        r.live.set_field("target_size", "2", group="Advanced")
        r.live.set_field("name", "OvBody", group="Advanced")

    def fillet_size(r):
        r.live.set_field("name", "NoRounds")
        r.live.set_field("max_deviation", "2.5", group="Advanced")

    def hole_picked(r):
        r.live.tick("similar")
        r.live.set_field("name", "NoHoles")

    def cap_all(r):
        r.live.set_field("leak_max_gap", "3", group="Advanced")
        r.live.set_field("name", "DuctAir", group="Names")

    def volume(r):
        r.live.tick("cap_openings")
        r.live.set_field("name", "VolAir", group="Names")
        r.live.set_field("region_name", "Vol air", group="Names")
        r.live.set_field("seeds", "0, 0, 20", group="Leak detection")

    return (
        ("Enclosure sphere by radius", fx_car, ("Car",), "FoamCAD_EnclosureBox", enclosure_sphere,
         lambda s: s.get("radius") is not None and s.get("name") == "DomSphere" and "clearance" not in s),
        ("Spherical Enclosure", fx_car, ("Car",), "FoamCAD_EnclosureSphere", sphere_button,
         has("radius", "name", "subtract_obstacles")),
        ("Cylindrical Enclosure", fx_car, ("Car",), "FoamCAD_EnclosureCylinder", cylinder_button,
         has("name", "subtract_obstacles")),
        ("Subtract Obstacle names", fx_domain, ("Domain", "Ob1"), "FoamCAD_SubtractObstacle", subtract,
         lambda s: s.get("name") == "AirBody" and s.get("region_name") == "Air zone"),
        ("Rotating Region box", fx_air, ("Air",), "FoamCAD_RotatingRegion", rotating_box,
         lambda s: s.get("zone") == "box" and "lengths" in s and "position" in s),
        ("Refinement flow-named", fx_car, ("Car",), "FoamCAD_RefinementVolume", refinement_flow,
         lambda s: "margins" in s and s.get("up_axis") == "+y" and "margin" not in s),
        ("Overset flow-relative", fx_air, ("Air", "Shaft"), "FoamCAD_OversetRegion", overset_flow,
         has("flow_axis", "up_axis", "target_size", "name")),
        ("Remove Fillets size filter", fx_body, ("Body",), "FoamCAD_PrepDefeatureFillet", fillet_size,
         lambda s: s.get("name") == "NoRounds" and "max_deviation" in s),
        ("Remove Holes picked", fx_body, ("Body." + hole_face(),), "FoamCAD_PrepDefeatureHole", hole_picked,
         lambda s: s.get("similar") is True and s.get("name") == "NoHoles"),
        ("Cap All Openings", fx_skin, ("Skin",), "FoamCAD_CapAllOpenings", cap_all, has("leak_max_gap", "name")),
        ("Volume Extract", fx_skin, ("Skin",), "FoamCAD_VolumeExtract", volume,
         lambda s: s.get("name") == "VolAir" and s.get("seeds") == [[0.0, 0.0, 20.0]]),
    )


def scenario(live, lane):
    RECORDER.install()
    run = Run(live, lane)
    part = (os.environ.get("W3G_PART") or "").strip()
    try:
        for step in ((lambda: keys(run, lane),) if part in ("", "keys") else ()):
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - one part failing must not hide the others
                import traceback
                traceback.print_exc()
                lane.check(False, "keys ran to its end", "%s: %s" % (type(exc).__name__, exc))
        only = [n.strip() for n in (os.environ.get("W3G_ROUTES") or "").split(",") if n.strip()]
        cases = routes(run)
        cases = {"": cases, "keys": (), "routes1": cases[:6], "routes2": cases[6:]}[part]
        for case in cases:
            if only and case[0] not in only:
                continue
            try:
                run.route(*case)
            except Exception as exc:  # noqa: BLE001
                import traceback
                traceback.print_exc()
                lane.check(False, "%s ran to its end" % case[0], "%s: %s" % (type(exc).__name__, exc))
        refusals = (
            ("Volume Extract bad seed", fx_skin, ("Skin",), "FoamCAD_VolumeExtract",
             lambda r: r.live.set_field("seeds", "1, 2", group="Leak detection"), "seeds"),
            ("Overset up axis = flow axis", fx_air, ("Air", "Shaft"), "FoamCAD_OversetRegion",
             lambda r: (r.choose("cushion", "Flow-relative"), r.choose("up_axis", "+x")), "up_axis"),
        )
        for case in (refusals if part in ("", "keys") else ()):
            try:
                run.refused(*case)
            except Exception as exc:  # noqa: BLE001
                lane.check(False, "%s ran to its end" % case[0], "%s: %s" % (type(exc).__name__, exc))
    finally:
        RECORDER.uninstall()
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        (Path(live.folder) / "rows.json").write_text(json.dumps(run.rows, indent=1, default=str), encoding="utf-8")


L.run(scenario, "p24_w3g_options", timeout=860)
