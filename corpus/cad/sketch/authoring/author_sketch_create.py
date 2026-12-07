# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the CAD.SKETCH.CREATE cases of the sketch corpus (WP-I1; artifact 5 §4).

Certifies CAD.SKETCH.CREATE (6.2): creating a bare, attached sketch must place it
exactly where it was asked to sit, orient its local frame by the requested plane,
and add no geometry of its own (geometry is the Sketcher's job; FC3 owns creation
and attachment, which is what a Pad needs).

The goldens are structural and closed-form:

  placement base  == the requested position, component for component (or the
                     origin when no position is given)
  sketch normal   == the plane's rotation applied to the local +Z axis
  sketch x-axis   == the plane's rotation applied to the local +X axis
  geometry count  == 0 and shape edges == 0 (a bare sketch carries no geometry)

The plane -> frame map is **derived here, not copied from the operation's
output**: the documented attachment convention is

  XY = identity, XZ = rotation of +90 deg about X, YZ = rotation of +120 deg about (1, 1, 1)
  (owner D47, BUG-3609: the stock YZ plane, local x = world Y, y = world Z, normal +X)

and this script applies Rodrigues' rotation formula

  v' = v cos(t) + (k x v) sin(t) + k (k . v)(1 - cos(t))

in pure Python to the canonical axes to obtain the expected normal and x-axis.
A sketch attached to the wrong plane, or attached with the sign of the rotation
flipped, fails the resulting comparison.

Positions are pairwise distinct in all three components so a component swap
cannot pass unnoticed.

Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/cad/sketch/authoring/author_sketch_create.py
"""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

#: Documented attachment convention: plane -> (rotation axis, angle in degrees).
PLANE_ROTATION = {
    "XY": ((0.0, 0.0, 1.0), 0.0),
    "XZ": ((1.0, 0.0, 0.0), 90.0),
    "YZ": ((1.0 / math.sqrt(3.0),) * 3, 120.0),  # D47 (PLAN-027): stock YZ, normal +X
}


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _rotate(vector, axis, degrees):
    """Rodrigues' rotation of `vector` about the unit `axis` by `degrees`."""
    t = math.radians(degrees)
    c, s = math.cos(t), math.sin(t)
    kx, ky, kz = axis
    vx, vy, vz = vector
    cross = (ky * vz - kz * vy, kz * vx - kx * vz, kx * vy - ky * vx)
    dot = kx * vx + ky * vy + kz * vz
    out = tuple(
        v * c + cr * s + k * dot * (1.0 - c)
        for v, cr, k in zip(vector, cross, axis)
    )
    # Snap values that are exactly zero up to floating error: the goldens are
    # axis-aligned by construction, and a -0.0 or 6e-17 is noise, not signal.
    return tuple(0.0 if abs(component) < 1e-12 else round(component, 12) for component in out)


def frame_for(plane):
    axis, degrees = PLANE_ROTATION[plane]
    return {
        "normal": list(_rotate((0.0, 0.0, 1.0), axis, degrees)),
        "x_direction": list(_rotate((1.0, 0.0, 0.0), axis, degrees)),
        "y_direction": list(_rotate((0.0, 1.0, 0.0), axis, degrees)),
    }


# name, plane, position (None -> the sketch is created at the origin), description
CASES = [
    ("create_xy_at_7_11_13", "XY", (7, 11, 13),
     "a bare sketch attached to XY and placed off the origin"),
    ("create_xz_at_5_3_9", "XZ", (5, 3, 9),
     "a bare sketch attached to XZ and placed off the origin"),
    ("create_yz_at_2_17_6", "YZ", (2, 17, 6),
     "a bare sketch attached to YZ and placed off the origin"),
    ("create_xy_origin", "XY", None,
     "a bare sketch attached to XY at the default origin"),
    # Adopted from the retired author_create.py, which emitted these two under
    # an earlier truth.json: `expect.placement_base` and `expect.normal_axis`
    # (the normal named by letter) instead of `analytic.placement_base_mm` and
    # a full local frame, with no tolerance_basis at all. Two spellings of the
    # same fact meant the check had to try both on every case. The planes and
    # positions are unchanged, so the coverage is identical; the frame goldens
    # are now derived here by the same Rodrigues construction as every other
    # case rather than asserted as an axis letter.
    ("create_xz_at_4_6_9", "XZ", (4, 6, 9),
     "a bare sketch attached to XZ at a second off-origin position"),
    ("create_yz_at_3_8_5", "YZ", (3, 8, 5),
     "a bare sketch attached to YZ at a second off-origin position"),
]


