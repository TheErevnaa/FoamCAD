# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 2-D: the MCP protocol and error contract, over stdio as an outside client calls it.

Rows: BUG-2817 (schema errors name the argument and type; array items checked), BUG-2818 (parameters/inputs
filled), BUG-2819 (failures set isError), BUG-2823 / BUG-2901 (reads keep the revision; the journal marks each
entry's effect), BUG-2902 (model_rebuild with no values is no revision), BUG-2905 / BUG-2975 / BUG-2863 (one code
per condition), BUG-2907 (capability counts add up), BUG-2908 (a second server answers with a JSON-RPC error),
BUG-2909 (expected_version in the workflow schemas), BUG-2916 (document_inspect with an empty shape), BUG-2957
(saved selection refuses missing members).

Run with FoamCADCmd (run_checks.py --filter p24_w2d_mcp_protocol). Writes p24_w2d_mcp_protocol_record.json into
P24D_EVIDENCE when that names a directory.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="p24w2d-"))
fails, record = [], {"checks": []}


def check(label, ok, detail=""):
    ok = bool(ok)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, json.dumps(detail, default=str)[:500]), flush=True)
    record["checks"].append({"label": label, "ok": ok, "detail": json.dumps(detail, default=str)[:2000]})
    ok or fails.append(label)


def run(c, op, step_id="S1", **params):
    name = "t_" + op.replace(".", "_") + "_" + step_id
    put, bad = c.tool("workflow_put", name=name, steps=[J.step(op, step_id, **params)], expected_revision=c.revision())
    if bad:
        return put, bad
    return c.tool("workflow_run", name=name, expected_revision=c.revision())


def history(c):
    return c.tool("workflow_state")[0].get("history", [])


