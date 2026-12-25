# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-038 F-29-1, an agent beside an open dialog of the user.

The Transform dialog, PartDesign's Pad panel and Assembly's joint panel hold a transaction of the whole application. An
agent's command that runs at once, its undo, redo, save and close committed that transaction, so Cancel took nothing
back, or took the document away. Now they are refused with BUSY_DOCUMENT and the name of the dialog; reads are answered,
a command that runs in the background waits for the dialog, and after it the agent goes on.
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p38_jobs as J  # noqa: E402
import p38_l25_env as E  # noqa: E402

PID = os.getpid()
MM = {k: {"$type": "quantity", "value": 5, "unit": "mm"} for k in ("length", "width", "height")}


def items(**values):
    return {"$type": "mapping", "items": values}


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets
    run = J.Run("P38 AGENT BESIDE DIALOG GUI")
    folder = Path(tempfile.mkdtemp(prefix="p38-agent-"))
    server = E.Server("--metadata-only", pump=QtWidgets.QApplication.processEvents, FOAMCAD_MCP_BIND_PID=str(PID))
    Box = QtWidgets.QDialogButtonBox

    def revision():
        return server.tool("session_status").get("revision")

    def execute(operation, **params):
        return server.tool("session_execute", operation_id=operation, params=items(**params), expected_revision=revision())

    def document(label):
        """A new document that the agent is attached to."""
        server.tool("session_detach")
        row = server.tool("document_create", name=label, pid=PID)
        if "FAILED" in row:
            raise RuntimeError(row["FAILED"])
        server.tool("session_attach", session_id=row["session_id"], pid=PID)
        doc = FoamApp.getDocument(row["document"])
        doc.UndoMode = 1
        run.activate(doc)
        return doc

    def rename(text):
        return execute("CAD.OBJECT.RENAME", object="Tag", comment=text)

    def put(name):
        steps = [{"schema_version": 1, "command_id": "CAD.PRIMITIVE.CREATE", "step_id": "b", "params": items(kind="box", name=name, **MM)}]
        return server.tool("workflow_put", name=name, steps=steps, expected_revision=revision())

    def workflow(name, **options):
        return server.tool("workflow_run", name=name, expected_revision=revision(), **options)

    def beside(title, tool, moved_first, press, other=False):
        """Every call of the agent while the dialog is open, then the dialog's own end, then the agent goes on."""
        doc = document("Agent")
        user = tool(doc, run.box, run.pump)
        doc.addObject("App::FeaturePython", "Tag")
        path = folder / ("%s.foamcad" % title.replace(" ", "_").replace(",", ""))
        server.tool("document_save", document=doc.Name, path=str(path))
        control = [rename("one"), rename("two"), put("Later"), execute("DOC.HISTORY.UNDO")]
        run.check("%s: control: without a dialog each is carried out: %s" % (title, [c.get("FAILED") for c in control]),
                  not any("FAILED" in c for c in control) and doc.getObject("Tag").Label2 == "one")
        put("Later")
        far = None
        if other:    # the agent works in another document than the dialog
            far = document("Far")
            far.addObject("App::FeaturePython", "Tag")
            server.tool("document_save", document=far.Name, path=str(folder / "far.foamcad"))
            rename("one")
            put("Later")
            run.activate(doc)
        target = far or doc
        name = target.Name
        saved = Path(target.FileName).read_bytes()
        steps, before = doc.UndoCount, revision()
        user.open()
        run.pump(timeout=0.5)
        if moved_first:
            user.change()
            run.pump(timeout=0.5)
        shown = user.value()
        run.check(title + ": the dialog is open", bool(FoamGui.Control.activeDialog()))

        reads = {"session_status": server.tool("session_status"), "workflow_state": server.tool("workflow_state"),
                 "document_inspect": server.tool("document_inspect"), "document_list": server.tool("document_list"),
                 "query": server.tool("query", query_id="QUERY.DOCUMENT_INVENTORY"),
                 "CAMERA.GET": execute("CAD.CAMERA.GET")}
        run.check("%s: reads are answered: %s" % (title, {k: v["FAILED"] for k, v in reads.items() if "FAILED" in v}),
                  not any("FAILED" in v for v in reads.values()))

        def intact():
            return (bool(FoamGui.Control.activeDialog()) and user.value() == shown and doc.UndoCount in (steps, steps + 1)
                    and (doc.HasPendingTransaction or not moved_first))

        calls = (("a command that runs at once", lambda: rename("three")),
                 ("undo", lambda: execute("DOC.HISTORY.UNDO")), ("redo", lambda: execute("DOC.HISTORY.REDO")),
                 ("DOC.SAVE", lambda: execute("DOC.SAVE")),
                 ("DOC.SAVE_AS", lambda: execute("DOC.SAVE_AS", path=str(folder / "as.foamcad"), overwrite=True)),
                 ("document_save", lambda: server.tool("document_save", document=name)),
                 ("workflow_run", lambda: workflow("Later")), ("workflow_run dry", lambda: workflow("Later", dry_run=True)),
                 ("workflow_preview", lambda: server.tool("workflow_preview", name="Later", expected_revision=revision())),
                 ("workflow_put", lambda: put("More")),
                 ("workflow_checkpoint", lambda: server.tool("workflow_checkpoint", label="c")),
                 ("proposal_submit", lambda: server.tool("proposal_submit", operation_id="SEM.AUTO_GROUP",
                                                         params=items(), expected_revision=revision())),
                 ("document_close", lambda: server.tool("document_close", document=name, discard_unsaved=True)))
        for what, call in calls:
            answer = call()
            run.check("%s: %s is refused, the dialog is as it was: %s" % (title, what, answer.get("FAILED")),
                      answer.get("code") == "BUSY_DOCUMENT" and "dialog" in str(answer.get("FAILED"))
                      and name in FoamApp.listDocuments() and intact())
            if name not in FoamApp.listDocuments():
                return
        print("  the dialog is named: %s" % rename("three").get("FAILED"), flush=True)
        run.check(title + ": the unfinished change made no revision", revision() == before)
        run.check(title + ": nothing was written or changed", Path(target.FileName).read_bytes() == saved
                  and target.getObject("Tag").Label2 == "one" and target.getObject("Later") is None)

        if not moved_first:
            user.change()
            run.pump(timeout=0.5)
        J.button(press).click()
        run.pump(timeout=1.0)
        ok = press == Box.Ok
        run.check("%s: after the dialog %s, undo steps %d" % (title, user.value(), doc.UndoCount - steps),
                  abs(user.value() - (user.after if ok else user.before)) < 1e-9 and doc.UndoCount == steps + int(ok))
        if ok:
            doc.undo()
            run.check(title + ": one undo takes it back", abs(user.value() - user.before) < 1e-9)
            doc.redo()
            run.check(title + ": redo brings it again", abs(user.value() - user.after) < 1e-9)
        FoamGui.getDocument(doc.Name).resetEdit()
        run.pump(timeout=0.5)
        # The recipe is bound to a revision. OK makes a new one; after a Cancel the observer may name the rebuilt shape
        # a native edit, as it does without an agent. The agent saves its recipe again, as after any other edit.
        put("Later")
        goes_on = [workflow("Later"), rename("three"), execute("DOC.SAVE")]
        run.check("%s: then the agent goes on: %s" % (title, [c.get("FAILED") for c in goes_on]),
                  not any("FAILED" in c for c in goes_on) and target.getObject("Later") is not None
                  and target.getObject("Tag").Label2 == "three" and Path(target.FileName).read_bytes() != saved)

    def background(press):
        """A box of the agent runs in a worker: it is not refused, and lands after the dialog."""
        doc = document("Back")
        user = J.Transform(doc, run.box, run.pump)
        steps = doc.UndoCount
        user.open()
        user.change()
        answer = server.tool("session_execute", operation_id="CAD.PRIMITIVE.CREATE", wait=False,
                             params=items(kind="box", name="Wanted", **MM), expected_revision=revision())
        run.pump(timeout=5.0)
        run.check("background: the box waits, it is not refused: %s" % answer, answer.get("status") == "PENDING"
                  and doc.getObject("Wanted") is None and bool(FoamGui.Control.activeDialog()))
        J.button(press).click()
        run.check("background: it lands after the dialog", run.pump(lambda: doc.getObject("Wanted") is not None, 60))
        run.pump(timeout=1.0)
        ok = press == Box.Ok
        run.check("background: value %s, undo steps %d" % (user.value(), doc.UndoCount - steps),
                  abs(user.value() - (user.after if ok else user.before)) < 1e-9 and doc.UndoCount == steps + 1 + int(ok))

    def inline():
        """With execution set to inline a box runs at once too."""
        doc = document("Inline")
        user = J.Transform(doc, run.box, run.pump)
        os.environ["FOAMCAD_EXECUTION"] = "inline"
        try:
            user.open()
            user.change()
            answer = execute("CAD.PRIMITIVE.CREATE", kind="box", name="Wanted", **MM)
            J.button(Box.Cancel).click()
            run.pump(timeout=1.0)
            run.check("inline: the box is refused, Cancel takes the move back: %s, %s" % (answer.get("FAILED"), user.value()),
                      answer.get("code") == "BUSY_DOCUMENT" and user.value() == 0 and doc.getObject("Wanted") is None)
            answer = execute("CAD.PRIMITIVE.CREATE", kind="box", name="Wanted", **MM)
            run.check("inline: afterwards it is made: %s" % answer.get("FAILED"), doc.getObject("Wanted") is not None)
        finally:
            os.environ["FOAMCAD_EXECUTION"] = "scheduled"

    try:
        run.case(beside, "Transform", J.Transform, True, Box.Cancel)
        run.case(beside, "Transform OK", J.Transform, True, Box.Ok)
        run.case(beside, "Transform, not moved yet", J.Transform, False, Box.Cancel)
        run.case(beside, "Transform, not moved yet, OK", J.Transform, False, Box.Ok)
        run.case(beside, "Transform, other document", J.Transform, True, Box.Cancel, True)
        run.case(beside, "Pad", J.Pad, True, Box.Cancel)
        run.case(beside, "Pad OK", J.Pad, True, Box.Ok)
        run.case(beside, "joint", J.Joint, True, Box.Cancel)
        run.case(beside, "joint OK", J.Joint, True, Box.Ok)
        run.case(background, Box.Cancel)
        run.case(background, Box.Ok)
        run.case(inline)
    finally:
        server.end()
    return run.end()


if __name__ in ("__main__", "p38_agent_beside_dialog_gui_check"):
    sys.exit(main())
