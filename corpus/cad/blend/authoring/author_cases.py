# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the blend corpus (Master Plan WP-I1; artifact 5 §4).

This script is the sole author of corpus/cad/blend, and it emits four families:

  CAD.CHAMFER / CAD.FILLET -- constant blends on the four vertical edges of a
  box. Those edges sit at separate corners and do not interact, so the removed
  volume is exactly four independent prisms/quarter-rounds:

    chamfer(distance c):  removed = 4 * (1/2) c^2 * H          (triangular prisms)
    fillet (radius   r):  removed = 4 * (1 - pi/4) r^2 * H     (corner quarter-rounds)

  CAD.FILLET.VARIABLE -- the same four edges, radius running r1 -> r2. Here the
  volume has NO clean closed form, and this script does not invent one. See
  `_variable_case` for exactly which properties are certified and which one is
  recorded as uncertified, with the reason.

  CAD.DRAFT -- a box tapered about its bottom face. This one IS closed-form:
  the drafted solid is a frustum, and integrating its rectangular section

    V = L*W*H -+ tan(a)*(L+W)*H^2 + (4/3)*tan(a)^2*H^3

  gives the volume exactly (`-` tapering inward, `+` outward).

Plus refusal cases. §3.10 asks that nothing uncertified present itself as
certified, and a configuration the kernel cannot build is part of what these
two operations are: the refusal threshold is derived in closed form here, so
"it refuses" is a golden and not an observation.

**Every golden is that arithmetic, never a number read back from the operation
under test.** The check selects the four Z-parallel edges and the drafted faces
by geometry, not by a guessed index, so the arithmetic is the whole truth.

Pure Python (no CAD kernel): the golden is arithmetic on chosen dimensions.
Deterministic.

Run:  python corpus/cad/blend/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

# One box everywhere: 40 x 40 x 60 (V = 96000). Vertical edge length H = 60.
L = W = 40
H = 60
V_BOX = float(L * W * H)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _chamfer_removed(c):
    return 4 * 0.5 * c * c * H


def _fillet_removed(r):
    return 4 * (1 - math.pi / 4) * r * r * H


CASES = [
    ("chamfer_4_vertical_edges", "CAD.CHAMFER", "distance", 5,
     _chamfer_removed(5), 1e-9, "chamfer the four vertical edges 5 mm"),
    ("fillet_4_vertical_edges", "CAD.FILLET", "radius", 5,
     _fillet_removed(5), 1e-6, "fillet the four vertical edges r=5 mm"),
    ("chamfer_4_vertical_edges_3mm", "CAD.CHAMFER", "distance", 3,
     _chamfer_removed(3), 1e-9, "chamfer the four vertical edges 3 mm"),
    ("fillet_4_vertical_edges_8mm", "CAD.FILLET", "radius", 8,
     _fillet_removed(8), 1e-6, "fillet the four vertical edges r=8 mm"),
]


# -------------------------------------------------- variable-radius fillets


def _corner_removed(radius, height):
    """Material a CONSTANT blend of `radius` takes off four vertical edges.

    Valid only while the four corner blends stay apart, i.e. 2*radius <= the
    shorter plan dimension. Every case below honours that.
    """
    return 4 * (1 - math.pi / 4) * radius * radius * height


#: (case, L, W, H, r_start, r_end, mirror_case_or_None)
#:
#: The third entry is the mirror of the first: same box, radii swapped. A
#: fillet running r1 -> r2 up the edge and one running r2 -> r1 are reflections
#: of each other through the box's own mid-height plane, and the box is
#: symmetric under that reflection -- so the two solids are congruent and hold
#: exactly the same material. That is a closed-form equality about a volume
#: whose VALUE is not closed-form, which is why it is worth certifying.
VARIABLE_CASES = [
    ("fillet_variable_3_to_7_40x40x60", 40, 40, 60, 3, 7,
     "fillet_variable_7_to_3_40x40x60"),
    ("fillet_variable_2_to_6_50x40x30", 50, 40, 30, 2, 6, None),
    ("fillet_variable_7_to_3_40x40x60", 40, 40, 60, 7, 3,
     "fillet_variable_3_to_7_40x40x60"),
]

