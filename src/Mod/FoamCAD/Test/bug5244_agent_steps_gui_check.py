# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5243 / 5244 in the window: a connected program's steps are shown, and the view follows what it makes.

* sketch, pad and cut are each announced with their values, one after another, and marked; each is one undo step;
* no edit, dialog or open transaction comes with it, and the window answers while a step is shown;
* a call with show_steps_seconds=0 (argument or _meta) shows nothing, is fast, and leaves the setting; so does 0 set
  with the show_steps tool, which the preferences page shows;
* a recipe run shows its steps one after another;
* an untouched start document beside the agent's is not reported as another client's (BUG-5241);
* parts of growing and shrinking size come into view; after the person moves the camera it stays.
Run: Distribution/gui_evidence.py --script Test/bug5244_agent_steps_gui_check.py
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p38_jobs as J  # noqa: E402
import p38_l25_env as E  # noqa: E402

PID = os.getpid()
OUT = os.environ.get("BUG5244_OUT", "")
CARD = "FoamCADAgentStepCard"


def mm(value):
    return {"$type": "quantity", "value": value, "unit": "mm"}


def items(**values):
    return {"$type": "mapping", "items": values}


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    from Gui import agent_show_steps as show
    from Gui import analysis_overlay as overlay
    from Gui import native_calls as N

    run = J.Run("BUG-5243/5244 AGENT STEPS GUI", limit=280)
    seen, last = [], [time.monotonic(), 0.0]

    def look():
        """Pumps the window while an answer is awaited, and notes what a person sees."""
        QtWidgets.QApplication.processEvents()
        now = time.monotonic()
        last[1] = max(last[1], now - last[0])
        last[0] = now
        cards = [w for w in FoamGui.getMainWindow().findChildren(QtWidgets.QFrame, CARD) if w.isVisible()]
        if cards:
            state = (*(label.text() for label in cards[0].findChildren(QtWidgets.QLabel)),
                     overlay.kept(FoamApp.ActiveDocument.Name, show.CHANNEL) is not None)
            if not seen or seen[-1] != state:
                seen.append(state)
                if OUT:
                    FoamGui.getMainWindow().grab().save(str(Path(OUT) / ("step-%02d.png" % len(seen))))
        gui = FoamGui.ActiveDocument
        held.append(bool(FoamGui.Control.activeDialog()) or bool(gui and gui.getInEdit()))

    held = []
    server = E.Server("--metadata-only", pump=look, FOAMCAD_MCP_BIND_PID=str(PID))

    def revision():
        return server.tool("session_status").get("revision")

    def execute(operation, extra=None, **params):
        del seen[:], held[:]
        last[:] = [time.monotonic(), 0.0]
        started, at = time.monotonic(), revision()
        answer = server.tool("session_execute", operation_id=operation, params=items(**params), expected_revision=at,
                             **(extra or {}))
        run.pump(timeout=0.4)
        answer["took"] = time.monotonic() - started
        if "FAILED" in answer:
            run.check("%s: %s" % (operation, answer["FAILED"]), False)
        return answer

    def document(label):
        server.tool("session_detach")
        row = server.tool("document_create", name=label, pid=PID)
        server.tool("session_attach", session_id=row["session_id"], pid=PID)
        doc = FoamApp.getDocument(row["document"])
        doc.UndoMode = 1
        run.activate(doc)
        return doc

    def box(name, size, at=(0, 0, 0), extra=None):
        return execute("CAD.PRIMITIVE.CREATE", extra, kind="box", name=name, length=mm(size), width=mm(size),
                       height=mm(size), position=[mm(v) for v in at])

    def steps_shown():
        doc = document("Shown")
        answer = server.tool("show_steps", seconds=1)
        run.check("show_steps sets the hold: %s" % answer, answer.get("seconds") == 1.0)
        for operation, params, words in (
                ("CAD.SKETCH.CONSTRAIN", {"plane": "XY", "width": mm(40), "height": mm(30), "name": "Outline"},
                 ("40 mm", "30 mm")),
                ("CAD.PAD", {"profile": "Outline", "length": mm(20), "name": "Block"}, ("20 mm",)),
                ("CAD.SKETCH.CONSTRAIN", {"plane": "XY", "width": mm(10), "height": mm(10), "name": "Hole",
                                          "offset": mm(20)}, ("10 mm",)),
                ("CAD.POCKET", {"base": "Block", "profile": "Hole", "depth": mm(5), "name": "Cut"}, ("5 mm",))):
            undo = doc.UndoCount
            answer = execute(operation, **params)
            texts = [row[1] for row in seen]
            lines = [text.count("\n") + 1 if text else 0 for text in texts]
            run.check("%s: its %d values come one at a time: %s" % (operation, len(params), lines),
                      sorted(set(lines)) == list(range(1, len(params) + 1)) and all(w in texts[-1] for w in words))
            run.check("%s: the result is marked: %s" % (operation, [row[2] for row in seen]), seen[-1][2])
            run.check("%s: held %.1f s" % (operation, answer["took"]), 1.3 <= answer["took"] < 8)
            run.check("%s: the card and the mark are gone" % operation,
                      not [w for w in FoamGui.getMainWindow().findChildren(QtWidgets.QFrame, CARD) if w.isVisible()]
                      and overlay.kept(doc.Name, show.CHANNEL) is None)
            run.check("%s: one undo step (%d), no edit or dialog, longest wait of the window %.2f s"
                      % (operation, doc.UndoCount - undo, last[1]),
                      doc.UndoCount == undo + 1 and not any(held) and not doc.HasPendingTransaction)

    def without_pause():
        doc = document("Fast")
        server.tool("show_steps", seconds=5)
        answer = box("ByArgument", 10, extra={"show_steps_seconds": 0})
        run.check("hold 0 by argument: nothing shown, %.1f s" % answer["took"], not seen and answer["took"] < 4)
        started = time.monotonic()
        server.ask("tools/call", {"name": "session_execute", "_meta": {"X-Show-Steps-Seconds": 0}, "arguments": {
            "operation_id": "CAD.PRIMITIVE.CREATE", "expected_revision": revision(),
            "params": items(kind="box", name="ByMeta", length=mm(5), width=mm(5), height=mm(5))}})
        run.check("hold 0 by _meta: nothing shown, %.1f s" % (time.monotonic() - started),
                  not seen and time.monotonic() - started < 4 and doc.getObject("ByMeta") is not None)
        run.check("the setting is still 5", server.tool("show_steps").get("seconds") == 5.0)
        server.tool("show_steps", seconds=0)
        answer = box("Off", 10)
        run.check("setting 0: nothing shown, %.1f s" % answer["took"], not seen and answer["took"] < 4)
        from Gui.preferences_page import PreferencesPage
        page = PreferencesPage()
        page.loadSettings()
        value = page.form.findChild(QtWidgets.QDoubleSpinBox, "FoamCADPref_ShowAgentStepsSeconds")
        run.check("the preferences page has it: %s" % (value and value.value()), value is not None and value.value() == 0)
        bad = server.tool("show_steps", seconds=99)
        run.check("99 s is refused: %s" % bad.get("FAILED"), bad.get("code") == "INVALID_INPUT")

    def recipe():
        doc = document("Recipe")
        server.tool("show_steps", seconds=0.5)
        steps = [{"schema_version": 1, "command_id": "CAD.PRIMITIVE.CREATE", "step_id": n,
                  "params": items(kind="box", name=n, length=mm(10), width=mm(10), height=mm(10),
                                  position=[mm(20 * i), mm(0), mm(0)])} for i, n in enumerate("ABC")]
        server.tool("workflow_put", name="Three", steps=steps, expected_revision=revision())
        for grouped in (False, True):
            del seen[:]
            undo = doc.UndoCount
            answer = server.tool("workflow_run", name="Three", expected_revision=revision(), undo_group=grouped)
            titles = list(dict.fromkeys(row[0] for row in seen))
            run.check("recipe, one undo %s: three steps shown: %s %s" % (grouped, titles, answer.get("FAILED")),
                      "FAILED" not in answer and len(titles) == 3 and "10 mm" in seen[-1][1])
            run.check("recipe, one undo %s: undo steps %d" % (grouped, doc.UndoCount - undo),
                      doc.UndoCount - undo == (1 if grouped else 3))
            server.tool("workflow_put", name="Three", steps=steps, expected_revision=revision())

    def follow():
        doc = document("Follow")
        server.tool("show_steps", seconds=0, follow=True)
        view = FoamGui.ActiveDocument.ActiveView

        def in_view(name):
            b = doc.getObject(name).Shape.BoundBox
            bounds = (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)
            pixels = [tuple(view.getPointOnViewport(FoamApp.Vector(*p))) for p in N.grid_points(bounds)]
            return N.framing(view, bounds)["shown"], show.extent_share(pixels, tuple(view.getSize()))
        for name, size, at in (("Small", 10, (0, 0, 0)), ("Middle", 300, (500, 0, 0)), ("Large", 5000, (3000, 0, 0)),
                               ("Tiny", 8, (-4000, 0, 0))):
            box(name, size, at)
            run.pump(timeout=1.0)
            shown, share = in_view(name)
            run.check("%s is in view (%.2f) and not tiny (%.3f)" % (name, shown, share), shown >= 0.95 and share >= 0.04)
        view.viewTop()
        view.getCameraNode().position.setValue(90000.0, 0.0, 100.0)
        run.pump(timeout=1.0)
        before = show.camera_pose(view)
        box("After", 20000, (0, 30000, 0))
        run.pump(timeout=1.0)
        run.check("the camera the person moved stays", show.camera_pose(view) == before)
        server.tool("view_set", camera="iso", fit="all")
        box("Later", 50000, (0, 90000, 0))
        run.pump(timeout=1.0)
        shown, share = in_view("Later")
        run.check("after a view the agent chose it follows again (%.2f)" % shown, shown >= 0.95)

    def start_document():
        """BUG-5241: beside an untouched start document the first answer says nothing of another client."""
        server.tool("session_detach")
        start = FoamApp.newDocument("Design_00")
        start.setAutoCreated(True)
        run.activate(start)
        run.pump(timeout=1.0)
        answer = server.tool("document_create", name="Mine", pid=PID)
        run.check("no word of the start document: %s" % {k: v for k, v in answer.items() if "window" in str(v)},
                  "FAILED" not in answer and "another client" not in str(answer))
        run.check("the start document is as it was", not FoamGui.getDocument(start.Name).Modified)
        start.addObject("Part::Box", "Work")
        start.recompute()
        os.environ["EREVNAA_HOSTED"] = "1"
        try:
            note = str(server.tool("document_create", name="Second", pid=PID))
        finally:
            del os.environ["EREVNAA_HOSTED"]
        run.check("a document with work is named, and a hosted window points to a new tab",
                  start.Name in note and "Erevnaa.AI to open another FoamCAD tab" in note and "-NewInstance" not in note)

    try:
        for case in (start_document, steps_shown, without_pause, recipe, follow):
            run.case(case)
    finally:
        server.end()
    return run.end()


if __name__ in ("__main__", "bug5244_agent_steps_gui_check"):
    sys.exit(main())
