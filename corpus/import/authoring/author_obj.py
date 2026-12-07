# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the Wavefront OBJ import cases (artifact 5 §4).

Certifies DOC.IMPORT.OBJ. The matrix row records `No exact geometry`, and that
is the whole point of these cases: OBJ is a tessellated mesh format, so the
import is a sewn triangle shell with `solids == 0`, exactly as the STL and IGES
cases record their own formats' real limits (§3.10). Nothing here pretends an
OBJ is a B-rep.

**Every golden is closed form, derived from the construction arithmetic**, and
none is read back from the importer:

  box       V = l*w*h = 60*50*40 = 120000 mm^3
            triangles = 6 rectangular faces * 2 = 12
            vertices  = 8 box corners

  ell       an L-profile prism: the box less a 30x25 corner block, full height.
            V = 60*50*40 - 30*25*40 = 120000 - 30000 = 90000 mm^3
            The profile is a hexagon, so each cap triangulates into 6-2 = 4
            triangles (a simple n-gon triangulates into exactly n-2 triangles;
            that is a theorem, not a property of this mesher), and the 6 side
            rectangles give 2 each:
            triangles = 2*4 + 6*2 = 20
            vertices  = 6 profile corners * 2 caps = 12

The second case exists because a box alone cannot distinguish "the importer
sews a shell" from "the importer got lucky on a convex solid". The L-prism is
non-convex and its caps are not rectangles, so its triangle count is a real
prediction rather than a restatement of 6*2.

Both shapes are polyhedral on purpose. A tessellated cylinder would have a
chord-error volume that is *not* closed form, and a golden nobody can derive is
a golden nobody can check; planar faces are exact at any deviation, so the
arithmetic above holds identically.

Determinism: unlike IGES, OBJ embeds no date -- the only comment FoamCAD writes
is a fixed attribution line, which was verified by reading the file, not
assumed. So no timestamp freezing is needed here and none is done. The script
regenerates byte-identically.

Run:  foamcadcmd corpus/import/authoring/author_obj.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import FoamApp  # noqa: E402
import Mesh  # noqa: E402
import Part  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]

L, W, H = 60, 50, 40
#: The corner block removed to make the L-profile. Strictly inside the box in
#: x and y and full height in z, so the result is a prism and not a general
#: polyhedron -- which is what makes the cap triangulation predictable.
NL, NW = 30, 25

#: Tessellation deviation in mm. Irrelevant to the geometry here (a planar face
#: has zero chord error at any value) and kept explicit so the fixture does not
#: silently inherit a default that could change under it.
DEVIATION = 0.1


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _box() -> "Part.Shape":
    return Part.makeBox(L, W, H)


def _ell() -> "Part.Shape":
    return Part.makeBox(L, W, H).cut(
        Part.makeBox(NL, NW, H, FoamApp.Vector(L - NL, W - NW, 0))
    )


#: (name, builder, closed-form volume, closed-form triangles, closed-form
#: vertices, description). Read the arithmetic, not the importer.
CASES = (
    (
        f"box_{L}x{W}x{H}",
        _box,
        float(L * W * H),
        6 * 2,
        8,
        "l*w*h",
        f"import a {L}x{W}x{H} box via OBJ; tessellated shell, volume preserved",
    ),
    (
        f"ell_{L}x{W}x{H}_notch{NL}x{NW}",
        _ell,
        float(L * W * H - NL * NW * H),
        2 * (6 - 2) + 6 * 2,
        6 * 2,
        "l*w*h - notch_l*notch_w*h",
        f"import a non-convex L-profile prism via OBJ; {2 * (6 - 2) + 6 * 2} "
        f"triangles, volume preserved",
    ),
)