def main() -> int:
    failures = []
    authored = []
    print("=" * 72)
    print("Authoring corpus/cad/sketch (CAD.SKETCH.CREATE)")
    print("=" * 72)

    for name, plane, position, description in CASES:
        if plane not in PLANE_ROTATION:
            failures.append(f"{name}: unknown plane {plane}")
            continue
        frame = frame_for(plane)
        base = [0.0, 0.0, 0.0] if position is None else [float(c) for c in position]
        axis, degrees = PLANE_ROTATION[plane]

        case_dir = _ROOT / name
        pos_yaml = ("  position: null   # defaults to the origin\n" if position is None
                    else f"  position: [{position[0]}, {position[1]}, {position[2]}]\n")
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/cad/sketch/authoring/author_sketch_create.py\n"
            "#\n"
            "# Goldens are structural and closed-form: the placement base is the\n"
            "# requested position, and the frame is the documented plane rotation\n"
            "# applied to the canonical axes (computed here, NOT read from\n"
            "# CAD.SKETCH.CREATE).\n"
            f"case_id: cad.sketch.{name}\n"
            "operation: CAD.SKETCH.CREATE\n"
            "geometry_class: sketch\n"
            "source: native\n"
            f'description: "{description}"\n'
            "input:\n"
            "  units: mm\n"
            f"  plane: {plane}\n"
            + pos_yaml
            + "tolerance_basis:\n"
            "  derived_tol_abs: 1e-09\n"
            "  note: placement and frame are exact; comparison is componentwise\n"
            "expect:\n"
            "  status: COMMITTED\n"
            "  created_objects: 1\n"
            "  geometry_count: 0\n"
            "  edges: 0\n"
            f"  rotation: {{ axis: [{axis[0]}, {axis[1]}, {axis[2]}], degrees: {degrees} }}\n"
            f"  placement_base: [{base[0]}, {base[1]}, {base[2]}]\n"
            f"  normal: [{frame['normal'][0]}, {frame['normal'][1]}, {frame['normal'][2]}]\n"
            f"  x_direction: [{frame['x_direction'][0]}, {frame['x_direction'][1]}, "
            f"{frame['x_direction'][2]}]\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)

        truth = {
            "case_id": f"cad.sketch.{name}",
            "operation": "CAD.SKETCH.CREATE",
            "plane": plane,
            "position": list(position) if position is not None else None,
            "analytic": {
                "placement_base_mm": base,
                "normal": frame["normal"],
                "x_direction": frame["x_direction"],
                "y_direction": frame["y_direction"],
                "rotation_axis": list(axis),
                "rotation_degrees": degrees,
                "rule": "plane rotation (Rodrigues) applied to the canonical axes; "
                        "base is the requested position",
            },
            "expect": {"created_objects": 1, "geometry_count": 0, "edges": 0, "valid": True},
            "tolerance_basis": {"derived_tol_abs": 1e-09,
                                "note": "exact structural goldens; componentwise comparison"},
        }
        _write(case_dir / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        authored.append({"case": name, "operation": "CAD.SKETCH.CREATE", "plane": plane})
        print(f"  {name:<24} plane={plane} base={base} normal={frame['normal']} "
              f"xdir={frame['x_direction']}")

    # Merge into the family index additively: the existing CAD.SKETCH.CONSTRAIN
    # entries are preserved verbatim.
    index_path = _ROOT / "INDEX.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else []
    if not isinstance(index, list):
        failures.append("INDEX.json is not the expected list of case entries")
    else:
        known = {entry.get("case") for entry in index}
        for entry in authored:
            if entry["case"] not in known:
                index.append(entry)
        _write(index_path, json.dumps(index, indent=2, sort_keys=True) + "\n")

    written = 0
    for name, *_ in CASES:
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
        print(f"AUTHORED {len(CASES)} CAD.SKETCH.CREATE cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