#: Why the volume of a variable blend is not given a golden here.
_VARIABLE_VOLUME_REASON = (
    "OCCT builds a variable blend as an evolved surface, and its removed "
    "volume is NOT the constant-radius corner rule integrated over a linear "
    "r(z): for the 3 -> 7 mm case that integral gives 94643.716 mm3 where the "
    "kernel gives 94626.738, seventeen cubic millimetres apart. No closed form "
    "for the kernel's own law is derivable from the construction, so this "
    "corpus states BOUNDS that are closed-form and leaves the value open. "
    "Recording the kernel's answer as the golden would certify nothing -- it "
    "would only assert that the operation agrees with itself (3.10)."
)


def _variable_case(name, length, width, height, r_start, r_end, mirror):
    """One CAD.FILLET.VARIABLE case: everything derivable, and nothing else.

    Certified, all from construction arithmetic:

      * topology -- 6 box faces plus one blend face per edge = 10; 12 box edges
        less the 4 consumed, plus 4 per blend (2 seams + a top and bottom arc)
        = 24; each of the 8 box corner vertices splits into the two ends of an
        arc = 16.
      * bounding box -- a blend of a CONVEX vertical edge removes material from
        inside the box, and the six planar faces keep their planes, so the
        extent is the box's own.
      * volume bounds -- the section at height z is a corner of some radius
        r(z) strictly between r_start and r_end, so the material removed is
        strictly between what the two constant blends remove. Both endpoints
        are the exact constant-blend closed form.
      * mirror symmetry, where a mirror case exists (see VARIABLE_CASES).

    Uncertified, with the reason recorded rather than a number invented: the
    volume itself.
    """
    volume_box = float(length * width * height)
    r_lo, r_hi = float(min(r_start, r_end)), float(max(r_start, r_end))
    # Larger radius removes more material, so it gives the LOWER volume.
    lower = volume_box - _corner_removed(r_hi, height)
    upper = volume_box - _corner_removed(r_lo, height)

    analytic = {
        "volume_box_mm3": volume_box,
        "volume_certified": False,
        "volume_uncertified_reason": _VARIABLE_VOLUME_REASON,
        "volume_bounds_mm3": {
            "lower_exclusive": round(lower, 6),
            "upper_exclusive": round(upper, 6),
            "rule": "V_box - 4*(1-pi/4)*r^2*H, at r=max(r1,r2) and r=min(r1,r2)",
            "derivation": (
                "r(z) runs strictly between r1 and r2 along the edge, so the "
                "removed material is strictly between the two constant blends"
            ),
        },
        "topology": {"faces": 10, "edges": 24, "vertices": 16, "solids": 1},
        "topology_rule": "faces 6+n, edges 12-n+4n, vertices 8*2, for n=4 vertical edges",
        "bounding_box_certified": True,
        "bounding_box_mm": {
            "min": [0.0, 0.0, 0.0],
            "max": [float(length), float(width), float(height)],
        },
        "bounding_box_rule": (
            "unchanged from the base box: blending a convex edge removes "
            "material inward and leaves all six planar faces in their planes"
        ),
    }
    if mirror:
        analytic["mirror_case"] = mirror
        analytic["mirror_rule"] = (
            "r1->r2 and r2->r1 on a box symmetric about its mid-height are "
            "reflections of one another, hence equal in material"
        )

    truth = {
        "case_id": f"cad.blend.{name}",
        "operation": "CAD.FILLET.VARIABLE",
        "base": {"type": "box", "length": length, "width": width, "height": height},
        "edge_selection": "vertical",
        "radius_start": r_start,
        "radius_end": r_end,
        "analytic": analytic,
        "expect": {"succeeds": True, "solids": 1, "valid": True},
        "tolerance_basis": {
            "derived_tol_rel": 1e-06,
            "bounds_tol_rel": 0.0,
            "mirror_tol_rel": 1e-09,
            "bounding_box_tol_mm": 1e-06,
            "note": (
                "bounds are strict inequalities, so they need no tolerance; the "
                "mirror pair is a congruence, so its tolerance covers only "
                "kernel round-off"
            ),
        },
    }

    case_yaml = (
        "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
        "#   python corpus/cad/blend/authoring/author_cases.py\n"
        "#\n"
        "# The VOLUME of a variable blend has no closed form and is deliberately\n"
        "# NOT given a golden here (see expect.volume_certified). Topology,\n"
        "# bounding box and the volume bounds are closed-form; they are the\n"
        "# certified properties. Nothing below is read from CAD.FILLET.VARIABLE.\n"
        f"case_id: cad.blend.{name}\n"
        "operation: CAD.FILLET.VARIABLE\n"
        "geometry_class: analytic_solid\n"
        "source: native\n"
        f'description: "variable fillet r={r_start} -> {r_end} mm on the four vertical edges"\n'
        "input:\n"
        "  units: mm\n"
        "  base: { type: box, length: %d, width: %d, height: %d }\n" % (length, width, height)
        + "  edge_selection: vertical\n"
        + f"  radius_start: {r_start}\n"
        + f"  radius_end: {r_end}\n"
        + "tolerance_basis:\n"
        "  derived_tol_rel: 1e-06\n"
        "  note: bounds are strict; the mirror pair is a congruence\n"
        "expect:\n"
        "  status: COMMITTED\n"
        "  solids: 1\n"
        "  valid: true\n"
        "  faces: 10\n"
        "  edges: 24\n"
        "  vertices: 16\n"
        "  volume_certified: false\n"
        f"  volume_gt: {round(lower, 6)}\n"
        f"  volume_lt: {round(upper, 6)}\n"
        "  bounding_box: { min: [0, 0, 0], max: [%d, %d, %d] }\n" % (length, width, height)
        + "determinism:\n"
        "  repeat: 3\n"
        "  identical: true\n"
    )

    index_entry = {
        "case": name,
        "operation": "CAD.FILLET.VARIABLE",
        "volume_mm3": None,
        "volume_certified": False,
        "volume_bounds_mm3": [round(lower, 6), round(upper, 6)],
    }
    return case_yaml, truth, index_entry


