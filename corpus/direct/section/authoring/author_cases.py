# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the DIRECT.SECTION_EDIT corpus (WP-I1; artifact 5 §4).

Artifact 1 records this row's limitation as "Inherently interactive", and that
is true of the *interaction*: dragging a plane through a live 3D view is a GUI
concern. It is not true of the geometry the dragging finally commands, which is
a half-space cut at a stated plane -- parameterized, deterministic, and
therefore certifiable. This corpus certifies that half, and says so; the
dragging remains the GUI's, uncertified and undisclosed as certified.

**Every golden is closed-form arithmetic on the chosen dimensions, and is never
read from the operation.** Sectioning an `l x w x h` box at `axis = offset`
leaves a box, so the volume is a product of three edges:

    axis Z, keep the -side:  l * w * offset
    axis Z, keep the +side:  l * w * (h - offset)
    axis X, keep the -side:  offset * w * h
    axis X, keep the +side:  (l - offset) * w * h
    axis Y, keep the -side:  l * offset * h
    axis Y, keep the +side:  l * (w - offset) * h

The face count is a golden too, and a sharper one than the volume: a box cut by
an axis-aligned plane is still a box, so it still has exactly six faces. A cut
that left the tool's own geometry welded on, or that failed to merge the new
face with its neighbours, would keep the volume and lose that.

One case is a **refusal**: a plane outside the body's own extent. Such a cut
either changes nothing or removes everything, and both would be reported as a
successful section -- 3.8's silent modification in its two purest forms. The
operation must refuse, and the corpus asserts that it does.

Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/direct/section/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

_TOL = 1e-09


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


#: (name, l, w, h, axis, offset, keep_positive, permitted, description)
CASES = [
    ("section_z12_keep_below_40x30x20", 40, 30, 20, "Z", 12, False, True,
     "section a block at Z = 12 and keep the lower part"),
    ("section_x15_keep_above_36x28x22", 36, 28, 22, "X", 15, True, True,
     "section a block at X = 15 and keep the larger-X part"),
    ("section_y9_keep_below_44x26x18", 44, 26, 18, "Y", 9, False, True,
     "section a block at Y = 9 and keep the lower-Y part"),
    ("section_z99_outside_20x20x20", 20, 20, 20, "Z", 99, False, False,
     "refuse a plane outside the body: the cut would keep everything or "
     "nothing, and report either as a section"),
]


def _kept_volume(l, w, h, axis, offset, keep_positive):
    """The surviving box's volume, as a product of its three edges."""
    extent = {"X": l, "Y": w, "Z": h}[axis]
    kept = (extent - offset) if keep_positive else offset
    others = {"X": w * h, "Y": l * h, "Z": l * w}[axis]
    return float(kept * others)


def main() -> int:
    failures, index = [], []
    print("=" * 72)
    print("Authoring corpus/direct/section")
    print("=" * 72)

    for name, l, w, h, axis, offset, keep_positive, permitted, description in CASES:
        base = float(l * w * h)
        extent = {"X": l, "Y": w, "Z": h}[axis]
        cuts = 0 < offset < extent
        if cuts != permitted:
            failures.append(
                f"{name}: expect_permitted={permitted} but the plane "
                f"{'does' if cuts else 'does not'} cut the body"
            )

        golden = _kept_volume(l, w, h, axis, offset, keep_positive) if permitted else base
        rule = (
            "the kept box is (extent along axis, clipped at offset) x the other "
            "two edges"
            if permitted else
            "refused: the body is untouched, so its volume is still l*w*h"
        )

        case = _ROOT / name
        _write(case / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/direct/section/authoring/author_cases.py\n"
               "#\n"
               "# The golden below is closed-form arithmetic on the chosen\n"
               "# dimensions, NOT read from DIRECT.SECTION_EDIT.\n"
               f"case_id: direct.section.{name}\n"
               "operation: DIRECT.SECTION_EDIT\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
               + f"  axis: {axis}\n"
               + f"  offset: {offset}\n"
               + f"  keep_positive: {'true' if keep_positive else 'false'}\n"
               "tolerance_basis:\n"
               f"  derived_tol_rel: {_TOL}\n"
               "expect:\n"
               f"  section_permitted: {'true' if permitted else 'false'}\n"
               "  solids: 1\n"
               "  faces: 6\n"
               "  valid: true\n"
               f"  volume: {{ value: {golden}, unit: mm^3, tol_rel: {_TOL} }}\n"
               "determinism:\n"
               "  repeat: 3\n"
               "  identical: true\n")

        truth = {
            "case_id": f"direct.section.{name}",
            "operation": "DIRECT.SECTION_EDIT",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "axis": axis,
            "offset": offset,
            "keep_positive": keep_positive,
            "expect": {"section_permitted": permitted, "solids": 1, "faces": 6,
                       "valid": True},
            "analytic": {"volume_before_mm3": base, "volume_mm3": golden,
                         "removed_volume_mm3": round(base - golden, 9),
                         "faces": 6, "rule": rule},
            "tolerance_basis": {"derived_tol_rel": _TOL,
                                "note": "an axis-aligned section of a box is a "
                                        "box: six faces, edge-product volume"},
        }
        _write(case / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")

        index.append({"case": name, "operation": "DIRECT.SECTION_EDIT",
                      "section_permitted": permitted, "volume_mm3": golden})
        print(f"  {name:<38} {'cut' if permitted else 'refuse'} -> {golden}")

    names = [entry["case"] for entry in index]
    if len(set(names)) != len(names):
        failures.append("duplicate case names")
    if not any(e["section_permitted"] for e in index):
        failures.append("no cutting case: the happy path would be uncertified")
    if not any(not e["section_permitted"] for e in index):
        failures.append("no refusal case: the 3.8 guard would be uncertified")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

    written = 0
    for name in names:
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
        print(f"AUTHORED {len(names)} cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
