# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-A: cases and fixtures of the Direct tools live checks (MCP input tools only).

Rows: BUG-2762 (PLAN-023 L1-005: Pull, Move and Replace have no field for maintain_relations / relations), the Fill
and Imprint keys of BUG-2759 (PLAN-023 L6-012: Fill intent, name, seed; Imprint name, tool_face), ledger T088
(Replace options PARTIAL) and the lane's key ledger: every key of Pull, Move Face, Replace, Replace NURBS, Move Body,
Move Component, Imprint, Split Face, Patch Loop, Fill, Fill Holes and Fill Round has a panel control, or is on the
lane's coverage list (keys set from picks, refused keys, MCP-only keys with a reason: W3/A/coverage.csv).

Each tool is opened by clicking its ribbon control with the fixture selected; ui_state reads the panel and every key
in ``CASES`` must be the facade name of one of its fields (a field in a collapsed Advanced group counts).
Test set-up that is not the tool under test: fixtures are Part features built on the GUI thread and the selection is
set through the selection API before the ribbon click (as every *_p24_gui_check does).
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import p24_live as L  # noqa: E402

RELATIONS = ["maintain_relations", "relations"]
GROW = ["intent", "seed", "name"]
PLACE = ["position_x", "position_y", "position_z", "rotation", "axis", "frame", "reference", "anchor_x", "anchor_y",
         "anchor_z", "copy", "count", "up_to", "up_to_axis", "relative_rotation"]
TWO_BODY = ["base", "tool", "extend", "tool_face", "name"]
#: (label, ribbon action, selection (strings; "<top>", "<hole>", "<round>" are looked up), field names).
CASES = [
    ("Pull", "FoamCAD_Pull", ["<top>"], ["distance", "result_policy", "symmetric", "target_body", "through_all",
                                          "thickness", "draft", "direction", "direction_ref", "component_name"]
     + GROW + RELATIONS),
    ("Move", "FoamCAD_MoveFace", ["<top>"], ["distance", "face_rotation", "face_axis", "feature_x", "rotation",
                                              "axis", "copy"] + GROW + RELATIONS),
    ("Move with Relations", "FoamCAD_DirectEditRelations", ["<hole>"], ["pitch_diameter", "move_x"]),
    ("Replace", "FoamCAD_DirectReplaceFace", ["<top>"], ["offset", "target_ref"] + GROW + RELATIONS),
    ("Replace NURBS", "FoamCAD_DirectReplaceFaceNurbs", ["<top>"], ["replacement_ref", "boundary_tolerance",
                                                                     "max_deviation", "samples", "name"]),
    ("Move Body", "FoamCAD_DirectMoveBody", ["Block"], PLACE),
    ("Move Component", "FoamCAD_DirectMoveComponent", ["Comp"], PLACE),
    ("Imprint", "FoamCAD_DirectImprint", ["Base", "Tool"], TWO_BODY),
    ("Split Face", "FoamCAD_DirectSplitFace", ["Base", "Tool"], TWO_BODY),
    ("Patch Loop", "FoamCAD_DirectFillLoopPatch", ["Open"], ["method", "wire", "boundaries", "guides", "points",
                                                            "degree", "iterations", "max_degree", "max_segments",
                                                            "points_on_curve", "tolerance_2d", "tolerance_3d",
                                                            "tolerance_g1", "tolerance_g2", "anisotropy", "name"]),
    ("Fill", "FoamCAD_Fill", ["<hole>"], ["variant"] + GROW),
    ("Fill Holes", "FoamCAD_FillHole", ["<hole>"], GROW),
    ("Fill Round", "FoamCAD_FillRound", ["<round>"], GROW),
]


# ---- fixtures (Part features built on the GUI thread)
def block(P, V):
    """40 x 40 x 10 with rounded vertical edges (r 2) and a through hole (r 3) at the centre."""
    box = P.makeBox(40, 40, 10)
    vertical = [e for e in box.Edges if abs(e.Vertexes[0].Point.z - e.Vertexes[1].Point.z) > 1]
    return box.makeFillet(2.0, vertical).cut(P.makeCylinder(3, 12, V(20, 20, -1))).removeSplitter()


