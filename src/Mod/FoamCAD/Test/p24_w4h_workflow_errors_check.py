# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-H: workflow refusals over a headless stdio MCP server (BUG-2820, BUG-2821, BUG-2904).

The cases are in p24_w4h_workflow_cases.py; p24_w4h_workflow_errors_gui_check.py runs the same cases attached to a
live window. Run with FoamCADCmd (run_checks.py --filter p24_w4h_workflow_errors). Writes
p24_w4h_workflow_errors_record.json into P24_CHECK_EVIDENCE when that names a directory.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402
from p24_w4h_workflow_cases import cases  # noqa: E402

work = Path(tempfile.mkdtemp(prefix="p24w4h-"))
fails, record = [], {"checks": []}


def check(label, ok, detail=""):
    ok = bool(ok)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, json.dumps(detail, default=str)[:500]), flush=True)
    record["checks"].append({"label": label, "ok": ok, "detail": json.dumps(detail, default=str)[:2000]})
    ok or fails.append(label)


c = J.Client(work / "server")
try:
    cases(c.tool, check, work, attached=False)
finally:
    c.close()

record["fails"] = fails
if os.environ.get("P24_CHECK_EVIDENCE"):
    Path(os.environ["P24_CHECK_EVIDENCE"], "p24_w4h_workflow_errors_record.json").write_text(
        json.dumps(record, indent=1, default=str), encoding="utf-8")
shutil.rmtree(work, ignore_errors=True)
print("p24_w4h_workflow_errors: %d fail" % len(fails), flush=True)
if fails:
    raise SystemExit(1)
