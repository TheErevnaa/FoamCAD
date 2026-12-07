# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the inspection corpus (Master Plan §6.7; artifact 5 §4).

WHAT THIS CERTIFIES
-------------------
`corpus/cad/measure` certifies CAD.MEASURE's volume and surface area on two
primitives. §6.7 asks for more than two numbers, and CAD.MEASURE reports more
than two: it also returns centre of mass, a bounding box, the solid/face/edge/
vertex counts, and validity and closure flags. None of those had a golden.

These cases supply one, for every property the operation actually reports, on
primitives *and* on composites whose properties are still closed form:

    volume            §6.7 "Volume"
    area              §6.7 "Surface area"
    center_of_mass    §6.7 "Center of mass"
    bounding_box      §6.7 "Bounding dimensions" and "Coordinate readout"
    faces/edges/verts topology, which is what makes the areas checkable
    is_closed/valid   the precondition every other number depends on

**EVERY GOLDEN IS CONSTRUCTION ARITHMETIC, NEVER A MEASURED VALUE.**

Composite centres of mass are first moments over the construction operands:

    com = (sum_i m_i * c_i) / (sum_i m_i)      m_i signed: added or removed

which is arithmetic on the dimensions chosen here, not a centroid read back
from the kernel.

WHY THE TORUS BOUND IS NOW CERTIFIED
-----------------------------------
It was not. `Shape.BoundBox` is a GUARANTEED-enclosing bound rather than the
smallest one: OCCT bounds a toroidal face by the control polygon of its
rational spline form, so the reported box exceeded the true extent by exactly
1/cos(pi/8) in the two radial directions -- 41.1309 against a true 38 for
R=31, r=7. The closed form was recorded and deliberately NOT asserted, because
authoring the reported number as a golden would have certified the
approximation as if it were the answer.

That was the right call while it stood, and the finding it produced is what
got fixed: `CAD.MEASURE` now uses `optimalBoundingBox`, which computes the real
extent. So the closed form 2*(R+r) is asserted directly, and this case is a
regression guard for a defect that a looser golden would have hidden forever.

Run:  python corpus/measure/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

TOL_REL = 1e-9      # closed forms against a kernel that agrees to ~1e-12
TOL_ABS_MM = 1e-6   # coordinates: absolute, because a centroid may be zero


# ------------------------------------------------------------- primitives


def box(l, w, h):
    return dict(
        fixture={"id": f"box_{l}x{w}x{h}", "builder": "primitive",
                 "params": {"type": "box", "length": l, "width": w, "height": h}},
        volume=float(l * w * h),
        area=float(2 * (l * w + l * h + w * h)),
        com=[l / 2.0, w / 2.0, h / 2.0],
        bbox={"min": [0.0, 0.0, 0.0], "max": [float(l), float(w), float(h)]},
        counts={"solids": 1, "faces": 6, "edges": 12, "vertices": 8},
        formulas={"volume": "l*w*h", "area": "2*(lw+lh+wh)",
                  "com": "(l/2, w/2, h/2)",
                  "bbox": "(0,0,0)-(l,w,h)",
                  "counts": "a hexahedron: 6 faces, 12 edges, 8 vertices"},
    )


def cylinder(r, h):
    return dict(
        fixture={"id": f"cylinder_r{r}_h{h}", "builder": "primitive",
                 "params": {"type": "cylinder", "radius": r, "height": h}},
        volume=math.pi * r * r * h,
        area=2 * math.pi * r * (r + h),
        com=[0.0, 0.0, h / 2.0],
        bbox={"min": [-float(r), -float(r), 0.0], "max": [float(r), float(r), float(h)]},
        counts={"solids": 1, "faces": 3},
        formulas={"volume": "pi*r^2*h", "area": "2*pi*r*(r+h)",
                  "com": "(0, 0, h/2) by axial symmetry",
                  "bbox": "(-r,-r,0)-(r,r,h)",
                  "counts": "one lateral cylindrical face and two planar caps"},
    )


def sphere(r):
    return dict(
        fixture={"id": f"sphere_r{r}", "builder": "primitive",
                 "params": {"type": "sphere", "radius": r}},
        volume=4.0 / 3.0 * math.pi * r ** 3,
        area=4.0 * math.pi * r * r,
        com=[0.0, 0.0, 0.0],
        bbox={"min": [-float(r)] * 3, "max": [float(r)] * 3},
        counts={"solids": 1, "faces": 1},
        formulas={"volume": "4/3*pi*r^3", "area": "4*pi*r^2",
                  "com": "the centre, by central symmetry",
                  "bbox": "(-r,-r,-r)-(r,r,r)",
                  "counts": "a single spherical face"},
    )


