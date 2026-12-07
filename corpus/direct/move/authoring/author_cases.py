# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the direct-move corpus (Master Plan WP-I1; artifact 5 §4).

Certifies DIRECT.MOVE.FACE and DIRECT.MOVE.BODY (7.3).

    MOVE.FACE: moving the +Z face of an l x w x h box outward by d makes it
               l x w x (h + d); new volume l*w*(h+d) = l*w*h + (l*w)*d.
    MOVE.BODY: a rigid translation preserves volume exactly.

**The goldens are closed-form, not read from the operations.** MOVE.FACE's is the
same area*d arithmetic as a planar pull; MOVE.BODY's is the invariant that a
rigid motion cannot change volume.

Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/direct/move/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


# MOVE.FACE: (name, l, w, h, distance)  -> golden l*w*(h+d)
# MOVE.BODY: (name, l, w, h, translate) -> golden l*w*h (preserved)
FACE_CASES = [
    ("move_face_top_40x30x20_by8", 40, 30, 20, 8),
]
BODY_CASES = [
    ("move_body_cube10_x50", 10, 10, 10, [50, 0, 0]),
    ("move_body_15x12x9_xyz", 15, 12, 9, [30, 40, 20]),
]


def _emit(name, op, base, extra_yaml, golden, tol, description, extra_truth):
    case_dir = _ROOT / name
    case_yaml = (
        "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
        "#   python corpus/direct/move/authoring/author_cases.py\n"
        f"case_id: direct.move.{name}\n"
        f"operation: {op}\n"
        "geometry_class: analytic_solid\n"
        "source: native\n"
        f'description: "{description}"\n'
        "input:\n"
        "  units: mm\n"
        "  base: { type: box, length: %d, width: %d, height: %d }\n" % (base[0], base[1], base[2])
        + extra_yaml
        + "tolerance_basis:\n"
        f"  derived_tol_rel: {tol:.0e}\n"
        "expect:\n"
        "  status: COMMITTED\n"
        "  solids: 1\n"
        "  valid: true\n"
        f"  volume: {{ value: {golden}, unit: mm^3, tol_rel: {tol:.0e} }}\n"
        "determinism:\n"
        "  repeat: 3\n"
        "  identical: true\n"
    )
    _write(case_dir / "case.yaml", case_yaml)
    truth = {
        "case_id": f"direct.move.{name}", "operation": op,
        "base": {"type": "box", "length": base[0], "width": base[1], "height": base[2]},
        "analytic": {"volume_mm3": golden}, "expect": {"solids": 1, "valid": True},
        "tolerance_basis": {"derived_tol_rel": tol},
    }
    truth.update(extra_truth)
    _write(case_dir / "expected" / "truth.json", json.dumps(truth, indent=2, sort_keys=True) + "\n")


def main() -> int:
    failures = []
    names = []
    print("=" * 72)
    print("Authoring corpus/direct/move")
    print("=" * 72)

    for name, l, w, h, d in FACE_CASES:
        golden = float(l * w * (h + d))
        _emit(name, "DIRECT.MOVE.FACE", (l, w, h),
              f"  face_selection: plus_z\n  distance: {d}\n",
              golden, 1e-9, f"move the top face outward {d} mm",
              {"face_selection": "plus_z", "distance": d,
               "analytic": {"volume_mm3": golden, "rule": "l*w*(h+d)"}})
        names.append(name)
        print(f"  {name:<32} MOVE.FACE golden={golden}")

    for name, l, w, h, t in BODY_CASES:
        golden = float(l * w * h)
        _emit(name, "DIRECT.MOVE.BODY", (l, w, h),
              f"  translate: [{t[0]}, {t[1]}, {t[2]}]\n",
              golden, 1e-9, f"rigid translate by {t} preserves volume",
              {"translate": t, "analytic": {"volume_mm3": golden, "rule": "l*w*h (rigid, preserved)"}})
        names.append(name)
        print(f"  {name:<32} MOVE.BODY golden={golden} (preserved)")

    for name in names:
        for artefact in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")

    print("\n" + "=" * 72)
    print(f"AUTHORED {len(names)} cases into {_ROOT}" if not failures else f"FAILED: {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
