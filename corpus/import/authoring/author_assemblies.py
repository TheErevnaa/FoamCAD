# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the STEP-assembly and large-assembly corpus (WP-I1; artifact 5 §4 / §20.1).

Two §20.1 reference classes need multi-part imported STEP geometry:

  corpus/import/assembly -> "Imported STEP assemblies" (real multi-solid CAD)
  corpus/perf/large       -> "Large assemblies" (many parts, lazy-load / perf)

Each fixture is a compound of non-overlapping boxes exported to STEP. The golden
total volume is the exact sum of the box volumes, and the golden solid count is
the number of boxes — both closed-form, not read from the importer.

Deterministic: integer millimetres, fixed layout, frozen STEP timestamp.

Run:  foamcadcmd corpus/import/authoring/author_assemblies.py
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
_PERF = _ROOT.parent / "perf"
EPOCH = "1970-01-01T00:00:00"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _normalise_step(path: Path) -> None:
    text = io.open(path, "r", encoding="utf-8", newline="").read()
    header, marker, rest = text.partition("ENDSEC;")
    if not marker:
        return
    patched = re.sub(r"(FILE_NAME\('[^']*',')[^']*(')",
                     lambda m: m.group(1) + EPOCH + m.group(2), header, count=1)
    _write(path, (patched + marker + rest).replace("\r\n", "\n"))


def _grid(parts, sep=60):
    """A compound of `parts` = [(l,w,h), ...] laid out along X, non-overlapping."""
    solids = []
    x = 0.0
    total = 0.0
    for (l, w, h) in parts:
        solids.append(Part.makeBox(l, w, h, FoamApp.Vector(x, 0, 0)))
        total += l * w * h
        x += l + sep
    return Part.makeCompound(solids), float(total)


def _emit(base_dir: Path, cls: str, name: str, parts, description):
    shape, total = _grid(parts)
    case_dir = base_dir / name
    ref = case_dir / "input" / "assembly.step"
    ref.parent.mkdir(parents=True, exist_ok=True)
    shape.exportStep(str(ref))
    _normalise_step(ref)
    n = len(parts)
    _write(case_dir / "case.yaml",
           "# FoamCAD-authored (artifact 5 §4). Golden total volume and solid\n"
           "# count are closed-form (sum of boxes, part count); NOT read from the\n"
           f"# importer. {cls} reference class (§20.1).\n"
           f"case_id: {cls}.{name}\n"
           "operation: DOC.IMPORT.STEP\n"
           "geometry_class: assembly\n"
           "source: step\n"
           f'description: "{description}"\n'
           "input:\n"
           f"  file: {name}/input/assembly.step\n"
           "  units: mm\n"
           "tolerance_basis:\n  derived_tol_rel: 1e-06\n"
           "expect:\n"
           "  status: COMMITTED\n"
           f"  solids: {n}\n"
           f"  total_volume: {{ value: {round(total, 6)}, unit: mm^3, tol_rel: 1e-06 }}\n"
           "determinism:\n  repeat: 3\n  identical: true\n")
    _write(case_dir / "expected" / "truth.json", json.dumps(
        {"case_id": f"{cls}.{name}", "operation": "DOC.IMPORT.STEP",
         "reference_file": "input/assembly.step", "parts": n,
         "analytic": {"solids": n, "total_volume_mm3": round(total, 6)},
         "tolerance_basis": {"derived_tol_rel": 1e-06}}, indent=2, sort_keys=True) + "\n")
    return n, round(total, 3)


# Imported STEP assemblies: 2..5 distinct parts each (8 cases).
ASSEMBLIES = [
    ("asm_pair", [(30, 20, 10), (25, 25, 25)]),
    ("asm_triple", [(40, 20, 10), (20, 20, 20), (15, 30, 10)]),
    ("asm_quad", [(30, 30, 10), (20, 20, 20), (10, 40, 10), (25, 15, 15)]),
    ("asm_quint", [(50, 20, 10), (20, 20, 20), (15, 15, 30), (25, 25, 5), (12, 12, 12)]),
    ("asm_pair_flat", [(60, 40, 5), (30, 30, 8)]),
    ("asm_triple_tall", [(20, 20, 50), (15, 15, 40), (10, 10, 60)]),
    ("asm_quad_mixed", [(35, 25, 12), (18, 18, 18), (40, 10, 10), (22, 22, 8)]),
    ("asm_quint_small", [(10, 10, 10), (12, 8, 6), (9, 9, 9), (14, 6, 6), (8, 8, 12)]),
]

# Large assemblies: many identical parts in a row (4 cases).
LARGE = [
    ("grid_20", [(10, 10, 10)] * 20),
    ("grid_50", [(10, 10, 10)] * 50),
    ("grid_100", [(8, 8, 8)] * 100),
    ("grid_200", [(6, 6, 6)] * 200),
]


def main() -> int:
    print("=" * 72)
    print("Authoring corpus/import/assembly + corpus/perf/large")
    print("=" * 72)
    failures = []
    for name, parts in ASSEMBLIES:
        n, v = _emit(_ROOT / "assembly", "import.assembly", name, parts, f"{len(parts)}-part STEP assembly")
        print(f"  assembly/{name:<16} parts={n} total={v}")
    for name, parts in LARGE:
        n, v = _emit(_PERF / "large", "perf.large", name, parts, f"{len(parts)}-part large assembly")
        print(f"  large/{name:<12} parts={n} total={v}")
    for base, cases in ((_ROOT / "assembly", ASSEMBLIES), (_PERF / "large", LARGE)):
        for name, _ in cases:
            for a in (base / name / "case.yaml", base / name / "expected" / "truth.json",
                      base / name / "input" / "assembly.step"):
                if not a.exists():
                    failures.append(str(a))
    print(f"\nAUTHORED {len(ASSEMBLIES)} assemblies + {len(LARGE)} large" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


_code = main()
if __name__ == "__main__":
    sys.exit(_code)
