# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-D, BUG-2777 (PLAN-023 L3-013): every Surface, Repair and Regions key has a control (live).

Each tool is opened by clicking its ribbon control with the fixture selected, and ui_state must show a panel field
for every key the lane gave a control (cases, fixtures and test set-up in w3d_live.py).
Run: python <gui_slot.py> <token> --runtime a --script Test/bug2777_surface_repair_regions_keys_p24_gui_check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402
import w3d_live as W  # noqa: E402

L.run(W.scenario, "bug2777_surface_repair_regions_keys_p24_gui_check")
