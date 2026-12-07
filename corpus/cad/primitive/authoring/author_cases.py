# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the native-primitive corpus (Master Plan WP-I1; artifact 5 §4).

Certifies CAD.PRIMITIVE.CREATE: does the operation produce a primitive of the
demanded dimensions with the right volume and topology?

**The ground truth is a closed-form formula, not the operation under test.**

Each case's golden volume is computed analytically (l*w*h for a box, pi*r^2*h
for a cylinder, and so on) and written into the case. It is never read back
from CAD.PRIMITIVE.CREATE — if it were, the corpus would certify whatever that
operation happens to produce as correct by definition, the exact inverse of
§6.8. The reference STEP that ships beside each case is only a geometry artefact
for a check to load and compare against; the *number* it is judged by comes from
the formula.

Determinism (artifact 5 §8): every dimension is an exact integer of a
millimetre, nothing is random, the case order is fixed, and the STEP export
timestamp is frozen. Re-running reproduces the corpus byte-for-byte.

Run:  foamcadcmd corpus/cad/primitive/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import math
import re
import sys
from pathlib import Path

import FoamApp  # noqa: F401,E402
import Part  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
EPOCH = "1970-01-01T00:00:00"
TOLERANCE_FLOOR = 1.0e-9


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _round(value, places=9):
    return round(float(value), places)


def _normalise_step(path: Path) -> None:
    """Freeze only the FILE_NAME header timestamp; never touch DATA."""
    with io.open(path, "r", encoding="utf-8", newline="") as handle:
        text = handle.read()
    header, marker, rest = text.partition("ENDSEC;")
    if not marker:
        return
    patched = re.sub(
        r"(FILE_NAME\('[^']*',')[^']*(')",
        lambda m: m.group(1) + EPOCH + m.group(2),
        header,
        count=1,
    )
    _write(path, (patched + marker + rest).replace("\r\n", "\n"))


def _tolerance_from(roundtrip_error: float) -> float:
    """One decade above the measured STEP round-trip error, floored."""
    if roundtrip_error <= 0:
        return TOLERANCE_FLOOR
    decade = 10 ** (math.floor(math.log10(roundtrip_error)) + 1)
    return max(TOLERANCE_FLOOR, decade)


# --------------------------------------------------------------------------
# Cases. Each builder returns (shape, analytic_volume, expected_faces, params,
# description). analytic_volume is the closed form; expected_faces is the OCCT
# B-rep face count for that primitive (deterministic for these shapes).
# --------------------------------------------------------------------------

def _box(l, w, h):
    return Part.makeBox(l, w, h), float(l * w * h), 6, {"type": "box", "length": l, "width": w, "height": h}


def _cylinder(r, h):
    return Part.makeCylinder(r, h), math.pi * r * r * h, 3, {"type": "cylinder", "radius": r, "height": h}


def _sphere(r):
    return Part.makeSphere(r), (4.0 / 3.0) * math.pi * r ** 3, 1, {"type": "sphere", "radius": r}


def _cone(r, h):
    return Part.makeCone(r, 0.0, h), (1.0 / 3.0) * math.pi * r * r * h, 2, {"type": "cone", "radius": r, "height": h}