def cone(r, h):
    slant = math.sqrt(r * r + h * h)
    return dict(
        fixture={"id": f"cone_r{r}_h{h}", "builder": "primitive",
                 "params": {"type": "cone", "radius": r, "height": h}},
        volume=math.pi * r * r * h / 3.0,
        area=math.pi * r * (r + slant),
        com=[0.0, 0.0, h / 4.0],
        bbox={"min": [-float(r), -float(r), 0.0], "max": [float(r), float(r), float(h)]},
        counts={"solids": 1, "faces": 2},
        formulas={"volume": "pi*r^2*h/3", "area": "pi*r*(r + sqrt(r^2+h^2))",
                  "com": "(0, 0, h/4): the centroid of a solid cone lies a "
                         "quarter of the way from base to apex",
                  "bbox": "(-r,-r,0)-(r,r,h)",
                  "counts": "one conical face and one planar base disc"},
    )


def torus(big_r, small_r):
    return dict(
        fixture={"id": f"torus_R{big_r}_r{small_r}", "builder": "primitive",
                 "params": {"type": "torus", "radius1": big_r, "radius2": small_r}},
        volume=2.0 * math.pi ** 2 * big_r * small_r ** 2,
        area=4.0 * math.pi ** 2 * big_r * small_r,
        com=[0.0, 0.0, 0.0],
        bbox=None,  # see the module docstring: OCCT over-reports it
        bbox_closed_form={"min": [-(big_r + small_r), -(big_r + small_r), -float(small_r)],
                          "max": [big_r + small_r, big_r + small_r, float(small_r)]},
        bbox_uncertified_reason=(
            "OCCT bounds a toroidal face by the control polygon of its "
            "rational spline form, which exceeds the true extent by "
            "1/cos(pi/8) radially. The closed form is recorded but not "
            "asserted; the discrepancy is reported as a finding."
        ),
        counts={"solids": 1, "faces": 1},
        formulas={"volume": "2*pi^2*R*r^2 (Pappus)", "area": "4*pi^2*R*r (Pappus)",
                  "com": "the centre, by symmetry",
                  "bbox": "(-(R+r),-(R+r),-r)-((R+r),(R+r),r)",
                  "counts": "a single toroidal face"},
    )


# ------------------------------------------------------------- composites


def slot_block(L, W, H, sx, sw, sd):
    """A block with a full-width slot: the same fixture corpus/select uses."""
    base_m = L * W * H
    cut_m = sw * W * sd
    volume = base_m - cut_m
    # first moments: the whole block minus the removed slab
    cx = (base_m * (L / 2.0) - cut_m * (sx + sw / 2.0)) / volume
    cy = W / 2.0
    cz = (base_m * (H / 2.0) - cut_m * (H - sd / 2.0)) / volume
    area = (L * W                       # bottom
            + sx * W + (L - sx - sw) * W  # two tops
            + sw * W                    # slot floor
            + 2 * (W * sd)              # two slot walls
            + 2 * (W * H)               # two ends
            + 2 * (L * H - sw * sd))    # two sides
    return dict(
        fixture={"id": f"slot_{L}x{W}x{H}", "builder": "box_cut",
                 "base": {"length": L, "width": W, "height": H},
                 "tool": {"length": sw, "width": W + 20, "height": sd + 10,
                          "position": [sx, -10, H - sd]}},
        volume=float(volume),
        area=float(area),
        com=[cx, cy, cz],
        bbox={"min": [0.0, 0.0, 0.0], "max": [float(L), float(W), float(H)]},
        counts={"solids": 1, "faces": 10, "edges": 24, "vertices": 16},
        formulas={
            "volume": "L*W*H - sw*W*sd",
            "area": "L*W + sx*W + (L-sx-sw)*W + sw*W + 2*W*sd + 2*W*H + 2*(L*H - sw*sd)",
            "com": "first moments: (M_box*c_box - M_slab*c_slab)/(M_box - M_slab)",
            "bbox": "the slot is interior, so the block's own extent is unchanged",
            "counts": "Euler: V - E + F = 16 - 24 + 10 = 2 for a genus-0 solid",
        },
    )