def open_box(P, V):
    """A box shell without its top face: one free loop for Patch Loop."""
    box = P.makeBox(20, 20, 10, V(200, 0, 0))
    return P.makeShell([f for f in box.Faces if abs(f.CenterOfMass.z - 10) > 1e-6])


def component(doc):
    """An App::Part holding one box (Move Component's target)."""
    import Part
    import FoamApp as App
    part = doc.addObject("App::Part", "Comp")
    inner = doc.addObject("Part::Feature", "CompBox")
    inner.Shape = Part.makeBox(10, 10, 10, App.Vector(0, 100, 0))
    part.addObject(inner)
    doc.recompute()
    return part.Name


def fixtures(live):
    live.feature("Block", block)
    live.feature("Base", lambda P, V: P.makeBox(20, 20, 10, V(100, 0, 0)))
    live.feature("Tool", lambda P, V: P.makeBox(5, 5, 5, V(105, 5, 7)))
    live.feature("Open", open_box)
    live.gui(component)


def face_of(name, test):
    def find(doc):
        shape = doc.getObject(name).Shape
        return "%s.Face%d" % (name, next(i for i, f in enumerate(shape.Faces, 1) if test(f)))
    return find


def top(f):
    return f.Surface.__class__.__name__ == "Plane" and abs(f.CenterOfMass.z - 10) < 1e-6


def hole(f):
    s = f.Surface
    return s.__class__.__name__ == "Cylinder" and abs(s.Radius - 3) < 1e-6


def round_face(f):
    s = f.Surface
    return s.__class__.__name__ == "Cylinder" and abs(s.Radius - 2) < 1e-6


def picks(live):
    return {"<top>": live.gui(face_of("Block", top)), "<hole>": live.gui(face_of("Block", hole)),
            "<round>": live.gui(face_of("Block", round_face))}


def has_field(panel, key):
    return any(f.get("field") == key for f in panel.get("fields") or [])


def keys_case(live, lane, label, action, keys, select):
    live.esc_to_idle()
    live.select(*select)
    out, _err = live.open_tool(action, wait_ms=2000)
    time.sleep(0.8)
    panel = live.panel()
    if not panel.get("fields") and "not reached" in str(out):
        # BUG-3071/3097: another application coming to the front closed the drop-down before its entry was
        # clicked; the tool never ran. Open it once more (listed in the input retries).
        live.__dict__.setdefault("retries", []).append("%s: %s" % (label, str(out)[:120]))
        live.esc_to_idle()
        live.select(*select)
        out, _err = live.open_tool(action, wait_ms=2000)
        time.sleep(0.8)
        panel = live.panel()
    live.shot("%s-panel" % label.replace(" ", "_"))
    named = sorted({f.get("field") for f in panel.get("fields") or [] if f.get("field")})
    lane.note("%s (%s): panel=%s fields=%s" % (label, action, panel.get("objectName"), named))
    opened = lane.check(bool(panel.get("fields")), "%s: the tool opens an options panel" % label,
                        "" if panel.get("fields") else "open: %s" % str(out)[:200])
    for key in keys:
        lane.check(opened and has_field(panel, key), "%s: the panel has a field for '%s'" % (label, key))
    live.esc_to_idle()
    return panel


def keys_scenario(live, lane):
    fixtures(live)
    where = picks(live)
    for label, action, select, keys in CASES:
        try:
            keys_case(live, lane, label, action, keys, [where.get(s, s) for s in select])
        except Exception as exc:  # noqa: BLE001 - one tool failing must not hide the others
            lane.check(False, "%s ran to its end" % label, "%s: %s" % (type(exc).__name__, exc))
    seen = live.__dict__.get("retries") or []
    lane.note("input retries: %d %s" % (len(seen), seen[:10]))
