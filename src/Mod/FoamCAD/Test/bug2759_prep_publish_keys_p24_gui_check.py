# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2759 (High; lane report only, never independently verified): Prepare/Publish keys (live).

Baseline fault (PLAN-023 L6-012): Protect: regions. Wrap: export_path, name, passages, representation. Defeature
Fillet and Hole: name, policy, tolerance, max_deviation; Hole also similar, similar_by. Fill: intent, name, seed.
Imprint: name, tool_face. Defeature Rule: tolerance. Publish CFD Geometry: combined_name, require_fluid_volume.
Acceptance (PLAN-024 wave 3, lanes 3-G and 3-H): the Protect, Wrap, Defeature and Publish panels have every key.

Fixtures and picks as PLAN-023 L6 (l6_recipes f_featured, f_wrap, f_imprint, f_duct). Each tool is opened by
clicking its ribbon control through input_pointer with the fixture selected; ui_state reads the panel.
Run: python <gui_slot.py> <token> --runtime baseline --script Test/bug2759_prep_publish_keys_p24_gui_check.py ...
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

DEF = ["name", "policy", "tolerance", "max_deviation"]
CASES = [
    ("Protect Faces", "FoamCAD_PrepProtect", "hole", ["regions"]),
    ("Wrap Envelope", "FoamCAD_PrepWrap", ["Left", "Right"], ["export_path", "name", "passages", "representation"]),
    ("Remove Selected Rounds", "FoamCAD_PrepDefeatureFillet", ["Body"], DEF),
    ("Remove Selected Holes", "FoamCAD_PrepDefeatureHole", ["Body"], DEF),
    # similar / similar_by grow a pick of hole faces (PREP.DEFEATURE.HOLE): asked with a hole face picked
    ("Remove Selected Holes (hole picked)", "FoamCAD_PrepDefeatureHole", "hole", DEF + ["similar", "similar_by"]),
    ("Fill", "FoamCAD_Fill", "hole", ["intent", "name", "seed"]),
    ("Imprint", "FoamCAD_DirectImprint", ["Base", "Tool"], ["name", "tool_face"]),
    ("Publish CFD Geometry", "FoamCAD_PublishCfdGeometry", [], ["combined_name", "require_fluid_volume"]),
]


def body(P, V):
    box = P.makeBox(40, 40, 10)
    vertical = [e for e in box.Edges if abs(e.Vertexes[0].Point.z - e.Vertexes[1].Point.z) > 1]
    return box.makeFillet(2.0, vertical).cut(P.makeCylinder(2, 12, V(20, 20, -1))).removeSplitter()


def hole_face(doc):
    s = doc.getObject("Body").Shape
    return "Body.Face%d" % next(i for i, f in enumerate(s.Faces, 1) if f.Surface.__class__.__name__ == "Cylinder"
                                and abs(f.Surface.Radius - 2) < 1e-6 and abs(f.Surface.Center.x - 20) < 1e-6)


def scenario(live, lane):
    live.feature("Body", body)
    live.feature("Left", lambda P, V: P.makeBox(10, 10, 10, V(100, 0, 0)))
    live.feature("Right", lambda P, V: P.makeBox(10, 10, 10, V(110.3, 0, 0)))
    live.feature("Base", lambda P, V: P.makeBox(20, 20, 10, V(200, 0, 0)))
    live.feature("Tool", lambda P, V: P.makeBox(5, 5, 5, V(205, 5, 10)))
    live.feature("Duct", lambda P, V: P.makeBox(40, 10, 10, V(300, 0, 0)))
    for name, role, members in (("Inlet", "inlet", ["Duct.Face1"]), ("Outlet", "outlet", ["Duct.Face2"]),
                                ("Walls", "wall", ["Duct.Face%d" % i for i in (3, 4, 5, 6)])):
        live.ex("SEM.SURFACE.CREATE", name=name, role=role, members=members)
    live.ex("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=["Duct"])
    hole = live.gui(hole_face)
    for label, action, sel, keys in CASES:
        L.keys_case(live, lane, label, action, keys, select=[hole] if sel == "hole" else sel)
    # Defeature Rule is its own dock (FoamCADDefeatureRule), not the shared options panel keys_case reads
    live.esc_to_idle()
    live.select("Body")
    live.open_tool("FoamCAD_DefeatureRule")
    rule = live.panel("FoamCADDefeatureRule")
    opened = lane.check(bool(rule.get("fields")), "Defeature Rule: the tool opens its dock")
    lane.check(opened and live.has_key("tolerance", rule), "Defeature Rule: the panel has a control for 'tolerance'")


L.run(scenario, "bug2759_prep_publish_keys_p24_gui_check")