# ------------------------------------------------------------------- drafts


def _draft_volume(length, width, height, angle_deg, outward):
    """Exact volume of a box tapered on all four sides about its base face.

    The neutral plane is the z=0 face, so the section at height z is
    (L -+ 2*t*z) by (W -+ 2*t*z) with t = tan(angle). Integrating over
    0 <= z <= H:

        V = L*W*H -+ t*(L+W)*H^2 + (4/3)*t^2*H^3

    The quadratic term keeps its sign either way, because it comes from the
    product of the two tapered dimensions.
    """
    t = math.tan(math.radians(angle_deg))
    sign = 1.0 if outward else -1.0
    return (
        length * width * height
        + sign * t * (length + width) * height * height
        + (4.0 / 3.0) * t * t * height ** 3
    )


#: (case, L, W, H, angle_deg, outward)
DRAFT_CASES = [
    ("draft_box_40x40x60_5deg_inward", 40, 40, 60, 5, False),
    ("draft_box_50x50x30_3deg_inward", 50, 50, 30, 3, False),
    ("draft_box_40x40x60_5deg_outward", 40, 40, 60, 5, True),
]


def _draft_case(name, length, width, height, angle_deg, outward):
    """One CAD.DRAFT case. Unlike the variable blend, this one is fully exact.

    A drafted box is a frustum: six planar faces, twelve edges, eight vertices,
    all of which survive the taper. So topology, bounding box AND volume are
    every one of them closed-form, and the case certifies all three.
    """
    t = math.tan(math.radians(angle_deg))
    volume = _draft_volume(length, width, height, angle_deg, outward)
    reach = t * height  # how far each drafted face travels at the far end

    if outward:
        box_min = [-reach, -reach, 0.0]
        box_max = [length + reach, width + reach, float(height)]
    else:
        box_min = [0.0, 0.0, 0.0]
        box_max = [float(length), float(width), float(height)]

    truth = {
        "case_id": f"cad.blend.{name}",
        "operation": "CAD.DRAFT",
        "base": {"type": "box", "length": length, "width": width, "height": height},
        "face_selection": "side",
        "neutral_face_selection": "bottom",
        "angle_deg": angle_deg,
        "outward": outward,
        "analytic": {
            "volume_mm3": round(volume, 6),
            "volume_certified": True,
            "rule": "L*W*H -+ tan(a)*(L+W)*H^2 + (4/3)*tan(a)^2*H^3",
            "derivation": (
                "the section at height z is (L -+ 2*tan(a)*z) by "
                "(W -+ 2*tan(a)*z); integrate over 0 <= z <= H"
            ),
            "topology": {"faces": 6, "edges": 12, "vertices": 8, "solids": 1},
            "topology_rule": "a drafted box is a frustum: the taper moves faces, it does not add any",
            "bounding_box_certified": True,
            "bounding_box_mm": {
                "min": [round(v, 6) for v in box_min],
                "max": [round(v, 6) for v in box_max],
            },
            "bounding_box_rule": (
                "the neutral section keeps the base dimensions; the far end "
                "moves tan(a)*H per side"
            ),
        },
        "expect": {"succeeds": True, "solids": 1, "valid": True},
        "tolerance_basis": {
            "derived_tol_rel": 1e-09,
            "bounding_box_tol_mm": 1e-06,
            "note": "frustum volume is exact; the tolerance covers kernel round-off only",
        },
    }

    direction = "outward" if outward else "inward"
    case_yaml = (
        "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
        "#   python corpus/cad/blend/authoring/author_cases.py\n"
        "#\n"
        "# Golden volume is the closed-form frustum integral,\n"
        "# NOT read from CAD.DRAFT.\n"
        f"case_id: cad.blend.{name}\n"
        "operation: CAD.DRAFT\n"
        "geometry_class: analytic_solid\n"
        "source: native\n"
        f'description: "draft the four side faces {angle_deg} deg {direction} about the bottom face"\n'
        "input:\n"
        "  units: mm\n"
        "  base: { type: box, length: %d, width: %d, height: %d }\n" % (length, width, height)
        + "  face_selection: side\n"
        + "  neutral_face_selection: bottom\n"
        + f"  angle_deg: {angle_deg}\n"
        + f"  outward: {'true' if outward else 'false'}\n"
        + "tolerance_basis:\n"
        "  derived_tol_rel: 1e-09\n"
        "  note: frustum volume is exact\n"
        "expect:\n"
        "  status: COMMITTED\n"
        "  solids: 1\n"
        "  valid: true\n"
        "  faces: 6\n"
        "  edges: 12\n"
        "  vertices: 8\n"
        f"  volume: {{ value: {round(volume, 6)}, unit: mm^3, tol_rel: 1e-09 }}\n"
        "  bounding_box: { min: [%s, %s, %s], max: [%s, %s, %s] }\n"
        % tuple(f"{round(v, 6)}" for v in (*box_min, *box_max))
        + "determinism:\n"
        "  repeat: 3\n"
        "  identical: true\n"
    )

    index_entry = {
        "case": name,
        "operation": "CAD.DRAFT",
        "volume_mm3": round(volume, 6),
        "volume_certified": True,
    }
    return case_yaml, truth, index_entry