def drilled_plate(L, W, H, bores):
    """A plate pierced by through bores of given radii and positions."""
    base_m = L * W * H
    hole_m = [math.pi * b["radius"] ** 2 * H for b in bores]
    volume = base_m - sum(hole_m)
    cx = (base_m * (L / 2.0) - sum(m * b["x"] for m, b in zip(hole_m, bores))) / volume
    cy = (base_m * (W / 2.0) - sum(m * b["y"] for m, b in zip(hole_m, bores))) / volume
    cz = H / 2.0  # every bore is symmetric about mid-thickness
    pierced = L * W - sum(math.pi * b["radius"] ** 2 for b in bores)
    area = (2 * pierced + 2 * (W * H) + 2 * (L * H)
            + sum(2 * math.pi * b["radius"] * H for b in bores))
    return dict(
        fixture={"id": f"plate_{L}x{W}x{H}_bores", "builder": "plate_bores",
                 "base": {"length": L, "width": W, "height": H}, "bores": bores},
        volume=float(volume),
        area=float(area),
        com=[cx, cy, cz],
        bbox={"min": [0.0, 0.0, 0.0], "max": [float(L), float(W), float(H)]},
        counts={"solids": 1, "faces": 6 + len(bores)},
        formulas={
            "volume": "L*W*H - sum(pi*ri^2*H)",
            "area": "2*(L*W - sum(pi*ri^2)) + 2*W*H + 2*L*H + sum(2*pi*ri*H)",
            "com": "first moments of the plate minus each drilled cylinder",
            "bbox": "through bores remove material inside the plate's extent",
            "counts": "six planar faces plus one cylindrical face per bore",
        },
    )


def filleted_block(L, W, H, r):
    """A block with its four vertical edges rounded at one radius."""
    corner_loss = (4 - math.pi) * r * r          # four corners, each r^2 - pi r^2/4
    volume = L * W * H - corner_loss * H
    cap = L * W - corner_loss
    area = (2 * cap + 2 * (W - 2 * r) * H + 2 * (L - 2 * r) * H
            + 4 * (math.pi * r / 2.0) * H)
    return dict(
        fixture={"id": f"fillet_{L}x{W}x{H}_r{r}", "builder": "box_fillet_vertical",
                 "base": {"length": L, "width": W, "height": H}, "radius": r},
        volume=float(volume),
        area=float(area),
        com=[L / 2.0, W / 2.0, H / 2.0],
        bbox={"min": [0.0, 0.0, 0.0], "max": [float(L), float(W), float(H)]},
        counts={"solids": 1, "faces": 10, "edges": 24, "vertices": 16},
        formulas={
            "volume": "L*W*H - (4-pi)*r^2*H",
            "area": "2*(L*W - (4-pi)*r^2) + 2*(W-2r)*H + 2*(L-2r)*H + 4*(pi*r/2)*H",
            "com": "the block's centre: rounding four edges alike keeps both "
                   "planes of symmetry",
            "bbox": "the fillets cut inward, so the extent is unchanged",
            "counts": "4 rounds + 2 ends + 2 sides + 2 caps = 10 faces; "
                      "Euler 16 - 24 + 10 = 2",
        },
    )


def spike(r, h1, h2):
    """A cylinder with a coaxial cone fused on top."""
    m_cyl = math.pi * r * r * h1
    m_cone = math.pi * r * r * h2 / 3.0
    volume = m_cyl + m_cone
    cz = (m_cyl * (h1 / 2.0) + m_cone * (h1 + h2 / 4.0)) / volume
    area = (2 * math.pi * r * h1
            + math.pi * r * math.sqrt(r * r + h2 * h2)
            + math.pi * r * r)
    return dict(
        fixture={"id": f"spike_r{r}_h{h1}_c{h2}", "builder": "cyl_cone_fuse",
                 "radius": r, "cylinder_height": h1, "cone_height": h2},
        volume=float(volume),
        area=float(area),
        com=[0.0, 0.0, cz],
        bbox={"min": [-float(r), -float(r), 0.0],
              "max": [float(r), float(r), float(h1 + h2)]},
        counts={"solids": 1, "faces": 3},
        formulas={
            "volume": "pi*r^2*h1 + pi*r^2*h2/3",
            "area": "2*pi*r*h1 + pi*r*sqrt(r^2+h2^2) + pi*r^2 "
                    "(the shared disc at z=h1 is consumed by the fuse)",
            "com": "(M_cyl*h1/2 + M_cone*(h1 + h2/4)) / (M_cyl + M_cone)",
            "bbox": "(-r,-r,0)-(r,r,h1+h2)",
            "counts": "one cylindrical, one conical, one planar base disc",
        },
    )


CASES = [
    ("box_63x47x29", lambda: box(63, 47, 29),
     "a rectangular block: every reported property in closed form"),
    ("cylinder_r13_h41", lambda: cylinder(13, 41),
     "a right circular cylinder"),
    ("sphere_r19", lambda: sphere(19),
     "a sphere: centre of mass at the origin, so the coordinate check is absolute"),
    ("cone_r23_h37", lambda: cone(23, 37),
     "a right circular cone: centroid a quarter of the way up"),
    ("torus_R31_r7", lambda: torus(31, 7),
     "a torus: volume and area by Pappus; bounding box declared uncertified"),
    ("slot_60x40x30", lambda: slot_block(60, 40, 30, 18, 16, 10),
     "a slotted block: composite volume, area and first-moment centroid"),
    ("plate_90x50x12_bores", lambda: drilled_plate(
        90, 50, 12, [{"radius": 5, "x": 20, "y": 25},
                     {"radius": 5, "x": 45, "y": 25},
                     {"radius": 8, "x": 70, "y": 25}]),
     "a plate with three through bores of two distinct radii"),
    ("fillet_52x34x26_r6", lambda: filleted_block(52, 34, 26, 6),
     "a block with four rounded vertical edges"),
    ("spike_r9_h23_c15", lambda: spike(9, 23, 15),
     "a cylinder fused to a coaxial cone: centroid by mass-weighted moments"),
]


