# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the §17 publication-contract corpus (WP-I1; artifact 5 §4).

The four gate cases live in author_cases.py. This script authors the rest of
the §17 package -- what is *in* it:

  corpus/publish          -> PUB.GENERATE_EXACT, PUB.GENERATE_TESSELLATION,
                             PUB.GENERATE_MANIFEST      (§17.1, §17.2, §17.3)

Every golden is construction-derived:

  * exact (§17.1)  -- the STEP in the package is re-imported and its volume
    compared with the closed form of the primitive the fixture built. A B-rep
    that survives the round trip is the whole claim of "exact geometry".

  * tessellation (§17.2) -- the STL is re-read and its volume computed by the
    divergence theorem. The tolerance is *derived from the tessellation
    parameters*, not measured:
      - every face of a box is planar, so a chordal tessellation of it is the
        face itself: the deficit is identically zero and only IEEE-754 vertex
        rounding remains;
      - a cylinder of radius R tessellated to chordal deviation d has its
        circle replaced by an INSCRIBED n-gon, so the mesh volume can only be
        low, never high. With the half-angle t = pi/n, the sagitta is
        R(1-cos t) <= d and the relative area deficit is 1 - sin(2t)/(2t).
        Using sin x >= x - x^3/6 the deficit is at most (2t)^2/6 = 2t^2/3, and
        using 1-cos t >= (t^2/2)(1 - t^2/12) >= 0.917 t^2/2 for t <= 1 gives
        t^2 <= 2.182 d/R. Hence 0 <= (V_exact - V_mesh)/V_exact <= 1.46 d/R,
        rounded up to 1.5 d/R. Both ends are asserted: a mesh that came out
        *bigger* than the solid is not an inscribed tessellation.

  * manifest (§17.3) -- the fixture names a known partition of a box's six
    faces, so the surface count, the export names, the per-region member
    counts and the per-region areas are all arithmetic on the box's own
    dimensions. The §17.3 field list is asserted as a field list.

Pure Python case specs, executed by Test/publish_corpus_check.py.

Run:  python corpus/publish/authoring/author_cases.py        # gate cases first
      python corpus/publish/authoring/author_publication.py  # then these
