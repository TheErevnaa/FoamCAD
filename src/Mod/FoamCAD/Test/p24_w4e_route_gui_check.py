# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W4 lane 4-E (live): GUI vs MCP for the lane's feature tools, and the GUI messages it fixed.

route_diff (each committed from the GUI alone with Done in a fresh document, then the command the GUI sent replayed
through MCP ``session_execute`` in a second fresh document with the same fixture; BUG-3023 owner decision 2026-11-20:
MCP defaults to a Body as the GUI does, so the replay sends what the GUI sent less ``body=True``):
- Pad, Pocket, Hole (BUG-2836 / 3023), Circular Pattern (blank name default, BUG-3023), Conical Pull (BUG-3023),
  Revolve with the default axis on a profile the vertical axis crosses (BUG-2839).
Messages:
- Unsuppress on a feature that is not suppressed says so once and adds no undo step (BUG-2833).
- Fair Surface on a 2 x 2 pole face says why in the Report view, without advising a hold that is refused (BUG-2949).
- List Relations answers above the fold of the Inspect dock (BUG-2972).
Run: python <gui_slot.py> p24-w4-e --runtime g --script Test/p24_w4e_route_gui_check.py --json <out.json>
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
SAID = []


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


def listen():
    """Record what the GUI tells the user (statusbar.notify is behind user_message/warning/error; read only)."""
    for mod in ("Gui.statusbar", "statusbar"):
        m = sys.modules.get(mod)
        if m is None or getattr(m, "_l_wrapped", False):
            continue
        real = m.notify
        m.notify = lambda text, level="message", *rest, real=real: (SAID.append((level, str(text).strip())),
                                                                     real(text, level, *rest))[1]
        m._l_wrapped = True
    return True


def report_text():
    import FoamGui
    from PySide6 import QtWidgets
    texts = []
    for dock in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget):
        if dock.objectName() in ("Report view", "ReportView") or "Report" in dock.windowTitle():
            for edit in dock.findChildren(QtWidgets.QTextEdit) + dock.findChildren(QtWidgets.QPlainTextEdit):
                texts.append(edit.toPlainText())
    return "\n".join(texts)


def inspect_header():
    import FoamGui
    from PySide6 import QtWidgets
    dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADInspect")
    header = getattr(dock, "_foamcad_header", None) if dock is not None else None
    return header.text() if header is not None else None


# ---- fixtures (built on the GUI thread)
def _square(sk, x0, y0, s):
    import Part
    import Sketcher
    pts = [App.Vector(x0, y0, 0), App.Vector(x0 + s, y0, 0), App.Vector(x0 + s, y0 + s, 0), App.Vector(x0, y0 + s, 0)]
    for i in range(4):
        sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]))
    for i in range(4):
        sk.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))


def fx_pad(doc):
    _square(doc.addObject("Sketcher::SketchObject", "PadSk"), 0, 0, 20)


def fx_block(doc):
    import Part
    doc.addObject("Part::Feature", "Block").Shape = Part.makeBox(20, 20, 10, App.Vector(30, 0, 0))


def fx_pocket(doc):
    import Part
    doc.addObject("Part::Feature", "Block").Shape = Part.makeBox(20, 20, 10)
    sk = doc.addObject("Sketcher::SketchObject", "PocketSk")
    sk.Placement = App.Placement(App.Vector(0, 0, 10), App.Rotation())
    sk.addGeometry(Part.Circle(App.Vector(10, 10, 0), App.Vector(0, 0, 1), 3))


def fx_revolve(doc):
    # The V axis crosses it and it stands on the H axis. A profile that touches no axis opens on Picked edge
    # (BUG-3826), so the circle clear of both axes that stood here has no default to test.
    _square(doc.addObject("Sketcher::SketchObject", "RevSk"), -5, 0, 10)


def fx_fair(doc):
    import Part
    net = Part.BSplineSurface()
    net.buildFromPolesMultsKnots([[App.Vector(0, 0, 0), App.Vector(0, 15, 0)],
                                  [App.Vector(20, 0, 2), App.Vector(20, 15, 2)]], [2, 2], [2, 2], [0, 1], [0, 1],
                                 False, False, 1, 1)
    doc.addObject("Part::Feature", "Surf").Shape = net.toShape()


