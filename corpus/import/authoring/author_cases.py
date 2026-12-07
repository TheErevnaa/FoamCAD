# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the import corpus (Master Plan WP-I1; artifact 5 §4).

Certifies DOC.IMPORT.STEP and DOC.IMPORT.BREP: does importing a known solid
preserve its volume and topology through the exact-geometry formats?

**The golden is the box's closed-form volume (l*w*h), not read from the
importer.** A reference box is exported to STEP and BREP here; the check imports
each and compares the measured volume to the closed form within the format's
measured round-trip tolerance.

Only STEP and BREP: both are exact B-rep exchange formats, so volume is
preserved to round-off. IGES (surface soup) and STL (tessellated) are lossy in
ways that need their own, looser cases and are deliberately not authored here.

Determinism: integer millimetres, frozen STEP timestamp.

Run:  foamcadcmd corpus/import/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path

import FoamApp  # noqa: F401,E402
import Part  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
EPOCH = "1970-01-01T00:00:00"

# One reference solid: a 60 x 50 x 40 box, V = 120000, 6 faces.
L, W, H = 60, 50, 40
V = float(L * W * H)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _normalise_step(path: Path) -> None:
    with io.open(path, "r", encoding="utf-8", newline="") as handle:
        text = handle.read()
    header, marker, rest = text.partition("ENDSEC;")
    if not marker:
        return
    patched = re.sub(r"(FILE_NAME\('[^']*',')[^']*(')",
                     lambda m: m.group(1) + EPOCH + m.group(2), header, count=1)
    _write(path, (patched + marker + rest).replace("\r\n", "\n"))


FORMATS = [
    ("step", "DOC.IMPORT.STEP", "step", 1e-9),
    ("brep", "DOC.IMPORT.BREP", "brep", 1e-9),
]


def main() -> int:
    failures = []
    box = Part.makeBox(L, W, H)
    built = sum(s.Volume for s in box.Solids)
    if abs(built - V) / V >= 1e-9:
        failures.append(f"authored box volume {built} != analytic {V}")
    print("=" * 72)
    print(f"Authoring corpus/import (reference box {L}x{W}x{H}, V={V})")
    print("=" * 72)

    index = []
    for cls, op, ext, tol in FORMATS:
        case_dir = _ROOT / cls / f"box_{L}x{W}x{H}"
        ref = case_dir / "input" / f"box.{ext}"
        ref.parent.mkdir(parents=True, exist_ok=True)
        if ext == "step":
            box.exportStep(str(ref))
            _normalise_step(ref)
        else:
            box.exportBrep(str(ref))

        reloaded = Part.Shape()
        reloaded.read(str(ref))
        rv = sum(s.Volume for s in reloaded.Solids)
        roundtrip = abs(rv - built) / built if built else 0.0
        print(f"  {cls:<6} {op:<18} round-trip {roundtrip:.2e}")

        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   foamcadcmd corpus/import/authoring/author_cases.py\n"
            "#\n"
            "# Golden volume is l*w*h in closed form, NOT read from the importer.\n"
            f"case_id: import.{cls}.box\n"
            f"operation: {op}\n"
            "geometry_class: analytic_solid\n"
            f"source: {cls}\n"
            f'description: "import a {L}x{W}x{H} box and preserve its volume"\n'
            "input:\n"
            f"  file: {cls}/box_{L}x{W}x{H}/input/box.{ext}\n"
            "  units: mm\n"
            "tolerance_basis:\n"
            f"  step_roundtrip_rel: {float(f'{roundtrip:.3e}')}\n"
            f"  derived_tol_rel: {tol:.0e}\n"
            "expect:\n"
            "  status: COMMITTED\n"
            "  solids: 1\n"
            "  faces: 6\n"
            "  valid: true\n"
            f"  volume: {{ value: {round(V, 6)}, unit: mm^3, tol_rel: {tol:.0e} }}\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)
        truth = {
            "case_id": f"import.{cls}.box",
            "operation": op,
            "reference_file": f"input/box.{ext}",
            "analytic": {"volume_mm3": round(V, 6), "rule": "l*w*h"},
            "expect": {"solids": 1, "faces": 6, "valid": True},
            "tolerance_basis": {"step_roundtrip_rel": float(f"{roundtrip:.3e}"),
                                "derived_tol_rel": tol,
                                "note": "exact B-rep exchange; golden is closed-form"},
        }
        _write(case_dir / "expected" / "truth.json", json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"class": cls, "operation": op, "volume_mm3": round(V, 6)})

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

    written = 0
    for cls, _op, ext, _tol in FORMATS:
        case_dir = _ROOT / cls / f"box_{L}x{W}x{H}"
        for artefact in (case_dir / "case.yaml", case_dir / "expected" / "truth.json",
                         case_dir / "input" / f"box.{ext}"):
            if not artefact.exists():
                failures.append(f"{cls}: {artefact.name} not written")
            else:
                written += 1

    print("\n" + "=" * 72)
    if failures:
        print(f"AUTHORING FAILED: {len(failures)}")
        for f in failures:
            print(f"  - {f}")
    else:
        print(f"AUTHORED {len(FORMATS)} import classes ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


_code = main()
if __name__ == "__main__":
    sys.exit(_code)
