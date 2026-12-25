# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W2 lane 2-B: GUI vs MCP for the operations whose handles and labels lane 2-B changed (route_diff).

Each case is committed from the GUI alone, through the new in-canvas label (click its value box, type, Enter: D9, one
undo step), in a fresh document; the command the GUI built is replayed through MCP ``session_execute`` in a second
fresh document with the same fixture, and the two are compared object by object (``harness/route_diff``).

- Thicken: the Second Offset typed into its label (BUG-2808..2811, 2883).
- Pull "Both sides": the distance typed into the other side's label (BUG-2882).
- Pad Two Sides: the second length typed into its own handle's value box (BUG-2812). Choosing Two Sides shows
  Second length, which takes the handle (BUG-4353), so its box is the pill; Length is the one with the label.
Run: python <gui_slot.py> p24-w2-b --runtime b --script Test/p24_w2b_route_gui_check.py --json <out.json>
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


def fx_sheet(doc):
    import Part
    doc.addObject("Part::Feature", "Sheet").Shape = Part.makePlane(40, 40)


def fx_block(doc):
    import Part
    doc.addObject("Part::Feature", "Block").Shape = Part.makeBox(10, 10, 10)


def fx_sketch(doc):
    import Part
    import Sketcher
    sk = doc.addObject("Sketcher::SketchObject", "PadSk")
    pts = [App.Vector(0, 0, 0), App.Vector(20, 0, 0), App.Vector(20, 20, 0), App.Vector(0, 20, 0)]
    for i in range(4):
        sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
    for i in range(4):
        sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))


class Run:
    def __init__(self, live, lane):
        self.live, self.lane, self.c = live, lane, live.c
        self.doc, self.n, self.rows = None, 0, []

    def fresh(self, tag, fixture):
        self.close_doc()
        self.n += 1
        made, err = self.c.tool("document_create", name="W2B%s%d" % (tag, self.n), pid=os.getpid())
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

    def select(self, obj, sub=""):
        def sel():
            import FoamGui
            FoamGui.Selection.clearSelection()
            FoamGui.Selection.addSelection(self.doc, obj, sub)
        on_gui(sel)

    def undo(self):
        return on_gui(lambda: App.getDocument(self.doc).UndoCount)

    def objects(self):
        return on_gui(lambda: [o.Name for o in App.getDocument(self.doc).Objects])

    def type_in_label(self, key, text):
        """Click the value box of handle *key*, replace its text and press Enter there: one commit (D9). The main
        handle's box is the pill (D8, BUG-3542), every other handle's is in its label."""
        row = next((h for h in self.live.ui().get("handles") or [] if h.get("id") == key), {})
        label = row.get("canvas_label")
        name = label.replace("Label_", "LabelValue_") if label else row.get("value_box")
        if not self.lane.check(name, "%s has a value box in the view" % key, row):
            return
        out, err = self.live.ptr(action="click", widget=name, wait_ms=500)
        self.lane.check(not err, "the %s value box takes the click" % key, out)
        self.live.keys("Ctrl+A", wait_ms=100)
        self.live.typ(text, wait_ms=300)
        focus = on_gui(lambda: (lambda w: w.objectName() if w is not None else None)(
            __import__("PySide6.QtWidgets", fromlist=["QApplication"]).QApplication.focusWidget()))
        self.lane.note("focus before Enter: %r" % (focus,))
        self.live.keys("Return", wait_ms=1500)

    def wait_undo(self, undo0, seconds=15.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end and self.undo() == undo0:
            time.sleep(0.25)
        time.sleep(0.6)
        return self.undo()

    def case(self, label, fixture, select, action, prepare, key, text):
        self.live.esc_to_idle()
        self.fresh("G", fixture)
        self.select(*select)
        self.live.open_tool(action, wait_ms=2000)
        time.sleep(0.8)
        if not self.lane.check(self.live.panel().get("fields"), "%s: the tool opens its panel" % label):
            return
        prepare()
        time.sleep(0.6)
        undo0, objects0 = self.undo(), self.objects()
        mark = RECORDER.mark()
        self.type_in_label(key, text)
        undo1 = self.wait_undo(undo0)
        self.live.shot(label.replace(" ", "_") + "-after")
        commits = RECORDER.commits(mark)
        self.lane.check(undo1 - undo0 == 1 and len(commits) == 1,
                        "%s: typing %s in the %s label and Enter commits one undo step" % (label, text, key),
                        {"undo": [undo0, undo1], "commits": [c["command_id"] for c in commits],
                         "new": [o for o in self.objects() if o not in objects0]})
        if not commits:
            return
        sent = commits[0]["params"]
        self.lane.note("%s: GUI sent %s %s" % (label, commits[0]["command_id"], json.dumps(sent, default=str)))
        value = sent.get(key.replace("_other", ""))
        self.lane.check(value == [float(text), "mm"], "%s: the typed %s is the %s sent" % (label, text, key), value)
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


def choose(live, key, text):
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


def scenario(live, lane):
    RECORDER.install()
    run = Run(live, lane)
    cases = (
        ("Thicken", fx_sheet, ("Sheet", "Face1"), "FoamCAD_SurfaceThicken", lambda: None, "offset2", "0.7"),
        ("Pull Both sides", fx_block, ("Block", "Face6"), "FoamCAD_Pull",
         lambda: lane.check(live.tick("symmetric", True), "Pull: Both sides ticked"), "distance_other", "2"),
        ("Pad Two Sides", fx_sketch, ("PadSk", ""), "FoamCAD_Pad",
         lambda: lane.check(choose(live, "end_condition", "Two Sides"), "Pad: End = Two Sides"), "length2", "3"),
    )
    try:
        for case in cases:
            try:
                run.case(*case)
            except Exception as exc:  # noqa: BLE001 - one case failing must not hide the others
                import traceback
                traceback.print_exc()
                lane.check(False, "%s ran to its end" % case[0], "%s: %s" % (type(exc).__name__, exc))
    finally:
        RECORDER.uninstall()
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        (Path(live.folder) / "rows.json").write_text(json.dumps(run.rows, indent=1, default=str), encoding="utf-8")


L.run(scenario, "p24_w2b_route", timeout=880)
