# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W6 lane OD-A2 (live): the OD-A follow-ups, driven through the MCP input tools only (``p24_live``).

- BUG-3283: Pad and Pocket committed from the GUI (ribbon tool, Done) into a Body hide their profile sketch, App and
  view, as the stock PartDesign tools do; the same command replayed over MCP ``session_execute`` (body left out,
  BUG-3023) hides it too, and route_diff GUI vs MCP passes.
- BUG-3023 follow-up: a Tapped Hole from the GUI (its Body box on, the default) and the MCP replay without body=
  both build a PartDesign Hole in a Body (route_diff passes).
- BUG-3284: the ribbon's Print to PDF opens FoamCAD's form, never a modal dialog: Esc writes nothing, a missing
  folder is refused with the reason while the form stays open, one Done writes the PDF (Qt's PDF writer, no
  printer) and adds no undo step.
Run: python <gui_slot.py> p24-od-a2 --runtime j --script Test/od_a2_followups_p24_gui_check.py --json <out.json>
"""
import json
import os
import sys
import tempfile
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


def wait_for(test, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if test():
            return True
        time.sleep(0.3)
    return False


# ---- fixtures (built on the GUI thread)
def fx_pad(doc):
    import Part
    import Sketcher
    sk = doc.addObject("Sketcher::SketchObject", "PadSk")
    pts = [App.Vector(0, 0, 0), App.Vector(20, 0, 0), App.Vector(20, 20, 0), App.Vector(0, 20, 0)]
    for i in range(4):
        sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
    for i in range(4):
        sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))


def fx_pocket(doc):
    import Part
    doc.addObject("Part::Feature", "Block").Shape = Part.makeBox(20, 20, 10)
    sk = doc.addObject("Sketcher::SketchObject", "PocketSk")
    sk.Placement = App.Placement(App.Vector(0, 0, 10), App.Rotation())
    sk.addGeometry(Part.Circle(App.Vector(10, 10, 0), App.Vector(0, 0, 1), 3))


def fx_block(doc):
    import Part
    doc.addObject("Part::Feature", "Block").Shape = Part.makeBox(20, 20, 10)


class Run:
    def __init__(self, live, lane):
        self.live, self.lane, self.c = live, lane, live.c
        self.doc, self.n = None, 0

    def fresh(self, tag, fixture):
        self.close_doc()
        self.n += 1
        made, err = self.c.tool("document_create", name="ODA2%s%d" % (tag, self.n), pid=os.getpid())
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
        on_gui(build)
        self.c.tool("view_set", camera="isometric", fit="all")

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
            for obj, sub in picks:
                FoamGui.Selection.addSelection(self.doc, obj, sub)
        on_gui(sel)

    def undo(self):
        return on_gui(lambda: App.getDocument(self.doc).UndoCount)

    def shown(self, name):
        """(App Visibility, view Visibility, type) of *name* in the current document."""
        def read():
            obj = App.getDocument(self.doc).getObject(name)
            if obj is None:
                return None
            vo = getattr(obj, "ViewObject", None)
            return (bool(obj.Visibility), bool(vo.Visibility) if vo is not None else None, obj.TypeId)
        return on_gui(read)

    def kinds(self):
        return on_gui(lambda: {o.Name: o.TypeId for o in App.getDocument(self.doc).Objects})

    @staticmethod
    def settle(quiet=1.5, seconds=15.0):
        end = time.monotonic() + seconds
        count, since = len(RECORDER.calls), time.monotonic()
        while time.monotonic() < end:
            time.sleep(0.25)
            if len(RECORDER.calls) != count:
                count, since = len(RECORDER.calls), time.monotonic()
            elif time.monotonic() - since >= quiet:
                return

    def choose(self, key, text):
        """Pick *text* in the choice field *key*: click the combo, then the item in its list (input tools only)."""
        name, f = self.live.scroll_to(key)
        if f is None:
            return False
        if str(f.get("value")) == text:
            return True
        point = self.live.inside(f, self.live.geometry(name).get("width") or 270, dx=40)
        for attempt in range(6):  # another session's window coming to the front closes an open list (BUG-3071)
            clicked, _err = self.live.ptr(action="click", widget=name, point=point, wait_ms=800)
            out = self.live.ptr(action="click", item=text, wait_ms=900)
            if str((self.live.field(key) or {}).get("value")) == text:
                return True
            focus = str(((clicked or {}).get("focus") or {}).get("class") or "")
            if focus.endswith("QComboBox") and "none is open" in str(out):
                # the list closed before the item click (BUG-3071): the focused, closed box takes a typed initial
                # letter as a choice; never Return (that is Done) nor Escape (that cancels the tool)
                self.live.typ(text[0], wait_ms=600)
                if str((self.live.field(key) or {}).get("value")) == text:
                    self.lane.note("choice %s -> %s taken by its initial on attempt %d" % (key, text, attempt + 1))
                    return True
            self.lane.note("choice %s -> %s not taken (attempt %d): %s" % (key, text, attempt + 1, str(out)[:200]))
            time.sleep(0.5 * (attempt + 1))
        return False

    def route(self, label, fixture, picks, action, setup=None, profile=None, result_type=None):
        """GUI commit (Done), then the command the GUI sent replayed over MCP less body=True; checks per case."""
        self.live.esc_to_idle()
        self.fresh("G", fixture)
        self.select(*picks)
        self.live.open_tool(action, wait_ms=2000)
        time.sleep(1.0)
        if not self.lane.check(self.live.panel().get("fields"), "%s: the tool opens its panel" % label):
            return
        if setup is not None and not self.lane.check(setup(), "%s: the panel is set up through the input tools"
                                                     % label, self.live.panel().get("fields")):
            self.live.esc_to_idle()
            return
        self.settle()
        undo0 = self.undo()
        mark = RECORDER.mark()
        self.live.commit("Done", wait_ms=2500)
        wait_for(lambda: self.undo() != undo0, 20)
        time.sleep(0.6)
        self.live.wait_closed(20)
        self.live.esc_to_idle()
        self.live.shot(label.replace(" ", "_") + "-gui")
        previews = {c["seq"] for c in RECORDER.since(mark, via="preview")}
        commits = [c for c in RECORDER.commits(mark) if c["seq"] - 1 not in previews]
        undo1 = self.undo()
        self.lane.check(undo1 - undo0 == 1 and len(commits) == 1, "%s: Done commits one undo step" % label,
                        {"undo": [undo0, undo1], "commits": [(c["command_id"], c["params"]) for c in commits]})
        if not commits:
            return
        sent = commits[0]["params"]
        self.lane.note("%s: GUI sent %s %s" % (label, commits[0]["command_id"], json.dumps(sent, default=str)))
        kinds = self.kinds()
        if result_type is not None:
            self.lane.check(result_type in kinds.values() and "PartDesign::Body" in kinds.values(),
                            "%s (GUI): a %s in a Body" % (label, result_type), kinds)
        if profile is not None:
            vis = self.shown(profile)
            self.lane.check(vis is not None and vis[0] is False and vis[1] is False,
                            "%s (GUI): the profile %s is hidden, App and view (BUG-3283)" % (label, profile), vis)
        gui_doc = self.doc
        gui_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(gui_doc), undo_steps=1))
        self.fresh("M", fixture)
        from foamcad.agent.codec import encode
        params = {k: unplain(v) for k, v in sent.items()}
        if params.get("body") is True:  # BUG-3023: body left out is the Body route over MCP
            del params["body"]
        rev = self.c.tool("session_status")[0]["revision"]
        value, err = self.c.tool("session_execute", operation_id=commits[0]["command_id"], expected_revision=rev,
                                 params=encode(params))
        ok = not err and value.get("ok", True) is not False and value.get("succeeded", True) is not False
        kinds = self.kinds()
        if result_type is not None:
            self.lane.check(ok and result_type in kinds.values() and "PartDesign::Body" in kinds.values(),
                            "%s (MCP, body left out): a %s in a Body" % (label, result_type), kinds)
        if profile is not None:
            vis = self.shown(profile)
            self.lane.check(vis is not None and vis[0] is False and vis[1] is False,
                            "%s (MCP): the profile %s is hidden, App and view (BUG-3283)" % (label, profile), vis)
        mcp_doc = self.doc
        mcp_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(mcp_doc), gui=True))
        result = route_diff.compare(gui_cap, mcp_cap)
        summary = route_diff.summary(result)
        if not summary.endswith("PASS"):
            self.lane.note("%s: route_diff detail %s" % (label, json.dumps(
                {k: v for k, v in result.items() if v and k != "ok"}, default=str)[:1500]))
        passed = summary.endswith("PASS")
        self.lane.check(ok and passed and not result["visibility"],
                        "%s: GUI and MCP give the same objects and visibility (route_diff)" % label,
                        summary if ok else json.dumps(value, default=str)[:300])

    def tapped(self):
        picked = self.choose("hole_type", "Tapped")
        body = (self.live.field("body") or {}).get("value")
        self.lane.note("Tapped Hole setup: Type picked %s, Body box %r, Type now %r" % (
            picked, body, (self.live.field("hole_type") or {}).get("value")))
        return picked and bool(body)

    # ---- BUG-3284
    def pdf(self):
        self.live.esc_to_idle()
        self.fresh("P", fx_block)
        folder = tempfile.mkdtemp(prefix="foamcad_oda2_pdf_")
        out = os.path.join(folder, "view.pdf")
        u0 = self.undo()

        def form_open():
            return self.live.active().get("options_tool") == "Print to PDF"

        def modal():
            from PySide6 import QtWidgets
            w = QtWidgets.QApplication.activeModalWidget()
            return None if w is None else "%s / %s" % (type(w).__name__, w.windowTitle())

        def status():
            def read():
                from Gui.options_host import _find
                dock = _find()
                return dock._foamcad_status.text() if dock is not None and hasattr(dock, "_foamcad_status") else None
            return on_gui(read)

        def open_form():
            self.live.esc_to_idle()
            self.live.open_tool("Std_PrintPdf", wait_ms=2500)
            return wait_for(form_open, 10)

        opened = open_form()
        self.lane.check(opened and on_gui(modal) is None,
                        "BUG-3284: the ribbon's Print to PDF opens FoamCAD's form, no modal dialog",
                        (self.live.active().get("options_tool"), on_gui(modal)))
        if not opened:
            return
        self.live.shot("pdf-form")
        self.live.keys("Escape", wait_ms=700)
        self.lane.check(wait_for(lambda: not form_open(), 5) and not os.listdir(folder) and self.undo() == u0,
                        "Esc closes the PDF form, writes nothing, adds no undo step", os.listdir(folder))
        self.lane.check(open_form(), "the PDF form opens again")
        bad = os.path.join(folder, "missing", "view.pdf")
        _typed, err = self.live.set_field("output", bad, then=None)
        self.live.commit("Done", wait_ms=2500)
        time.sleep(1.0)
        said = str(status())
        self.lane.check(not err and form_open() and "does not exist" in said and not os.listdir(folder),
                        "a PDF in a missing folder is refused with the reason, the form stays open", said)
        _typed, err = self.live.set_field("output", out, then=None)
        keep = self.live.keep_open()
        self.live.commit("Done", wait_ms=4000)
        wrote = wait_for(lambda: os.path.isfile(out) and os.path.getsize(out) > 1000, 30)
        time.sleep(0.5)
        data = open(out, "rb").read() if os.path.isfile(out) else b""
        self.lane.check(not err and wrote and data.startswith(b"%PDF") and os.listdir(folder) == ["view.pdf"],
                        "BUG-3284: one Done writes the PDF", "%s, %d bytes, %s" % (out, len(data),
                                                                                   os.listdir(folder)))
        self.lane.check(on_gui(modal) is None, "no dialog came back after Done", on_gui(modal))
        self.lane.note("status after Done: %s" % status())
        if keep:
            self.live.keys("Escape", wait_ms=700)
        self.lane.check(wait_for(lambda: not form_open(), 10), "the PDF form closes (Done, or Esc after a kept Done)",
                        self.live.active().get("options_tool"))
        self.lane.check(self.undo() == u0, "writing the PDF adds no undo step", "%s -> %s" % (u0, self.undo()))
        for name in os.listdir(folder):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass


def scenario(live, lane):
    RECORDER.install()
    run = Run(live, lane)
    steps = (
        lambda: run.route("Pad", fx_pad, (("PadSk", ""),), "FoamCAD_Pad", profile="PadSk",
                          result_type="PartDesign::Pad"),
        lambda: run.route("Pocket", fx_pocket, (("PocketSk", ""), ("Block", "")), "FoamCAD_Pocket",
                          profile="PocketSk", result_type="PartDesign::Pocket"),
        lambda: run.route("Tapped Hole", fx_block, (("Block", "Face6"),), "FoamCAD_Hole", setup=run.tapped,
                          result_type="PartDesign::Hole"),
        run.pdf,
    )
    try:
        for step in steps:
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - one case failing must not hide the others
                import traceback
                traceback.print_exc()
                lane.check(False, "a case ran to its end", "%s: %s" % (type(exc).__name__, exc))
    finally:
        RECORDER.uninstall()
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass


L.run(scenario, "od_a2_followups", timeout=700)
