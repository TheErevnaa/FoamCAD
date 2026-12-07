# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2749 (High): the Camera panel has a control for every CAD.CAMERA.SET key (live).

Baseline fault (PLAN-023 L4-004, confirmed by V2): no field for up, focal_length, sensor_height, ortho_height, fit,
from or photo; all 7 work over MCP.
Acceptance (PLAN-024 wave 1, lane 1-I): the Camera panel previews and commits from any view, with every
CAD.CAMERA.SET key (the preview/commit half is bug2750_camera_panel_p24_gui_check).

The tool is opened by clicking its ribbon button through input_pointer; ui_state reads the panel. A key counts when a
panel control carries it (facade field name, objectName suffix or label), also inside a collapsed Advanced group.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2749_camera_keys_p24_gui_check.py --json <path>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

KEYS = ["up", "focal_length", "sensor_height", "ortho_height", "fit", "from", "photo"]


def scenario(live, lane):
    live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=live.mm(10), width=live.mm(10), height=live.mm(10))
    L.keys_case(live, lane, "Camera", "FoamCAD_Camera", KEYS)


L.run(scenario, "bug2749_camera_keys_p24_gui_check")
