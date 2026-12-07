# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-B, BUG-2764: every key of the Solid-feature tools has a panel control (live).

Baseline fault (PLAN-023 audit, lane 3-B row of BUG-2764): Round Edge offered Radius and Round / Chamfer only
(12 CAD.FILLET keys the operation takes had no control); Loft, Sweep, Revolve, Datum and Driven Pattern lacked
name / centreline / helix-origin / row-direction keys; Sphere / Cone / Torus and Pull Up To had no Name.
Acceptance (PLAN-024 wave 3): every non-refused facade key of the tool's operation is a panel control (a field
in a collapsed Advanced / More group counts), or is on the lane's D8 MCP-only list with a reason
(W3/B/mcp_only_d8.csv); Wrap is checked as already complete.

Each tool is opened by clicking its ribbon control through input_pointer; ui_state reads the panel.
Run: python <gui_slot.py> <token> --runtime <h|baseline> --script Test/bug2764_solid_keys_p24_gui_check.py --json <path>
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

ROUND_EDGE = ["distance", "radius_mode", "width", "distance1", "distance2", "rho", "setback", "hold_line",
              "radius_rows", "keep_features", "propagate", "method", "name"]
LOFT = ["name", "check_compatibility", "mode", "binormal", "auxiliary", "transition", "profile_orientation"]
SWEEP = ["name", "guide_scale", "helix_origin"]


def _square(z):
    def make(Part, V):
        return Part.makePolygon([V(0, 0, z), V(10, 0, z), V(10, 10, z), V(0, 10, z), V(0, 0, z)])
    return make


def scenario(live, lane):
    mm = live.mm
    ok, v = live.ex("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(20), width=mm(20), height=mm(20))
    lane.note("fixture Box: %s" % ("committed" if ok else str(v)[:200]))
    live.feature("LoftLow", _square(0))
    live.feature("LoftHigh", _square(30))
    live.feature("SweepPath", lambda Part, V: Part.makeLine(V(5, 5, 0), V(5, 5, -40)))
    live.feature("RevProfile", lambda Part, V: Part.Face(Part.makePolygon(
        [V(30, 0, 0), V(40, 0, 0), V(40, 0, 10), V(30, 0, 10), V(30, 0, 0)])))
    live.feature("Cyl", lambda Part, V: Part.makeCylinder(10, 30, V(60, 0, 0)))
    live.feature("WrapSketch", lambda Part, V: Part.makePolygon(
        [V(72, -2, 10), V(72, 2, 10), V(72, 2, 14), V(72, -2, 14), V(72, -2, 10)]))
    cyl_face = live.gui(lambda doc: next("Cyl.Face%d" % (i + 1) for i, f in enumerate(doc.getObject("Cyl").Shape.Faces)
                                         if f.Surface.__class__.__name__ == "Cylinder"))

    L.keys_case(live, lane, "Round Edge", "FoamCAD_DirectPullEdgeRound", ROUND_EDGE, select=["Box.Edge1"])
    L.keys_case(live, lane, "Fillet", "FoamCAD_Fillet", ["radius_mode", "radius", "keep_features", "name"],
                select=["Box.Edge1"])
    L.keys_case(live, lane, "Revolve", "FoamCAD_Revolve", ["name"], select=["RevProfile"])
    L.keys_case(live, lane, "Datum", "FoamCAD_CreateDatum", ["kind", "reference", "offset", "name"],
                select=["Box.Face6"])
    L.keys_case(live, lane, "Driven Pattern", "FoamCAD_PatternDriven", ["driver", "axis", "feature", "name"],
                select=["Box"])
    L.keys_case(live, lane, "Loft", "FoamCAD_Loft", LOFT, select=["LoftLow", "LoftHigh"])
    L.keys_case(live, lane, "Sweep", "FoamCAD_Sweep", SWEEP, select=["LoftLow", "SweepPath"])
    for label, action in (("Sphere", "FoamCAD_CreateSphere"), ("Cone", "FoamCAD_CreateCone"),
                          ("Torus", "FoamCAD_CreateTorus")):
        L.keys_case(live, lane, label, action, ["angle", "reference", "axis", "rotation", "name"])
    L.keys_case(live, lane, "Pull Up To", "FoamCAD_DirectPullUpTo",
                ["faces", "up_to", "offset", "result_policy", "target_body", "component_name", "name"],
                select=["Box.Face6"])
    L.keys_case(live, lane, "Wrap", "FoamCAD_Wrap", ["face", "sketch", "mode", "depth", "angle", "name"],
                select=[cyl_face, "WrapSketch"])


L.run(scenario, "bug2764_solid_keys_p24_gui_check")