# ------------------------------------------------------------------ emit


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _r(value):
    if isinstance(value, float):
        return round(value, 9)
    if isinstance(value, list):
        return [_r(v) for v in value]
    if isinstance(value, dict):
        return {k: _r(v) for k, v in value.items()}
    return value


def main() -> int:
    print("=" * 72)
    print("Authoring corpus/measure")
    print("=" * 72)

    index = []
    for name, builder, description in CASES:
        spec = builder()
        analytic = {
            "volume_mm3": _r(spec["volume"]),
            "area_mm2": _r(spec["area"]),
            "center_of_mass_mm": _r(spec["com"]),
            "bounding_box_mm": _r(spec["bbox"]),
            "counts": spec["counts"],
            "is_valid": True,
            "is_closed": True,
            "formulas": spec["formulas"],
        }
        # Every case now declares a real bound. The `bbox is None` branch
        # existed only for the torus, whose reported box was the spline
        # control polygon rather than the geometry; CAD.MEASURE now uses
        # optimalBoundingBox, so the closed form is assertable.
        if spec["bbox"] is None:
            spec["bbox"] = spec["bbox_closed_form"]
            analytic["bounding_box_mm"] = _r(spec["bbox"])
        analytic["bounding_box_certified"] = True

        truth = {
            "case_id": f"measure.{name}",
            "operation": "CAD.MEASURE",
            "fixture": spec["fixture"],
            "analytic": analytic,
            "tolerance_basis": {
                "derived_tol_rel": TOL_REL,
                "coordinate_tol_abs_mm": TOL_ABS_MM,
                "counts_are_exact": True,
            },
            "expect": {"semantically_inert": True},
        }
        case_dir = _ROOT / name
        _write(case_dir / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")

        bbox_line = (
            f"  bounding_box: {{ certified: false, reason: control-polygon-bound }}\n"
            if spec["bbox"] is None else
            f"  bounding_box: {{ min: {_r(spec['bbox']['min'])}, "
            f"max: {_r(spec['bbox']['max'])}, unit: mm, tol_abs: {TOL_ABS_MM} }}\n"
        )
        _write(case_dir / "case.yaml", (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/measure/authoring/author_cases.py\n"
            "#\n"
            "# Goldens are closed-form construction arithmetic, NOT values\n"
            "# read back from CAD.MEASURE.\n"
            f"case_id: measure.{name}\n"
            "operation: CAD.MEASURE\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{description}"\n'
            f"fixture: {spec['fixture']['id']}\n"
            "tolerance_basis:\n"
            f"  derived_tol_rel: {TOL_REL}\n"
            f"  coordinate_tol_abs_mm: {TOL_ABS_MM}\n"
            "  counts_are_exact: true\n"
            "expect:\n"
            "  status: COMMITTED\n"
            f"  volume: {{ value: {_r(spec['volume'])}, unit: mm^3, tol_rel: {TOL_REL} }}\n"
            f"  area: {{ value: {_r(spec['area'])}, unit: mm^2, tol_rel: {TOL_REL} }}\n"
            f"  center_of_mass: {{ value: {_r(spec['com'])}, unit: mm, "
            f"tol_abs: {TOL_ABS_MM} }}\n"
            + bbox_line
            + f"  counts: {json.dumps(spec['counts'], sort_keys=True)}\n"
            "  semantically_inert: true\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        ))

        index.append({
            "case": name,
            "fixture": spec["fixture"]["id"],
            "volume_mm3": analytic["volume_mm3"],
            "area_mm2": analytic["area_mm2"],
            "center_of_mass_mm": analytic["center_of_mass_mm"],
            "faces": spec["counts"]["faces"],
            "bounding_box_certified": analytic["bounding_box_certified"],
        })
        print(f"  {name:<26} V={analytic['volume_mm3']:<18} "
              f"A={analytic['area_mm2']:<18} com={analytic['center_of_mass_mm']}")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

    failures = []
    for name, *_ in CASES:
        for artefact in (_ROOT / name / "case.yaml",
                         _ROOT / name / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")

    print("\n" + "=" * 72)
    if failures:
        print(f"AUTHORING FAILED: {len(failures)}")
        for f in failures:
            print(f"  - {f}")
    else:
        print(f"AUTHORED {len(CASES)} cases into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
