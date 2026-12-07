# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the selection corpus (Master Plan §6.1, §12.7, §12.8; artifact 5 §4).

WHAT THIS CERTIFIES
-------------------
§12.8's predicate engine (`foamcad/semantic/rules.py`) was unit-tested against
hand-built `EntityInfo` records but had no geometric corpus: nothing proved a
predicate selects the faces construction arithmetic says it should on real OCCT
geometry. These cases close that.

Four operation families, each in its own subfamily directory so that a consumer
which iterates one of them never executes a case belonging to another:

    intent/     DIRECT.SELECT        §6.1 interactive selection intents
    rule/       DIRECT.SELECT.RULE   §12.8 predicates and boolean combination
    evaluate/   SEM.RULE.EVALUATE    §12.8 preview, statistics, re-invocation
    group/      SEM.SELECTION.SAVE   §12.7 static / rule / hybrid named selections

**EVERY GOLDEN IS CONSTRUCTION ARITHMETIC, NEVER A MEASURED VALUE.**

Each fixture is built so that its face inventory is fully determined by the
dimensions chosen here, and every count and area below is derived from those
dimensions by the closed forms written next to it. Nothing in this file imports
a CAD kernel; it is pure Python and deterministic.

THE FIXTURES
------------
`slot`  a rectangular block (L,W,H) with a full-width slot of width `sw` and
        depth `sd` cut at x in [sx, sx+sw]. Ten planar faces, all of known area:

            bottom        L*W
            two tops      sx*W and (L-sx-sw)*W     (coplanar at z=H)
            slot floor    sw*W                     (at z=H-sd)
            two slot walls sd*W ... no: H? -> sd*W is the floor; the walls are
                          W*sd each  (x = sx and x = sx+sw)
            two ends      W*H each
            two sides     L*H - sw*sd each

`fillet` a block (L,W,H) with radius `r` fillets on its four vertical edges.
        Four quarter-cylinder faces of radius r and area (pi*r/2)*H; two
        end faces (W-2r)*H; two side faces (L-2r)*H; two caps L*W-(4-pi)r^2.

`plate` a plate (L,W,H) drilled through by cylinders of radii r1, r2, r3.
        Three internal cylindrical faces of area 2*pi*ri*H; six planar faces.

`spike` a cylinder (r, h1) fused to a coaxial cone (base radius r, apex, h2).
        Three faces: one cylindrical and one conical, both of radius r --
        which is what makes §6.1's "cylindrical **or** conical faces of the
        same radius" a testable statement rather than a slogan.

Run:  python corpus/select/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

TOL_REL = 1e-9  # counts are exact; areas are sums of exact closed forms


# --------------------------------------------------------------- fixtures
#
# Pairwise-distinct dimensions throughout, so that a face matched by an area
# or a radius cannot be matched by coincidence with a different one.

SLOT = {
    "id": "slot_60x40x30",
    "builder": "box_cut",
    "base": {"length": 60, "width": 40, "height": 30},
    # The tool over-hangs the base in y and z so the cut is a clean through
    # slot rather than a face-coincident boolean.
    "tool": {"length": 16, "width": 60, "height": 20, "position": [18, -10, 20]},
}

FILLET = {
    "id": "fillet_52x34x26_r6",
    "builder": "box_fillet_vertical",
    "base": {"length": 52, "width": 34, "height": 26},
    "radius": 6,
}

PLATE = {
    "id": "plate_90x50x12_bores",
    "builder": "plate_bores",
    "base": {"length": 90, "width": 50, "height": 12},
    "bores": [
        {"radius": 5, "x": 20, "y": 25},
        {"radius": 5, "x": 45, "y": 25},
        {"radius": 8, "x": 70, "y": 25},
    ],
}

#: The one fixture that is not a closed solid. A box with its +Z face dropped:
#: five faces, and exactly four free edges -- the four the removed top used to
#: share with the walls. §12.8's opening and free-edge predicates cannot be
#: certified on a closed solid, because on a closed solid their honest answer
#: is zero for every face; this fixture is what makes a non-zero answer
#: derivable by hand. See `_geometry_fixtures._open_shell_box` for why the
#: final step is not a Facade operation.
SHELL = {
    "id": "open_shell_40x30x20_no_top",
    "builder": "open_shell_box",
    "base": {"length": 40, "width": 30, "height": 20},
    "open_face": "z_max",
}

SPIKE = {
    "id": "spike_r9_h23_c15",
    "builder": "cyl_cone_fuse",
    "radius": 9,
    "cylinder_height": 23,
    "cone_height": 15,
}


def slot_areas():
    """Every face area of the slot fixture, from its dimensions alone."""
    L = SLOT["base"]["length"]
    W = SLOT["base"]["width"]
    H = SLOT["base"]["height"]
    sx = SLOT["tool"]["position"][0]
    sw = SLOT["tool"]["length"]
    sd = SLOT["tool"]["height"] + SLOT["tool"]["position"][2] - H  # 20 + 20 - 30
    return {
        "L": L, "W": W, "H": H, "sx": sx, "sw": sw, "sd": sd,
        "bottom": L * W,                       # z = 0
        "top_low_x": sx * W,                   # z = H, x in [0, sx]
        "top_high_x": (L - sx - sw) * W,       # z = H, x in [sx+sw, L]
        "slot_floor": sw * W,                  # z = H - sd
        "slot_wall": W * sd,                   # x = sx and x = sx+sw
        "end": W * H,                          # x = 0 and x = L
        "side": L * H - sw * sd,               # y = 0 and y = W
    }