# ---------------------------------------------------------------- refusals

#: (case, operation, description, analytic-block, input-block-as-yaml)
#:
#: §3.10: where the kernel or the handler cannot honour a configuration, the
#: operation must refuse and say why -- not produce something plausible. Each
#: threshold below is derived, so "it refuses" is a golden and not a report.
REFUSAL_CASES = [
    {
        "case": "fillet_variable_refusal_3_to_25_40x40x60",
        "operation": "CAD.FILLET.VARIABLE",
        "description": "variable fillet whose large end exceeds half the plan width",
        "input": {
            "base": {"type": "box", "length": 40, "width": 40, "height": 60},
            "edge_selection": "vertical",
            "radius_start": 3,
            "radius_end": 25,
        },
        "analytic": {
            "refusal_threshold_mm": 20.0,
            "rule": "adjacent corner blends on a face of width L collide once r > L/2",
            "derivation": (
                "two blends on the same 40 mm face each consume r of it, so "
                "they meet at r = 20; the requested 25 mm end overruns that by "
                "5 mm and no blend surface exists"
            ),
        },
        "expect_contains": "variable blends is uneven",
    },
    {
        "case": "draft_refusal_40x40x60_25deg",
        "operation": "CAD.DRAFT",
        "description": "inward draft whose taper closes the section before the far end",
        "input": {
            "base": {"type": "box", "length": 40, "width": 40, "height": 60},
            "face_selection": "side",
            "neutral_face_selection": "bottom",
            "angle_deg": 25,
            "outward": False,
        },
        "analytic": {
            "refusal_threshold_deg": round(math.degrees(math.atan(1.0 / 3.0)), 6),
            "rule": "an inward draft survives to the far end only while L - 2*tan(a)*H > 0",
            "derivation": (
                "L=40, H=60 gives tan(a) < 1/3, i.e. a < 18.434949 deg; at 25 "
                "deg the section is 40 - 2*tan(25)*60 = -15.96 mm wide, so the "
                "solid inverts before z=H"
            ),
        },
        "expect_contains": "taper closes the section",
    },
    {
        "case": "draft_refusal_curved_neutral_cyl_r20_h40",
        "operation": "CAD.DRAFT",
        "description": "draft whose nominated neutral face is a cylinder, not a plane",
        "input": {
            "base": {"type": "cylinder", "radius": 20, "height": 40},
            "face_selection": "planar",
            "neutral_face_selection": "curved",
            "angle_deg": 5,
            "outward": False,
        },
        "analytic": {
            "rule": "a draft angle is measured about a face's trace on a PLANE",
            "derivation": (
                "the lateral face of a cylinder is a Cylinder surface, so it "
                "has no planar trace for the drafted face to rotate about; the "
                "operation is undefined and must say so rather than guess a "
                "substitute plane -- this row's known limitation is exactly "
                "'Neutral-plane selection sensitive'"
            ),
        },
        "expect_contains": "is a Cylinder, not a plane",
    },
]


