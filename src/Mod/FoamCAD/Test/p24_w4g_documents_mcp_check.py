# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-G: the headless MCP document rows, through the real server (Server.dispatch).

    python Distribution/run_checks.py --no-units --filter p24_w4g_documents_mcp

BUG-2826  headless document_save saves (plain, to a path, by name); document_close/create/open are refused saying
          why and what to do instead.
BUG-2822  workflow_edit / workflow_suppress of an executed recipe name the branch document the server now works on.
BUG-2910  every path-taking tool and DOC.EXPORT.* refuse a relative path with the same words, writing nothing.
Run with FoamCADCmd. FOAMCAD_W4G_MODULE: another module tree to test (the base, for the failing-first run).
"""
import json
import os
import sys
import tempfile
from pathlib import Path

import FoamApp

MODULE = os.environ.get("FOAMCAD_W4G_MODULE") or str(Path(__file__).resolve().parents[1])
for _name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
    sys.modules.pop(_name)
sys.path.insert(0, MODULE)

RELATIVE = "a relative path is refused: give the full path"
fails = []


def check(label, ok, detail=""):
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, str(detail)[:400]), flush=True)
    ok or fails.append(label)


def server_on(work, name):
    doc = FoamApp.newDocument(name)
    doc.addObject("Part::Box", "Box")
    doc.recompute()
    doc.saveAs(str(work / (name + ".FCStd")))
    FoamApp.closeDocument(doc.Name)
    sys.argv = ["mcp_entry.py", "--document", str(work / (name + ".FCStd")), "--checkpoints", str(work / "cp")]
    from foamcad.agent import mcp
    server = mcp.Server(mcp._service_from_arguments())
    server.dispatch({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "w4g", "version": "1"}}})
    ident = [0]

    def call(tool, **arguments):
        ident[0] += 1
        reply = json.loads(json.dumps(server.dispatch({"jsonrpc": "2.0", "id": ident[0], "method": "tools/call",
                                                       "params": {"name": tool, "arguments": arguments}}),
                                      default=str))
        result = reply.get("result", {})
        return (not result.get("isError") and "error" not in reply), result.get("structuredContent", reply)
    return server, call


def text(value):
    return json.dumps(value, default=str)


def step(op, step_id, **params):
    from foamcad.agent.codec import encode
    return {"command_id": op, "schema_version": 1, "step_id": step_id, "params": encode(params)}


def mm(v):
    from foamcad.facade import Quantity
    return Quantity(float(v), "mm")


def documents(work):
    server, call = server_on(work, "W4GSave")
    doc = server.service.facade.document
    saved = str(work / "W4GSave.FCStd")
    before = os.path.getmtime(saved)
    ok, res = call("document_save")
    check("BUG-2826 headless document_save with no path saves the --document file", ok and res.get("saved")
          and os.path.getmtime(saved) >= before, res)
    target = str(work / "copy.foamcad")
    ok, res = call("document_save", path=target)
    check("BUG-2826 headless document_save to an absolute path writes it", ok and os.path.isfile(target)
          and res.get("file_path", "").lower() == target.lower(), res)
    ok, res = call("document_save", document=doc.Name)
    check("BUG-2826 headless document_save naming the document saves it", ok and res.get("saved"), res)
    ok, res = call("document_save", document="NoSuchDoc")
    check("BUG-2826 naming another document is refused as MISSING_REFERENCE naming the one held",
          not ok and "MISSING_REFERENCE" in text(res) and doc.Name in text(res), res)
    ok, res = call("document_close", document=doc.Name)
    check("BUG-2826 headless document_close is refused saying it cannot close its only document",
          not ok and "UNSUPPORTED_OPERATION" in text(res) and "cannot close" in text(res), res)
    ok, res = call("document_create", name="Other")
    check("BUG-2826 headless document_create is refused saying there is no window and what to do",
          not ok and "UNSUPPORTED_OPERATION" in text(res) and "no window" in text(res), res)
    ok, res = call("document_open", path=saved)
    check("BUG-2826 headless document_open is refused the same way",
          not ok and "UNSUPPORTED_OPERATION" in text(res) and "no window" in text(res), res)


def branches(work):
    server, call = server_on(work, "W4GBranch")
    first = server.service.facade.document.Name
    rev = call("workflow_state")[1]["revision"]
    steps = [step("CAD.PRIMITIVE.CREATE", "A", kind="box", name="A", length=mm(10), width=mm(10), height=mm(10)),
             step("CAD.PRIMITIVE.CREATE", "B", kind="box", name="B", length=mm(5), width=mm(5), height=mm(5))]
    ok, res = call("workflow_put", name="r", steps=steps, expected_revision=rev)
    ok2, run = call("workflow_run", name="r", expected_revision=rev)
    check("BUG-2822 setup: the recipe runs", ok and ok2 and run.get("ok"), {"put": res, "run": run})
    rev = call("workflow_state")[1]["revision"]
    ok, res = call("workflow_edit", name="r", steps=steps[:1] + [step("CAD.PRIMITIVE.CREATE", "B", kind="box",
                   name="B", length=mm(6), width=mm(6), height=mm(6))], expected_revision=rev)
    now = server.service.facade.document.Name
    check("BUG-2822 workflow_edit of an executed recipe names the branch document it now works on",
          ok and now != first and res.get("document") == now and res.get("previous_document") == first
          and "session_id" in res, {"reply": res, "first": first, "now": now})
    ok2, run = call("workflow_run", name="r", expected_revision=call("workflow_state")[1]["revision"])
    rev = call("workflow_state")[1]["revision"]
    before = server.service.facade.document.Name
    ok, res = call("workflow_suppress", name="r", step_id="B", expected_revision=rev)
    now = server.service.facade.document.Name
    check("BUG-2822 workflow_suppress of an executed recipe names the branch document",
          ok and res.get("document") == now and res.get("previous_document") == before and "session_id" in res,
          {"reply": res, "before": before, "now": now, "rerun": ok2})


def relative_paths(work):
    server, call = server_on(work, "W4GPaths")
    cwd = os.getcwd()
    os.chdir(work)
    try:
        refusals = {}
        rev = call("workflow_state")[1]["revision"]
        for op, suffix in (("DOC.EXPORT.STL", ".stl"), ("DOC.EXPORT.OBJ", ".obj"), ("DOC.EXPORT.STEP", ".step"),
                           ("DOC.EXPORT.BREP", ".brep")):
            name = "rel_" + op.rsplit(".", 1)[1].lower()
            ok, res = call("workflow_put", name=name, steps=[step(op, "e", path="rel_out" + suffix)],
                           expected_revision=rev)
            if ok:
                ok, res = call("workflow_run", name=name, expected_revision=rev)
                ok = ok and res.get("ok")
            refusals[op] = (ok, text(res))
            check(f"BUG-2910 {op} refuses a relative path", not ok and RELATIVE in text(res)
                  and not (work / ("rel_out" + suffix)).exists(), res)
        for tool, arguments in (("document_save", {"path": "rel.foamcad"}), ("document_open", {"path": "rel.foamcad"}),
                                ("view_capture", {"path": "rel.png", "camera": {"eye": [0, 0, 100],
                                                  "target": [0, 0, 0], "up": [0, 1, 0]}}),
                                ("workflow_export", {"directory": "rel_bundle"}),
                                ("workflow_open_bundle", {"directory": "rel_bundle"}),
                                ("geometry_export_step", {"directory": "rel_step"}),
                                ("model_rebuild", {"expected_revision": rev, "export": {"path": "rel_rebuild.stl"}})):
            ok, res = call(tool, **arguments)
            refusals[tool] = (ok, text(res))
            check(f"BUG-2910 {tool} refuses a relative path with the same words",
                  not ok and RELATIVE in text(res) and "INVALID_INPUT" in text(res), res)
        written = sorted(p.name for p in work.iterdir() if p.name.startswith("rel"))
        check("BUG-2910 nothing was written under the server's working folder", not written, written)
    finally:
        os.chdir(cwd)


def main():
    root = Path(tempfile.mkdtemp(prefix="w4g-mcp-"))
    for part in (documents, branches, relative_paths):
        work = root / part.__name__
        work.mkdir()
        try:
            part(work)
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            check(f"{part.__name__} completes without exception", False, exc)
    print("p24_w4g_documents_mcp: %d fail" % len(fails), flush=True)
    if fails:
        raise SystemExit(1)


main()