def fillet_areas():
    L = FILLET["base"]["length"]
    W = FILLET["base"]["width"]
    H = FILLET["base"]["height"]
    r = FILLET["radius"]
    return {
        "L": L, "W": W, "H": H, "r": r,
        "round": (math.pi * r / 2.0) * H,      # quarter cylinder, x4
        "end": (W - 2 * r) * H,                # x = 0 and x = L
        "side": (L - 2 * r) * H,               # y = 0 and y = W
        "cap": L * W - (4 - math.pi) * r * r,  # z = 0 and z = H
    }


def plate_areas():
    L = PLATE["base"]["length"]
    W = PLATE["base"]["width"]
    H = PLATE["base"]["height"]
    bores = PLATE["bores"]
    holes = sum(math.pi * b["radius"] ** 2 for b in bores)
    return {
        "L": L, "W": W, "H": H,
        "cap": L * W - holes,                  # z = 0 and z = H, pierced
        "end": W * H,                          # x = 0 and x = L
        "side": L * H,                         # y = 0 and y = W
        "bore": [2 * math.pi * b["radius"] * H for b in bores],
    }


def shell_areas():
    """Every face area of the open-shell fixture, and its free-edge tally.

    Closed form, all of it. The box has twelve edges: four around the top,
    four around the bottom, four vertical. Dropping the +Z face leaves the four
    top edges used by one wall each -- free -- while the bottom four are still
    shared by a wall and the floor, and the verticals by two walls. So each
    wall carries exactly one free edge and the floor carries none, which is
    what makes "is an opening" name the four walls and nothing else.
    """
    L = SHELL["base"]["length"]
    W = SHELL["base"]["width"]
    H = SHELL["base"]["height"]
    return {
        "L": L, "W": W, "H": H,
        "floor": L * W,                        # z = 0, the one retained cap
        "wall_x": W * H,                       # x = 0 and x = L
        "wall_y": L * H,                       # y = 0 and y = W
        "walls": 2 * W * H + 2 * L * H,        # every face carrying a free edge
        "free_edges_per_wall": 1,
        "free_edges_total": 4,
    }


def spike_areas():
    r = SPIKE["radius"]
    h1 = SPIKE["cylinder_height"]
    h2 = SPIKE["cone_height"]
    return {
        "r": r, "h1": h1, "h2": h2,
        "lateral": 2 * math.pi * r * h1,                        # cylinder
        "cone": math.pi * r * math.sqrt(r * r + h2 * h2),       # slant
        "base": math.pi * r * r,                                # disc at z = 0
    }


# ------------------------------------------------------------- selectors
#
# §5 of the task, and plain engineering sense: a case never names a face by a
# guessed index. It names the geometric property that makes the face unique,
# and the check asserts that exactly one face has it. If OCCT renumbers the
# faces, the case still points at the same geometry -- and if the property is
# not in fact unique, the case fails loudly rather than certifying the wrong
# face.


def sel(**kw):
    """A face selector: every key given must hold, and exactly one face must match."""
    return kw


# ----------------------------------------------------------------- cases


