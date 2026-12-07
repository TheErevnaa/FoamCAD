# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the external-aerodynamics corpus (Master Plan WP-I1; artifact 5 §4).

Certifies CFD.ENCLOSURE.BOX, .CYLINDER, .SPHERE, .CUSTOM and
CFD.SUBTRACT_OBSTACLE (11.1, 11.3): building a wind-tunnel domain around a body
and subtracting the body to leave the fluid.

**The goldens are closed-form, not read from the operations.** For a body whose
bounding box is bx x by x bz, a box enclosure with margins adds them per axis:

    enclosure = (bx + upstream + downstream)
              * (by + 2*side)
              * (bz + top + bottom)
    fluid     = enclosure - body_volume

The body here is a box (body_volume = bx*by*bz exactly), so both are arithmetic
on chosen dimensions.

Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/cfd/external/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


# (name, body(bx,by,bz), margins{upstream,downstream,side,top,bottom}, description)
# Dimensions are deliberately all-distinct: a perfectly cubic domain produces
# congruent fluid faces that (correctly) route to semantic review, which fc6
# already exercises. These cases certify the enclosure/fluid *volumes*, so they
# keep every dimension distinct and commit cleanly.
CASES = [
    ("enclosure_compact_body", (24, 20, 16),
     {"upstream": 10, "downstream": 14, "side": 8, "top": 6, "bottom": 12},
     "a compact wind tunnel around a small body"),
    ("enclosure_asymmetric_body", (30, 20, 10),
     {"upstream": 50, "downstream": 100, "side": 40, "top": 30, "bottom": 30},
     "wind tunnel with a long downstream wake"),
    ("enclosure_slim_body", (18, 26, 12),
     {"upstream": 20, "downstream": 60, "side": 15, "top": 10, "bottom": 14},
     "a slim body in a modest tunnel"),
    ("enclosure_wide_body", (44, 30, 22),
     {"upstream": 30, "downstream": 70, "side": 25, "top": 18, "bottom": 16},
     "a wide body with generous clearance"),
]


def _enclosure_volume(body, m):
    bx, by, bz = body
    return (float(bx + m["upstream"] + m["downstream"])
            * float(by + 2 * m["side"])
            * float(bz + m["top"] + m["bottom"]))


# --------------------------------------------------------- cylinder cases
#
# §11.1's tube. The radius covers the bounding box's *corner* across the flow,
# not its half-width -- size on half-width and the box's corners poke through
# the far field:
#
#     R = sqrt((a/2)^2 + (b/2)^2) + side      a, b = the two cross-flow lengths
#     L = along + upstream + downstream
#     V = pi*R^2*L,   fluid = V - body
#
# `top` and `bottom` do not apply to a tube and are given as zero rather than
# omitted, so the case says which margins the shape ignores instead of leaving
# it to be inferred.
#
# (name, body(bx,by,bz), flow_axis, margins, description)
CYLINDER_CASES = [
    ("cylinder_flow_x_wake", (30, 20, 12), "+x",
     {"upstream": 25, "downstream": 60, "side": 18, "top": 0, "bottom": 0},
     "a tube along +x with a long downstream run"),
    ("cylinder_flow_z_tall", (26, 18, 40), "+z",
     {"upstream": 15, "downstream": 35, "side": 22, "top": 0, "bottom": 0},
     "a tall body in a tube along +z: the flow axis picks which lengths are radial"),
    # Adopted from an earlier authoring generation that left these two in
    # corpus/cfd/external with no `flow_axis` (the +x tunnel was implied), no
    # `top`/`bottom` margins, and an `analytic` carrying neither the body
    # volume nor the fluid volume. No script emitted them. The bodies, margins
    # and implied +x flow axis are unchanged, so R and L reproduce their
    # goldens exactly; the body and fluid volumes are new coverage.
    ("cyl_tunnel_long_wake", (32, 22, 14), "+x",
     {"upstream": 12, "downstream": 44, "side": 9, "top": 0, "bottom": 0},
     "a tube along +x with a long wake behind a squat body"),
    ("cyl_tunnel_compact_body", (24, 18, 12), "+x",
     {"upstream": 10, "downstream": 30, "side": 8, "top": 0, "bottom": 0},
     "a compact tube along +x around a small body"),
]

