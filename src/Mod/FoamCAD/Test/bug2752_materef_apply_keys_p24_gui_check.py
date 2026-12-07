# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2752 (High): Apply Mate References exposes every MATEREF.APPLY key in the GUI (live).

Baseline fault (PLAN-023 L5-012): no GUI way to set names, others, targets or all_matches;
Gui/commands_assembly_matereg.py sends only assembly and target (the button commits at once, no panel).
Acceptance (PLAN-024 wave 2, lane 2-E): Apply Mate References works from the GUI with every key.

The component LB is selected, the button clicked through input_pointer, and ui_state reads the panel.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2752_materef_apply_keys_p24_gui_check.py ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

KEYS = ["names", "others", "targets", "all_matches"]


def scenario(live, lane):
    mm = live.mm
    for name in ("PartA", "PartB"):
        live.ex("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(10), width=mm(10), height=mm(10))
    ok, v = live.ex("CAD.ASSEMBLY.CREATE", name="AsmM")
    ok = ok and live.ex("CAD.ASSEMBLY.INSERT", assembly="AsmM", source="PartA", name="LA")[0]
    ok = ok and live.ex("CAD.ASSEMBLY.INSERT", assembly="AsmM", source="PartB", name="LB")[0]
    if lane.check(ok, "fixture: assembly AsmM with components LA and LB", "" if ok else v):
        L.keys_case(live, lane, "Apply Mate References", "FoamCAD_MateReferenceApply", KEYS, select=["LB"])


L.run(scenario, "bug2752_materef_apply_keys_p24_gui_check")
