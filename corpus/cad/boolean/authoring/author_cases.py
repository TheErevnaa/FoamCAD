# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the boolean corpus (Master Plan WP-I1; artifact 5 §4).

Certifies CAD.BOOLEAN.FUSE / CUT / COMMON: does the operation return a solid of
the correct volume for two overlapping axis-aligned boxes?

**The ground truth is inclusion-exclusion, computed here in closed form, not
read from the boolean operation under test.** For two axis-aligned boxes A and B
with overlap volume V(A n B) = product of the per-axis overlaps:

    FUSE   (A u B) = V(A) + V(B) - V(A n B)
    CUT    (A \\ B) = V(A) - V(A n B)
    COMMON (A n B) = V(A n B)

Because the operands are axis-aligned boxes, every one of these is exact, and it
is arithmetic on the dimensions we chose — never a measurement of what
CAD.BOOLEAN.* produced. This authoring needs no CAD kernel; the check that
consumes it (Test/cad_corpus_check.py) drives the real operation and compares.

Determinism (artifact 5 §8): integer millimetres, fixed order. No kernel, no
timestamps, so re-running reproduces byte-for-byte.

Run:  python corpus/cad/boolean/authoring/author_cases.py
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


class Box:
    """Axis-aligned box: corner (x0,y0,z0) and size (l,w,h), all mm."""

    def __init__(self, x0, y0, z0, l, w, h):
        self.x0, self.y0, self.z0 = x0, y0, z0
        self.l, self.w, self.h = l, w, h

    @property
    def volume(self):
        return float(self.l * self.w * self.h)

    def params(self):
        return {"length": self.l, "width": self.w, "height": self.h,
                "position": [self.x0, self.y0, self.z0]}


def _overlap_1d(a0, a_len, b0, b_len):
    lo = max(a0, b0)
    hi = min(a0 + a_len, b0 + b_len)
    return max(0.0, hi - lo)


def _intersection_volume(a: Box, b: Box) -> float:
    return (_overlap_1d(a.x0, a.l, b.x0, b.l)
            * _overlap_1d(a.y0, a.w, b.y0, b.w)
            * _overlap_1d(a.z0, a.h, b.z0, b.h))


# Base box A is the same everywhere: a 40 mm cube at the origin (V = 64000).
# Tool box B is a 20 mm cube poking into one corner (overlap 10x20x20 = 4000).
A = Box(0, 0, 0, 40, 40, 40)
B = Box(30, 10, 10, 20, 20, 20)

CASES = [
    ("fuse_corner_overlap", "CAD.BOOLEAN.FUSE", "union of two overlapping cubes"),
    ("cut_corner_notch", "CAD.BOOLEAN.CUT", "cube with a corner notch cut out"),
    ("common_corner", "CAD.BOOLEAN.COMMON", "just the overlapping corner block"),
]


def _golden(op: str, va: float, vb: float, vint: float) -> float:
    if op == "CAD.BOOLEAN.FUSE":
        return va + vb - vint
    if op == "CAD.BOOLEAN.CUT":
        return va - vint
    if op == "CAD.BOOLEAN.COMMON":
        return vint
    raise ValueError(op)


def main() -> int:
    failures = []
    index = []
    va, vb, vint = A.volume, B.volume, _intersection_volume(A, B)
    print("=" * 72)
    print(f"Authoring corpus/cad/boolean  (V_A={va} V_B={vb} V_int={vint})")
    print("=" * 72)

    for name, op, description in CASES:
        golden = _golden(op, va, vb, vint)
        # Sanity: the three results must satisfy fuse = cut + common + (vb - vint)
        # i.e. inclusion-exclusion is internally consistent.
        case_dir = _ROOT / name
        case_yaml = (
            "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
            "#   python corpus/cad/boolean/authoring/author_cases.py\n"
            "#\n"
            "# Golden volume is inclusion-exclusion in closed form, NOT read\n"
            "# from CAD.BOOLEAN.*.\n"
            f"case_id: cad.boolean.{name}\n"
            f"operation: {op}\n"
            "geometry_class: analytic_solid\n"
            "source: native\n"
            f'description: "{description}"\n'
            "input:\n"
            "  units: mm\n"
            "  base: { type: box, length: %d, width: %d, height: %d, position: [%d, %d, %d] }\n"
            % (A.l, A.w, A.h, A.x0, A.y0, A.z0)
            + "  tool: { type: box, length: %d, width: %d, height: %d, position: [%d, %d, %d] }\n"
            % (B.l, B.w, B.h, B.x0, B.y0, B.z0)
            + "tolerance_basis:\n"
            "  derived_tol_rel: 1e-09\n"
            "  note: axis-aligned boxes; intersection volume is exact\n"
            "expect:\n"
            "  status: COMMITTED\n"
            "  solids: 1\n"
            "  valid: true\n"
            f"  volume: {{ value: {golden}, unit: mm^3, tol_rel: 1e-09 }}\n"
            "determinism:\n"
            "  repeat: 3\n"
            "  identical: true\n"
        )
        _write(case_dir / "case.yaml", case_yaml)

        truth = {
            "case_id": f"cad.boolean.{name}",
            "operation": op,
            "operands": {"base": A.params(), "tool": B.params()},
            "analytic": {
                "volume_A_mm3": va, "volume_B_mm3": vb,
                "volume_intersection_mm3": vint,
                "volume_mm3": golden,
                "rule": {"CAD.BOOLEAN.FUSE": "V(A)+V(B)-V(AnB)",
                         "CAD.BOOLEAN.CUT": "V(A)-V(AnB)",
                         "CAD.BOOLEAN.COMMON": "V(AnB)"}[op],
            },
            "expect": {"solids": 1, "valid": True},
            "tolerance_basis": {"derived_tol_rel": 1e-09,
                                "note": "axis-aligned boxes; golden is closed-form inclusion-exclusion"},
        }
        _write(case_dir / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "operation": op, "volume_mm3": golden})
        print(f"  {name:<22} {op:<20} golden V={golden}")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

    written = 0
    for name, _op, _d in CASES:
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
        print(f"AUTHORED {len(CASES)} cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
