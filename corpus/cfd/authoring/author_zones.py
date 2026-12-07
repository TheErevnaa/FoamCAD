# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the rotating/porous zone corpus (Master Plan WP-I1; artifact 5 §4).

Certifies CFD.ROTATING_REGION and CFD.POROUS_REGION (11.4, 11.5): carving a
cylindrical zone out of a cylindrical fluid domain splits it into an inside
zone and the surrounding fluid, whose volumes sum to the whole domain.

**The goldens are closed-form, not read from the operations.** For a fluid
cylinder of radius R and height H, a coaxial zone cylinder of radius r and
height h fully inside it has:

    inside  = pi * r^2 * h
    outside = pi * R^2 * H - inside
    sum     = pi * R^2 * H   (the whole domain)

Writes into corpus/cfd/rotating and corpus/cfd/porous. Pure Python. Deterministic.

Run:  python corpus/cfd/authoring/author_zones.py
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


# (subdir, name, op, role, fluid(R,H), zone(r,h,base_z), description)
CASES = [
    ("rotating", "rotor_in_cylinder", "CFD.ROTATING_REGION", "rotating_volume",
     (50, 200), (30, 40, 80), "an MRF rotor zone coaxial inside the fluid"),
    ("rotating", "small_rotor", "CFD.ROTATING_REGION", "rotating_volume",
     (60, 150), (20, 30, 60), "a small rotating zone in a wider duct"),
    ("rotating", "tall_rotor", "CFD.ROTATING_REGION", "rotating_volume",
     (50, 240), (35, 60, 90), "a taller rotor zone"),
    ("rotating", "thin_rotor_disk", "CFD.ROTATING_REGION", "rotating_volume",
     (70, 180), (40, 20, 80), "a thin rotor disk"),
    ("rotating", "narrow_rotor", "CFD.ROTATING_REGION", "rotating_volume",
     (45, 160), (15, 50, 55), "a narrow rotor in a slim duct"),
    ("rotating", "wide_rotor", "CFD.ROTATING_REGION", "rotating_volume",
     (80, 200), (55, 70, 65), "a wide rotor zone"),
    ("porous", "filter_full_radius", "CFD.POROUS_REGION", "porous_volume",
     (50, 200), (50, 30, 10), "a full-radius porous slab (a filter)"),
    ("porous", "porous_core", "CFD.POROUS_REGION", "porous_volume",
     (40, 120), (25, 40, 40), "a porous core inside the duct"),
    ("porous", "porous_slab_thick", "CFD.POROUS_REGION", "porous_volume",
     (60, 220), (60, 50, 20), "a thick full-radius porous slab"),
    ("porous", "porous_plug", "CFD.POROUS_REGION", "porous_volume",
     (55, 160), (30, 60, 50), "a porous plug"),
]


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/cfd/{rotating,porous}")
    print("=" * 72)

    for subdir, name, op, role, fluid, zone, description in CASES:
        R, H = fluid
        r, h, base_z = zone
        fluid_v = math.pi * R * R * H
        inside = math.pi * r * r * h
        outside = fluid_v - inside
        case_dir = _ROOT / subdir / name
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Goldens are closed-form\n"
               "# (inside = pi*r^2*h; outside = fluid - inside); NOT read from\n"
               f"# {op}.\n"
               f"case_id: cfd.{subdir}.{name}\n"
               f"operation: {op}\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  fluid: { type: cylinder, radius: %d, height: %d }\n" % (R, H)
               + "  zone: { type: cylinder, radius: %d, height: %d, base_z: %d }\n" % (r, h, base_z)
               + "tolerance_basis:\n  derived_tol_rel: 1e-06\n"
               "expect:\n"
               "  status: REVIEW_OR_COMMITTED\n"
               f"  inside_volume: {{ value: {round(inside, 6)}, unit: mm^3, tol_rel: 1e-06 }}\n"
               f"  outside_volume: {{ value: {round(outside, 6)}, unit: mm^3, tol_rel: 1e-06 }}\n"
               f"  role: {role}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cfd.{subdir}.{name}", "operation": op,
             "fluid": {"type": "cylinder", "radius": R, "height": H},
             "zone": {"type": "cylinder", "radius": r, "height": h, "base_z": base_z},
             "role": role,
             "analytic": {"fluid_volume_mm3": round(fluid_v, 6),
                          "inside_volume_mm3": round(inside, 6),
                          "outside_volume_mm3": round(outside, 6),
                          "rule": "inside=pi*r^2*h; outside=pi*R^2*H-inside"},
             "tolerance_basis": {"derived_tol_rel": 1e-06}},
            indent=2, sort_keys=True) + "\n")
        index.append({"case": f"{subdir}/{name}", "inside_mm3": round(inside, 6)})
        print(f"  {subdir}/{name:<20} inside={inside:.4f} outside={outside:.4f}")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")
    for subdir, name, *_ in CASES:
        for a in (_ROOT / subdir / name / "case.yaml", _ROOT / subdir / name / "expected" / "truth.json"):
            if not a.exists():
                failures.append(f"{subdir}/{name}: {a.name}")
    print(f"AUTHORED {len(CASES)} zone cases" if not failures else f"FAILED {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
