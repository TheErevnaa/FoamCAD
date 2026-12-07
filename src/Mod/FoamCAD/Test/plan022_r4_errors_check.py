# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-022 R4: errors that name the failing feature, over the MCP server as an outside client calls it.

Drives the real server (Server.dispatch, no GUI) with six forced failures -- incompatible loft sections, a fillet
radius too large, a boolean with an empty result, a cut that removes the whole body, a parameter out of range and a
missing reference -- and checks that each failed step's ``error`` block names the right step and object with the
right code, that later steps are ``skipped``, that a stale ``expected_revision`` on workflow_run and workflow_put is
STALE_REVISION, and that document_inspect reports ``failed_checks`` and ``invalid_since``. Over every failing call
of the run: none lacks ``code`` and ``step_id``.

Run with FoamCADCmd (run_checks.py --filter plan022_r4_errors). Writes its record next to the evidence when
PLAN022_EVIDENCE names a directory.
"""
import json, os, sys, tempfile
from pathlib import Path

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
work = Path(tempfile.mkdtemp(prefix="p022r4-"))
doc = FoamApp.newDocument("P022R4")
blk = doc.addObject("Part::Box", "Blk")
rnd = doc.addObject("Part::Fillet", "Rnd")
rnd.Base = blk
rnd.Edges = [(1, 20.0, 20.0)]  # a radius twice the box: the recompute fails
cut = doc.addObject("Part::Cut", "AfterRnd")
cut.Base, cut.Tool = rnd, doc.addObject("Part::Cylinder", "Pin")
open_faces = Part.makeBox(10, 10, 10, FoamApp.Vector(40, 0, 0)).Faces[:-1]
doc.addObject("Part::Feature", "Leaky").Shape = Part.Solid(Part.Shell(open_faces))
doc.recompute()
doc.saveAs(str(work / "start.FCStd"))
FoamApp.closeDocument(doc.Name)
sys.argv = ["mcp_entry.py", "--document", str(work / "start.FCStd"), "--checkpoints", str(work / "cp")]

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.codec import OutputRef, encode  # noqa: E402
from foamcad.agent.step_errors import FIELDS  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402

server = mcp.Server(mcp._service_from_arguments())
fails, ident, failing_calls, record = [], [0], [], {"cases": {}}


def call(tool, **arguments):
    ident[0] += 1
    reply = json.loads(json.dumps(server.dispatch({"jsonrpc": "2.0", "id": ident[0], "method": "tools/call",
                                                   "params": {"name": tool, "arguments": arguments}}), default=str))
    result = reply.get("result", {})
    content = result.get("structuredContent", reply)
    if result.get("isError"):
        failing_calls.append({"tool": tool, "error": content.get("error"), "code": content.get("code")})
    elif isinstance(content, dict) and content.get("error"):
        failing_calls.append({"tool": tool, "error": content["error"], "code": content["error"].get("code")})
    return not result.get("isError"), content


def check(label, ok, detail=""):
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, json.dumps(detail, default=str)[:400]), flush=True)
    ok or fails.append(label)


def step(op, sid, **params):
    return {"command_id": op, "schema_version": 1, "step_id": sid, "params": encode(params)}


mm = lambda v: Quantity(float(v), "mm")  # noqa: E731


def box(name, l, w, h, pos=(0, 0, 0)):
    return step("CAD.PRIMITIVE.CREATE", name, kind="box", name=name, length=mm(l), width=mm(w), height=mm(h),
                position=[mm(v) for v in pos])


def sketch(name, z, points, closed=True):
    out = [step("CAD.SKETCH.CREATE", name, name=name, station={"axis": "Z", "offset": mm(z)})]
    count = len(points) if closed else len(points) - 1
    for i in range(count):
        a, b = points[i], points[(i + 1) % len(points)]
        out.append(step("CAD.SKETCH.GEOMETRY.CREATE", f"{name}_l{i}", sketch=OutputRef(name), geometry="line",
                        start=[mm(a[0]), mm(a[1])], end=[mm(b[0]), mm(b[1])]))
    return out


square = [(-10, -10), (10, -10), (10, 10), (-10, 10)]
CASES = {
    # case: (steps, failing step id, expected object, expected code)
    "loft_incompatible": (sketch("A", 0, square) + sketch("B", 30, square, closed=False)
                          + [step("CAD.LOFT", "loft", name="Lft", sections=[OutputRef("A"), OutputRef("B")],
                                  solid=True), box("Later", 5, 5, 5)],
                          "loft", "Lft", "LOFT_SECTIONS_INCOMPATIBLE"),
    "fillet_too_large": ([box("Cube", 10, 10, 10, (100, 0, 0)),
                          step("CAD.FILLET", "round", base=OutputRef("Cube"), radius=mm(20), edges=[1], name="Rnd2"),
                          box("Later", 5, 5, 5)], "round", "Rnd2", "FILLET_RADIUS_TOO_LARGE"),
    "boolean_empty": ([box("P", 10, 10, 10, (200, 0, 0)), box("Q", 10, 10, 10, (260, 0, 0)),
                       step("CAD.BOOLEAN.COMMON", "common", base=OutputRef("P"), tool=OutputRef("Q"), name="Cm"),
                       box("Later", 5, 5, 5)], "common", "Cm", "BOOLEAN_EMPTY_RESULT"),
    "cut_removes_body": ([box("S", 10, 10, 10, (300, 0, 0)), box("T", 30, 30, 30, (290, -10, -10)),
                          step("CAD.BOOLEAN.CUT", "cut", base=OutputRef("S"), tool=OutputRef("T"), name="Ct"),
                          box("Later", 5, 5, 5)], "cut", "Ct", "BOOLEAN_REMOVES_BODY"),
    "param_out_of_range": ([step("PARAM.REGISTER", "width", name="Width", value=mm(50), minimum=mm(10),
                                 maximum=mm(100)),
                            step("PARAM.SET", "too_wide", parameter="Width", value=mm(500)),
                            box("Later", 5, 5, 5)], "too_wide", "Width", "PARAM_OUT_OF_RANGE"),
    "missing_reference": ([box("U", 10, 10, 10, (400, 0, 0)),
                           step("CAD.BOOLEAN.FUSE", "fuse", base=OutputRef("U"), tool="Ghost", name="Fu"),
                           box("Later", 5, 5, 5)], "fuse", "Ghost", "MISSING_REFERENCE"),  # BUG-2790: the missing one
}

server.dispatch({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "p022r4", "version": "1"}}})

for case, (steps, failing, obj, code) in CASES.items():
    revision = call("workflow_state")[1]["revision"]
    ok, put = call("workflow_put", name=case, steps=steps, expected_revision=revision)
    if not ok:
        check(f"{case}: workflow_put accepts the recipe", False, put)
        continue
    ok, result = call("workflow_run", name=case, expected_revision=revision)
    # PLAN-024 BUG-2819: a run that failed at a step is ok=false and sets isError; its result still carries the steps
    rows = result.get("steps", []) if result.get("ok") is False and not ok else []
    bad = [s for s in rows if not s.get("committed") and s.get("status") != "skipped"]
    error = (bad[0].get("error") or {}) if bad else {}
    record["cases"][case] = {"error": error, "statuses": [(s.get("step_id"), s.get("status")) for s in rows],
                             "top_error": result.get("error")}
    check(f"{case}: the run fails at step {failing!r}", not ok and len(bad) == 1 and bad[0].get("step_id") == failing,
          [(s.get("step_id"), s.get("status")) for s in rows])
    check(f"{case}: error names step {failing!r}, object {obj!r}, code {code}",
          (error.get("step_id"), error.get("object"), error.get("code")) == (failing, obj, code), error)
    check(f"{case}: the error block has every field", tuple(error) == FIELDS, list(error))
    check(f"{case}: the result's top-level error is the step's", result.get("error") == error, result.get("error"))
    after = rows[rows.index(bad[0]) + 1:] if bad else []
    check(f"{case}: the steps after it are skipped", bool(after) and all(s.get("status") == "skipped" for s in after),
          [(s.get("step_id"), s.get("status")) for s in after])
    check(f"{case}: the legacy fields are kept", bad and {"error_code", "message", "status", "committed"} <= set(bad[0]),
          sorted(bad[0]) if bad else None)

# A refused tool call: stale revisions.
revision = call("workflow_state")[1]["revision"]
ok, stale = call("workflow_run", name="missing_reference", expected_revision="bogus")
check("workflow_run with a stale expected_revision is STALE_REVISION",
      not ok and stale.get("code") == "STALE_REVISION" and (stale.get("error") or {}).get("code") == "STALE_REVISION",
      stale)
ok, stale = call("workflow_put", name="again", steps=CASES["missing_reference"][0], expected_revision="bogus")
check("workflow_put with a stale expected_revision is STALE_REVISION",
      not ok and stale.get("code") == "STALE_REVISION" and stale.get("details", {}).get("current_revision") == revision,
      stale)
check("a refused call keeps code/message/retryable/details", not ok and {"code", "message", "retryable", "details"}
      <= set(stale), sorted(stale))
ok, bad_put = call("workflow_put", name="bad", expected_revision=revision,
                   steps=[box("V", 1, 1, 1), step("CAD.BOOLEAN.FUSE", "nope", base=OutputRef("V"),
                                                           tool=OutputRef("later"), name="X"),
                          box("later", 1, 1, 1)])
check("a recipe step workflow_put refuses is named by its step id",
      not ok and (bad_put.get("error") or {}).get("step_id") == "nope", bad_put)

# document_inspect: failed_checks and invalid_since.
ok, inspect = call("document_inspect")
objects = {o.get("id"): o for o in (inspect.get("objects") or [])} if ok else {}
record["inspect"] = {k: {f: v.get(f) for f in ("valid", "failed_checks", "invalid_since")} for k, v in objects.items()}
check("document_inspect: the failed fillet reports recompute_failed and is invalid since itself",
      "recompute_failed" in (objects.get("Rnd", {}).get("failed_checks") or [])
      and objects.get("Rnd", {}).get("invalid_since") == "Rnd", record["inspect"].get("Rnd"))
check("document_inspect: the cut built on it is invalid since the fillet",
      objects.get("AfterRnd", {}).get("invalid_since") == "Rnd", record["inspect"].get("AfterRnd"))
check("document_inspect: an open solid fails not_closed",
      "not_closed" in (objects.get("Leaky", {}).get("failed_checks") or []), record["inspect"].get("Leaky"))
check("document_inspect: a sound body has no failed checks and no invalid_since",
      objects.get("Blk", {}).get("failed_checks") == [] and objects.get("Blk", {}).get("invalid_since") is None,
      record["inspect"].get("Blk"))

# Over the whole failure set.
lacking = [c for c in failing_calls if not (c.get("error") or {}).get("code") or "step_id" not in (c.get("error") or {})]
check(f"no failing MCP call ({len(failing_calls)}) lacks code and step_id", failing_calls and not lacking, lacking)
step_failures = [c for c in failing_calls if c["tool"] == "workflow_run" and c.get("code") not in ("STALE_REVISION",)]
check("every failed recipe step names its step_id", all((c["error"] or {}).get("step_id") for c in step_failures),
      step_failures)
record["failing_calls"] = failing_calls
record["fails"] = fails
if os.environ.get("PLAN022_EVIDENCE"):
    Path(os.environ["PLAN022_EVIDENCE"], "r4_errors_record.json").write_text(json.dumps(record, indent=1, default=str))
print("plan022_r4_errors: %d fail" % len(fails), flush=True)
if fails:
    raise SystemExit(1)