def intent_cases():
    """DIRECT.SELECT: §6.1's interactive selection intents."""
    s = slot_areas()
    f = fillet_areas()
    p = plate_areas()
    k = spike_areas()

    top_low = sel(surface_type="Plane", normal=[0, 0, 1], area=s["top_low_x"])
    corner_round = sel(surface_type="Cylinder", radius=f["r"],
                       centroid_below=[f["L"] / 2.0, f["W"] / 2.0, None])
    # The spike has exactly one face of each surface family, so the family
    # alone names each of them; the radius clause is there to state which
    # radius the case is about rather than to disambiguate.
    spike_shaft = sel(surface_type="Cylinder", radius=k["r"])
    spike_tip = sel(surface_type="Cone", radius=k["r"])
    # Two bores share a radius, so radius alone does not name one face. The
    # midpoint between the first two bore centres is a half-space that holds
    # exactly the first bore and no other face centroid.
    first_bore = sel(
        surface_type="Cylinder",
        radius=PLATE["bores"][0]["radius"],
        centroid_below=[(PLATE["bores"][0]["x"] + PLATE["bores"][1]["x"]) / 2.0,
                        None, None],
    )

    return [
        dict(
            name="intent_single_slot_top",
            fixture=SLOT, intent="single", seed=top_low,
            faces=1, area=s["top_low_x"],
            rule="`single` returns the seed and nothing else",
        ),
        dict(
            name="intent_coplanar_slot_top",
            fixture=SLOT, intent="coplanar", seed=top_low,
            faces=2, area=s["top_low_x"] + s["top_high_x"],
            rule="the slot divides the z=H face into exactly two coplanar "
                 "faces of areas sx*W and (L-sx-sw)*W; the slot floor is "
                 "parallel but offset by sd so it is excluded",
        ),
        dict(
            name="intent_parallel_normal_slot_top",
            fixture=SLOT, intent="parallel_normal", seed=top_low,
            faces=3, area=s["top_low_x"] + s["top_high_x"] + s["slot_floor"],
            rule="three faces have outward normal +Z: the two tops and the "
                 "slot floor; `parallel_normal` is same-facing, so the "
                 "bottom (-Z) is excluded",
        ),
        dict(
            name="intent_opposite_normal_slot_top",
            fixture=SLOT, intent="opposite_normal", seed=top_low,
            faces=2, area=s["top_low_x"] + s["bottom"],
            rule="exactly one face has normal -Z (the bottom, L*W); the "
                 "expansion always retains the seed",
        ),
        dict(
            name="intent_same_area_slot_top",
            fixture=SLOT, intent="same_area", seed=top_low,
            faces=1, area=s["top_low_x"],
            rule="sx*W is a pairwise-distinct area in this fixture, so the "
                 "seed is the only face of its size",
        ),
        dict(
            name="intent_same_area_slot_end",
            fixture=SLOT, intent="same_area",
            seed=sel(surface_type="Plane", normal=[-1, 0, 0], area=s["end"], plane_offset=0.0),
            faces=2, area=2 * s["end"],
            rule="the two end faces x=0 and x=L both have area W*H",
        ),
        dict(
            name="intent_connected_slot",
            fixture=SLOT, intent="connected", seed=top_low,
            faces=10, area=(s["bottom"] + s["top_low_x"] + s["top_high_x"]
                            + s["slot_floor"] + 2 * s["slot_wall"]
                            + 2 * s["end"] + 2 * s["side"]),
            rule="a closed solid is edge-connected, so transitive growth "
                 "through shared edges reaches every face; the total is the "
                 "whole surface area",
        ),
        dict(
            name="intent_external_slot",
            fixture=SLOT, intent="external", seed=top_low,
            faces=10, area=(s["bottom"] + s["top_low_x"] + s["top_high_x"]
                            + s["slot_floor"] + 2 * s["slot_wall"]
                            + 2 * s["end"] + 2 * s["side"]),
            rule="the extractor marks only cylindrical faces internal; a "
                 "fixture with no cylinder therefore has ten external faces "
                 "and none internal",
        ),
        dict(
            name="intent_internal_slot_empty",
            fixture=SLOT, intent="internal", seed=top_low,
            faces=0, area=0.0,
            rule="the complement of the previous case: no cylindrical face, "
                 "so no internal face",
        ),
        dict(
            name="intent_all_holes_plate",
            fixture=PLATE, intent="all_holes", seed=first_bore,
            faces=3, area=sum(p["bore"]),
            rule="a hole is an internal cylindrical face; the plate is "
                 "drilled three times, so sum(2*pi*ri*H) over the three bores",
        ),
        dict(
            name="intent_internal_plate",
            fixture=PLATE, intent="internal", seed=first_bore,
            faces=3, area=sum(p["bore"]),
            rule="the three bores are the only internal faces",
        ),
        dict(
            name="intent_same_radius_fillet",
            fixture=FILLET, intent="same_radius", seed=corner_round,
            faces=4, area=4 * f["round"],
            rule="filleting the four vertical edges with one radius yields "
                 "four quarter cylinders of area (pi*r/2)*H each",
        ),
        dict(
            name="intent_same_radius_spike_from_cylinder",
            fixture=SPIKE, intent="same_radius", seed=spike_shaft,
            faces=2, area=k["lateral"] + k["cone"],
            rule="§6.1 'select cylindrical OR conical faces of the same "
                 "radius': the shaft and the tip fused to it share base "
                 "radius r, so a cylinder seed must return both. The planar "
                 "base disc has no radius and cannot join them. An intent "
                 "that required the two faces to be of one surface family "
                 "would return the shaft alone",
        ),
        dict(
            name="intent_same_radius_spike_from_cone",
            fixture=SPIKE, intent="same_radius", seed=spike_tip,
            faces=2, area=k["lateral"] + k["cone"],
            rule="the same statement seeded from the other surface family: "
                 "same-radius is symmetric, so a cone seed returns the "
                 "cylinder and the total is unchanged",
        ),
        dict(
            name="intent_tangent_chain_fillet",
            fixture=FILLET, intent="tangent_chain", seed=corner_round,
            faces=8, area=4 * f["round"] + 2 * f["end"] + 2 * f["side"],
            rule="§6.1 'select the tangent face chain': a vertical-edge "
                 "fillet blends smoothly into the end plane and the side "
                 "plane it joins, each of those runs on into the next fillet, "
                 "and the chain closes around the block: 4 quarter cylinders "
                 "+ 2 ends + 2 sides = 8. The two caps share an edge with "
                 "every fillet but meet it at ninety degrees, so a chain that "
                 "returned all ten faces would be reporting adjacency rather "
                 "than tangency -- and `connected` is the intent that means "
                 "adjacency",
        ),
        dict(
            name="intent_tangent_chain_slot_top_alone",
            fixture=SLOT, intent="tangent_chain", seed=top_low,
            faces=1, area=s["top_low_x"],
            rule="the negative control for the filleted chain: every edge of "
                 "this fixture is a ninety-degree break between two planes, "
                 "so the tangent chain from any face is that face alone even "
                 "though the solid is fully edge-connected",
        ),
    ]


def _rule(predicate):
    """A serialized §12.8 rule, as SelectionRuleDefinition.from_dict reads it."""
    return {"rule_id": None, "name": "", "description": "",
            "entity_kind": "face", "predicate": predicate}