# ----------------------------------------------------------- sphere cases
#
# §11.1's omnidirectional far field. A sphere has no upstream, so Margins does
# not apply: either the radius is given, or a clearance is added to the model's
# circumscribing radius.
#
#     R = sqrt(bx^2+by^2+bz^2)/2 + clearance   (or R = radius, given)
#     V = 4/3*pi*R^3,   fluid = V - body
#
# (name, body, {"clearance": c} | {"radius": r}, description)
SPHERE_CASES = [
    ("sphere_clearance_30", (30, 20, 12), {"clearance": 30},
     "a far field 30 mm clear of the body's circumscribing sphere"),
    ("sphere_radius_48", (26, 18, 10), {"radius": 48},
     "a far field given as an absolute radius (§11.1's 'absolute dimensions')"),
    # Adopted from an earlier authoring generation that spelled the same spec
    # under `sizing` instead of `sphere` and carried neither the body volume
    # nor the fluid volume in `analytic`. No script emitted them. Both sizing
    # modes were already implemented by `_sphere_radius`, so the radii and
    # enclosure volumes below reproduce their goldens exactly.
    ("sphere_clearance_body", (30, 22, 14), {"clearance": 12},
     "a far field 12 mm clear of a second body's circumscribing sphere"),
    ("sphere_explicit_radius", (26, 20, 16), {"radius": 40},
     "a second far field given as an absolute radius"),
]


# ----------------------------------------------------------- custom cases
#
# §11.1's "custom" enclosure: the walls are given, not derived from clearances.
# That inverts what has to be checked. A box/cylinder/sphere enclosure contains
# the model by construction and there is nothing to verify; here containment is
# the whole question, because an enclosure that does not contain the model is
# geometry the kernel builds and a mesher meshes -- the obstacle simply
# protrudes through its own far field.
#
# Two ways to give the walls, and both are certified:
#
#   bounds  six absolute coordinates.   V = product of the extents
#   shape   a solid the analyst already
#           modelled, copied as-is.     V = the solid's own closed form
#
# The `shape` case uses a cylinder rather than a box on purpose: its bounding
# box contains the body while the *solid* need not, so it is the case that
# distinguishes the bounding-box test `domain.custom_enclosure` can make from
# the exact one only a kernel can. The body sits on the cylinder's axis with
# room for its corners, so it is genuinely inside both.
#
# The refusal case is certified for the same reason the leaking-joint case is:
# returning a plausible domain there is the failure that reaches a solver.
#
# (name, body(bx,by,bz), spec, description)
CUSTOM_CASES = [
    ("custom_bounds_offset_walls", (30, 20, 14),
     {"kind": "bounds", "min": (-18, -25, -9), "max": (72, 45, 38)},
     "a domain dimensioned by hand, clear of the body on all six walls"),
    ("custom_bounds_flush_ground", (26, 18, 12),
     {"kind": "bounds", "min": (-20, -22, 0), "max": (66, 40, 30)},
     "a domain whose floor is flush with the body: zero clearance, and meant"),
    ("custom_shape_cylinder_tunnel", (24, 20, 16),
     {"kind": "shape", "shape": "cylinder", "radius": 30, "height": 36,
      "position": (12, 10, -10)},
     "a tube the analyst modelled themselves, adopted as the enclosure"),
    ("custom_bounds_body_protrudes", (30, 20, 14),
     {"kind": "bounds", "min": (5, -10, -5), "max": (60, 40, 30), "refused": True},
     "walls that cut through the body: refused, not quietly accepted"),
]


def _custom_geometry(body, spec):
    """Closed-form enclosure volume and per-wall clearance for a custom case.

    Clearance is measured from the body's bounding box to each wall: positive is
    clear, zero is flush, negative means the body is outside its own domain.
    The body is a box at the origin, so its bounding box is [0, b] on each axis.
    """
    if spec["kind"] == "shape":
        # A cylinder along +Z from its base. Its bounding box is what the pure
        # sizing sees, and it is what the clearances are measured against.
        radius, height = float(spec["radius"]), float(spec["height"])
        cx, cy, cz = (float(v) for v in spec["position"])
        volume = math.pi * radius * radius * height
        low = (cx - radius, cy - radius, cz)
        high = (cx + radius, cy + radius, cz + height)
        rule = ("V = pi*R^2*h of the supplied solid, copied unchanged; "
                "clearances from the body bbox to the solid's bounding box")
    else:
        low = tuple(float(v) for v in spec["min"])
        high = tuple(float(v) for v in spec["max"])
        volume = (high[0] - low[0]) * (high[1] - low[1]) * (high[2] - low[2])
        rule = ("V = (xmax-xmin)*(ymax-ymin)*(zmax-zmin); "
                "clearances from the body bbox to each given wall")

    clearances = {}
    for axis, index in (("x", 0), ("y", 1), ("z", 2)):
        clearances[f"{axis}min"] = 0.0 - low[index]
        clearances[f"{axis}max"] = high[index] - float(body[index])
    return volume, low, high, clearances, rule


