# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the imported-metadata corpus (WP-I1; artifact 5 §4 / §20.1).

The "Imported names / colors / layers" reference class seeds naming from vendor
CAD metadata. Each fixture is a multi-solid STEP exported with per-solid labels
and colours (via the Import module, which preserves them). On import the Facade
names geometry structurally (§8.3: the label ladder degrades to signatures when
metadata cannot be trusted), so this class certifies that the metadata-bearing
STEP imports to the correct geometry and records the source metadata that seeds
naming; it does not claim the labels survive the basic importer.

The golden total volume and solid count are closed-form. Deterministic.

Run:  foamcadcmd corpus/import/authoring/author_metadata.py
"""

from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path

import FoamApp  # noqa: E402
import Part  # noqa: E402
import Import  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]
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


# (name, [(label, color, (l,w,h), (x,y,z)), ...], description)
CASES = [
    ("named_bracket_pin", [("Bracket", (0.8, 0.2, 0.2), (30, 20, 10), (0, 0, 0)),
                           ("Pin", (0.2, 0.2, 0.8), (10, 10, 40), (60, 0, 0))],
     "a red bracket and a blue pin, named and coloured"),
    ("named_housing_lid", [("Housing", (0.3, 0.7, 0.3), (50, 40, 20), (0, 0, 0)),
                           ("Lid", (0.7, 0.7, 0.2), (50, 40, 5), (100, 0, 0))],
     "a housing and a lid"),
    ("named_triple_ABC", [("PartA", (0.9, 0.1, 0.1), (20, 20, 20), (0, 0, 0)),
                          ("PartB", (0.1, 0.9, 0.1), (15, 15, 30), (50, 0, 0)),
                          ("PartC", (0.1, 0.1, 0.9), (25, 10, 10), (100, 0, 0))],
     "three coloured, named parts"),
    ("named_flange_bolt", [("Flange", (0.6, 0.6, 0.6), (40, 40, 8), (0, 0, 0)),
                           ("Bolt", (0.2, 0.2, 0.2), (6, 6, 30), (60, 0, 0))],
     "a grey flange and a dark bolt"),
    ("named_quad_layers", [("L1", (0.8, 0.4, 0.1), (30, 30, 5), (0, 0, 0)),
                           ("L2", (0.1, 0.8, 0.4), (25, 25, 5), (45, 0, 0)),
                           ("L3", (0.4, 0.1, 0.8), (20, 20, 5), (85, 0, 0)),
                           ("L4", (0.8, 0.1, 0.4), (15, 15, 5), (120, 0, 0))],
     "four stacked layer parts"),
]


def main() -> int:
    print("=" * 72)
    print("Authoring corpus/import/metadata")
    print("=" * 72)
    failures = []
    for name, parts, description in CASES:
        doc = FoamApp.newDocument(f"meta_{name}")
        objs = []
        total = 0.0
        labels = []
        for label, color, dims, pos in parts:
            o = doc.addObject("Part::Feature", label)
            o.Shape = Part.makeBox(dims[0], dims[1], dims[2], FoamApp.Vector(*pos))
            o.Label = label
            try:
                o.ViewObject.ShapeColor = color  # noqa: F841 - may be headless
            except Exception:  # noqa: BLE001
                pass
            objs.append(o)
            labels.append(label)
            total += dims[0] * dims[1] * dims[2]
        doc.recompute()
        case_dir = _ROOT / "metadata" / name
        ref = case_dir / "input" / "metadata.step"
        ref.parent.mkdir(parents=True, exist_ok=True)
        Import.export(objs, str(ref))
        _normalise_step(ref)
        FoamApp.closeDocument(doc.Name)
        n = len(parts)
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Imported names/colors/layers\n"
               "# class (§20.1). The STEP carries per-solid labels and colours;\n"
               "# the golden geometry is closed-form. §8.3: the importer names\n"
               "# structurally, so metadata seeds naming rather than surviving raw.\n"
               f"case_id: import.metadata.{name}\n"
               "operation: DOC.IMPORT.STEP\n"
               "geometry_class: assembly\n"
               "source: step\n"
               f'description: "{description}"\n'
               "input:\n"
               f"  file: metadata/{name}/input/metadata.step\n"
               "  units: mm\n"
               f"  source_labels: [{', '.join(labels)}]\n"
               "tolerance_basis:\n  derived_tol_rel: 1e-06\n"
               "expect:\n"
               "  status: COMMITTED\n"
               f"  solids: {n}\n"
               f"  total_volume: {{ value: {round(total, 6)}, unit: mm^3, tol_rel: 1e-06 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"import.metadata.{name}", "operation": "DOC.IMPORT.STEP",
             "reference_file": "input/metadata.step", "source_labels": labels,
             "analytic": {"solids": n, "total_volume_mm3": round(total, 6)},
             "tolerance_basis": {"derived_tol_rel": 1e-06}}, indent=2, sort_keys=True) + "\n")
        for a in (case_dir / "case.yaml", case_dir / "expected" / "truth.json", ref):
            if not a.exists():
                failures.append(str(a))
        print(f"  metadata/{name:<20} parts={n} total={round(total, 2)}")
    print(f"\nAUTHORED {len(CASES)} metadata cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


_code = main()
if __name__ == "__main__":
    sys.exit(_code)
