# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the DIRECT.SHELL cases of the direct-offset corpus (WP-I1; artifact 5 §4).

Certifies DIRECT.SHELL (7.6): hollowing an l x w x h box inward by wall
thickness t with the +Z face opened leaves a tray. Every golden is closed form:

    inner cavity   li = l - 2t,  wi = w - 2t,  hi = h - t
                   (the four walls and the floor each take t; there is no
                    ceiling to take, because the +Z face is the opening)

    volume  V = l*w*h - li*wi*hi

    area    A = outer + inner + rim, with
              outer = l*w + 2*(l*h + w*h)      floor + four walls, outside
              inner = li*wi + 2*(li*hi + wi*hi) floor + four walls, inside
              rim   = l*w - li*wi               the flat ring around the opening

    faces   11 = 5 outer + 5 inner + 1 rim
            The rim is a single face with an inner and an outer wire, not four.

**The goldens are closed-form, never read from the operation.** The check picks
the face to open by its outward normal (+Z), never by a guessed index.

LAYOUT: these cases live in `corpus/direct/offset/shell/`, not at the top level
of `corpus/direct/offset/`. `Test/direct_corpus_check.py` (owned elsewhere)
iterates *every* top-level case directory of offset/ and executes each one as a
DIRECT.OFFSET.FACE case with a `distance` key, without filtering on the
truth.json "operation" key; a DIRECT.SHELL case placed at the top level would
crash it. The subfamily directory keeps the two families independent. Certified
by `Test/direct_structure_corpus_check.py`.

Pure Python (no CAD kernel). Deterministic.

Run:  python corpus/direct/offset/authoring/author_shell_cases.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_FAMILY = Path(__file__).resolve().parents[1]      # corpus/direct/offset
_ROOT = _FAMILY / "shell"                           # corpus/direct/offset/shell


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _merge_index(path: Path, entries: list) -> None:
    """Add *entries* to an INDEX.json without removing anything already there."""
    existing = []
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
    mine = {e["case"]: e for e in entries}
    merged = [mine.pop(e["case"], e) for e in existing]
    merged += [e for e in entries if e["case"] in mine]
    _write(path, json.dumps(merged, indent=2, sort_keys=True) + "\n")


# (name, l, w, h, t, description). Dimensions pairwise distinct across cases and
# distinct from the DIRECT.OFFSET.FACE cases in the parent directory.
# 2t < min(l, w) and t < h, so the cavity is non-degenerate.
CASES = [
    ("shell_open_top_36x28x22_t3", 36, 28, 22, 3, "hollow a block to a 3 mm tray, top open"),
    ("shell_open_top_24x20x14_t2", 24, 20, 14, 2, "hollow a smaller block to a 2 mm tray"),
    # Adopted from an earlier authoring generation that left these two cases in
    # corpus/direct/offset/shell/ with `face_selection` instead of
    # `open_face_selection`, no `inward`, and an `analytic` carrying only the
    # volume. No script emitted them, so they could not be regenerated and the
    # DIRECT.SHELL section had to filter them out to avoid a KeyError. The
    # dimensions and thicknesses are unchanged, so the coverage is identical;
    # this script now derives the same volume plus the areas and face counts
    # it derives for every other case, from the same closed form.
    ("shell_open_top_30x24x18_t2", 30, 24, 18, 2, "hollow a tall block to a 2 mm tray"),
    ("shell_open_top_26x20x12_t3", 26, 20, 12, 3, "hollow a shallow block to a 3 mm tray"),
]


def golden(l: int, w: int, h: int, t: int) -> dict:
    li, wi, hi = l - 2 * t, w - 2 * t, h - t
    outer = l * w + 2 * (l * h + w * h)
    inner = li * wi + 2 * (li * hi + wi * hi)
    rim = l * w - li * wi
    return {
        "cavity_mm": [li, wi, hi],
        "volume_mm3": float(l * w * h - li * wi * hi),
        "area_mm2": float(outer + inner + rim),
        "area_parts_mm2": {"outer": float(outer), "inner": float(inner), "rim": float(rim)},
        "faces": 11,
        "rule": "open-top shell: cavity (l-2t) x (w-2t) x (h-t); "
                "V = l*w*h - (l-2t)*(w-2t)*(h-t); "
                "A = [l*w + 2*(l*h + w*h)] + [li*wi + 2*(li*hi + wi*hi)] + [l*w - li*wi]; "
                "faces = 5 outer + 5 inner + 1 rim = 11",
    }


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print(f"Authoring {_ROOT} (DIRECT.SHELL)")
    print("=" * 72)

    for name, l, w, h, t, description in CASES:
        analytic = golden(l, w, h, t)
        case_dir = _ROOT / name

        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/direct/offset/authoring/author_shell_cases.py\n"
               "#\n"
               "# Goldens are the closed-form open-top shell volume, area and face\n"
               "# count, NOT read from DIRECT.SHELL. Lives in the shell/ subfamily\n"
               "# so it is not mistaken for a DIRECT.OFFSET.FACE case.\n"
               f"case_id: direct.offset.shell.{name}\n"
               "operation: DIRECT.SHELL\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  base: { type: box, length: %d, width: %d, height: %d }\n" % (l, w, h)
               + "  open_face_selection: plus_z\n"
               + f"  thickness: {t}\n"
               + "  inward: true\n"
               + "tolerance_basis:\n"
               "  derived_tol_rel: 1e-09\n"
               "  counts_are_exact: true\n"
               "expect:\n"
               "  status: COMMITTED\n"
               "  solids: 1\n"
               "  valid: true\n"
               f"  faces: {analytic['faces']}\n"
               f"  volume: {{ value: {analytic['volume_mm3']}, unit: mm^3, tol_rel: 1e-09 }}\n"
               f"  area: {{ value: {analytic['area_mm2']}, unit: mm^2, tol_rel: 1e-09 }}\n"
               "determinism:\n"
               "  repeat: 3\n"
               "  identical: true\n")

        truth = {
            "case_id": f"direct.offset.shell.{name}",
            "operation": "DIRECT.SHELL",
            "base": {"type": "box", "length": l, "width": w, "height": h},
            "open_face_selection": "plus_z",
            "thickness": t,
            "inward": True,
            "analytic": analytic,
            "expect": {"solids": 1, "valid": True, "faces": analytic["faces"]},
            "tolerance_basis": {"derived_tol_rel": 1e-09, "counts_are_exact": True},
        }
        _write(case_dir / "expected" / "truth.json",
               json.dumps(truth, indent=2, sort_keys=True) + "\n")
        index.append({"case": f"shell/{name}", "operation": "DIRECT.SHELL",
                      "volume_mm3": analytic["volume_mm3"], "area_mm2": analytic["area_mm2"]})
        print(f"  {name:<30} V={analytic['volume_mm3']} A={analytic['area_mm2']} faces=11")

    _merge_index(_ROOT / "INDEX.json",
                 [dict(e, case=e["case"].split("/", 1)[1]) for e in index])
    _merge_index(_FAMILY / "INDEX.json", index)

    for name, *_ in CASES:
        for artefact in (_ROOT / name / "case.yaml", _ROOT / name / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")

    print("\n" + "=" * 72)
    print(f"AUTHORED {len(CASES)} shell cases into {_ROOT}"
          if not failures else f"FAILED: {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
