# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-4466, a refused agent request leaves the document's modified mark as it
was.

R29 (ERE-3, build 18aa327e2a): on two fresh saved documents a session_execute CAD.PRIMITIVE.CREATE with unitless
numbers (INVALID_INPUT, revision unchanged) set ui_state ``modified`` from False to True. CAD.PRIMITIVE.CREATE is
routed to a worker, so the refusal finished after `_execute_guarded` had returned, and the session's base checkpoint
(which writes the workflow property) had marked the document. The base checkpoint now runs inside the live session's
``keep_modified``. The request comes from a worker thread, as over MCP (job_wait.agent_execute).
"""
import sys
import tempfile
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from job_wait import agent_execute  # noqa: E402


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    from Gui.agent_session import LiveAgentSession
    from Gui.commands import session
    from foamcad.agent.protocol import ApiRequest
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    for _ in range(10):
        app.processEvents()
    folder = Path(tempfile.mkdtemp(prefix="foamcad_bug4466_"))
    for round_ in (1, 2):
        doc = FoamApp.newDocument("Bodies%d" % round_)
        live = None
        try:
            FoamApp.setActiveDocument(doc.Name)
            FoamGui.setActiveDocument(doc.Name)
            doc.saveAs(str(folder / ("bodies%d.foamcad" % round_)))
            gui_doc = FoamGui.getDocument(doc.Name)
            gui_doc.Modified = False
            for _ in range(10):
                app.processEvents()
            live = LiveAgentSession(session(doc))
            service = live.service
            before_modified, before_undo = bool(gui_doc.Modified), doc.UndoCount

            request = ApiRequest(operation_id="CAD.PRIMITIVE.CREATE",
                                 params={"kind": "box", "name": "BadBox", "length": 10, "width": 10, "height": 10},
                                 expected_revision=service.revision, request_id=str(uuid.uuid4()))
            response = agent_execute(service, request)
            for _ in range(20):
                app.processEvents()
            codes = [error.get("code") for error in response.errors]
            print("  round %d refused: status %s, codes %s, revisions %s -> %s, timings %s"
                  % (round_, response.status, codes, response.before_revision, response.after_revision,
                     sorted(response.timings)), flush=True)
            check("round %d: the unitless create is refused INVALID_INPUT with the revision unchanged" % round_,
                  not response.ok and "INVALID_INPUT" in codes
                  and response.before_revision == response.after_revision, codes)
            check("round %d: modified stays %s after the refusal (was %s, now %s; undo %d -> %d)"
                  % (round_, before_modified, before_modified, bool(gui_doc.Modified), before_undo, doc.UndoCount),
                  before_modified is False and bool(gui_doc.Modified) is False)

            request = ApiRequest(operation_id="CAD.PRIMITIVE.CREATE",
                                 params={"kind": "box", "name": "GoodBox", "length": Quantity(10, "mm"),
                                         "width": Quantity(10, "mm"), "height": Quantity(10, "mm")},
                                 expected_revision=service.revision, request_id=str(uuid.uuid4()))
            response = agent_execute(service, request)
            for _ in range(20):
                app.processEvents()
            check("round %d: a valid create commits and marks the document modified (%s)" % (round_, response.status),
                  response.ok and response.before_revision != response.after_revision and bool(gui_doc.Modified))
        finally:
            if live is not None:
                live.stop()
            FoamApp.closeDocument(doc.Name)
    for path in folder.rglob("*"):
        if path.is_file():
            path.unlink(missing_ok=True)
    print("BUG-4466 MODIFIED: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug4466_modified_gui_check"):
    sys.exit(main())
