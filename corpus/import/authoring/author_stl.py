# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the STL import case (WP-I1; artifact 5 §4).

Certifies DOC.IMPORT.STL after the mesh-import fix: importing a box's STL yields
a tessellated shell (12 triangles, solids == 0) whose volume equals the box
volume. STL is not exact (8.1); the shell is the honest result.

**The golden volume is l*w*h in closed form**, not read from the importer.
Deterministic (STL export is stable for a box).

Run:  foamcadcmd corpus/import/authoring/author_stl.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import FoamApp  # noqa: F401,E402
import Part  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
L, W, H = 60, 50, 40
V = float(L * W * H)


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def main() -> int:
    box = Part.makeBox(L, W, H)
    case_dir = _ROOT / "stl" / f"box_{L}x{W}x{H}"
    ref = case_dir / "input" / "box.stl"
    ref.parent.mkdir(parents=True, exist_ok=True)
    box.exportStl(str(ref))
    print(f"STL exported: {ref.name}")
    _write(case_dir / "case.yaml",
           "# FoamCAD-authored (artifact 5 §4). Golden volume is l*w*h; NOT read\n"
           "# from the importer. STL is tessellated: a 12-triangle shell (8.1).\n"
           "case_id: import.stl.box\n"
           "operation: DOC.IMPORT.STL\n"
           "geometry_class: mesh\n"
           "source: stl\n"
           f'description: "import a {L}x{W}x{H} box via STL; tessellated shell, volume preserved"\n'
           "input:\n"
           f"  file: stl/box_{L}x{W}x{H}/input/box.stl\n"
           "  units: mm\n"
           "tolerance_basis:\n  derived_tol_rel: 1e-06\n"
           "expect:\n"
           "  status: COMMITTED\n"
           "  solids: 0\n"
           "  faces: 12\n"
           f"  volume: {{ value: {round(V, 6)}, unit: mm^3, tol_rel: 1e-06 }}\n"
           "determinism:\n  repeat: 3\n  identical: true\n")
    _write(case_dir / "expected" / "truth.json", json.dumps(
        {"case_id": "import.stl.box", "operation": "DOC.IMPORT.STL",
         "reference_file": "input/box.stl",
         "analytic": {"volume_mm3": round(V, 6), "rule": "l*w*h"},
         "expect": {"solids": 0, "faces": 12, "valid": True},
         "tolerance_basis": {"derived_tol_rel": 1e-06,
                             "note": "STL tessellation; a closed box shell, not a solid"}},
        indent=2, sort_keys=True) + "\n")
    ok = (case_dir / "case.yaml").exists() and ref.exists()
    print("AUTHORED STL case" if ok else "FAILED")
    return 0 if ok else 1


_code = main()
if __name__ == "__main__":
    sys.exit(_code)