def rule_cases():
    """DIRECT.SELECT.RULE: §12.8 predicates evaluated on real geometry."""
    s = slot_areas()
    f = fillet_areas()
    p = plate_areas()
    h = shell_areas()
    k = spike_areas()
    r1 = PLATE["bores"][0]["radius"]
    r3 = PLATE["bores"][2]["radius"]
    bore_r1 = p["bore"][0] + p["bore"][1]

    cases = [
        # -- surface type ------------------------------------------------
        dict(
            name="rule_surface_type_plane_plate", fixture=PLATE,
            predicate={"predicate": "surface_type", "surface_type": "plane"},
            faces=6, area=2 * p["cap"] + 2 * p["end"] + 2 * p["side"],
            rule="a drilled plate keeps its six planar faces; the bores add "
                 "cylinders, they do not remove planes",
        ),
        dict(
            name="rule_surface_type_cylinder_plate", fixture=PLATE,
            predicate={"predicate": "surface_type", "surface_type": "cylinder"},
            faces=3, area=sum(p["bore"]),
            rule="one cylindrical face per through bore",
        ),
        dict(
            name="rule_not_plane_plate", fixture=PLATE,
            predicate={"predicate": "not",
                       "term": {"predicate": "surface_type", "surface_type": "plane"}},
            faces=3, area=sum(p["bore"]),
            rule="negation of the plane predicate over a nine-face shape: "
                 "9 - 6 = 3",
        ),
        dict(
            name="rule_or_cylinder_or_cone_spike", fixture=SPIKE,
            predicate={"predicate": "or", "terms": [
                {"predicate": "surface_type", "surface_type": "cylinder"},
                {"predicate": "surface_type", "surface_type": "cone"}]},
            faces=2, area=k["lateral"] + k["cone"],
            rule="the fused spike has one cylindrical and one conical face; "
                 "the third face is the planar base disc",
        ),

        # -- radius (§6.1: same-radius cylindrical or conical faces) -----
        dict(
            name="rule_radius_equals_small_bore_plate", fixture=PLATE,
            predicate={"predicate": "radius_equals", "value": float(r1), "tolerance": 1e-6},
            faces=2, area=bore_r1,
            rule="two of the three bores were drilled at the same radius",
        ),
        dict(
            name="rule_radius_equals_large_bore_plate", fixture=PLATE,
            predicate={"predicate": "radius_equals", "value": float(r3), "tolerance": 1e-6},
            faces=1, area=p["bore"][2],
            rule="exactly one bore has the larger radius",
        ),
        dict(
            name="rule_radius_range_plate", fixture=PLATE,
            predicate={"predicate": "and", "terms": [
                {"predicate": "surface_type", "surface_type": "cylinder"},
                {"predicate": "radius_range", "minimum": float(r1) - 1.0,
                 "maximum": float(r1) + 1.0}]},
            faces=2, area=bore_r1,
            rule="a band around the small radius that excludes the large one",
        ),
        dict(
            name="rule_radius_equals_cyl_and_cone_spike", fixture=SPIKE,
            predicate={"predicate": "radius_equals", "value": float(SPIKE["radius"]),
                       "tolerance": 1e-6},
            faces=2, area=k["lateral"] + k["cone"],
            rule="§6.1 'cylindrical OR conical faces of the same radius': the "
                 "cylinder and the cone share base radius r, and the radius "
                 "predicate matches both regardless of surface family",
        ),
        dict(
            name="rule_radius_equals_fillet", fixture=FILLET,
            predicate={"predicate": "radius_equals", "value": float(FILLET["radius"]),
                       "tolerance": 1e-6},
            faces=4, area=4 * f["round"],
            rule="four vertical edges filleted at one radius",
        ),

        # -- direction ---------------------------------------------------
        dict(
            name="rule_normal_direction_plus_z_slot", fixture=SLOT,
            predicate={"predicate": "normal_direction", "direction": [0, 0, 1],
                       "mode": "same", "angle_tol_deg": 0.1},
            faces=3, area=s["top_low_x"] + s["top_high_x"] + s["slot_floor"],
            rule="three up-facing faces: the two tops and the slot floor",
        ),
        dict(
            name="rule_normal_direction_minus_z_slot", fixture=SLOT,
            predicate={"predicate": "normal_direction", "direction": [0, 0, -1],
                       "mode": "same", "angle_tol_deg": 0.1},
            faces=1, area=s["bottom"],
            rule="only the bottom faces -Z",
        ),
        dict(
            name="rule_normal_parallel_axis_z_slot", fixture=SLOT,
            predicate={"predicate": "normal_parallel_to_axis", "axis": [0, 0, 1],
                       "mode": "either", "angle_tol_deg": 0.1},
            faces=4, area=(s["top_low_x"] + s["top_high_x"] + s["slot_floor"]
                           + s["bottom"]),
            rule="'either' facing adds the bottom to the three up-facing "
                 "faces: 3 + 1",
        ),
        dict(
            name="rule_normal_opposite_x_slot", fixture=SLOT,
            predicate={"predicate": "normal_direction", "direction": [1, 0, 0],
                       "mode": "opposite", "angle_tol_deg": 0.1},
            faces=2, area=s["end"] + s["slot_wall"],
            rule="two faces point -X: the x=0 end (W*H) and the far slot "
                 "wall (W*sd)",
        ),
        dict(
            name="rule_axis_parallel_to_z_bores_plate", fixture=PLATE,
            predicate={"predicate": "and", "terms": [
                {"predicate": "surface_type", "surface_type": "cylinder"},
                {"predicate": "axis_parallel_to", "axis": [0, 0, 1],
                 "mode": "either", "angle_tol_deg": 0.1}]},
            faces=3, area=sum(p["bore"]),
            rule="all three bores were drilled along Z",
        ),
        dict(
            name="rule_axis_parallel_to_z_fillet", fixture=FILLET,
            predicate={"predicate": "and", "terms": [
                {"predicate": "surface_type", "surface_type": "cylinder"},
                {"predicate": "axis_parallel_to", "axis": [0, 0, 1],
                 "mode": "either", "angle_tol_deg": 0.1}]},
            faces=4, area=4 * f["round"],
            rule="the four vertical-edge fillets are cylinders about Z",
        ),

        # -- size --------------------------------------------------------
        dict(
            name="rule_area_range_ends_plate", fixture=PLATE,
            predicate={"predicate": "area_range",
                       "minimum": p["end"] - 1.0, "maximum": p["end"] + 1.0},
            faces=2, area=2 * p["end"],
            rule="a band around W*H isolates the two end faces; every other "
                 "face area in this fixture lies outside it",
        ),
        dict(
            name="rule_area_equals_sides_slot", fixture=SLOT,
            predicate={"predicate": "area_equals", "value": float(s["side"]),
                       "rel_tol": 1e-9},
            faces=2, area=2 * s["side"],
            rule="the two side faces each have area L*H - sw*sd",
        ),
        dict(
            name="rule_area_range_between_distinct_slot", fixture=SLOT,
            # sx*W = 720 and (L-sx-sw)*W = 1040; a band strictly between the
            # slot floor (640) and the ends (1200) admits exactly those two.
            predicate={"predicate": "area_range",
                       "minimum": (s["slot_floor"] + s["top_low_x"]) / 2.0,
                       "maximum": (s["top_high_x"] + s["end"]) / 2.0},
            faces=2, area=s["top_low_x"] + s["top_high_x"],
            rule="the ten face areas are known exactly; a band whose bounds "
                 "are midpoints of consecutive distinct areas isolates the "
                 "two top faces",
        ),

        # -- position ----------------------------------------------------
        dict(
            name="rule_bounding_box_side_zmax_slot", fixture=SLOT,
            predicate={"predicate": "bounding_box_side", "side": "zmax",
                       "tolerance": 1e-6},
            faces=2, area=s["top_low_x"] + s["top_high_x"],
            rule="the model's zmax is H; only the two top faces have their "
                 "centroid there (the slot floor sits at H-sd)",
        ),
        dict(
            name="rule_centroid_range_z_top_slot", fixture=SLOT,
            predicate={"predicate": "centroid_range", "axis": "z",
                       "minimum": s["H"] - 1e-6, "maximum": None},
            faces=2, area=s["top_low_x"] + s["top_high_x"],
            rule="only the two z=H faces have a centroid at height H",
        ),
        dict(
            name="rule_distance_from_plane_top_slot", fixture=SLOT,
            predicate={"predicate": "distance_from_plane", "origin": [0, 0, s["H"]],
                       "normal": [0, 0, 1], "minimum": None, "maximum": 1e-6,
                       "signed": False},
            faces=2, area=s["top_low_x"] + s["top_high_x"],
            rule="distance zero from the plane z=H picks the same two faces "
                 "as the bounding-box-side rule; two independent predicates "
                 "must agree on one geometric fact",
        ),
        dict(
            name="rule_distance_from_point_first_bore_plate", fixture=PLATE,
            predicate={"predicate": "distance_from_point",
                       "point": [PLATE["bores"][0]["x"], PLATE["bores"][0]["y"],
                                 PLATE["base"]["height"] / 2.0],
                       "minimum": None, "maximum": 1e-6},
            faces=1, area=p["bore"][0],
            rule="a through bore's cylindrical face has its centroid on the "
                 "bore axis at mid-height; no other face centroid is there",
        ),
        dict(
            name="rule_centroid_near_first_bore_plate", fixture=PLATE,
            predicate={"predicate": "centroid_near",
                       "point": [PLATE["bores"][0]["x"], PLATE["bores"][0]["y"],
                                 PLATE["base"]["height"] / 2.0],
                       "tolerance": 1e-6},
            faces=1, area=p["bore"][0],
            rule="a point-proximity predicate distinct from distance_from_"
                 "point: the first bore's face centroid sits on its axis at "
                 "mid-thickness and no other face centroid does",
        ),
        dict(
            name="rule_distance_from_body_self_plate", fixture=PLATE,
            predicate={"predicate": "distance_from_body", "body": "@target",
                       "minimum": None, "maximum": 1e-6},
            faces=9, area=(2 * p["cap"] + 2 * p["end"] + 2 * p["side"]
                           + sum(p["bore"])),
            rule="§6.1 'select by source body' measured as a distance: every "
                 "face centroid lies inside its own body's bounds, so the "
                 "distance is zero for all 6 + 3 faces. The matrix declares "
                 "this predicate a bounding-box approximation, and this case "
                 "certifies it at the one distance where the approximation "
                 "is exact",
        ),
        dict(
            name="rule_distance_from_axis_first_bore_plate", fixture=PLATE,
            predicate={"predicate": "distance_from_axis",
                       "origin": [PLATE["bores"][0]["x"], PLATE["bores"][0]["y"], 0],
                       "direction": [0, 0, 1], "minimum": None, "maximum": 1e-6},
            faces=1, area=p["bore"][0],
            rule="perpendicular distance zero from the first bore's axis",
        ),

        # -- relationships ----------------------------------------------
        dict(
            name="rule_coplanar_with_top_slot", fixture=SLOT,
            predicate={"predicate": "coplanar_with", "reference": "@seed",
                       "tolerance": 1e-6, "angle_tol_deg": 0.1,
                       "either_facing": False},
            reference_selector=sel(surface_type="Plane", normal=[0, 0, 1],
                                   area=s["top_low_x"]),
            faces=2, area=s["top_low_x"] + s["top_high_x"],
            rule="coplanarity is same normal AND same offset; the slot floor "
                 "shares the normal but not the offset, so 2 not 3",
        ),
        dict(
            name="rule_tangent_to_corner_round_fillet", fixture=FILLET,
            predicate={"predicate": "tangent_to", "reference": "@seed",
                       "angle_tol_deg": 0.1},
            reference_selector=sel(surface_type="Cylinder", radius=float(FILLET["radius"]),
                                   centroid_below=[f["L"] / 2.0, f["W"] / 2.0, None]),
            faces=2, area=f["end"] + f["side"],
            rule="a vertical-edge fillet meets exactly two faces smoothly: "
                 "the end and the side plane it blends, whose normals are "
                 "perpendicular to the fillet axis. The caps share an edge "
                 "with it but meet at ninety degrees, so they are excluded",
        ),
        dict(
            name="rule_parent_body_plate", fixture=PLATE,
            predicate={"predicate": "parent_body", "name": "@target"},
            faces=9, area=(2 * p["cap"] + 2 * p["end"] + 2 * p["side"]
                           + sum(p["bore"])),
            rule="§6.1 'select by source body': every face of the target "
                 "belongs to it, so the rule admits all 6 + 3 faces and the "
                 "total is the whole surface area",
        ),

        # -- explicit list and constants ---------------------------------
        dict(
            name="rule_reference_in_bores_plate", fixture=PLATE,
            predicate={"predicate": "reference_in", "references": "@selected"},
            reference_selector_all=sel(surface_type="Cylinder",
                                       radius=float(r1)),
            faces=2, area=bore_r1,
            rule="§6.1 'convert a saved selection into a dynamic rule': an "
                 "explicit list IS a predicate, so a static selection widens "
                 "into a rule without changing type",
        ),
        dict(
            name="rule_always_plate", fixture=PLATE,
            predicate={"predicate": "always", "value": True},
            faces=9, area=(2 * p["cap"] + 2 * p["end"] + 2 * p["side"]
                           + sum(p["bore"])),
            rule="the constant rule admits every candidate; count must equal "
                 "`evaluated`, which is the fixture's face count",
        ),
        dict(
            name="rule_never_plate", fixture=PLATE,
            predicate={"predicate": "always", "value": False},
            faces=0, area=0.0,
            rule="the empty preview: a rule that matches nothing must report "
                 "zero rather than failing",
        ),

        # -- internal / external ----------------------------------------
        dict(
            name="rule_is_internal_plate", fixture=PLATE,
            predicate={"predicate": "is_internal", "internal": True},
            faces=3, area=sum(p["bore"]),
            rule="§6.1 'select internal or external faces': the three bores "
                 "are the wetted internal surfaces",
        ),
        dict(
            name="rule_is_external_plate", fixture=PLATE,
            predicate={"predicate": "is_internal", "internal": False},
            faces=6, area=2 * p["cap"] + 2 * p["end"] + 2 * p["side"],
            rule="the complement: 9 - 3 = 6, and the two partitions sum to "
                 "the whole surface area",
        ),

        # -- loop count (12.8: a face with more than one loop has a hole) --
        #
        # These are new-in-this-revision: `loop_count` read a field the face
        # extraction never filled, and the field defaulted to 1, so the
        # commonest loop rule of all -- "faces with a single boundary loop" --
        # admitted every face of every model. The two cases below pin the
        # measured partition instead.
        dict(
            name="rule_loop_count_pierced_caps_plate", fixture=PLATE,
            predicate={"predicate": "loop_count", "minimum": 4},
            faces=2, area=2 * p["cap"],
            rule="each cap of the plate is pierced by all three bores, so it "
                 "is bounded by one outer loop plus three hole loops = 4; no "
                 "other face of the fixture reaches four, because a rectangle "
                 "is bounded by one loop and a bore's lateral face by its two "
                 "end circles at most",
        ),
        dict(
            name="rule_loop_count_unpierced_plate", fixture=PLATE,
            predicate={"predicate": "not",
                       "term": {"predicate": "loop_count", "minimum": 4}},
            faces=7, area=2 * p["end"] + 2 * p["side"] + sum(p["bore"]),
            rule="the complement over a nine-face shape: 9 - 2 = 7, and the "
                 "two partitions sum to the whole surface area",
        ),

        # -- opening / free-edge status (12.8) ---------------------------
        #
        # The closed-solid half of the pair. These goldens are zero and four
        # non-zero counts elsewhere would be the defect: the fields used to
        # default to `not an opening` and `no free edges`, so a zero here
        # certified nothing. Now the plate is measured and the shell below
        # answers the same questions the other way, which is what separates a
        # measurement from a default.
        dict(
            name="rule_no_openings_on_closed_plate", fixture=PLATE,
            predicate={"predicate": "is_opening", "opening": True},
            faces=0, area=0.0,
            rule="the plate is a closed solid: every edge is shared by exactly "
                 "two faces, so no face carries a free edge and none bounds an "
                 "opening",
        ),
        dict(
            name="rule_not_an_opening_closed_plate", fixture=PLATE,
            predicate={"predicate": "is_opening", "opening": False},
            faces=9, area=(2 * p["cap"] + 2 * p["end"] + 2 * p["side"]
                           + sum(p["bore"])),
            rule="the complement on a closed solid is every face; a measured "
                 "'no' about all nine, where the fabricated default asserted "
                 "the same thing about faces nobody had looked at",
        ),
        dict(
            name="rule_no_free_edges_on_closed_plate", fixture=PLATE,
            predicate={"predicate": "free_edges", "minimum": 1},
            faces=0, area=0.0,
            rule="no face of a closed solid has a free edge -- including the "
                 "three bores, whose seam belongs to one face and is not a "
                 "boundary",
        ),
        dict(
            name="rule_is_opening_shell_walls", fixture=SHELL,
            predicate={"predicate": "is_opening", "opening": True},
            faces=4, area=h["walls"],
            rule="dropping the top face leaves its four edges used by one wall "
                 "each; a face carrying a free edge bounds an opening, so the "
                 "four walls match and the floor does not",
        ),
        dict(
            name="rule_free_edges_shell_walls", fixture=SHELL,
            predicate={"predicate": "free_edges", "minimum": 1},
            faces=4, area=h["walls"],
            rule="one free edge per wall (the edge the removed top used to "
                 "share) and none on the floor, whose four edges are still "
                 "shared with the walls",
        ),
        dict(
            name="rule_free_edges_two_per_face_shell", fixture=SHELL,
            predicate={"predicate": "free_edges", "minimum": 2},
            faces=0, area=0.0,
            rule="no wall carries two: each shares its other three edges, two "
                 "vertically with its neighbours and one with the floor",
        ),
        dict(
            name="rule_shell_floor_is_not_an_opening", fixture=SHELL,
            predicate={"predicate": "is_opening", "opening": False},
            faces=1, area=h["floor"],
            rule="the retained cap is the one face all of whose edges are "
                 "still shared, so it alone is not an opening",
        ),

        # -- length (6.1: select edges by length) ------------------------
        dict(
            name="rule_length_range_admits_no_face_plate", fixture=PLATE,
            predicate={"predicate": "length_range", "minimum": 0.0},
            faces=0, area=0.0,
            rule="a face has no length, so an edge-length rule admits none of "
                 "the nine; the field defaulted to 0.0, which made an "
                 "unbounded-below length range match every face there is",
        ),
    ]
    return cases


