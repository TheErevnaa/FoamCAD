# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-H: workflow refusals over MCP attached to a live window (BUG-2820, BUG-2821, BUG-2904).

The attached route runs the recipe store on the window's owner thread (session.workflow_call), a different code path
from the headless server, so the same cases (p24_w4h_workflow_cases.py) are checked here too.
Run: python <gui_slot.py> <token> --runtime <lane> --script Test/p24_w4h_workflow_errors_gui_check.py --json ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
from p24_w4h_workflow_cases import cases  # noqa: E402


def scenario(live, lane):
    cases(live.c.tool, lambda label, ok, detail="": lane.check(ok, label, detail), live.folder, attached=True)


L.run(scenario, "p24_w4h_workflow_errors_gui")
