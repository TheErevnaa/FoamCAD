# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2755 (High; lane report only): BIM panels have ifc_type and base fields (live).

Baseline fault (PLAN-023 L6-004): no ifc_type field on Project, Site, Building, Level, Grid, Section Plane; no base
field on Column, Space.
Acceptance (PLAN-024 wave 1, lane 1-F): ifc_type and base fields present.

Grid (BUG-4799) and Section Plane (BUG-4996) left the list: they have no IFC class, and the facade refuses one.

Each BIM ribbon button is clicked through input_pointer in an empty live document; ui_state reads the panel.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2755_bim_fields_p24_gui_check.py --json <path>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

CASES = [("Project", "FoamCAD_BimProject", ["ifc_type"]), ("Site", "FoamCAD_BimSite", ["ifc_type"]),
         ("Building", "FoamCAD_BimBuilding", ["ifc_type"]), ("Level", "FoamCAD_BimLevel", ["ifc_type"]),
         ("Column", "FoamCAD_BimColumn", ["base"]), ("Space", "FoamCAD_BimSpace", ["base"])]


def scenario(live, lane):
    for label, action, keys in CASES:
        L.keys_case(live, lane, label, action, keys)


L.run(scenario, "bug2755_bim_fields_p24_gui_check")
