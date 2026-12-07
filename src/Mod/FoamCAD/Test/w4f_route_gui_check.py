# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W4-F: GUI vs MCP for New Drawing Sheet (route_diff; BUG-2990).

The New Drawing Sheet form is opened from the ribbon in a fresh document and committed with its defaults (Done: one
undo step). Two MCP replays in fresh documents are compared with it object by object (``harness/route_diff``):
the command exactly as the GUI sent it, and DRAWING.NEW_SHEET with the same name but no template (the operation's own
default). Before BUG-2990 the second differed: the form offered A3_Landscape_titleblock, the operation A3_Landscape.
Run: python <gui_slot.py> p24-w4-f --runtime i --script Test/w4f_route_gui_check.py --json <out.json>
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


class Run:
    def __init__(self, live, lane):
        self.live, self.lane, self.c = live, lane, live.c
        self.doc, self.n, self.rows = None, 0, []

    def fresh(self, tag):
        self.close_doc()
        self.n += 1
        made, err = self.c.tool("document_create", name="W4F%s%d" % (tag, self.n), pid=os.getpid())
        if err:
            raise RuntimeError("document_create: %s" % made)
        self.doc = made["document"]
        self.c.tool("session_attach", session_id=made["session_id"])

        def activate():
            import FoamGui
            App.setActiveDocument(self.doc)
            FoamGui.setActiveDocument(self.doc)
        on_gui(activate)

    def close_doc(self):
        if self.doc:
            name = self.doc
            self.c.tool("session_detach")
            on_gui(lambda: App.closeDocument(name) if name in App.listDocuments() else None)
            self.doc = None

    def undo(self):
        return on_gui(lambda: App.getDocument(self.doc).UndoCount)

    def capture(self, **kw):
        name = self.doc
        return on_gui(lambda: route_diff.capture_document(App.getDocument(name), **kw))

    def template_file(self):
        """The sheet's template file (route_diff compares objects and shapes; the file is a property it skips)."""
        name = self.doc
        return on_gui(lambda: [os.path.basename(str(o.Template.Template)) for o in App.getDocument(name).Objects
                               if o.TypeId == "TechDraw::DrawPage"])

    def replay(self, label, command_id, params, gui_cap, gui_template):
        self.live.esc_to_idle()
        self.fresh("M")
        ok, value = self.live.ex(command_id, **params)
        result = route_diff.compare(gui_cap, self.capture(gui=True))
        summary = route_diff.summary(result)
        self.lane.check(ok and summary.endswith("PASS"), "%s: GUI and MCP give the same objects (route_diff)" % label,
                        summary if ok else json.dumps(value, default=str)[:300])
        template = self.template_file()
        self.lane.check(template == gui_template, "%s: the same template file" % label,
                        {"gui": gui_template, "mcp": template})
        self.rows.append({"case": label, "command": command_id, "params": params, "summary": summary,
                          "diff": result})


def scenario(live, lane):
    RECORDER.install()
    run = Run(live, lane)
    try:
        live.esc_to_idle()
        run.fresh("G")
        live.open_tool("FoamCAD_DrawingNewSheet", wait_ms=2000)
        time.sleep(0.8)
        fields = {f.get("field"): f.get("value") for f in live.panel().get("fields") or []}
        lane.check(fields.get("template") == "A3_Landscape_titleblock",
                   "the New Drawing Sheet form offers the A3 title-block sheet", fields.get("template"))
        undo0, mark = run.undo(), RECORDER.mark()
        live.commit("Done")
        live.wait_closed()
        time.sleep(0.6)
        commits = RECORDER.commits(mark)
        lane.check(run.undo() - undo0 == 1 and len(commits) == 1, "Done commits one undo step",
                   {"undo": [undo0, run.undo()], "commits": [c["command_id"] for c in commits]})
        if not commits:
            return
        sent = dict(commits[0]["params"])
        lane.note("GUI sent %s %s" % (commits[0]["command_id"], json.dumps(sent, default=str)))
        gui_cap, gui_template = run.capture(undo_steps=1), run.template_file()
        run.replay("New Drawing Sheet, as sent", commits[0]["command_id"], sent, gui_cap, gui_template)
        bare = {k: v for k, v in sent.items() if k not in ("template", "projection")}
        run.replay("New Drawing Sheet, MCP defaults (no template)", commits[0]["command_id"], bare, gui_cap,
                   gui_template)
    finally:
        RECORDER.uninstall()
        try:
            live.esc_to_idle()
            run.close_doc()
        except Exception:  # noqa: BLE001
            pass
        (Path(live.folder) / "rows.json").write_text(json.dumps(run.rows, indent=1, default=str), encoding="utf-8")


L.run(scenario, "w4f_route", timeout=600)