CASES = [
    ("unit_cube", lambda: _box(10, 10, 10), "control: a 10 mm cube, volume 1000 exactly"),
    ("box_40x30x20", lambda: _box(40, 30, 20), "rectangular block, all three dimensions distinct"),
    ("cylinder_r15_h50", lambda: _cylinder(15, 50), "right circular cylinder"),
    ("sphere_r25", lambda: _sphere(25), "sphere; volume is the robust truth, one B-rep face"),
    ("cone_r20_h60", lambda: _cone(20, 60), "full cone to a sharp apex"),
    ("wide_cylinder_r30_h100", lambda: _cylinder(30, 100), "a wider, taller cylinder"),
    ("small_cone_r10_h20", lambda: _cone(10, 20), "a small cone"),
    ("slab_box_100x100x5", lambda: _box(100, 100, 5), "a thin square slab"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/cad/primitive")
    print("=" * 72)

    for name, builder, description in CASES:
        shape, analytic_volume, expected_faces, params = builder()
        case_dir = _ROOT / name

        # The authoring's own sanity gate: the built solid must match the
        # closed form, or the *authoring* is wrong (not the operation).
        built_volume = sum(s.Volume for s in shape.Solids)
        error = abs(built_volume - analytic_volume) / analytic_volume
        status = "ok" if error < 1e-6 else "MISMATCH"
        if error >= 1e-6:
            failures.append(
                f"{name}: built {built_volume} != analytic {analytic_volume} (rel {error:.2e})"
            )
        faces = len(shape.Faces)
        if faces != expected_faces:
            failures.append(f"{name}: {faces} faces, expected {expected_faces}")
        print(f"  {name:<20} V={analytic_volume:.6f} faces={faces} cross-check {status} (rel {error:.2e})")

        # Ship a reference STEP; measure what the format cost and derive tol.
        step_file = case_dir / "input" / f"{name}.step"
        step_file.parent.mkdir(parents=True, exist_ok=True)
        shape.exportStep(str(step_file))
        _normalise_step(step_file)
        reloaded = Part.Shape()
        reloaded.read(str(step_file))
        reloaded_volume = sum(s.Volume for s in reloaded.Solids)
        roundtrip = abs(reloaded_volume - built_volume) / built_volume if built_volume else 0.0
        tolerance = _tolerance_from(roundtrip)
        print(f"  {'':<20} STEP round-trip {roundtrip:.2e} -> tol_rel {tolerance:.0e}")

        bbox = shape.BoundBox
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   foamcadcmd corpus/cad/primitive/authoring/author_cases.py\n"
            "#\n"
            "# The golden volume is the closed-form formula, NOT read from\n"
            "# CAD.PRIMITIVE.CREATE. The STEP is a reference artefact only.\n"
            f"case_id: cad.primitive.{name}\n"
            "operation: CAD.PRIMITIVE.CREATE\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{description}"\n'
            "input:\n"
            f"  reference_file: input/{name}.step\n"
            "  units: mm\n"
            "  params:\n"
            + "".join(f"    {k}: {v}\n" for k, v in params.items())
            + "tolerance_basis:\n"
            f"  step_roundtrip_rel: {float(f'{roundtrip:.3e}')}\n"
            f"  derived_tol_rel: {tolerance:.0e}\n"
            "expect:\n"
            "  status: COMMITTED\n"
            "  solids: 1\n"
            f"  faces: {expected_faces}\n"
            "  valid: true\n"
            f"  volume: {{ value: {_round(analytic_volume, 6)}, unit: mm^3, tol_rel: {tolerance:.0e} }}\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)

        truth = {
            "case_id": f"cad.primitive.{name}",
            "operation": "CAD.PRIMITIVE.CREATE",
            "params": params,
            "analytic": {
                "volume_mm3": _round(analytic_volume, 6),
                "formula": {
                    "box": "l*w*h", "cylinder": "pi*r^2*h",
                    "sphere": "4/3*pi*r^3", "cone": "1/3*pi*r^2*h",
                }[params["type"]],
            },
            "expect": {
                "solids": 1,
                "faces": expected_faces,
                "valid": True,
                "bbox_mm": {
                    "xlen": _round(bbox.XLength, 6),
                    "ylen": _round(bbox.YLength, 6),
                    "zlen": _round(bbox.ZLength, 6),
                },
            },
            "tolerance_basis": {
                "step_roundtrip_rel": float(f"{roundtrip:.3e}"),
                "derived_tol_rel": tolerance,
                "floor": TOLERANCE_FLOOR,
                "note": "golden volume is closed-form; never read from the operation under test",
            },
        }
        _write(case_dir / "expected" / "truth.json", json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "description": description,
                      "type": params["type"], "volume_mm3": _round(analytic_volume, 6)})

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

    # A run that wrote nothing must not look like a run that reproduced.
    written = 0
    for name, _b, _d in CASES:
        for artefact in (
            _ROOT / name / "case.yaml",
            _ROOT / name / "expected" / "truth.json",
            _ROOT / name / "input" / f"{name}.step",
        ):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} was not written")
            else:
                written += 1

    print("\n" + "=" * 72)
    if failures:
        print(f"AUTHORING FAILED: {len(failures)}")
        for failure in failures:
            print(f"  - {failure}")
    else:
        print(f"AUTHORED {len(CASES)} cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


_code = main()
if __name__ == "__main__":
    sys.exit(_code)
