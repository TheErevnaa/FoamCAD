# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the facade-level internal-extraction corpus (artifact 5 §4).

Certifies `CFD.EXTRACT_INTERNAL` (§11.2) **through the governed Facade**, inside
the boundary ADR-RG4-001 drew. Its sibling corpus one directory up
(`corpus/cfd/internal/*`, 12 STEP cases) certifies the extraction *engine*
against files, and `Test/rg4_extraction_check.py` is what consumes it; these
cases are constructed in-process and go through the command, the revision graph
and the semantic region table, which the STEP cases do not exercise.

RG4's answer was a boundary, not a yes, so these cases are written to it:

  * **Certified, automatic.** An enclosed cavity is an inner shell, and
    `Part.Solid` of that shell is the fluid exactly. A vessel with one cavity
    yields `l*w*h`; a vessel with two disconnected cavities yields both,
    enumerated separately -- summing them would answer a question no analyst
    asked (criterion 2).

  * **Certified, automatic.** A joint gap between two solids is a leak: it is
    measured and located, and no fluid volume is produced. The golden is the gap
    itself (`gap`) and the plane it lies on (`split_z + gap/2`, the midpoint
    between the two mating faces), because a planar joint gap has no unique
    closest *point* -- see ADR-RG4-001.

  * **Guided only.** An uncapped duct has no inner shell, and the certified
    behaviour is that it says so. A case here that expected a volume would be
    certifying a guess.

Goldens are closed-form arithmetic on chosen dimensions. The fluid is modelled
first and the wall derived from it (outer box minus cavity), so every volume is
known by construction and none is read from the extractor. Dimensions are
pairwise distinct: a cube-shaped cavity cannot distinguish a correct extraction
from one that swapped two axes.

Pure Python, no CAD kernel; the check builds the geometry from these parameters.
Deterministic.

Run:  python corpus/cfd/internal/facade/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _box(length, width, height, x=0, y=0, z=0):
    return {"length": length, "width": width, "height": height, "x": x, "y": y, "z": z}


#: (name, scenario, recipe, description)
CASES = [
    ("sealed_cavity_single", "sealed",
     {"outer": _box(60, 44, 34),
      "cavities": [_box(40, 24, 14, 10, 10, 10)]},
     "one enclosed cavity in a single solid: the certified automatic class"),
    ("sealed_cavities_disconnected", "sealed",
     {"outer": _box(84, 52, 38),
      "cavities": [_box(26, 18, 12, 8, 9, 11), _box(14, 10, 16, 55, 20, 14)]},
     "two disconnected cavities, enumerated separately rather than summed"),
    ("leak_joint_gap_0p15", "leaking_joint",
     {"outer": _box(66, 42, 36),
      "cavities": [_box(34, 22, 12, 12, 10, 12)],
      "joint": {"split_z": 18, "gap": 0.15}},
     "a 0.15 mm gap at the joint: no fluid volume, and the gap is measured and "
     "located on its plane"),
    ("leak_joint_gap_1p25", "leaking_joint",
     {"outer": _box(66, 42, 36),
      "cavities": [_box(34, 22, 12, 12, 10, 12)],
      "joint": {"split_z": 18, "gap": 1.25}},
     "a 1.25 mm gap: an order of magnitude wider, still located on the same plane"),
    ("open_duct_uncapped", "open_duct",
     {"duct": {"outer_radius": 12, "inner_radius": 8, "height": 80}},
     "an uncapped duct has no inner shell: the certified behaviour is to return "
     "no cavity and say so (§21.5 guided workflow; ADR-RG4-001)"),
]