def _author_customs(index, failures):
    for name, body, spec, description in CUSTOM_CASES:
        body_vol = float(body[0] * body[1] * body[2])
        enc_vol, low, high, clearances, rule = _custom_geometry(body, spec)
        refused = bool(spec.get("refused"))
        protruding = sorted(k for k, v in clearances.items() if v < 0.0)
        if bool(protruding) != refused:
            # The case's label and its arithmetic must agree, or the corpus
            # asserts one thing and demonstrates another.
            failures.append(
                f"{name}: refused={refused} but the protruding walls are "
                f"{protruding or 'none'}"
            )
        fluid_vol = None if refused else enc_vol - body_vol
        flush = sorted(k for k, v in clearances.items() if v == 0.0)

        case_dir = _ROOT / name
        if spec["kind"] == "shape":
            spec_yaml = (
                "  shape:\n"
                f"    type: {spec['shape']}\n"
                f"    radius: {spec['radius']}\n"
                f"    height: {spec['height']}\n"
                "    position: [%g, %g, %g]\n" % spec["position"]
            )
        else:
            spec_yaml = (
                "  bounds:\n"
                "    min: [%g, %g, %g]\n" % tuple(spec["min"])
                + "    max: [%g, %g, %g]\n" % tuple(spec["max"])
            )
        expect_yaml = (
            "  status: REFUSED\n"
            "  reason: model_protrudes\n"
            f"  protruding_walls: [{', '.join(protruding)}]\n"
            if refused else
            "  status: REVIEW_OR_COMMITTED\n"
            f"  enclosure_volume: {{ value: {round(enc_vol, 6)}, unit: mm^3, "
            "tol_rel: 1e-09 }\n"
            f"  fluid_volume: {{ value: {round(fluid_vol, 6)}, unit: mm^3, "
            "tol_rel: 1e-09 }\n"
            f"  flush_walls: [{', '.join(flush)}]\n"
        )
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/cfd/external/authoring/author_cases.py\n"
               "#\n"
               "# Goldens are closed-form (the product of the given extents, or\n"
               "# pi*R^2*h for a supplied tube; fluid = enclosure - body). NOT read\n"
               "# from CFD.ENCLOSURE.CUSTOM / CFD.SUBTRACT_OBSTACLE.\n"
               "#\n"
               "# The walls are given here, so containment is checked rather than\n"
               "# guaranteed: the clearances below are the check, and a negative\n"
               "# one is a body outside its own far field.\n"
               f"case_id: cfd.external.{name}\n"
               "operation: CFD.ENCLOSURE.CUSTOM\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  body: { type: box, length: %d, width: %d, height: %d }\n" % body
               + spec_yaml
               + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               + "expect:\n"
               + expect_yaml
               + "determinism:\n  repeat: 3\n  identical: true\n")

        analytic = {
            "body_volume_mm3": body_vol,
            "enclosure_volume_mm3": enc_vol,
            "enclosure_min_mm": list(low),
            "enclosure_max_mm": list(high),
            "clearances_mm": clearances,
            "flush_walls": flush,
            "protruding_walls": protruding,
            "rule": rule,
        }
        expect = {"refused": refused}
        if refused:
            expect["protruding_walls"] = protruding
        else:
            analytic["fluid_volume_mm3"] = fluid_vol
            expect.update({"enclosure_volume_mm3": enc_vol,
                           "fluid_volume_mm3": fluid_vol,
                           "flush_walls": flush})
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cfd.external.{name}",
             "operation": "CFD.ENCLOSURE.CUSTOM",
             "body": {"type": "box", "length": body[0], "width": body[1],
                      "height": body[2]},
             "custom": {k: (list(v) if isinstance(v, tuple) else v)
                        for k, v in spec.items()},
             "analytic": analytic,
             "expect": expect,
             "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")

        entry = {"case": name, "enclosure_mm3": enc_vol}
        if not refused:
            entry["fluid_mm3"] = fluid_vol
        index.append(entry)
        print(f"  {name:<28} enclosure={enc_vol:.6f}"
              + (f" fluid={fluid_vol:.6f}" if not refused else " REFUSED"))
        for artefact in (case_dir / "case.yaml", case_dir / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")


def _cylinder_geometry(body, flow_axis, m):
    """Closed-form radius and length of the tube around *body*."""
    index = "xyz".index(flow_axis[-1])
    radial = [length for i, length in enumerate(body) if i != index]
    radius = math.sqrt((radial[0] / 2.0) ** 2 + (radial[1] / 2.0) ** 2) + m["side"]
    length = float(body[index] + m["upstream"] + m["downstream"])
    return radius, length


def _sphere_radius(body, spec):
    if "radius" in spec:
        return float(spec["radius"])
    diagonal = math.sqrt(sum(float(d) ** 2 for d in body))
    return diagonal / 2.0 + float(spec["clearance"])


def _author_cylinders(index, failures):
    for name, body, flow_axis, m, description in CYLINDER_CASES:
        body_vol = float(body[0] * body[1] * body[2])
        radius, length = _cylinder_geometry(body, flow_axis, m)
        enc_vol = math.pi * radius * radius * length
        fluid_vol = enc_vol - body_vol
        case_dir = _ROOT / name
        margins_yaml = "".join(f"    {k}: {v}\n" for k, v in m.items())
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/cfd/external/authoring/author_cases.py\n"
               "#\n"
               "# Goldens are closed-form (pi*R^2*L with R the bbox corner reach +\n"
               "# side clearance; fluid = enclosure - body). NOT read from\n"
               "# CFD.ENCLOSURE.CYLINDER / CFD.SUBTRACT_OBSTACLE.\n"
               f"case_id: cfd.external.{name}\n"
               "operation: CFD.ENCLOSURE.CYLINDER\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  body: { type: box, length: %d, width: %d, height: %d }\n" % body
               + f"  flow_axis: \"{flow_axis}\"\n"
               + "  margins:\n"
               + margins_yaml
               + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               "expect:\n"
               "  status: COMMITTED\n"
               f"  radius: {{ value: {round(radius, 9)}, unit: mm, tol_rel: 1e-09 }}\n"
               f"  length: {{ value: {length}, unit: mm, tol_rel: 1e-09 }}\n"
               f"  enclosure_volume: {{ value: {round(enc_vol, 6)}, unit: mm^3, tol_rel: 1e-09 }}\n"
               f"  fluid_volume: {{ value: {round(fluid_vol, 6)}, unit: mm^3, tol_rel: 1e-09 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cfd.external.{name}",
             "operation": "CFD.ENCLOSURE.CYLINDER",
             "body": {"type": "box", "length": body[0], "width": body[1], "height": body[2]},
             "flow_axis": flow_axis,
             "margins": m,
             "analytic": {"body_volume_mm3": body_vol,
                          "radius_mm": radius,
                          "length_mm": length,
                          "enclosure_volume_mm3": enc_vol,
                          "fluid_volume_mm3": fluid_vol,
                          "rule": "R=sqrt((a/2)^2+(b/2)^2)+side over the two cross-flow "
                                  "lengths; L=along+upstream+downstream; V=pi*R^2*L; "
                                  "fluid=enclosure-body"},
             "expect": {"enclosure_volume_mm3": enc_vol, "fluid_volume_mm3": fluid_vol},
             "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "enclosure_mm3": enc_vol, "fluid_mm3": fluid_vol})
        print(f"  {name:<28} R={radius:.6f} L={length} enclosure={enc_vol:.6f}")
        for artefact in (case_dir / "case.yaml", case_dir / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")


def _author_spheres(index, failures):
    for name, body, spec, description in SPHERE_CASES:
        body_vol = float(body[0] * body[1] * body[2])
        radius = _sphere_radius(body, spec)
        enc_vol = 4.0 / 3.0 * math.pi * radius ** 3
        fluid_vol = enc_vol - body_vol
        case_dir = _ROOT / name
        spec_yaml = "".join(f"  {k}: {v}\n" for k, v in spec.items())
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/cfd/external/authoring/author_cases.py\n"
               "#\n"
               "# Goldens are closed-form (4/3*pi*R^3 with R the circumscribing\n"
               "# radius + clearance, or the radius as given; fluid = enclosure -\n"
               "# body). NOT read from CFD.ENCLOSURE.SPHERE.\n"
               f"case_id: cfd.external.{name}\n"
               "operation: CFD.ENCLOSURE.SPHERE\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  body: { type: box, length: %d, width: %d, height: %d }\n" % body
               + spec_yaml
               + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               "expect:\n"
               "  status: COMMITTED\n"
               f"  radius: {{ value: {round(radius, 9)}, unit: mm, tol_rel: 1e-09 }}\n"
               f"  enclosure_volume: {{ value: {round(enc_vol, 6)}, unit: mm^3, tol_rel: 1e-09 }}\n"
               f"  fluid_volume: {{ value: {round(fluid_vol, 6)}, unit: mm^3, tol_rel: 1e-09 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cfd.external.{name}",
             "operation": "CFD.ENCLOSURE.SPHERE",
             "body": {"type": "box", "length": body[0], "width": body[1], "height": body[2]},
             "sphere": spec,
             "analytic": {"body_volume_mm3": body_vol,
                          "radius_mm": radius,
                          "enclosure_volume_mm3": enc_vol,
                          "fluid_volume_mm3": fluid_vol,
                          "rule": "R=sqrt(bx^2+by^2+bz^2)/2+clearance (or R=radius); "
                                  "V=4/3*pi*R^3; fluid=enclosure-body"},
             "expect": {"enclosure_volume_mm3": enc_vol, "fluid_volume_mm3": fluid_vol},
             "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "enclosure_mm3": enc_vol, "fluid_mm3": fluid_vol})
        print(f"  {name:<28} R={radius:.6f} enclosure={enc_vol:.6f}")
        for artefact in (case_dir / "case.yaml", case_dir / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/cfd/external")
    print("=" * 72)

    for name, body, m, description in CASES:
        body_vol = float(body[0] * body[1] * body[2])
        enc_vol = _enclosure_volume(body, m)
        fluid_vol = enc_vol - body_vol
        case_dir = _ROOT / name
        margins_yaml = "".join(f"    {k}: {v}\n" for k, v in m.items())
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/cfd/external/authoring/author_cases.py\n"
            "#\n"
            "# Goldens are closed-form (bbox + margins; fluid = enclosure - body),\n"
            "# NOT read from CFD.ENCLOSURE.BOX / CFD.SUBTRACT_OBSTACLE.\n"
            f"case_id: cfd.external.{name}\n"
            "operation: CFD.ENCLOSURE.BOX\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{description}"\n'
            "input:\n"
            "  units: mm\n"
            "  body: { type: box, length: %d, width: %d, height: %d }\n" % body
            + "  margins:\n"
            + margins_yaml
            + "tolerance_basis:\n"
            "  derived_tol_rel: 1e-09\n"
            "expect:\n"
            "  status: COMMITTED\n"
            f"  enclosure_volume: {{ value: {enc_vol}, unit: mm^3, tol_rel: 1e-09 }}\n"
            f"  fluid_volume: {{ value: {fluid_vol}, unit: mm^3, tol_rel: 1e-09 }}\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)
        truth = {
            "case_id": f"cfd.external.{name}",
            "operation": "CFD.ENCLOSURE.BOX",
            "body": {"type": "box", "length": body[0], "width": body[1], "height": body[2]},
            "margins": m,
            "analytic": {"body_volume_mm3": body_vol, "enclosure_volume_mm3": enc_vol,
                         "fluid_volume_mm3": fluid_vol,
                         "rule": "(bx+up+down)*(by+2*side)*(bz+top+bottom); fluid=enclosure-body"},
            "expect": {"enclosure_volume_mm3": enc_vol, "fluid_volume_mm3": fluid_vol},
            "tolerance_basis": {"derived_tol_rel": 1e-09},
        }
        _write(case_dir / "expected" / "truth.json", json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "enclosure_mm3": enc_vol, "fluid_mm3": fluid_vol})
        print(f"  {name:<28} enclosure={enc_vol} fluid={fluid_vol}")

    _author_cylinders(index, failures)
    _author_spheres(index, failures)
    _author_customs(index, failures)

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for artefact in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")

    total = len(CASES) + len(CYLINDER_CASES) + len(SPHERE_CASES) + len(CUSTOM_CASES)
    print("\n" + "=" * 72)
    print(f"AUTHORED {total} cases into {_ROOT}" if not failures else f"FAILED: {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