def evaluate_cases():
    """SEM.RULE.EVALUATE: the same engine reached through the naming path."""
    p = plate_areas()
    s = slot_areas()
    r1 = PLATE["bores"][0]["radius"]
    bore_r1 = p["bore"][0] + p["bore"][1]
    return [
        dict(
            name="eval_radius_equals_small_bore_plate", fixture=PLATE,
            predicate={"predicate": "radius_equals", "value": float(r1), "tolerance": 1e-6},
            faces=2, area=bore_r1, evaluated=9,
            rule="§12.8 'rules must be previewable and must report how many "
                 "entities they match': count is the two same-radius bores "
                 "and `evaluated` is the fixture's nine faces",
        ),
        dict(
            name="eval_statistics_planes_plate", fixture=PLATE,
            predicate={"predicate": "surface_type", "surface_type": "plane"},
            faces=6, area=2 * p["cap"] + 2 * p["end"] + 2 * p["side"], evaluated=9,
            min_area=p["end"], max_area=p["cap"],
            rule="§6.1 'display selection statistics': min and max area over "
                 "the six planar faces are W*H and the pierced cap",
        ),
        dict(
            name="eval_parity_with_direct_slot_tops", fixture=SLOT,
            predicate={"predicate": "bounding_box_side", "side": "zmax",
                       "tolerance": 1e-6},
            faces=2, area=s["top_low_x"] + s["top_high_x"], evaluated=10,
            parity_with="DIRECT.SELECT.RULE",
            rule="§6.1 forbids separate incompatible selection models: the "
                 "direct and the semantic path must return the identical "
                 "reference list for the identical rule",
        ),
        dict(
            name="eval_reinvoke_stable_plate", fixture=PLATE,
            predicate={"predicate": "is_internal", "internal": True},
            faces=3, area=sum(p["bore"]), evaluated=9,
            previous="@expected",
            diff={"added": 0, "removed": 0, "retained": 3, "stable": True, "churn": 0},
            rule="§6.1 'reinvoke a saved selection': re-evaluated against "
                 "unchanged geometry the rule must report zero churn",
        ),
        dict(
            name="eval_reinvoke_churn_plate", fixture=PLATE,
            predicate={"predicate": "radius_equals", "value": float(r1), "tolerance": 1e-6},
            faces=2, area=bore_r1, evaluated=9,
            previous="@first_only",
            diff={"added": 1, "removed": 0, "retained": 1, "stable": False, "churn": 1},
            rule="given a previous match holding only the first of the two "
                 "same-radius bores, the diff is exactly one addition, one "
                 "retention and no removals",
        ),
        dict(
            name="eval_explain_terms_plate", fixture=PLATE,
            predicate={"predicate": "and", "terms": [
                {"predicate": "surface_type", "surface_type": "cylinder"},
                {"predicate": "radius_equals", "value": float(r1), "tolerance": 1e-6}]},
            faces=2, area=bore_r1, evaluated=9,
            explain=[
                {"predicate": "surface_type", "admits": 3},
                {"predicate": "radius_equals", "admits": 2},
            ],
            rule="per-term admission counts diagnose an empty preview: the "
                 "surface-type term alone admits the three bores, the radius "
                 "term alone admits the two equal ones, and the conjunction "
                 "admits two",
        ),
    ]