c = J.Client(work / "a")
try:
    # -- BUG-2817: schema errors -------------------------------------------------------------------------------
    reply = c.rpc("tools/call", {"name": "geometry_export_step", "arguments": {"directory": str(work / "x"),
                                                                                "objects": [1]}})
    err = reply.get("error") or {}
    check("2817 objects=[1] is -32602 naming objects[0] and string",
          err.get("code") == -32602 and "objects[0]" in err.get("message", "") and "string" in err.get("message", "")
          and (err.get("data") or {}).get("parameter") == "objects[0]", err)
    err = c.rpc("tools/call", {"name": "workflow_put", "arguments": {"name": 5, "steps": [],
                                                                      "expected_revision": "x"}}).get("error") or {}
    check("2817 a wrong type names the argument and the expected type",
          "'name'" in err.get("message", "") and "must be string, not integer" in err.get("message", ""), err)
    err = c.rpc("tools/call", {"name": "workflow_put", "arguments": {"name": "a", "steps": [],
                                                                      "expected_revision": "x",
                                                                      "bogus": 1}}).get("error") or {}
    check("2817 an unknown argument is named", "'bogus'" in err.get("message", ""), err)
    err = c.rpc("tools/call", {"name": "session_attach", "arguments": {}}).get("error") or {}
    check("2817 a missing argument is named with its type", "missing required argument" in err.get("message", "")
          and (err.get("data") or {}).get("parameter"), err)

    # -- base model ----------------------------------------------------------------------------------------------
    out, bad = run(c, "CAD.PRIMITIVE.CREATE", kind="box", name="BoxA", length=J.mm(10), width=J.mm(10),
                   height=J.mm(10))
    check("base box commits", not bad and out.get("ok"), out)

    # -- BUG-2818: parameters and inputs ---------------------------------------------------------------------------
    value, bad = c.tool("geometry_export_step", directory=str(work / "x"), objects=["Nope"])
    block = value.get("error") or {}
    check("2818 a refused tool call names objects and the missing input",
          bad and "objects" in block.get("parameters", []) and block.get("inputs") == ["Nope"], block)
    value, bad = c.tool("workflow_run", name="t_CAD_PRIMITIVE_CREATE_S1", expected_revision="rev_stale")
    block = value.get("error") or {}
    check("2818 a stale workflow_run names expected_revision",
          bad and value.get("code") == "STALE_REVISION" and "expected_revision" in block.get("parameters", []), value)

    # -- BUG-2819: isError (a recipe refused at put time is isError too) ---------------------------------------------
    out, bad = run(c, "CAD.PRIMITIVE.CREATE", kind="box", name="BoxB", length=J.mm(-10))
    check("2819 a refused recipe step sets isError", bad and (out.get("error") or {}).get("code") == "INVALID_INPUT",
          out.get("error"))
    value, bad = c.tool("query", query_id="QUERY.NOPE")
    check("2819 a REFUSED query sets isError", bad and value.get("status") == "REFUSED", value)
    value, bad = c.tool("query", query_id="QUERY.DOCUMENT_INVENTORY")
    check("2819 an answered query keeps isError false", not bad, value.get("status"))

    # -- BUG-2823 / D6: reads keep the revision ------------------------------------------------------------------
    reads = (("SEM.VALIDATE", {}), ("SEM.REVIEW.LIST", {}), ("SEM.SUGGEST_NAMES", {"target": "BoxA"}),
             ("PREP.ANALYZE", {"target": "BoxA"}), ("CFD.DETECT_OPENINGS", {"walls": ["BoxA"]}),
             ("PARAM.COMPARE", {}))
    for op, params in reads:
        before = c.revision()
        n0 = len(history(c))
        out, bad = run(c, op, **params)
        entries = history(c)[n0:]
        effects = [(e.get("command_id"), e.get("status"), e.get("effect")) for e in entries]
        if bad:
            check(f"2823 {op} runs", False, out.get("error") or out)
            continue
        check(f"2823 {op} keeps the revision; its journal entry is read_only",
              c.revision() == before and entries and entries[-1].get("effect") == "read_only",
              {"before": before, "after": c.revision(), "entries": effects})

    # -- BUG-2902: model_rebuild with no values --------------------------------------------------------------------
    before = c.revision()
    value, bad = c.tool("model_rebuild", expected_revision=before)
    check("2902 model_rebuild with no values is no new revision", not bad and value.get("unchanged") is True
          and c.revision() == before, {k: value.get(k) for k in ("unchanged", "committed", "new_revision", "error")})

    # -- BUG-2975 / 2863: codes ------------------------------------------------------------------------------------
    run(c, "PARAM.REGISTER", name="bl", value=J.mm(30))
    run(c, "PARAM.CONFIG.ADD", name="cA")
    before = c.revision()
    n0 = len(history(c))
    out, bad = run(c, "PARAM.CONFIG.ACTIVATE", name="nosuch")
    check("2975 activating a missing configuration is MISSING_REFERENCE",
          bad and (out.get("error") or {}).get("code") == "MISSING_REFERENCE", out.get("error"))
    check("2819 a failed recipe run (ok=false) sets isError", bad and out.get("ok") is False, out.get("ok"))
    entries = history(c)[n0:]
    check("2901 the failed step stays journaled, marked refused; revision kept",
          entries and entries[-1].get("effect") == "refused" and c.revision() == before,
          [(e.get("command_id"), e.get("status"), e.get("effect")) for e in entries])
    out, bad = run(c, "PARAM.CONFIG.ADD", step_id="S2", name="cA")
    check("2975 a duplicate configuration name is INVALID_INPUT",
          bad and (out.get("error") or {}).get("code") == "INVALID_INPUT", out.get("error"))

    # -- BUG-2957: saved selection members ------------------------------------------------------------------------
    before = c.revision()
    out, bad = run(c, "SEM.SELECTION.SAVE", name="sel1", members=["NoSuchBody.Face1", "BoxA.Face99"])
    check("2957 a selection of missing members is refused (MISSING_REFERENCE), revision kept",
          bad and (out.get("error") or {}).get("code") == "MISSING_REFERENCE" and c.revision() == before,
          out.get("error"))
    out, bad = run(c, "SEM.SELECTION.SAVE", step_id="S2", name="sel2", members=["BoxA.Face1"])
    check("2957 a selection of real members commits", not bad and out.get("ok"), out.get("error"))

    # -- BUG-2907: capability counts -------------------------------------------------------------------------------
    cap = c.tool("capabilities")[0]
    ops, summary = cap.get("operations", []), cap.get("summary", {})
    resources = c.rpc("resources/list", {})["result"]["resources"]
    available = sum(1 for o in ops if o.get("available", True))
    check("2907 total = available + unavailable, and uncertified_total counts every row",
          summary.get("total") == len(ops) == summary.get("available", 0) + summary.get("unavailable", -1)
          and summary.get("uncertified_total") == sum(1 for o in ops if not o.get("certified", True)),
          {"ops": len(ops), "summary": {k: v for k, v in summary.items() if k != "scope"}, "resources": len(resources)})
    check("2907 resources/list holds one resource per available operation", len(resources) == available,
          {"resources": len(resources), "available": available})

    # -- BUG-2905: one code per condition --------------------------------------------------------------------------
    value, bad = c.tool("execution_begin", name="t_CAD_PRIMITIVE_CREATE_S1", expected_revision="rev_stale")
    check("2905 execution_begin with a stale revision is STALE_REVISION", bad and value.get("code") == "STALE_REVISION",
          value)
    codes = {}
    for tool, args in (("session_execute", {"operation_id": "CAD.MEASURE", "expected_revision": "x"}),
                       ("session_job_status", {"job_id": "x"}), ("proposal_status", {})):
        value, bad = c.tool(tool, **args)
        codes[tool] = value.get("code") if bad else "ok"
    check("2905 'no live session' is one code (UNSUPPORTED_OPERATION)",
          set(codes.values()) == {"UNSUPPORTED_OPERATION"}, codes)

    # -- BUG-2909: expected_version ---------------------------------------------------------------------------------
    tools = {t["name"]: t for t in c.rpc("tools/list", {})["result"]["tools"]}
    missing = [n for n in ("workflow_put", "workflow_edit", "workflow_suppress")
               if "expected_version" not in tools[n]["inputSchema"]["properties"]]
    check("2909 workflow_put/edit/suppress publish expected_version", not missing, missing)
    value, bad = c.tool("workflow_put", name="t_version", expected_revision=c.revision(), expected_version=-1,
                        steps=[J.step("CAD.PRIMITIVE.CREATE", "V1", kind="box", name="BoxV", length=J.mm(5),
                                      width=J.mm(5), height=J.mm(5))])
    check("2909 a stale expected_version is STALE_REVISION", bad and value.get("code") == "STALE_REVISION", value)

    # -- BUG-2908: second server ------------------------------------------------------------------------------------
    try:
        second = J.Client(work / "a", reply_timeout=60)
    except AssertionError as exc:  # no reply at all: the refused server exited without a JSON-RPC error
        check("2908 a second server on the same checkpoints answers initialize with a JSON-RPC error", False, str(exc))
    else:
        try:
            first_reply = second.transcript[0]["response"] if second.transcript else {}
            err = first_reply.get("error") or {}
            check("2908 a second server on the same checkpoints answers initialize with a JSON-RPC error",
                  err.get("code") == -32000 and (err.get("data") or {}).get("reason") == "host_locked"
                  and "checkpoint" in err.get("message", ""), first_reply)
        finally:
            second.close()
        check("2908 the refused server exits 1", second.process.returncode == 1, second.process.returncode)
