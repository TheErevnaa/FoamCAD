# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2756 (High; lane report only, never independently verified): Domain tool keys (live).

Baseline fault (PLAN-023 L6-006): Enclosure Box/Cylinder/Sphere/Custom lack name (also subtract_obstacles on
Cylinder/Sphere, radius on Sphere). Detect Openings and Cap All lack tolerance, max_deviation, policy (Cap All also
leak_max_gap). Subtract Obstacle lacks name, region_name.
Acceptance (PLAN-024 wave 3, lane 3-G): the enclosure and domain tools have a control for every key.

Fixtures as PLAN-023 L6 (l6_recipes f_car, f_skin, f_subtract). Each tool is opened by clicking its ribbon control
through input_pointer with the fixture selected; ui_state reads the panel.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2756_domain_keys_p24_gui_check.py --json <path>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

CASES = [
    ("Enclosure Box", "FoamCAD_EnclosureBox", ["Car"], ["name"]),
    ("Enclosure Cylinder", "FoamCAD_EnclosureCylinder", ["Car"], ["name", "subtract_obstacles"]),
    ("Enclosure Sphere", "FoamCAD_EnclosureSphere", ["Car"], ["name", "subtract_obstacles", "radius"]),
    ("Enclosure Custom", "FoamCAD_EnclosureCustom", ["Domain", "Ob1"], ["name"]),
    ("Detect Openings", "FoamCAD_DetectOpenings", ["Skin"], ["tolerance", "max_deviation", "policy"]),
    ("Cap All Openings", "FoamCAD_CapAllOpenings", ["Skin"], ["tolerance", "max_deviation", "policy", "leak_max_gap"]),
    ("Subtract Obstacle", "FoamCAD_SubtractObstacle", ["Domain", "Ob1"], ["name", "region_name"]),
]


def scenario(live, lane):
    live.feature("Car", lambda P, V: P.makeBox(40, 20, 10))
    live.feature("Skin", lambda P, V: P.makeCylinder(5, 40, V(0, 0, 0), V(0, 0, 1)).Faces[0])
    live.feature("Domain", lambda P, V: P.makeBox(100, 50, 50, V(100, 0, 0)))
    live.feature("Ob1", lambda P, V: P.makeBox(10, 10, 10, V(120, 20, 20)))
    for label, action, sel, keys in CASES:
        L.keys_case(live, lane, label, action, keys, select=sel)


L.run(scenario, "bug2756_domain_keys_p24_gui_check")