def group_cases():
    """SEM.SELECTION.SAVE: §12.7 named-selection groups.

    `identity` is not a count and not a measurement: it is §12.7's statement
    that a saved group is identified by its `selection_id` and not by its name,
    which is what lets a rename leave every pointer at the group intact. It can
    only be certified as an invariant -- the ID is a minted ULID, so a literal
    golden would be a transcription -- and there are exactly two things to say
    about it. It must exist, and re-saving the same group (which is how §6.1's
    static -> rule conversion is expressed) must not replace it.
    """
    p = plate_areas()
    r1 = PLATE["bores"][0]["radius"]
    return [
        dict(
            name="group_static_bores_plate", fixture=PLATE,
            mode="static",
            members_from={"predicate": "is_internal", "internal": True},
            member_count=3, identity={"assigned": True},
            rule="§12.7 static: an explicit current entity list. The list is "
                 "produced by a rule whose count is closed form (three "
                 "bores), then saved as members",
        ),
        dict(
            name="group_rule_bores_plate", fixture=PLATE,
            mode="rule",
            rule_predicate={"predicate": "is_internal", "internal": True},
            member_count=0, resolves_to=3, identity={"assigned": True},
            rule="§12.7 rule-based: recalculated from geometric predicates, "
                 "so it stores no members and resolves to the three bores",
        ),
        dict(
            name="group_hybrid_bores_plate", fixture=PLATE,
            mode="hybrid",
            members_from={"predicate": "is_internal", "internal": True},
            rule_predicate={"predicate": "radius_equals", "value": float(r1),
                            "tolerance": 1e-6},
            member_count=3, resolves_to=2, identity={"assigned": True},
            rule="§12.7 hybrid: history proposes, rule validates. Three "
                 "proposed members are narrowed by the radius rule to the "
                 "two equal-radius bores",
        ),
        dict(
            name="group_convert_static_to_rule_plate", fixture=PLATE,
            mode="rule", convert_from="static",
            members_from={"predicate": "is_internal", "internal": True},
            rule_predicate={"predicate": "is_internal", "internal": True},
            member_count=0, resolves_to=3, replaced=True,
            identity={"assigned": True, "preserved_on_replace": True},
            rule="§6.1 'convert a saved selection into a dynamic rule': the "
                 "static group is re-saved under the same name carrying a "
                 "rule; the mode moves static -> rule, `replaced` is true, "
                 "the rule resolves to the same three faces, and the group "
                 "keeps the selection_id it was minted with -- a conversion "
                 "that reissued the ID would break every pointer at the "
                 "group at the moment the user widened it",
        ),
    ]


