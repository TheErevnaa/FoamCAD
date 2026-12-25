# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 lane a3: what an agent is told, and what its recipe keeps, while a region review is open (headless).

BUG-4767: steps that end as REQUIRES_REVIEW are committed, so the recorded recipe holds them too.
BUG-4768: param_slider on an attached session answers a landed change as accepted, as the headless one does.
BUG-4801: document_inspect on an attached session keeps the code of a refusal (BUSY_DOCUMENT while a file opens).
BUG-4802: a too large round made with Pull gets FILLET_RADIUS_TOO_LARGE, as CAD.FILLET does.
Run: python Distribution/run_checks.py --only bug4767_agent_review_steps_check.py
"""
import os
import sys
import tempfile
import traceback
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

NAME = "bug4767_agent_review_steps_check"
lane = J.Lane(NAME)


def service(name):
    import FoamApp
    from foamcad.agent import session as SS
    from foamcad.agent.discovery import register_families
    from foamcad.capability import CapabilityRegistry
    from foamcad.facade import Facade
    from foamcad.revision import RevisionGraph
    from foamcad.semantic import RegionTable

    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(root_actor="agent"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    svc = SS.SessionService(facade, session_id="a3-" + uuid.uuid4().hex[:8], owner_mode="live_gui",
                            checkpoints_dir=os.path.join(tempfile.mkdtemp(prefix="p37-a3-"), "checkpoints"))
    svc.set_owner_dispatcher(lambda fn: fn())
    return doc, facade, svc


def review_and_slider():
    from foamcad.agent import tool_hooks
    from foamcad.agent.protocol import ApiRequest
    from foamcad.facade import Quantity

    doc, facade, svc = service("Review")
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def ex(op, **params):
        return svc.execute_command(ApiRequest(operation_id=op, params=params, expected_revision=str(facade.head),
                                              request_id=uuid.uuid4().hex))

    def box(name, length):
        return ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(length), width=mm(5), height=mm(5))

    def slide(label, value, **more):
        context = (tool_hooks.LiveContext(svc) if label == "attached" else tool_hooks.HeadlessContext(facade))
        try:
            answer = tool_hooks.run(context, "param_slider", {"action": "set", "values": {"len": value}, **more})
        except Exception as exc:  # noqa: BLE001 - the refusal is what is checked
            answer = {"refused": repr(exc)[:200]}
        return answer, doc.getObject("B1").Length.Value

    try:
        replies = [box("B1", 5),
                   ex("PARAM.REGISTER", name="Len", value=mm(5), minimum=mm(1), maximum=mm(50)),
                   ex("PARAM.BIND.PROPERTY", parameter="len", object="B1", property="Length")]
        lane.check(all(r.status == "COMMITTED" for r in replies), "the fixture commits", [r.status for r in replies])
        for label, value in (("attached", 7), ("headless", 8)):
            answer, length = slide(label, value)
            lane.check(answer.get("accepted") and length == value, "no review, %s: accepted, length %s" % (label, value),
                       (answer, length))
        # a slot cuts the named inlet in two: a critical name on several faces needs review from here on
        replies = [box("N1", 4), ex("SEM.SURFACE.CREATE", name="inlet", role="inlet", members=["N1.Face6"]),
                   ex("CAD.PRIMITIVE.CREATE", kind="box", name="S1", length=mm(6), width=mm(1), height=mm(2),
                      position=[mm(-1), mm(2), mm(4)]),
                   ex("DIRECT.COMBINE.SUBTRACT", base="N1", tool="S1")]
        replies += [box("C%d" % n, 5 + n) for n in range(6)]
        replies.append(ex("CAD.DELETE", objects=["C2"]))
        moved = [r for r in replies if r.before_revision != r.after_revision]
        states = [r.status for r in replies]
        lane.check(states.count("REQUIRES_REVIEW") >= 4 and len(moved) == len(replies),
                   "with the review open the steps land and ask for review", states)
        lane.check(not any("not recorded" in w for r in replies for w in r.warnings), "no step says it was not recorded")
        recipes = svc.workflow.state()["recipes"]
        recorded = [s["command_id"] for r in recipes.values() for s in r["steps"]]
        lane.check(recorded.count("CAD.PRIMITIVE.CREATE") == 9 and recorded.count("CAD.DELETE") == 1
                   and recorded.count("DIRECT.COMBINE.SUBTRACT") == 1
                   and recorded.count("SEM.SURFACE.CREATE") == 1, "BUG-4767: the recipe holds every landed step", recorded)
        runs = [o for r in recipes.values() for o in r["runs"][-1]["steps"]]
        lane.check("REQUIRES_REVIEW" in [o["status"] for o in runs], "BUG-4767: the recipe says which asked for review",
                   [o["status"] for o in runs])
        for label, value in (("headless", 9), ("attached", 11)):
            answer, length = slide(label, value)
            lane.check(answer.get("accepted") and length == value,
                       "BUG-4768: review open, %s: accepted, length %s" % (label, value), (answer, length))
        before = str(facade.head)
        answer, length = slide("attached", 400, snap=False)
        lane.check(not answer.get("accepted") and length == 11 and str(facade.head) == before,
                   "BUG-4768: a real refusal is still one", (answer, length))
        camera = ex("CAD.CAMERA.SET", name="Cam", eye=[100, 100, 100], target=[0, 0, 0])
        scene = ex("CAD.SCENE.SET", shadows=False)
        # the view and scene tools read `response.ok` (session.py): these steps touch no region, so they ask for no review
        lane.check(camera.ok and scene.ok, "a camera and a scene step commit with the review open",
                   [(r.status, (r.message or "")[:120]) for r in (camera, scene)])

        box("R1", 6), box("R2", 6)
        for op, params in (("CAD.FILLET", {"radius": mm(40)}), ("DIRECT.PULL.EDGE_ROUND", {"distance": mm(40)})):
            body = "R1" if op == "CAD.FILLET" else "R2"
            reply = ex(op, base=body, edges=[1], **params).to_dict()
            lane.check((reply.get("error") or {}).get("code") == "FILLET_RADIUS_TOO_LARGE",
                       "BUG-4802: %s 40 mm: FILLET_RADIUS_TOO_LARGE" % op, reply.get("error"))
    finally:
        svc.close()


def refused_inspect():
    from foamcad.agent import mcp, session as SS
    from foamcad.agent.workflow import WorkflowService

    _doc, _facade, svc = service("Busy")
    _other, relay, relay_service = service("Relay")
    pipe = SS.SessionServer(svc)
    pipe.start()
    server = mcp.Server(WorkflowService(relay, None))
    numbers = iter(range(1, 100))

    def rpc(method, params):
        return server.dispatch({"jsonrpc": "2.0", "id": next(numbers), "method": method, "params": params})

    def tool(name, **arguments):
        result = rpc("tools/call", {"name": name, "arguments": arguments}).get("result", {})
        return result.get("isError"), result.get("structuredContent") or {}

    def busy():
        raise SS.CadApiError(SS.ErrorCode.BUSY_DOCUMENT, "still opening")

    try:
        rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                           "clientInfo": {"name": "check", "version": "0"}})
        failed, attached = tool("session_attach", session_id=svc.session_id, pid=os.getpid())  # other windows may be open
        lane.check(not failed, "the server attaches", attached)
        lane.check(not tool("document_inspect")[0], "document_inspect answers on a ready document")
        svc._refuse_if_restoring = busy  # what the service does while the document is still opening
        for name in ("document_inspect", "workflow_state"):
            failed, value = tool(name)
            lane.check(failed and value.get("code") == "BUSY_DOCUMENT" and value.get("retryable") is True,
                       "BUG-4801: %s while a file opens: BUSY_DOCUMENT, retryable" % name, value)
        del svc._refuse_if_restoring
        lane.check(not tool("document_inspect")[0], "document_inspect answers again afterwards")
    finally:
        try:
            server.detach()
        except Exception:  # noqa: BLE001
            pass
        pipe.stop()
        svc.close()
        relay_service.close()


def main():
    for part in (review_and_slider, refused_inspect):
        try:
            part()
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            lane.check(False, "%s ran to its end" % part.__name__, exc)
    return lane.finish(os.environ.get("P24_CHECK_EVIDENCE"))


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