def _analytic(scenario, recipe):
    """Closed-form expectations for one recipe."""
    if scenario == "sealed":
        volumes = [float(c["length"] * c["width"] * c["height"])
                   for c in recipe["cavities"]]
        outer = recipe["outer"]
        wall = float(outer["length"] * outer["width"] * outer["height"]) - sum(volumes)
        return {
            # The extractor enumerates largest-first; the corpus states the same
            # order so a comparison is about volumes, not about sorting.
            "cavity_volumes_mm3": sorted(volumes, reverse=True),
            "total_cavity_volume_mm3": sum(volumes),
            "wall_volume_mm3": wall,
            "rule": "each cavity is l*w*h; wall = outer - sum(cavities)",
        }
    if scenario == "leaking_joint":
        joint = recipe["joint"]
        outer = recipe["outer"]
        cavity = sum(float(c["length"] * c["width"] * c["height"])
                     for c in recipe["cavities"])
        return {
            "gap_mm": float(joint["gap"]),
            # The two halves together are still the whole wall: splitting it and
            # sliding one half moves material, it does not create or destroy it.
            # The check measures this before extracting, so a fixture that built
            # the wrong vessel cannot pass as a leak that was detected.
            "wall_volume_mm3": float(
                outer["length"] * outer["width"] * outer["height"]) - cavity,
            # The two mating faces sit at split_z and split_z + gap; a point on
            # the gap is halfway between them.
            "leak_plane_z_mm": float(joint["split_z"]) + float(joint["gap"]) / 2.0,
            "between": [0, 1],
            "rule": "gap = the translation applied to the upper half; the leak "
                    "lies on z = split_z + gap/2, between solids 0 and 1",
        }
    duct = recipe["duct"]
    outer_r = float(duct["outer_radius"])
    inner_r = float(duct["inner_radius"])
    height = float(duct["height"])
    return {
        # The bore is a real volume -- pi*r^2*h -- and the point of the case is
        # that the extractor must NOT return it: it is open to atmosphere at
        # both ends. Stating it makes the refusal a decision rather than an
        # absence.
        "bore_volume_mm3": math.pi * inner_r ** 2 * height,
        "wall_volume_mm3": math.pi * (outer_r ** 2 - inner_r ** 2) * height,
        "rule": "an uncapped bore reaches the outside: there is no enclosed "
                "cavity to extract, and none may be invented",
    }


def _expect(scenario, recipe):
    if scenario == "sealed":
        return {"succeeds": True, "cavities": len(recipe["cavities"]), "leaks": 0,
                "method": "enclosed_shell"}
    if scenario == "leaking_joint":
        return {"succeeds": False, "cavities": 0, "leaks": 1,
                "method": "leak_detection"}
    return {"succeeds": False, "cavities": 0, "leaks": 0, "method": "none"}


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/cfd/internal/facade")
    print("=" * 72)

    for name, scenario, recipe, description in CASES:
        analytic = _analytic(scenario, recipe)
        expect = _expect(scenario, recipe)
        case_dir = _ROOT / name
        # JSON is valid YAML flow syntax, so the recipe travels as one line and
        # the case file stays parseable by the same reader as every other case.
        recipe_yaml = json.dumps(recipe, sort_keys=True)
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/cfd/internal/facade/authoring/author_cases.py\n"
               "#\n"
               "# Expectations are derived by CONSTRUCTION -- the fluid is modelled\n"
               "# first and the wall cut from it -- never recorded from the\n"
               "# extractor. Written to ADR-RG4-001's boundary: sealed cavities and\n"
               "# joint leaks are certified automatic; an uncapped duct is refused.\n"
               f"case_id: cfd.internal.facade.{name}\n"
               "operation: CFD.EXTRACT_INTERNAL\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               f"scenario: {scenario}\n"
               "input:\n"
               "  units: mm\n"
               f"  recipe: {recipe_yaml}\n"
               + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               "expect:\n"
               + "".join(f"  {k}: {json.dumps(v)}\n" for k, v in expect.items())
               + "analytic:\n"
               + "".join(f"  {k}: {json.dumps(v)}\n" for k, v in analytic.items())
               + "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cfd.internal.facade.{name}",
             "operation": "CFD.EXTRACT_INTERNAL",
             "scenario": scenario,
             "recipe": recipe,
             "analytic": analytic,
             "expect": expect,
             "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": name, "scenario": scenario,
                      "cavities": expect["cavities"], "leaks": expect["leaks"]})
        print(f"  {name:<32} {scenario:<14} cavities={expect['cavities']} "
              f"leaks={expect['leaks']}")
        # A run that wrote nothing must not be able to look like a run that
        # wrote the same thing (ADR-RG4-001).
        for artefact in (case_dir / "case.yaml", case_dir / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    if not (_ROOT / "INDEX.json").exists():
        failures.append("INDEX.json not written")

    print("\n" + "=" * 72)
    print(f"AUTHORED {len(CASES)} cases into {_ROOT}" if not failures
          else f"FAILED: {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
