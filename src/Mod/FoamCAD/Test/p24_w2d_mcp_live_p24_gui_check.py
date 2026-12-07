# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 2-D, live: the MCP error contract against an attached FoamCAD window.

* BUG-2818 / BUG-2819: a refused session_execute names the parameter (error.parameters) and sets isError; a
  ROLLED_BACK one sets isError too.
* BUG-2975: a missing configuration is MISSING_REFERENCE over session_execute.
* BUG-2905: a request_id reused for another operation says which operation it was used for.
* BUG-2823 (D6): SEM.VALIDATE keeps the revision and adds no undo step.
* BUG-2902: model_rebuild with no values keeps the revision and adds no undo step.
* BUG-2906: a background job's outcome agrees with its command status.
* BUG-3007: a pending proposal reads stale once the model moved past its base revision (Confirm is never pressed).
* BUG-3003: document_open of a file that is not a FoamCAD document is INVALID_INPUT.
* BUG-2978: Register Several with a bare number says no parameter was registered and asks for the unit
  (GUI, driven with the MCP input tools).
* GUI vs MCP: the bare-number batch is refused by both routes for the same reason.

Run: python <gui_slot.py> <token> --runtime d --script Test/p24_w2d_mcp_live_p24_gui_check.py --json <path>
"""
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

BATCH_TEXT, BATCH_REGISTER, PARAM_DOCK = "FoamCADParamBatchText", "FoamCADParamBatchRegister", "FoamCADParameters"


def execute(live, op, request_id=None, **params):
    args = {"operation_id": op, "expected_revision": live.revision(), "params": live._encode(params)}
    if request_id:
        args["request_id"] = request_id
    return live.c.tool("session_execute", **args)


def scenario(live, lane):
    box = dict(kind="box", length=live.mm(10), width=live.mm(10), height=live.mm(10))
    ok, v = live.ex("CAD.PRIMITIVE.CREATE", name="BoxA", **box)
    lane.check(ok, "fixture BoxA over session_execute", v if not ok else "")
    ok, v = live.ex("CAD.PRIMITIVE.CREATE", name="Big", kind="box", length=live.mm(30), width=live.mm(30),
                    height=live.mm(30), position=[live.mm(-10), live.mm(-10), live.mm(-10)])
    lane.check(ok, "fixture Big over session_execute", v if not ok else "")

    # BUG-2818 / 2819: a refused parameter
    v, err = execute(live, "CAD.PRIMITIVE.CREATE", kind="box", name="Bad", length=live.mm(-10))
    block = (v.get("error") or {}) if isinstance(v, dict) else {}
    lane.check(err and "length" in (block.get("parameters") or []),
               "2818/2819 a refused session_execute sets isError and names 'length' in error.parameters",
               {"isError": err, "error": block})

    # BUG-2819 / 2975: a rolled-back command
    live.ex("PARAM.REGISTER", name="bl", value=live.mm(30))
    live.ex("PARAM.CONFIG.ADD", name="cA")
    v, err = execute(live, "PARAM.CONFIG.ACTIVATE", name="nosuch")
    block = (v.get("error") or {}) if isinstance(v, dict) else {}
    lane.check(err and v.get("status") in ("ROLLED_BACK", "FAILED") and block.get("code") == "MISSING_REFERENCE",
               "2819/2975 a rolled-back session_execute sets isError; a missing configuration is MISSING_REFERENCE",
               {"isError": err, "status": v.get("status"), "error": block})

    # BUG-2905: request_id reuse with another operation
    execute(live, "SEM.VALIDATE", request_id="p24d-reuse")
    v, err = execute(live, "SEM.REVIEW.LIST", request_id="p24d-reuse")
    text = str(v.get("message") or v.get("errors") or v)
    lane.check(err and "already used for SEM.VALIDATE" in text,
               "2905 a request_id reused for another operation names the operation it was used for", text[:300])

    # BUG-2823 (D6): a read keeps the revision and the undo stack
    before, undo = live.revision(), live.undo()
    v, err = execute(live, "SEM.VALIDATE")
    lane.check(not err and live.revision() == before and live.undo() == undo,
               "2823 SEM.VALIDATE keeps the revision and adds no undo step",
               {"isError": err, "before": before, "after": live.revision(), "undo": [undo, live.undo()]})

    # BUG-2902: model_rebuild with no values
    before, undo = live.revision(), live.undo()
    v, err = live.c.tool("model_rebuild", expected_revision=before)
    lane.check(not err and v.get("unchanged") is True and live.revision() == before and live.undo() == undo,
               "2902 model_rebuild with no values keeps the revision and adds no undo step",
               {"isError": err, "unchanged": v.get("unchanged"), "undo": [undo, live.undo()]})

    # BUG-2906: a background job's outcome agrees with the command status
    v, err = live.c.tool("session_execute", operation_id="CAD.BOOLEAN.CUT", expected_revision=live.revision(),
                         params=live._encode({"base": "BoxA", "tool": "Big", "name": "CutAll"}), wait=False,
                         request_id="p24d-job")
    job = None
    for _ in range(120):
        job, jerr = live.c.tool("session_job_status", request_id="p24d-job")
        if not jerr and job.get("finalized"):
            break
        time.sleep(0.5)
    reply = job or {}
    job = reply.get("job") or {}
    final = ((reply.get("response") or {}).get("status")) or job.get("command_status")
    expected = {"COMMITTED": "committed", "REQUIRES_REVIEW": "committed", "ROLLED_BACK": "command_refused",
                "FAILED": "command_refused", "PLANNED": "computed"}.get(str(final), None)
    lane.check(job.get("outcome") is not None and (expected is None or job.get("outcome") == expected),
               "2906 the job outcome agrees with the command status",
               {"submitted": {"isError": err, "status": v.get("status")}, "outcome": job.get("outcome"),
                "command_status": job.get("command_status"), "response_status": final,
                "finalized": reply.get("finalized")})

    # BUG-3007: a proposal goes stale when the model moves (never confirmed here)
    head = live.revision()
    proposal, err = live.c.tool("proposal_submit", operation_id="SEM.AUTO_GROUP", params={"target": "BoxA"},
                                expected_revision=head, rationale="p24 2-D stale check (do not confirm)")
    pid = proposal.get("proposal_id", "") if isinstance(proposal, dict) else ""
    lane.check(not err and proposal.get("status") == "pending", "3007 proposal_submit queues a pending proposal",
               proposal)
    ok, _ = live.ex("CAD.PRIMITIVE.CREATE", name="Mover", **box)
    status, serr = live.c.tool("proposal_status", proposal_id=pid)
    lane.check(ok and not serr and status.get("status") == "stale",
               "3007 after the model moved, proposal_status reports the proposal stale",
               {"status": status.get("status"), "reason": status.get("reason")})

    # BUG-3003: document_open of a file that is not a FoamCAD document
    bad = live.folder / "not-a-document.foamcad"
    bad.write_text("not a zip archive", encoding="utf-8")
    v, err = live.c.tool("document_open", path=str(bad), pid=os.getpid())
    lane.check(err and v.get("code") == "INVALID_INPUT", "3003 document_open of a wrong-type file is INVALID_INPUT",
               {"isError": err, "code": v.get("code"), "message": str(v.get("message"))[:200]})

    # BUG-2978: Register Several with a bare number (GUI, MCP input tools)
    live.esc_to_idle()
    out, oerr = live.open_tool("FoamCAD_ParamRegisterBatch")
    live.ptr(action="click", widget=BATCH_TEXT, wait_ms=400)
    live.keys("ctrl+a", wait_ms=200)
    live.typ("gw=40", wait_ms=300)
    live.shot("2978-typed")
    live.ptr(action="click", widget=BATCH_REGISTER, wait_ms=1500)

    def status_text(_doc):
        import FoamGui
        from PySide import QtWidgets
        dock = FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, PARAM_DOCK)
        label = getattr(dock, "_foamcad_status", None) if dock is not None else None
        return label.text() if label is not None else None

    text = None
    for _ in range(40):
        text = live.gui(status_text)
        if text and ("registered" in text.lower()):
            break
        time.sleep(0.25)
    live.shot("2978-status")
    lane.check(bool(text) and text.startswith("No parameter registered") and "with its unit" in text,
               "2978 a bare number: 'No parameter registered' with the unit hint",
               {"status": text, "open": str(out)[:200], "retries": getattr(live, "retries", [])})
    live.esc_to_idle()

    # GUI vs MCP for the same batch: the MCP route refuses the same bare number with the same reason
    v, err = execute(live, "PARAM.REGISTER.BATCH", parameters=[{"name": "gw", "value": 40.0}])
    message = str((v.get("error") or {}).get("message") or v.get("message"))
    lane.check(err and "bare number" in message and "bare number" in str(text),
               "2978 GUI and MCP refuse the same bare-number batch for the same reason",
               {"mcp": message[:200], "gui": text})


L.run(scenario, "p24_w2d_mcp_live")