# ------------------------------------------------------------------ emit


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _round(value):
    if isinstance(value, float):
        return round(value, 9)
    if isinstance(value, list):
        return [_round(v) for v in value]
    if isinstance(value, dict):
        return {k: _round(v) for k, v in value.items()}
    return value


#: Fixture id -> (geometry_class, source). Absent means the default below:
#: a solid this product authored. The open shell is neither -- FoamCAD cannot
#: author one, and the class a user meets it in is an import -- so it says so
#: rather than being filed under a class it does not belong to.
_FIXTURE_CLASS = {
    SHELL["id"]: ("open_shell", "imported"),
}


def _yaml(case_id, operation, family, description, truth):
    """A human-readable companion to truth.json (the check reads the JSON)."""
    geometry_class, source = _FIXTURE_CLASS.get(
        truth["fixture"]["id"], ("analytic_solid", "native")
    )
    return (
        "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
        "#   python corpus/select/authoring/author_cases.py\n"
        "#\n"
        "# Goldens are construction arithmetic over the fixture's chosen\n"
        "# dimensions, NOT values read back from the operation under test.\n"
        "# Faces are named by geometric selector, never by index.\n"
        f"case_id: {case_id}\n"
        f"operation: {operation}\n"
        f"family: {family}\n"
        f"geometry_class: {geometry_class}\n"
        f"source: {source}\n"
        f'description: "{description}"\n'
        f"fixture: {truth['fixture']['id']}\n"
        "tolerance_basis:\n"
        f"  derived_tol_rel: {TOL_REL}\n"
        "  counts_are_exact: true\n"
        "expect:\n"
        "  status: COMMITTED\n"
        f"  matched_faces: {truth['analytic']['matched_faces']}\n"
        f"  matched_area: {{ value: {truth['analytic']['matched_area_mm2']}, "
        f"unit: mm^2, tol_rel: {TOL_REL} }}\n"
        "  semantically_inert: true\n"
        "determinism:\n"
        "  repeat: 3\n"
        "  identical: true\n"
    )