"""

from __future__ import annotations

import io
import json
import math
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

#: The box every box-shaped fixture here uses, and its face areas by index.
#: Part::Box enumerates faces x-min, x-max, y-min, y-max, z-min, z-max.
BOX = {"type": "box", "length": 100, "width": 60, "height": 40}
CYLINDER = {"type": "cylinder", "radius": 15, "height": 40}

#: Default deviation of PUB.GENERATE_TESSELLATION (foamcad/publish/handlers.py).
#: Recorded here because the tolerance below is derived from it.
DEFAULT_DEVIATION_MM = 0.1


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def box_volume(fixture: dict) -> float:
    return float(fixture["length"] * fixture["width"] * fixture["height"])


def cylinder_volume(fixture: dict) -> float:
    return math.pi * fixture["radius"] ** 2 * fixture["height"]


def box_face_areas(fixture: dict) -> list:
    """Face areas in Part::Box enumeration order (1-based indices 1..6)."""
    length, width, height = fixture["length"], fixture["width"], fixture["height"]
    return [
        float(width * height),   # Face1  x-min
        float(width * height),   # Face2  x-max
        float(length * height),  # Face3  y-min
        float(length * height),  # Face4  y-max
        float(length * width),   # Face5  z-min
        float(length * width),   # Face6  z-max
    ]


#: §17.3's manifest field list, as the keys a runtime manifest must carry.
MANIFEST_REQUIRED_FIELDS = [
    "schema_version",
    "package_version",
    "project_id",
    "document_name",
    "revision_id",
    "parent_revision_id",
    "publication_id",
    "units",
    "software",
    "semantics",
    "parameters",
    "validation",
    "provenance",
    "content_hashes",
]

_STEP_TOL = 1e-09
_STEP_BASIS = (
    "the closed form is a product (or pi r^2 h) of exactly-representable "
    "dimensions; a STEP round trip of an analytic primitive is exact up to "
    "IEEE-754 volume integration (measured <= 3e-16 relative), so 1e-9 "
    "relative is margin, not slack"
)


def _partition(fixture: dict, groups: list) -> list:
    """Resolve a naming plan into per-region member counts and areas."""
    areas = box_face_areas(fixture)
    resolved = []
    for display, role, indices in groups:
        resolved.append({
            "display_name": display,
            "export_name": display.lower().replace(" ", "_"),
            "role": role,
            "face_indices": list(indices),
            "member_count": len(indices),
            "area_mm2": round(sum(areas[i - 1] for i in indices), 9),
        })
    return resolved


THREE_WAY = [
    ("Inlet", "inlet", [1]),
    ("Outlet", "outlet", [2]),
    ("Walls", "wall", [3, 4, 5, 6]),
]
SIX_WAY = [
    ("Inlet", "inlet", [1]),
    ("Outlet", "outlet", [2]),
    ("Wall north", "wall", [3]),
    ("Wall south", "wall", [4]),
    ("Wall floor", "wall", [5]),
    ("Wall roof", "wall", [6]),
]
INLET_AND_WALLS = [
    ("Inlet", "inlet", [1]),
    ("Walls", "wall", [2, 3, 4, 5, 6]),
]


#: The three cylinder skins, as the fixture names them.
_CYLINDER_SKINS = [
    {"display_name": f"Skin {i}", "export_name": f"skin_{i}", "role": "wall",
     "face_indices": [i], "member_count": 1, "area_mm2": None}
    for i in (1, 2, 3)
]


def angular_deflection_rad(deviation_mm: float) -> float:
    """FoamCAD's derived angular criterion: `min(0.1, linear*5 + 0.005)` rad.

    Written from src/Mod/Part/App/TopoShape.cpp's `defaultAngularDeflection`,
    NOT imported from foamcad. A corpus golden that asked the code under test
    what it should expect would certify nothing.

    This is the reason a corpus case must compare two deviations *below* the
    saturation point to see any difference at all: `Shape.tessellate` takes only
    the linear tolerance, FoamCAD derives this from it, and on a curved face
    the finer of the two criteria decides the facet count. Above 0.019 mm the
    angular term is pinned at 0.1 rad and the linear request stops mattering.
    """
    return min(0.1, deviation_mm * 5.0 + 0.005)


#: Where the angular clamp takes over: 5d + 0.005 = 0.1.
SATURATION_MM = (0.1 - 0.005) / 5.0

_DEVIATION_CASES = [
    (
        "tessellation_deviation_drives_the_mesher",
        # Finest first. That is the order that used to fail: a shape meshed at
        # 0.001 mm answered the 0.01 mm request with the 0.001 mm mesh.
        [0.001, 0.01],
        "two deviations below the angular clamp produce two different meshes, "
        "and the coarser one is the same mesh whether or not a finer one was "
        "published first",
    ),
    (
        "tessellation_deviation_is_an_upper_bound_once_angular_saturates",
        [0.1, 5.0],
        "above 0.019 mm the derived angular criterion binds instead, so two "
        "deviations produce one mesh -- finer than either asked for, which is "
        "why deviation_is_upper_bound says bound and not achieved error",
    ),
]


def _deviation_case(name: str, deviations: list) -> dict:
    """Golden for a deviation-comparison case, derived from the criteria.

    Nothing here is a measured triangle count. What is asserted is:

      * how many *distinct* meshes the requested deviations may produce -- one
        where the angular criterion saturates, one per deviation below it;
      * the ratio of the facet counts, which in the angular-governed band is
        the inverse ratio of the derived angular criteria, because that is the
        criterion doing the work. Held to 5% because the cap triangulations do
        not scale with the circumferential criterion;
      * that a mesh published after a finer one is the mesh its own deviation
        asks for, compared against the same deviation published alone;
      * each mesh inscribed (deficit >= 0) and inside its own 1.5 d/R chordal
        bound -- which is what makes `deviation_is_upper_bound: true` a true
        statement even where the bound is loose.
    """
    radius = CYLINDER["radius"]
    angular = {str(d): angular_deflection_rad(d) for d in deviations}
    saturated = len(set(angular.values())) == 1
    expect = {
        "distinct_triangle_counts": 1 if saturated else len(deviations),
        "triangles_decrease_with_deviation": not saturated,
        "volume_converges_with_finer_deviation": not saturated,
        "coarsest_alone_matches": True,
        "angular_deflection_rad_by_deviation": angular,
        "exact_volume_mm3": cylinder_volume(CYLINDER),
        "deficit_rel_min": 0.0,
        "deficit_rel_max_by_deviation": {
            str(d): 1.5 * d / radius for d in deviations
        },
    }
    if not saturated:
        fine, coarse = min(deviations), max(deviations)
        expect["triangle_ratio"] = angular[str(coarse)] / angular[str(fine)]
        expect["triangle_ratio_tol_rel"] = 0.05

    basis = (
        f"FoamCAD derives an angular criterion min(0.1, 5d + 0.005) rad from the "
        f"linear deviation d and applies the finer of the two, so on a cylinder "
        f"the facet count is governed by the angular term whenever d exceeds "
        f"{SATURATION_MM} mm. "
    )
    if saturated:
        basis += (
            f"Both deviations here ({deviations}) are above it, so both derive "
            f"0.1 rad and one mesh answers both -- finer than either asked for. "
            f"The chordal bound 1.5 d/R still holds for each, which is the "
            f"claim deviation_is_upper_bound makes: a bound, not an achieved "
            f"chordal error."
        )
    else:
        basis += (
            f"Both deviations here ({deviations}) are below it, so the angular "
            f"criteria are {angular} and the circumferential segment counts are "
            f"in inverse ratio "
            f"{expect['triangle_ratio']:.6g}. The cap triangulations do not "
            f"scale with it, so the facet-count ratio is asserted to 5% rather "
            f"than exactly. Per-deviation deficit bound is the inscribed-n-gon "
            f"result 1.5 d/R derived in this file's header."
        )

    return {
        "case_id": f"publish.{name}",
        "operation": "PUB.GENERATE_TESSELLATION",
        "scenario": "deviation_controls_mesh",
        "fixture": CYLINDER,
        "regions": _CYLINDER_SKINS,
        "deviations_mm": list(deviations),
        "expect": expect,
        "tolerance_basis": {
            "derived_tol_rel": max(expect["deficit_rel_max_by_deviation"].values()),
            "basis": basis,
        },
    }


def _yaml_block(mapping: dict, indent: str = "  ") -> str:
    return "".join(f"{indent}{k}: {json.dumps(v)}\n" for k, v in mapping.items())


def _emit(subdir: str, name: str, operation: str, description: str,
          geometry_class: str, truth: dict) -> None:
    base = _ROOT / subdir if subdir else _ROOT
    case_dir = base / name
    _write(
        case_dir / "case.yaml",
        "# FoamCAD-authored (artifact 5 §4). Goldens are construction-derived:\n"
        "# closed-form volumes, fixture arithmetic on the named partition, and\n"
        "# a tessellation tolerance derived from the tessellation parameters.\n"
        f"case_id: {truth['case_id']}\n"
        f"operation: {operation}\n"
        f"geometry_class: {geometry_class}\n"
        "source: native\n"
        f'description: "{description}"\n'
        "input:\n"
        "  units: mm\n"
        f"  fixture: {json.dumps(truth['fixture'])}\n"
        f"  scenario: {truth['scenario']}\n"
        + (f"  regions: {json.dumps(truth['regions'])}\n" if "regions" in truth else "")
        + (f"  deviations_mm: {json.dumps(truth['deviations_mm'])}\n"
           if "deviations_mm" in truth else "")
        + (f"  deviation_mm: {json.dumps(truth['deviation_mm'])}\n"
           if "deviation_mm" in truth else "")
        + "expect:\n"
        + _yaml_block(truth["expect"])
        + (
            "tolerance_basis:\n" + _yaml_block(truth["tolerance_basis"])
            if "tolerance_basis" in truth else ""
        )
        + "determinism:\n  repeat: 3\n  identical: true\n",
    )
    _write(case_dir / "expected" / "truth.json",
           json.dumps(truth, indent=2, sort_keys=True) + "\n")


def _merge_index(subdir: str, entries: list) -> None:
    """Merge into an existing INDEX.json rather than clobbering it.

    corpus/publish/INDEX.json is shared with author_cases.py (the gate cases);
    a second authoring script that rewrote it would silently delete them.
    """
    base = _ROOT / subdir if subdir else _ROOT
    path = base / "INDEX.json"
    existing = []
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
    by_case = {e["case"]: e for e in existing}
    for entry in entries:
        by_case[entry["case"]] = entry
    merged = sorted(by_case.values(), key=lambda e: (e["operation"], e["case"]))
    _write(path, json.dumps(merged, indent=2, sort_keys=True) + "\n")


def generate_cases() -> list:
    """PUB.GENERATE_EXACT / _TESSELLATION / _MANIFEST, into corpus/publish."""
    cases = []

    # -- exact (§17.1) --------------------------------------------------
    cases.append(("", "exact_step_roundtrips_box", "PUB.GENERATE_EXACT",
                  "the exact B-rep in the package re-imports at the box's closed-form volume",
                  "analytic_solid", {
        "case_id": "publish.exact_step_roundtrips_box",
        "operation": "PUB.GENERATE_EXACT",
        "scenario": "generate_exact",
        "fixture": BOX,
        "regions": _partition(BOX, THREE_WAY),
        "expect": {
            "wrote_exact_geometry": True,
            "reimported_volume_mm3": box_volume(BOX),
        },
        "tolerance_basis": {"derived_tol_rel": _STEP_TOL, "basis": _STEP_BASIS},
    }))
    cases.append(("", "exact_step_roundtrips_cylinder", "PUB.GENERATE_EXACT",
                  "the same for a curved primitive: pi r^2 h survives the round trip",
                  "analytic_solid", {
        "case_id": "publish.exact_step_roundtrips_cylinder",
        "operation": "PUB.GENERATE_EXACT",
        "scenario": "generate_exact",
        "fixture": CYLINDER,
        "regions": [
            {"display_name": f"Skin {i}", "export_name": f"skin_{i}", "role": "wall",
             "face_indices": [i], "member_count": 1, "area_mm2": None}
            for i in (1, 2, 3)
        ],
        "expect": {
            "wrote_exact_geometry": True,
            "reimported_volume_mm3": cylinder_volume(CYLINDER),
        },
        "tolerance_basis": {"derived_tol_rel": _STEP_TOL, "basis": _STEP_BASIS},
    }))

    # -- tessellation (§17.2) -------------------------------------------
    cases.append(("", "tessellation_of_planar_box_is_exact", "PUB.GENERATE_TESSELLATION",
                  "a box's chordal tessellation is the box: zero deficit, 2 triangles per face",
                  "analytic_solid", {
        "case_id": "publish.tessellation_of_planar_box_is_exact",
        "operation": "PUB.GENERATE_TESSELLATION",
        "scenario": "generate_tessellation",
        "fixture": BOX,
        "regions": _partition(BOX, THREE_WAY),
        "deviation_mm": DEFAULT_DEVIATION_MM,
        "expect": {
            "triangles_min": 12,
            "mesh_volume_mm3": box_volume(BOX),
            "deficit_rel_max": 1e-09,
        },
        "tolerance_basis": {
            "derived_tol_rel": 1e-09,
            "basis": (
                "every face of a box is planar, so a chordal tessellation "
                "reproduces it exactly for any deviation_mm; the deficit is "
                "identically zero and only IEEE-754 rounding of the STL vertex "
                "coordinates remains. 12 = 2 triangles per rectangular face x 6 "
                "faces is the minimum triangulation of a closed box."
            ),
        },
    }))
    deviation = DEFAULT_DEVIATION_MM
    radius = CYLINDER["radius"]
    bound = 1.5 * deviation / radius
    cases.append(("", "tessellation_of_cylinder_within_chordal_bound",
                  "PUB.GENERATE_TESSELLATION",
                  "a cylinder's tessellation is inscribed and loses no more than the "
                  "chordal bound allows",
                  "analytic_solid", {
        "case_id": "publish.tessellation_of_cylinder_within_chordal_bound",
        "operation": "PUB.GENERATE_TESSELLATION",
        "scenario": "generate_tessellation",
        "fixture": CYLINDER,
        "regions": [
            {"display_name": f"Skin {i}", "export_name": f"skin_{i}", "role": "wall",
             "face_indices": [i], "member_count": 1, "area_mm2": None}
            for i in (1, 2, 3)
        ],
        "deviation_mm": deviation,
        "expect": {
            "triangles_min": 1,
            "exact_volume_mm3": cylinder_volume(CYLINDER),
            "deficit_rel_min": 0.0,
            "deficit_rel_max": bound,
        },
        "tolerance_basis": {
            "derived_tol_rel": bound,
            "basis": (
                f"inscribed n-gon at chordal deviation d={deviation} mm on radius "
                f"R={radius} mm. With t = pi/n: sagitta R(1-cos t) <= d, relative "
                f"area deficit 1 - sin(2t)/(2t) <= (2t)^2/6 = 2t^2/3, and "
                f"1-cos t >= 0.917 t^2/2 for t <= 1 gives t^2 <= 2.182 d/R. "
                f"Hence 0 <= deficit <= 1.46 d/R, rounded to 1.5 d/R = {bound}. "
                f"The lower bound is asserted too: an inscribed tessellation "
                f"cannot exceed the solid."
            ),
        },
    }))

    # -- tessellation: the deviation must DRIVE the mesh (§17.2) ---------
    #
    # The two cases above assert that one mesh is within the bound derived from
    # one deviation. That is true of a mesh built at any *finer* deviation too,
    # so they held while `deviation_mm` was reaching the manifest and not the
    # mesher: `Shape.tessellate(t)` keeps an existing triangulation when it is
    # already at least as fine as the request, and every deviation after the
    # first republished the first mesh. A cylinder answered 0.1, 1, 2 and 5 mm
    # with the same 500 triangles and the same volume, and the number in the
    # package described a request rather than the artifact beside it.
    #
    # A bound cannot catch that. Only a comparison between two deviations can,
    # so these two cases compare.
    for name, devs, description in _DEVIATION_CASES:
        cases.append(("", name, "PUB.GENERATE_TESSELLATION", description,
                      "analytic_solid", _deviation_case(name, devs)))

    # -- manifest (§17.3) -----------------------------------------------
    for name, groups, label in (
        ("manifest_lists_the_three_named_regions", THREE_WAY, "a three-way partition"),
        ("manifest_lists_the_six_named_regions", SIX_WAY, "a face-by-face partition"),
    ):
        regions = _partition(BOX, groups)
        cases.append(("", name, "PUB.GENERATE_MANIFEST",
                      f"the manifest lists exactly {label} of the box, by export name",
                      "analytic_solid", {
            "case_id": f"publish.{name}",
            "operation": "PUB.GENERATE_MANIFEST",
            "scenario": "generate_manifest",
            "fixture": BOX,
            "regions": regions,
            "volume_region": {"display_name": "Air", "export_name": "air",
                              "classification": "fluid_volume", "body_count": 1},
            "expect": {
                "surface_count": len(regions),
                "volume_count": 1,
                "export_names": sorted(r["export_name"] for r in regions),
                "member_counts": {r["export_name"]: r["member_count"] for r in regions},
                "areas_mm2": {r["export_name"]: r["area_mm2"] for r in regions},
                "volume_export_names": ["air"],
                "volume_body_counts": {"air": 1},
                # §17.3's volume field. The fixture's volume region is the
                # whole box, so its golden is the box's own closed form. It is
                # asserted by value because it was published as 0 for every
                # volume region the product ever wrote: the sum of the members'
                # face-signature areas, over members that are solids and carry
                # no face signature at all.
                "volume_mm3": {"air": box_volume(BOX)},
                "required_fields_present": MANIFEST_REQUIRED_FIELDS,
                "carries_no_face_token": True,
            },
            "tolerance_basis": {
                "derived_tol_rel": 1e-09,
                "basis": ("each region's area is the sum of the box faces the "
                          "fixture assigned to it; the box's face areas are "
                          "products of its own dimensions"),
            },
        }))
    return cases


def main() -> int:
    print("=" * 72)
    print("Authoring corpus/publish")
    print("=" * 72)
    failures: list[str] = []
    written: list = []

    top_entries = []
    for subdir, name, operation, description, geometry_class, truth in generate_cases():
        _emit(subdir, name, operation, description, geometry_class, truth)
        top_entries.append({"case": name, "operation": operation})
        written.append((subdir, name))
        print(f"  {name:<48} {operation}")
    _merge_index("", top_entries)

    for subdir, name in written:
        base = _ROOT / subdir if subdir else _ROOT
        for artefact in (base / name / "case.yaml",
                         base / name / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{subdir}/{name}: {artefact.name}")

    print("\n" + "=" * 72)
    print(f"AUTHORED {len(written)} publication cases into {_ROOT}"
          if not failures else f"FAILED {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
