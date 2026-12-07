# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2757 (High): CFD region tool option keys (live).

Baseline fault (PLAN-023 L6-007, confirmed by V2): Rotating and Porous lack lengths, position, zone. Refinement lacks
up_axis. Overset lacks flow_axis, name, target_size, up_axis.
Acceptance (PLAN-024 wave 3, lane 3-G): the rotating, porous, refinement and overset panels have every key.

Fixtures and picks as PLAN-023 L6 (l6_recipes f_rotating, f_car). Each tool is opened by clicking its ribbon
control through input_pointer with the fixture selected; ui_state reads the panel.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2757_cfd_region_keys_p24_gui_check.py ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

CASES = [
    ("Rotating Region", "FoamCAD_RotatingRegion", ["Air", "Shaft.Face1"], ["lengths", "position", "zone"]),
    ("Porous Region", "FoamCAD_PorousRegion", ["Air", "Shaft.Face1"], ["lengths", "position", "zone"]),
    ("Refinement Volume", "FoamCAD_RefinementVolume", ["Car"], ["up_axis"]),
    ("Overset Volume", "FoamCAD_OversetRegion", ["Air", "Shaft"], ["flow_axis", "name", "target_size", "up_axis"]),
]


def scenario(live, lane):
    live.feature("Air", lambda P, V: P.makeBox(100, 100, 100, V(-50, -50, -50)))
    live.feature("Shaft", lambda P, V: P.makeCylinder(10, 30, V(5, 5, 0), V(0, 1, 0)))
    live.feature("Car", lambda P, V: P.makeBox(40, 20, 10, V(200, 0, 0)))
    for label, action, sel, keys in CASES:
        L.keys_case(live, lane, label, action, keys, select=sel)


L.run(scenario, "bug2757_cfd_region_keys_p24_gui_check")