def emit(family, operation, cases, index):
    written = 0
    for case in cases:
        name = case["name"]
        case_id = f"select.{family}.{name}"
        truth = {
            "case_id": case_id,
            "operation": operation,
            "family": family,
            "fixture": case["fixture"],
            "analytic": {
                "matched_faces": case["faces"] if "faces" in case else case.get("member_count"),
                "matched_area_mm2": _round(float(case.get("area", 0.0))),
                "rule": case["rule"],
            },
            "tolerance_basis": {
                "derived_tol_rel": TOL_REL,
                "counts_are_exact": True,
            },
            "expect": {"semantically_inert": True},
        }
        for key in ("intent", "seed", "predicate", "reference_selector",
                    "reference_selector_all", "evaluated", "min_area",
                    "max_area", "previous", "diff", "explain", "parity_with",
                    "mode", "members_from", "rule_predicate", "member_count",
                    "resolves_to", "replaced", "convert_from", "identity"):
            if key in case:
                truth[key] = _round(case[key])

        case_dir = _ROOT / family / name
        _write(case_dir / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        _write(case_dir / "case.yaml",
               _yaml(case_id, operation, family, case["rule"].split(";")[0], truth))
        written += 2

        entry = {
            "case": f"{family}/{name}",
            "operation": operation,
            "fixture": case["fixture"]["id"],
            "matched_faces": truth["analytic"]["matched_faces"],
            "matched_area_mm2": truth["analytic"]["matched_area_mm2"],
        }
        index.append(entry)
        print(f"  {family}/{name:<45} n={entry['matched_faces']:<3} "
              f"A={entry['matched_area_mm2']}")
    return written


FAMILIES = (
    ("intent", "DIRECT.SELECT", intent_cases),
    ("rule", "DIRECT.SELECT.RULE", rule_cases),
    ("evaluate", "SEM.RULE.EVALUATE", evaluate_cases),
    ("group", "SEM.SELECTION.SAVE", group_cases),
)


def main() -> int:
    print("=" * 72)
    print("Authoring corpus/select")
    print("=" * 72)

    all_index = []
    total = 0
    for family, operation, builder in FAMILIES:
        cases = builder()
        print(f"\n[{family}] {operation}")
        family_index = []
        total += emit(family, operation, cases, family_index)
        _write(_ROOT / family / "INDEX.json",
               json.dumps(family_index, indent=2, sort_keys=True) + "\n")
        all_index.extend(family_index)

    _write(_ROOT / "INDEX.json",
           json.dumps(all_index, indent=2, sort_keys=True) + "\n")

    failures = []
    for entry in all_index:
        case_dir = _ROOT / entry["case"]
        for artefact in (case_dir / "case.yaml", case_dir / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{entry['case']}: {artefact.name} not written")

    print("\n" + "=" * 72)
    if failures:
        print(f"AUTHORING FAILED: {len(failures)}")
        for f in failures:
            print(f"  - {f}")
    else:
        print(f"AUTHORED {len(all_index)} cases ({total + len(FAMILIES) + 1} files) "
              f"into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
