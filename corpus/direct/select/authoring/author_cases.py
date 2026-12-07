# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the direct-select corpus (WP-I1; artifact 5 §4).

Certifies DIRECT.SELECT (7.1): seeding a selection on a box with the "single"
intent returns exactly one face, and does so without mutating the model (the
select operation is a query, semantically inert).

Truth is topological (one face returned, model unchanged), a fact about the
operation, not a reading of a golden number. Pure Python. Deterministic.

Run:  python corpus/direct/select/authoring/author_cases.py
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


# (name, l, w, h, seed) -> single intent returns one face
CASES = [
    ("select_single_seed1_40x30x20", 40, 30, 20, 1),
    ("select_single_seed3_cube10", 10, 10, 10, 3),
]


def main() -> int:
    failures = []
    index = []
    print("Authoring corpus/direct/select")
    for name, l, w, h, seed in CASES:
        case_dir = _ROOT / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4).\n"
               f"case_id: direct.select.{name}\n"
               "operation: DIRECT.SELECT\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "single-intent select from seed {seed}"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
               + f"  seed: {seed}\n  intent: single\n"
               "expect:\n"
               "  selected_faces: 1\n"
               "  semantically_inert: true\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"direct.select.{name}", "operation": "DIRECT.SELECT",
             "base": {"type": "box", "length": l, "width": w, "height": h},
             "seed": seed, "intent": "single",
             "expect": {"selected_faces": 1, "semantically_inert": True}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "seed": seed})
        print(f"  {name} seed={seed}")
    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for name, *_ in CASES:
        for a in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"{name}: {a.name}")
    print(f"AUTHORED {len(CASES)} select cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