class Run:
    def __init__(self, live, lane):
        self.live, self.lane, self.c = live, lane, live.c
        self.doc, self.n, self.rows = None, 0, []

    def fresh(self, tag, fixture):
        self.close_doc()
        self.n += 1
        made, err = self.c.tool("document_create", name="W4E%s%d" % (tag, self.n), pid=os.getpid())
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
            for obj, sub in picks:
                FoamGui.Selection.addSelection(self.doc, obj, sub)
        on_gui(sel)

    def undo(self):
        return on_gui(lambda: App.getDocument(self.doc).UndoCount)

    def objects(self):
        return on_gui(lambda: [o.Name for o in App.getDocument(self.doc).Objects])

    def wait_undo(self, undo0, seconds=20.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end and self.undo() == undo0:
            time.sleep(0.25)
        time.sleep(0.6)
        return self.undo()

    @staticmethod
    def settle(quiet=1.5, seconds=15.0):
        """Wait (bounded) until the recorder has logged nothing new for *quiet* seconds."""
        end = time.monotonic() + seconds
        count, since = len(RECORDER.calls), time.monotonic()
        while time.monotonic() < end:
            time.sleep(0.25)
            if len(RECORDER.calls) != count:
                count, since = len(RECORDER.calls), time.monotonic()
            elif time.monotonic() - since >= quiet:
                return

    def route(self, label, fixture, picks, action, expect=None):
        self.live.esc_to_idle()
        self.fresh("G", fixture)
        self.select(*picks)
        self.live.open_tool(action, wait_ms=2000)
        time.sleep(1.0)
        if not self.lane.check(self.live.panel().get("fields"), "%s: the tool opens its panel" % label):
            return
        self.settle()  # a live preview runs its command on a clone (execute, source gui): let it land before the mark
        undo0, objects0 = self.undo(), self.objects()
        mark = RECORDER.mark()
        self.live.commit("Done", wait_ms=2500)
        undo1 = self.wait_undo(undo0)
        self.live.wait_closed(20)
        self.live.shot(label.replace(" ", "_") + "-after")
        # a preview runs its command on a private clone (execute mode, source gui): the Recorder logs the
        # preview, then that clone's command. Pull stays armed on the result after Done, so its next preview
        # lands here; it is not a commit (the undo count says so too).
        previews = {c["seq"] for c in RECORDER.since(mark, via="preview")}
        commits = [c for c in RECORDER.commits(mark) if c["seq"] - 1 not in previews]
        self.lane.check(undo1 - undo0 == 1 and len(commits) == 1, "%s: Done commits one undo step" % label,
                        {"undo": [undo0, undo1], "commits": [(c["seq"], c["command_id"], c["params"]) for c in commits],
                         "calls": [(c["seq"], c["via"], c["mode"]) for c in RECORDER.since(mark)],
                         "new": [o for o in self.objects() if o not in objects0]})
        if not commits:
            return
        sent = commits[0]["params"]
        self.lane.note("%s: GUI sent %s %s" % (label, commits[0]["command_id"], json.dumps(sent, default=str)))
        if expect is not None:
            self.lane.check(expect(sent), "%s: the GUI sends what the row asks" % label, sent)
        gui_doc = self.doc
        gui_cap = on_gui(lambda: route_diff.capture_document(App.getDocument(gui_doc), undo_steps=1))
        self.live.esc_to_idle()
        self.fresh("M", fixture)
        from foamcad.agent.codec import encode
        params = {k: unplain(v) for k, v in sent.items()}
        if params.get("body") is True:  # BUG-3023 (OD-A): body left out is the Body route now; MCP needs no body=True
            del params["body"]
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
        self.rows.append({"case": label, "command": commits[0]["command_id"], "params": sent,
                          "replayed": sorted(params), "summary": summary,
                          "diff": result})

    def unsuppress(self):
        self.live.esc_to_idle()
        self.fresh("U", fx_block)
        self.select(("Block", ""))
        undo0, said0 = self.undo(), len(SAID)
        self.live.open_tool("FoamCAD_UnsuppressFeature", wait_ms=1500)
        time.sleep(1.5)
        said = [t for _l, t in SAID[said0:]]
        told = [t for t in said if "is not suppressed" in t]
        self.lane.check(len(told) == 1 and self.undo() == undo0 and not any("unsuppressed" in t for t in said),
                        "Unsuppress on a feature that is not suppressed says so once, no undo step (BUG-2833)",
                        {"said": said, "undo": [undo0, self.undo()]})

    def fair(self):
        self.live.esc_to_idle()
        self.fresh("F", fx_fair)
        self.select(("Surf", "Face1"))
        report0, said0 = len(on_gui(report_text)), len(SAID)
        self.live.open_tool("FoamCAD_SurfaceFair", wait_ms=2000)
        time.sleep(1.0)
        if not self.lane.check(self.live.panel().get("fields"), "Fair Surface opens its panel"):
            return
        undo0 = self.undo()
        self.live.commit("Done", wait_ms=2500)
        time.sleep(2.5)
        self.live.shot("Fair-after")
        said = [t for _l, t in SAID[said0:]]
        added = on_gui(report_text)[report0:]
        reason = [ln for ln in added.splitlines() if "nothing is free" in ln]
        self.lane.check(reason and all("Hold G" not in ln for ln in reason) and "No hold fits" in reason[-1]
                        and self.undo() == undo0,
                        "Fair on a 2 x 2 face: the Report view says why and advises no refused hold (BUG-2949)",
                        {"report": reason[-3:], "said": said[-4:], "status": self.live.panel().get("status")})
        self.live.esc_to_idle()

    def relations(self):
        self.live.esc_to_idle()
        self.fresh("R", fx_block)
        on_gui(lambda: __import__("FoamGui").Selection.clearSelection())
        self.live.open_tool("FoamCAD_FeatureRelationList", wait_ms=2000)
        end = time.monotonic() + 15
        header = None
        while time.monotonic() < end:
            header = on_gui(inspect_header)
            if header and "relation" in header.lower():
                break
            time.sleep(0.5)
        self.live.shot("Relations-after")
        self.lane.check(header is not None and "No feature relations" in header,
                        "List Relations answers in the Inspect header, not only in the technical tree (BUG-2972)",
                        header)
        self.live.esc_to_idle()


def scenario(live, lane):
    RECORDER.install()
    on_gui(listen)
    run = Run(live, lane)
    routes = (
        ("Pad", fx_pad, (("PadSk", ""),), "FoamCAD_Pad", lambda p: p.get("body") is True),
        ("Pocket", fx_pocket, (("PocketSk", ""), ("Block", "")), "FoamCAD_Pocket", None),
        ("Hole", fx_block, (("Block", "Face6"),), "FoamCAD_Hole", None),
        ("Circular Pattern", fx_block, (("Block", ""),), "FoamCAD_PatternCircular", lambda p: "name" not in p),
        ("Conical Pull", fx_block, (("Block", "Face6"),), "FoamCAD_DirectPullConical", None),
        ("Revolve default axis", fx_revolve, (("RevSk", ""),), "FoamCAD_Revolve",
         lambda p: str(p.get("axis", "")).endswith("H_Axis")),
    )
    try:
        for case in routes:
            try:
                run.route(*case)
            except Exception as exc:  # noqa: BLE001 - one case failing must not hide the others
                import traceback
                traceback.print_exc()
                lane.check(False, "%s ran to its end" % case[0], "%s: %s" % (type(exc).__name__, exc))
        for step in (run.unsuppress, run.fair, run.relations):
            try:
                step()
            except Exception as exc:  # noqa: BLE001
                lane.check(False, "%s ran to its end" % step.__name__, "%s: %s" % (type(exc).__name__, exc))
    finally:
        RECORDER.uninstall()
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        (Path(live.folder) / "rows.json").write_text(json.dumps(run.rows, indent=1, default=str), encoding="utf-8")


L.run(scenario, "p24_w4e_route", timeout=880)