finally:
    c.close()

# -- BUG-2916: document_inspect with an empty shape ------------------------------------------------------------------
doc = FoamApp.newDocument("P24W2D")
doc.addObject("Part::Box", "Blk")
doc.addObject("Part::Feature", "Empty").Shape = Part.makeCompound([])  # not null, no geometry: its box is +/-inf
doc.recompute()
start = work / "empty.FCStd"
doc.saveAs(str(start))
FoamApp.closeDocument(doc.Name)
c = J.Client(work / "b", extra_args=("--document", str(start)))
try:
    value, bad = c.tool("document_inspect")
    objects = {o.get("id"): o for o in (value.get("objects") or [])} if not bad else {}
    empty = objects.get("Empty", {})
    check("2916 document_inspect succeeds with an empty shape and reports no box for it",
          not bad and "Blk" in objects and "Empty" in objects and (empty.get("geometry") or {}).get("bbox") is None,
          value if bad else {"Empty": empty.get("geometry")})
finally:
    c.close()

record["fails"] = fails
if os.environ.get("P24D_EVIDENCE"):
    Path(os.environ["P24D_EVIDENCE"], "p24_w2d_mcp_protocol_record.json").write_text(
        json.dumps(record, indent=1, default=str), encoding="utf-8")
shutil.rmtree(work, ignore_errors=True)
print("p24_w2d_mcp_protocol: %d fail" % len(fails), flush=True)
if fails:
    raise SystemExit(1)