def _refusal_case(spec):
    """One refusal case: the operation must decline, and say why."""
    name = spec["case"]
    truth = {
        "case_id": f"cad.blend.{name}",
        "operation": spec["operation"],
        "input": spec["input"],
        "analytic": spec["analytic"],
        "expect": {
            "succeeds": False,
            "refused": True,
            "message_contains": spec["expect_contains"],
        },
        "tolerance_basis": {
            "derived_tol_rel": 0.0,
            "note": "a refusal is exact: the operation either declines or it does not",
        },
    }

    yaml_input = "".join(
        f"  {key}: {json.dumps(value)}\n" for key, value in sorted(spec["input"].items())
    )
    case_yaml = (
        "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
        "#   python corpus/cad/blend/authoring/author_cases.py\n"
        "#\n"
        "# A REFUSAL case. The threshold below is derived in closed form, so\n"
        "# 'this configuration is refused' is a golden, not an observation.\n"
        f"case_id: cad.blend.{name}\n"
        f"operation: {spec['operation']}\n"
        "geometry_class: analytic_solid\n"
        "source: native\n"
        f'description: "{spec["description"]}"\n'
        "input:\n"
        "  units: mm\n" + yaml_input
        + "tolerance_basis:\n"
        "  derived_tol_rel: 0.0\n"
        "  note: a refusal is exact\n"
        "expect:\n"
        "  status: REFUSED\n"
        "  succeeds: false\n"
        f"  message_contains: {json.dumps(spec['expect_contains'])}\n"
        "determinism:\n"
        "  repeat: 3\n"
        "  identical: true\n"
    )

    index_entry = {
        "case": name,
        "operation": spec["operation"],
        "volume_mm3": None,
        "expect_refused": True,
    }
    return case_yaml, truth, index_entry


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print(f"Authoring corpus/cad/blend  (box {L}x{W}x{H}, V={V_BOX})")
    print("=" * 72)

    for name, op, size_param, size, removed, tol, description in CASES:
        golden = V_BOX - removed
        case_dir = _ROOT / name
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/cad/blend/authoring/author_cases.py\n"
            "#\n"
            "# Golden volume is closed-form (four independent corner blends),\n"
            f"# NOT read from {op}.\n"
            f"case_id: cad.blend.{name}\n"
            f"operation: {op}\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{description}"\n'
            "input:\n"
            "  units: mm\n"
            "  base: { type: box, length: %d, width: %d, height: %d }\n" % (L, W, H)
            + "  edge_selection: vertical\n"
            + f"  {size_param}: {size}\n"
            + "tolerance_basis:\n"
            f"  derived_tol_rel: {tol:.0e}\n"
            "  note: four separate corners; removed volume is exact\n"
            "expect:\n"
            "  status: COMMITTED\n"
            "  solids: 1\n"
            "  valid: true\n"
            f"  volume: {{ value: {round(golden, 6)}, unit: mm^3, tol_rel: {tol:.0e} }}\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)

        truth = {
            "case_id": f"cad.blend.{name}",
            "operation": op,
            "base": {"type": "box", "length": L, "width": W, "height": H},
            "edge_selection": "vertical",
            "size_param": size_param,
            "size": size,
            "analytic": {
                "volume_box_mm3": V_BOX,
                "removed_mm3": round(removed, 6),
                "volume_mm3": round(golden, 6),
                "rule": ("4*(1/2)*c^2*H" if op == "CAD.CHAMFER" else "4*(1-pi/4)*r^2*H"),
            },
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": tol,
                                "note": "four independent corner blends; closed-form removed volume"},
        }
        _write(case_dir / "expected" / "truth.json", json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": op, "volume_mm3": round(golden, 6)})
        print(f"  {name:<42} {op:<20} removed={removed:.4f} golden={golden:.4f}")

    authored = [name for name, *_ in CASES]

    for spec in VARIABLE_CASES:
        case_yaml, truth, entry = _variable_case(*spec)
        _write(_ROOT / spec[0] / "case.yaml", case_yaml)
        _write(_ROOT / spec[0] / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append(entry)
        authored.append(spec[0])
        lo, hi = entry["volume_bounds_mm3"]
        print(f"  {spec[0]:<42} {'CAD.FILLET.VARIABLE':<20} "
              f"V in ({lo:.4f}, {hi:.4f}), value UNCERTIFIED")

    for spec in DRAFT_CASES:
        case_yaml, truth, entry = _draft_case(*spec)
        _write(_ROOT / spec[0] / "case.yaml", case_yaml)
        _write(_ROOT / spec[0] / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append(entry)
        authored.append(spec[0])
        print(f"  {spec[0]:<42} {'CAD.DRAFT':<20} golden={entry['volume_mm3']:.4f}")

    for spec in REFUSAL_CASES:
        case_yaml, truth, entry = _refusal_case(spec)
        _write(_ROOT / spec["case"] / "case.yaml", case_yaml)
        _write(_ROOT / spec["case"] / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append(entry)
        authored.append(spec["case"])
        print(f"  {spec['case']:<42} {spec['operation']:<20} REFUSAL")

    # Sorted by case name: the index must not depend on the order the families
    # happen to be emitted in, or a reordering here would show up as a corpus
    # diff that changed nothing.
    _write(_ROOT / "INDEX.json",
           json.dumps(sorted(index, key=lambda e: e["case"]), indent=2, sort_keys=True) + "\n")

    written = 0
    for name in authored:
        for artefact in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")
            else:
                written += 1

    print("\n" + "=" * 72)
    if failures:
        print(f"AUTHORING FAILED: {len(failures)}")
        for f in failures:
            print(f"  - {f}")
    else:
        print(f"AUTHORED {len(authored)} cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
