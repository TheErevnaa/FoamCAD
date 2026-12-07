# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: an agent's offloadable operation through the live session pipe.

Milestone C. A SessionClient on a plain thread (the MCP server's role) sends `CAD.BOOLEAN.CUT`
to the live GUI session while this main thread pumps the Qt event loop, and the check verifies:

* wait=true: the caller blocks, the GUI event loop does not (max loop gap), the response is the
  ordinary COMMITTED one, the Cut equals the in-process Cut and is one undo step;
* wait=false: PENDING with a job id, job_status follows running -> finished with the final response;
* cancel_job terminates the worker (no orphan process) and the request answers CANCELLATION_COMPLETE;
* a retry of the same request_id from a second connection joins the running job (one commit).

FOAMCAD_OFFLOAD_FIXTURE=<dir>/<name> picks <name>.base.brep/.tool.brep as in offload_cut_gui_check.py.
"""
import os
import subprocess
import sys
import threading
import time
import traceback


def main():
    import FoamApp
    import Part
    from PySide6 import QtWidgets

    os.environ["FOAMCAD_OFFLOAD"] = "1"
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    fixture = os.environ.get("FOAMCAD_OFFLOAD_FIXTURE", "")
    docs = []

    def make_doc(name):
        doc = FoamApp.newDocument(name)
        doc.UndoMode = 1
        docs.append(doc)
        if fixture:
            for obj, suffix in (("Base", "base"), ("Tool", "tool")):
                shape = Part.Shape()
                shape.read("%s.%s.brep" % (fixture, suffix))
                doc.addObject("Part::Feature", obj).Shape = shape
        else:
            doc.addObject("Part::Feature", "Base").Shape = Part.makeBox(400, 400, 20)
            tools = [Part.makeCylinder(2, 40, FoamApp.Vector(10 + 12 * i, 10 + 12 * j, -10))
                     for i in range(30) for j in range(30)]
            doc.addObject("Part::Feature", "Tool").Shape = Part.makeCompound(tools)
        doc.recompute()
        return doc

    def pump(done, timeout):
        """Run the event loop until done(); returns (finished, worst gap between turns).

        `turns` keeps the gaps of the last call, newest last, so a caller can tell the turns that ran
        before the job finished (the worker computing) from the commit and finalize turns after it."""
        end = time.time() + timeout
        worst, last = 0.0, time.perf_counter()
        turns.clear()
        while time.time() < end and not done():
            app.processEvents()
            time.sleep(0.005)
            now = time.perf_counter()
            turns.append(now - last)
            worst = max(worst, now - last)
            last = now
        return done(), worst

    turns = []

    def in_thread(fn):
        box = {}

        def run():
            try:
                box["value"] = fn()
            except BaseException as exc:  # noqa: BLE001
                box["error"] = exc
            box["done"] = True
        threading.Thread(target=run, daemon=True).start()
        return box

    def attach(doc):
        from Gui.agent_session import start_live_agent_session
        from Gui.commands import session
        from foamcad.agent.session import SessionClient
        live = start_live_agent_session(session(doc))
        FoamApp.setActiveDocument(doc.Name)
        client = SessionClient(live.session_id)
        return live, client

    def request(live, request_id, **extra):
        from foamcad.agent.protocol import ApiRequest
        return ApiRequest(operation_id="CAD.BOOLEAN.CUT", params={"base": "Base", "tool": "Tool", "refine": True},
                          expected_revision=str(live.service.revision), request_id=request_id, **extra)

    try:
        from Gui.offload_host import host
        pump(lambda: False, float(os.environ.get("FOAMCAD_OFFLOAD_WARMUP", "6")))

        # -- wait=true: the caller blocks off the GUI thread -------------------------------
        doc = make_doc("AsyncMcpWait")
        live, client = attach(doc)
        undo = doc.UndoCount
        req = request(live, "gui-wait-1")
        box = in_thread(lambda: client.execute(req))
        _f, early = pump(lambda: False, 2.0)  # dialog creation and first-use imports
        finished, worst = pump(lambda: box.get("done"), 1800)
        response = box.get("value")
        biggest = sorted(turns, reverse=True)[:3]
        # the two longest turns are the commit and the finalize (observers, recorder); the rest is the wait
        computing = max(sorted(turns)[:-2] or [0.0])
        print("ASYNC longest turns %s; longest while computing %.3f s" % (
            ", ".join("%.3f" % t for t in biggest), computing), flush=True)
        print("ASYNC display: shown %s" % (host().shown,), flush=True)
        print("ASYNC wait=true response timings %s" % (response.timings if response else box), flush=True)
        check("wait=true returned the committed response", finished and response is not None
              and response.status == "COMMITTED" and response.ok)
        check("the revision moved and the Cut exists", response is not None
              and response.after_revision != response.before_revision and doc.getObject("Cut") is not None)
        print("ASYNC max loop gap in the first 2 s %.3f s, while waiting %.3f s" % (early, worst), flush=True)
        check("the GUI event loop stayed responsive while the worker computed (gap %.0f ms < 500 ms)" % (
            computing * 1000), computing < 0.5)
        check("the commit and finalize turns on the GUI thread are each under 2.5 s (%.2f, %.2f)" % (
            biggest[0], biggest[1]), biggest[0] < 2.5 and biggest[1] < 2.5)
        check("one undo step", doc.UndoCount == undo + 1)
        cut = doc.getObject("Cut")
        if cut is not None and not fixture:
            reference = doc.getObject("Base").Shape.cut(doc.getObject("Tool").Shape)
            check("matches the in-process cut (volume %.3f vs %.3f, faces %d vs %d)" % (
                cut.Shape.Volume, reference.Volume, len(cut.Shape.Faces), len(reference.Faces)),
                abs(cut.Shape.Volume - reference.Volume) <= 1e-6 * max(1.0, reference.Volume)
                and len(cut.Shape.Faces) == len(reference.Faces))
        box = in_thread(lambda: client.execute(req))  # not on this (GUI) thread: it would wait for itself
        pump(lambda: box.get("done"), 30)
        replay = box.get("value")
        check("the same request_id replays its receipt without a second job",
              replay is not None and replay.status == "COMMITTED" and replay.after_revision == response.after_revision)
        client.close()
        pump(lambda: False, 1.0)

        # -- wait=false + status ------------------------------------------------------------
        doc = make_doc("AsyncMcpPending")
        live, client = attach(doc)
        began = time.perf_counter()
        box = in_thread(lambda: client.execute(request(live, "gui-pending-1"), wait=False))
        pump(lambda: box.get("done"), 30)
        pending = box.get("value")
        check("wait=false answered PENDING at once (%.2f s)" % (time.perf_counter() - began),
              pending is not None and pending.status == "PENDING" and pending.artifacts)
        job_id = pending.artifacts[0]["payload"]["job_id"]
        box = in_thread(lambda: client.job_status(job_id=job_id))
        pump(lambda: box.get("done"), 30)
        state = box.get("value", {})
        check("job_status shows the job in a worker (%s)" % (state.get("job", {}).get("state"),),
              state.get("job", {}).get("state") in ("running", "queued") and not state.get("finalized"))
        # BUG-3076: a "queued" job is not in the offload service's list yet; wait until it is, then for it.
        def offload_job():
            return next((j for j in host().service_for(doc, live.facade).jobs() if j.job_id == job_id), None)
        pump(lambda: offload_job() is not None or live.service.job_status(job_id=job_id).get("finalized"), 120)
        job = offload_job()
        check("the job reached the offload service, or finished first (%s)" % (job is not None,),
              job is not None or live.service.job_status(job_id=job_id).get("finalized"))
        pump(lambda: (job.done.is_set() if job is not None else True), 1800)
        pump(lambda: live.service.job_status(job_id=job_id)["finalized"], 30)
        final = live.service.job_status(job_id=job_id)
        check("job_status ends finished/committed with the final response (%s)" % (
            final["job"]["outcome"],), final["job"]["outcome"] == "committed"
            and final.get("response", {}).get("status") == "COMMITTED")
        client.close()

        # -- retry from a second connection joins the running job ----------------------------
        doc = make_doc("AsyncMcpJoin")
        live, first = attach(doc)
        from foamcad.agent.session import SessionClient
        second = SessionClient(live.session_id)
        req = request(live, "gui-join-1")
        undo = doc.UndoCount
        lost = in_thread(lambda: first.execute(req))
        pump(lambda: False, 1.0)
        joined = in_thread(lambda: second.execute(req))
        pump(lambda: joined.get("done"), 1800)
        response = joined.get("value")
        check("retry of the same request_id joined the running job and got the commit",
              response is not None and response.status == "COMMITTED")
        pump(lambda: lost.get("done"), 30)
        check("the original caller also got its answer", lost.get("value") is not None
              and lost["value"].status == "COMMITTED")
        check("exactly one Cut and one undo step", doc.UndoCount == undo + 1 and doc.getObject("Cut") is not None
              and doc.getObject("Cut001") is None)
        first.close()
        second.close()

        # -- cancel_job ------------------------------------------------------------------------
        doc = make_doc("AsyncMcpCancel")
        live, client = attach(doc)
        head = str(live.service.revision)
        box = in_thread(lambda: client.execute(request(live, "gui-cancel-1")))
        pump(lambda: False, 1.5)
        status = live.service.job_status(request_id="gui-cancel-1")
        job_id = status["job"]["job_id"]
        pid = host().launcher.pids.get(job_id)
        other = SessionClient(live.session_id)
        began = time.perf_counter()
        cancel = in_thread(lambda: other.cancel_job(job_id=job_id))
        pump(lambda: box.get("done") and cancel.get("done"), 30)
        latency = time.perf_counter() - began
        response = box.get("value")
        print("ASYNC cancel latency %.3f s; cancel_job -> %s; response %s" % (
            latency, cancel.get("value", cancel.get("error")), response.to_dict() if response else box), flush=True)
        check("cancel_job ended the request with CANCELLATION_COMPLETE (%.2f s)" % latency, response is not None
              and response.errors and response.errors[0]["code"] == "CANCELLATION_COMPLETE" and latency < 5.0)
        check("nothing applied", doc.getObject("Cut") is None and str(live.service.revision) == head)
        pump(lambda: False, 0.3)
        alive = subprocess.run(["tasklist", "/FI", "PID eq %s" % pid, "/NH"], capture_output=True,
                               text=True).stdout if pid else ""
        check("no orphan worker process", not pid or str(pid) not in alive)
        client.close()
        other.close()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        from Gui.agent_session import stop_live_agent_session
        for doc in docs:
            try:
                stop_live_agent_session(doc.Name)
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("ASYNC MCP GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "async_mcp_gui_check"):
    sys.exit(main())
