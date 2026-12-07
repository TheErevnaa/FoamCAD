# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2300: view_capture over the MCP server with no GUI, end to end.

The headless branch of view_capture (an exact `camera`, no live session) called a method the workflow service does
not have ("'WorkflowService' object has no attribute 'execute_command'"), so every headless capture failed; the
camera checks called the facade directly and missed it. This drives the real server (Server.dispatch): an inline
orthographic camera of plain numbers, an int fov, and a stored CAD.CAMERA.SET step with an int fov replayed through
workflow_put + execution.  Run with FoamCADCmd (run_checks.py --filter bug2300_mcp_headless_capture).
"""
import json, os, shutil, struct, sys, tempfile
from pathlib import Path

import FoamApp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
work = Path(tempfile.mkdtemp(prefix="b2300-"))
doc = FoamApp.newDocument("B2300")
box = doc.addObject("Part::Box", "Box")
doc.recompute()
doc.saveAs(str(work / "box.FCStd"))
FoamApp.closeDocument(doc.Name)
sys.argv = ["mcp_entry.py", "--document", str(work / "box.FCStd"), "--checkpoints", str(work / "cp")]
from foamcad.agent import mcp
server = mcp.Server(mcp._service_from_arguments())
fails = []; ident = [0]
def call(tool, **a):
    ident[0] += 1
    r = json.loads(json.dumps(server.dispatch({"jsonrpc": "2.0", "id": ident[0], "method": "tools/call",
                                               "params": {"name": tool, "arguments": a}}), default=str))
    res = r.get("result", {})
    return (not res.get("isError") and "error" not in r), res.get("structuredContent", r)
def check(label, ok, detail=""):
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, str(detail)[:300]), flush=True)
    ok or fails.append(label)
server.dispatch({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-06-18",
                 "capabilities": {}, "clientInfo": {"name": "b2300", "version": "1"}}})
png = str(work / "inline.png")
ok, res = call("view_capture", path=png, camera={"eye": [0, 0, 500], "target": [0, 0, 0], "up": [0, 1, 0],
               "projection": "orthographic", "ortho_height": 150, "width": 400, "height": 300}, scale_bar=25)
check("view_capture over MCP with an inline camera of plain numbers (int ortho_height, int scale_bar), no GUI",
      ok and os.path.isfile(png), res)
if os.path.isfile(png):
    data = open(png, "rb").read(); w, h = struct.unpack(">II", data[16:24])
    check("the PNG is the camera's 400 x 300", (w, h) == (400, 300), (w, h))
ok, res = call("view_capture", path=str(work / "persp.png"), camera={"eye": [300, -400, 200], "target": [0, 0, 0],
               "fov": 40})
check("view_capture over MCP with an int fov", ok and os.path.isfile(work / "persp.png"), res)
rev = call("workflow_state")[1]["revision"]
ok, put = call("workflow_put", name="cam", expected_revision=rev, steps=[{"command_id": "CAD.CAMERA.SET",
               "schema_version": 1, "step_id": "s0", "params": {"name": "Old", "eye": [300, -400, 200],
               "target": [0, 0, 0], "fov": 40}}])
check("workflow_put accepts a stored CAD.CAMERA.SET step with an int fov", ok, put)
ok, b = call("execution_begin", name="cam", expected_revision=rev)
ok2, receipt = call("execution_step", request_id="b2300-1", expected_revision=rev)
steps = ((receipt.get("result") or {}).get("steps") or [{}]) if ok2 else [{}]
check("the workflow step replays through execution and commits", ok and ok2 and steps[0].get("status") == "COMMITTED",
      receipt)
print("bug2300_mcp_headless_capture: %d fail" % len(fails), flush=True)
if fails:
    raise SystemExit(1)
