# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-A, BUG-2762 (PLAN-023 L1-005) and the Fill / Imprint half of BUG-2759: every Direct tool key has a
control (live).

Baseline fault: Pull, Move Face and Replace have no field for maintain_relations / relations; Fill has none for
intent, name, seed; Imprint none for name, tool_face; Fill Holes, Fill Round and Patch Loop run at once with no panel.
Each tool is opened by clicking its ribbon control with the fixture selected, and ui_state must show a panel field for
every key (cases and fixtures in w3a_live.py; keys set from picks and MCP-only keys: W3/A/coverage.csv).
Run: python <gui_slot.py> p24-w3-a --runtime g --script Test/bug2762_direct_keys_p24_gui_check.py --json <out.json>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
import w3a_live as W  # noqa: E402

L.run(W.keys_scenario, "bug2762_direct_keys_p24_gui_check")
