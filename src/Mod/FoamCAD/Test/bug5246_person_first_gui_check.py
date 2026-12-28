# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5246 in the window: an agent's change waits while the person's own Assistant works (agent-work.json).

* held: reads answer at once, a pad is not made and says why after 20 s; the window answers all the time;
* released after 2 s: the pad is not made either; asked again it is;
* a cancelled wait ends at once;
* showSteps false: three operations take no pause and the person's setting stays; a call's own hold still counts.
Run: Distribution/gui_evidence.py --script Test/bug5246_person_first_gui_check.py
"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import p38_jobs as J  # noqa: E402
import p38_l25_env as E  # noqa: E402

PID = os.getpid()


def mm(value):
    return {"$type": "quantity", "value": value, "unit": "mm"}


def main():
    import FoamApp
    from PySide6 import QtWidgets

    run = J.Run("BUG-5246 PERSON FIRST GUI", limit=280)
    work = Path(tempfile.mkdtemp()) / "agent-work.json"
    last, plan = [time.monotonic(), 0.0], []

    def look():
        QtWidgets.QApplication.processEvents()
        now = time.monotonic()
        last[:] = [now, max(last[1], now - last[0])]
        if plan and now >= plan[0][0]:
            plan.pop(0)[1]()

    def write(**content):
        part = work.with_suffix(".part")
        part.write_text(json.dumps({"version": 1, **content}), encoding="utf-8")
        os.replace(part, work)

    def hold():
        write(holds={"foamcad": int((time.time() + 60) * 1000)})

    server = E.Server("--metadata-only", pump=look, FOAMCAD_MCP_BIND_PID=str(PID),
                      FOAMCAD_HOST_WINDOW_FILE=str(work.with_name("host-window.json")))

    def document(name):
        server.tool("session_detach")
        row = server.tool("document_create", name=name, pid=PID)
        server.tool("session_attach", session_id=row["session_id"], pid=PID)
        doc = FoamApp.getDocument(row["document"])
        run.activate(doc)
        return doc

    def timed(name, /, **args):
        last[:] = [time.monotonic(), 0.0]
        started = time.monotonic()
        answer = server.tool(name, **args)
        return answer, time.monotonic() - started

    def execute(operation, extra=None, **params):
        return timed("session_execute", operation_id=operation, params={"$type": "mapping", "items": params},
                     expected_revision=server.tool("session_status").get("revision"), **(extra or {}))

    def pad(name, **extra):
        return execute("CAD.PAD", extra, profile="Outline", length=mm(20), name=name)

    def held():
        doc = document("Held")
        server.tool("show_steps", seconds=0)
        answer, took = execute("CAD.SKETCH.CONSTRAIN", plane="XY", width=mm(40), height=mm(30), name="Outline")
        run.check("no file: the sketch is made, %.1f s %s" % (took, answer.get("FAILED")), doc.getObject("Outline"))
        hold()
        undo = doc.UndoCount
        for name, args in (("query", {"query_id": "QUERY.MODEL.TREE"}), ("workflow_state", {}),
                           ("view_capture", {"path": str(work.with_name("held.png"))}), ("show_steps", {})):
            answer, took = timed(name, **args)
            run.check("held: %s answers in %.1f s %s" % (name, took, answer.get("FAILED")),
                      took < 5 and "the person" not in str(answer.get("FAILED")))
        answer, took = execute("QUERY.MODEL.TREE")
        run.check("held: session_execute of a query answers in %.1f s" % took,
                  took < 5 and "the person" not in str(answer.get("FAILED")))
        answer, took = pad("Never")
        run.check("held throughout: %.1f s, %s" % (took, answer), 19 < took < 25
                  and str(answer.get("FAILED")).startswith("Not done: the person is changing this program now."))
        run.check("the window answered all the time: %.2f s at most" % last[1], last[1] < 1.0)
        plan.append((time.monotonic() + 2, lambda: write(holds={})))
        answer, took = pad("Early")
        run.check("released after 2 s: %.1f s, %s" % (took, answer), 1.5 < took < 5
                  and str(answer.get("FAILED")).startswith("Not done: the person has just changed this program."))
        run.check("nothing was made", doc.UndoCount == undo and not doc.getObject("Never") and not doc.getObject("Early"))
        answer, took = pad("Block")
        run.check("asked again it is made: %s" % answer.get("FAILED"), doc.getObject("Block") is not None)

    def cancelled():
        doc = document("Cancelled")
        hold()
        undo, number = doc.UndoCount, server.number + 1
        plan.append((time.monotonic() + 1.5, lambda: (server.process.stdin.write(json.dumps(
            {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": number + 1}}).encode() + b"\n"),
            server.process.stdin.flush())))
        answer, took = execute("CAD.PRIMITIVE.CREATE", kind="box", name="Gone", length=mm(5), width=mm(5), height=mm(5))
        run.check("cancelled: %.1f s, %s" % (took, answer), took < 4 and answer.get("code") == "CANCELLATION_COMPLETE")
        run.check("cancelled: nothing was made", doc.UndoCount == undo and not doc.getObject("Gone"))

    def nobody_watches():
        write(holds={})
        doc = document("Unwatched")
        server.tool("show_steps", seconds=3)
        write(holds={}, showSteps=False)
        total = 0.0
        for name in "ABC":
            answer, took = execute("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(5), width=mm(5), height=mm(5))
            total += took
        run.check("showSteps false: three operations in %.1f s" % total, total < 6 and doc.getObject("C") is not None)
        run.check("the setting is still 3", server.tool("show_steps").get("seconds") == 3.0)
        answer, took = execute("CAD.PRIMITIVE.CREATE", {"show_steps_seconds": 1}, kind="box", name="D", length=mm(5),
                               width=mm(5), height=mm(5))
        run.check("show_steps_seconds 1 in the call pauses: %.1f s" % took, took >= 1.3 and doc.getObject("D") is not None)

    run.case(held)
    run.case(cancelled)
    run.case(nobody_watches)
    server.tool("show_steps", seconds=0)
    server.end()
    return run.end()


if __name__ in ("__main__", "bug5246_person_first_gui_check"):
    sys.exit(main())