def main() -> int:
    failures = []
    authored = []

    for name, build, volume, triangles, vertices, rule, description in CASES:
        case_dir = _ROOT / "obj" / name
        ref = case_dir / "input" / f"{name.split('_')[0]}.obj"
        ref.parent.mkdir(parents=True, exist_ok=True)

        shape = build()
        # The exact shape's own volume is a construction cross-check, not the
        # golden: if OCCT's boolean disagreed with the arithmetic, the fixture
        # is wrong before the importer is ever involved.
        if abs(shape.Volume - volume) > 1e-6 * volume:
            failures.append(f"{name}: constructed V {shape.Volume} != closed-form {volume}")
        Mesh.Mesh(shape.tessellate(DEVIATION)).write(str(ref))

        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   foamcadcmd corpus/import/authoring/author_obj.py\n"
               "#\n"
               f"# Golden volume is {rule} in closed form, NOT read from the importer.\n"
               "# OBJ is a mesh format: the import is a sewn shell (solids==0). The\n"
               "# row is review_required, so automation may not invoke it at all;\n"
               "# a human at the GUI may, and their result commits normally.\n"
               f"case_id: import.obj.{name.split('_')[0]}\n"
               "operation: DOC.IMPORT.OBJ\n"
               "geometry_class: mesh\n"
               "source: obj\n"
               f'description: "{description}"\n'
               "input:\n"
               f"  file: obj/{name}/input/{ref.name}\n"
               "  units: mm\n"
               "tolerance_basis:\n  derived_tol_rel: 1e-06\n"
               "expect:\n"
               "  status: COMMITTED\n"
               "  automation_safe: false\n"
               "  solids: 0\n"
               f"  faces: {triangles}\n"
               f"  volume: {{ value: {round(volume, 6)}, unit: mm^3, tol_rel: 1e-06 }}\n"
               "determinism:\n  repeat: 3\n  identical: true\n")

        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"import.obj.{name.split('_')[0]}",
             "operation": "DOC.IMPORT.OBJ",
             "reference_file": f"input/{ref.name}",
             "analytic": {"volume_mm3": round(volume, 6), "rule": rule,
                          "triangles": triangles, "vertices": vertices,
                          "triangle_rule": "a simple n-gon triangulates into n-2 triangles"},
             "expect": {"solids": 0, "faces": triangles, "valid": True,
                        # An import commits like any other; the honesty this
                        # row owes is elsewhere.
                        "status": "COMMITTED",
                        # `automation_safety: review_required` in the matrix:
                        # the registry must answer "not automation safe" and
                        # say so to an automation actor (3.10, 15.5). Read from
                        # the matrix row, not from the geometry code.
                        "automation_safe": False,
                        # Every face record the authoring mesh writes is already
                        # a triangle, so nothing is triangulated on read and the
                        # 3.8 disclosure must report zero.
                        "polygon_faces": 0},
             "tolerance_basis": {"derived_tol_rel": 1e-06,
                                 "note": "OBJ tessellation; a closed shell, not a solid"}},
            indent=2, sort_keys=True) + "\n")

        for artefact in (case_dir / "case.yaml", case_dir / "expected" / "truth.json", ref):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")
        authored.append({"class": "obj", "case": name,
                         "operation": "DOC.IMPORT.OBJ", "volume_mm3": volume})
        print(f"  {name:<32} V={volume} triangles={triangles} vertices={vertices} "
              f"bytes={ref.stat().st_size}")

    # Merge into the family index additively: the step and brep entries stay.
    index_path = _ROOT / "INDEX.json"
    index = json.loads(index_path.read_text(encoding="utf-8")) if index_path.exists() else []
    if not isinstance(index, list):
        failures.append("INDEX.json is not the expected list of entries")
    else:
        known = {(e.get("class"), e.get("case")) for e in index}
        for entry in authored:
            if (entry["class"], entry["case"]) not in known:
                index.append(entry)
        _write(index_path, json.dumps(index, indent=2, sort_keys=True) + "\n")

    print("\n" + "=" * 72)
    if failures:
        print(f"AUTHORING FAILED: {len(failures)}")
        for f in failures:
            print(f"  - {f}")
        return 1
    print(f"AUTHORED {len(CASES)} OBJ case(s) into {_ROOT / 'obj'}")
    return 0


_code = main()
if __name__ == "__main__":
    sys.exit(_code)
