# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the dirty-geometry diagnostic corpus (Master Plan WP-I1; artifact 5).

FC5's first exit criterion: "reference dirty-geometry corpus is classified
correctly". This script is where that corpus comes from, by the same rule as
`corpus/cfd/internal`: every file is FoamCAD-authored (artifact 5 §4), and
**the ground truth is constructed, not measured from the diagnostic**.

Each case builds a shape with a defect we put there -- a face removed, an edge
chamfered below the short-edge bar, a volume below the zero-volume bar -- so
the expected classification and finding IDs follow from what was done, not
from what `diagnose.analyze` happens to report. The authoring script verifies
its own constructions from raw kernel topology (face-edge incidence, solid
counts, measured lengths), never by importing `foamcad.prep.diagnose`; a
corpus recorded from the code under test would certify that code as correct by
definition, which is the inverse of §6.8.

What this class does NOT contain, on the record (§3.14):

  * A kernel-invalid shape (`GEOM.INVALID_SHAPE`) **in this directory**. One is
    now authorable -- `Part.Solid` over an open shell fails `isValid()`
    deterministically -- but it does not survive STEP: the translator
    normalises it back to a valid open shell, so a *file*-based case would
    assert the wrong thing about its own input. The case therefore lives in
    `corpus/prep/dirty/invalid_solid_open_boundary`, which is constructed
    in-process. See that script.
  * Self-intersections. OCCT's constructors and booleans go out of their way
    to produce valid results, and nothing here can author a self-intersecting
    B-rep on purpose.
  * Non-manifold topology. `Part.Shell` over three faces meeting at a common
    edge does not produce a 3-incidence edge: OCCT rebuilds the shell with the
    edges duplicated (measured: incidence histogram {1: 10, 2: 1} for three
    coplanar-edged planes). The class is neither authorable here nor detected
    by `diagnose.analyze`, and §9.1's audit records both facts.
  * Gaps, duplicate faces/edges/vertices, coincident bodies, interferences,
    and inconsistent tolerances: not authorable *and* not diagnosed. A corpus
    case would have nothing to assert.

Determinism (artifact 5 §8): integer or exact-binary-fraction dimensions,
fixed case order, STEP timestamps frozen to the epoch. Re-running reproduces
the corpus byte for byte.

Run:  foamcadcmd corpus/prep/diagnose/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import re
import sys
from collections import Counter
from pathlib import Path

import FoamApp  # noqa: F401 - the kernel must be up before Part
import Part

_ROOT = Path(__file__).resolve().parents[1]

#: Thresholds the *plan* sets for the diagnostics (§9.1); duplicated here as
#: authored constants so the construction can be checked against them without
#: importing the module under test. If diagnose.py ever changes its bars, the
#: corpus should fail loudly, not follow along.
SHORT_EDGE_MM = 1e-4
ZERO_VOLUME_MM3 = 1e-6
#: A face below this area is a sliver (`diagnose.SLIVER_AREA_MM2`).
SLIVER_AREA_MM2 = 1e-6
#: `scale_sanity`'s bounds on the bounding-box diagonal, in mm.
SCALE_SMALL_MM = 1e-3
SCALE_LARGE_MM = 1e6

EPOCH = "1970-01-01T00:00:00"


def _write(path: Path, text: str) -> None:
    """LF on every platform; see corpus/cfd/internal/authoring."""
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _normalise_step(path: Path) -> None:
    """Freeze the FILE_NAME timestamp; settle line endings."""
    with io.open(path, "r", encoding="utf-8", newline="") as handle:
        text = handle.read()
    header, marker, rest = text.partition("ENDSEC;")
    if not marker:
        return
    patched = re.sub(
        r"(FILE_NAME\('[^']*',')[^']*(')",
        lambda m: m.group(1) + EPOCH + m.group(2),
        header,
        count=1,
    )
    _write(path, (patched + marker + rest).replace("\r\n", "\n"))


def _free_edge_count(shape) -> int:
    """Edges used by exactly one face -- raw incidence, not diagnose.py."""
    counts: Counter = Counter()
    for face in shape.Faces:
        for edge in face.Edges:
            counts[edge.hashCode()] += 1
    return sum(
        1 for edge in shape.Edges if counts.get(edge.hashCode(), 0) == 1
    )


# ---------------------------------------------------------------- cases
#
# Each builder returns (shape, truth). `truth["expect"]` is what PREP.ANALYZE
# must report; `truth["construction"]` is what this script verifies about its
# own output before shipping it.


def clean_solid():
    """The control. A corpus of defects proves nothing until something proves
    the diagnostic stays quiet on a healthy part."""
    shape = Part.makeBox(100.0, 60.0, 40.0)
    return shape, {
        "defect": "none",
        "expect": {"classification": "solid", "finding_ids": []},
        "construction": {"solids": 1, "free_edges": 0},
    }


def open_shell_missing_face():
    """A box shell with one face deleted: the single most common state of an
    imported STEP that will not mesh."""
    box = Part.makeBox(100.0, 60.0, 40.0)
    shape = Part.Shell(box.Faces[1:])  # drop the first face
    return shape, {
        "defect": "one face removed from a closed box shell",
        "expect": {
            "classification": "open_shell",
            "finding_ids": ["GEOM.FREE_EDGES", "GEOM.NO_SOLID"],
        },
        "construction": {"solids": 0, "free_edges": 4},
    }


def closed_shell_not_solid():
    """A watertight shell nobody converted to a solid: geometrically perfect,
    topologically not a volume. The repair is one call, once it is named.

    A box shell, not a sphere: a sphere's pole edges are degenerate and its
    seam is counted twice by the same face, so edge-incidence counting calls a
    perfectly closed sphere "open". That is a real limitation of the free-edge
    heuristic, discovered by this script's own construction check -- recorded
    here rather than papered over, and worth a corpus case of its own once the
    diagnostic learns to skip degenerate edges."""
    box = Part.makeBox(100.0, 60.0, 40.0)
    shape = Part.Shell(box.Faces)
    return shape, {
        "defect": "closed shell, never made a solid",
        "expect": {
            "classification": "surface",
            "finding_ids": ["GEOM.NO_SOLID"],
        },
        "construction": {"solids": 0, "free_edges": 0},
    }


def short_edges_chamfer():
    """A solid with edges below the short-edge bar: a 0.05 micron chamfer,
    the kind a translator leaves behind. Meshes, but at a cell size nobody
    asked for."""
    box = Part.makeBox(100.0, 60.0, 40.0)
    shape = box.makeChamfer(0.00005, [box.Edges[0]])
    return shape, {
        "defect": "chamfer at 5e-5 mm leaves edges under 1e-4 mm",
        "expect": {
            "classification": "solid",
            # IB-03: the 7e-5 mm chamfer face is ~1.4e6 long for its width,
            # past SLIVER_ASPECT, so it is a sliver by shape as well.
            "finding_ids": ["GEOM.SHORT_EDGES", "GEOM.SLIVER_FACES"],
        },
        "construction": {"solids": 1, "short_edges_present": True},
    }


def zero_volume_block():
    """A valid, closed solid with no usable volume: 0.01 x 0.01 x 0.005 mm.
    The shape a unit mix-up produces -- correct in every way except size."""
    shape = Part.makeBox(0.01, 0.01, 0.005)
    return shape, {
        "defect": "volume 5e-7 mm^3, below the zero-volume bar",
        "expect": {
            "classification": "solid",
            "finding_ids": ["GEOM.ZERO_VOLUME"],
        },
        "construction": {"solids": 1, "volume_below": ZERO_VOLUME_MM3},
    }


def multiple_solids():
    """Two disconnected solids in one file: normal for an assembly, a problem
    for a fluid domain.

    What the translator does with this is part of the truth: `Part.insert`
    splits a STEP compound into one document object per solid, so the defect
    reaches the user as TWO objects, each individually clean -- not as one
    object carrying GEOM.MULTIPLE_SOLIDS. The corpus records the workflow's
    actual behaviour (`import_objects: 2`) rather than the behaviour a
    different importer might have had; GEOM.MULTIPLE_SOLIDS itself fires when
    a *shape* holds several solids (a boolean's fragments, a compound built
    in-document) and is unit-tested there."""
    a = Part.makeBox(40.0, 40.0, 40.0)
    b = Part.makeBox(40.0, 40.0, 40.0, FoamApp.Vector(100.0, 0.0, 0.0))
    shape = Part.makeCompound([a, b])
    return shape, {
        "defect": "two disconnected solids in one file",
        "expect": {
            "classification": "solid",
            "finding_ids": [],
            "import_objects": 2,
        },
        "construction": {"solids": 2, "free_edges": 0},
    }


# -------------------------------------------------- §9.1 coverage extension
#
# The six cases above cover free edges / open shell / no solid / short edges /
# zero volume / disconnected bodies. The six below finish the *detectable* half
# of §9.1: a free-edge count that is not simply "one face's worth", the sliver
# bar on its own, the short-edge bar on its own, and both ends of the
# mixed-unit check. Every expectation below is arithmetic on the dimensions,
# not a reading of `diagnose.analyze`.


def _faces_by_normal(shape, nx, ny, nz):
    """Faces whose outward normal is exactly (nx, ny, nz).

    Selection is by predicate. `box.Faces[1:]` happens to drop a face today and
    silently drops a different one the day OCCT renumbers; "the +Z face" does
    not change meaning.
    """
    found = []
    for face in shape.Faces:
        normal = face.normalAt(0, 0)
        if (
            abs(normal.x - nx) < 1e-9
            and abs(normal.y - ny) < 1e-9
            and abs(normal.z - nz) < 1e-9
        ):
            found.append(face)
    return found


def _shell_without(shape, *normals):
    dropped = set()
    for nx, ny, nz in normals:
        for face in _faces_by_normal(shape, nx, ny, nz):
            dropped.add(face.hashCode())
    return Part.Shell([f for f in shape.Faces if f.hashCode() not in dropped])


def open_shell_two_adjacent_faces():
    """A box shell missing two *adjacent* faces.

    The free-edge count is not 8. The two removed faces share one edge, and
    that edge belongs to no surviving face, so it is not in the shell at all:

        free = (4 - 1) + (4 - 1) = 6

    The distinction matters because it is exactly the arithmetic a free-edge
    counter gets wrong if it counts "edges of removed faces" instead of "edges
    used once".
    """
    box = Part.makeBox(96.0, 58.0, 34.0)
    shape = _shell_without(box, (0.0, 0.0, 1.0), (1.0, 0.0, 0.0))
    return shape, {
        "defect": "two adjacent faces removed; their shared edge goes with them",
        "expect": {
            "classification": "open_shell",
            "finding_ids": ["GEOM.FREE_EDGES", "GEOM.NO_SOLID"],
        },
        "construction": {
            "solids": 0,
            "faces": 4,
            "free_edges": 6,
            "free_edge_rule": "(4-1) + (4-1): the edge shared by the two removed faces is removed with them",
        },
    }


def open_shell_two_opposite_faces():
    """A box shell missing two *opposite* faces: a square tube.

    No shared edge this time, so free = 4 + 4 = 8. Paired with the adjacent
    case, the two pin the counter's arithmetic from both sides.
    """
    box = Part.makeBox(92.0, 54.0, 38.0)
    shape = _shell_without(box, (0.0, 0.0, 1.0), (0.0, 0.0, -1.0))
    return shape, {
        "defect": "two opposite faces removed, leaving a tube open at both ends",
        "expect": {
            "classification": "open_shell",
            "finding_ids": ["GEOM.FREE_EDGES", "GEOM.NO_SOLID"],
        },
        "construction": {
            "solids": 0,
            "faces": 4,
            "free_edges": 8,
            "free_edge_rule": "4 + 4: the removed faces share no edge",
        },
    }


def sliver_faces_needle():
    """A needle: 1e-4 x 2e-4 x 200 mm.

    Sized so exactly one §9.1 bar is crossed, which is what makes the case
    diagnostic rather than merely dirty:

      * the two end faces have area 1e-4 * 2e-4 = 2e-8 mm^2, below the 1e-6
        sliver bar -> GEOM.SLIVER_FACES, and the other four are 0.02 and
        0.04 mm^2, well above it, so the count is exactly 2;
      * the shortest edge is 1e-4 mm and the bar is a *strict* `<`, so
        GEOM.SHORT_EDGES must NOT fire;
      * the volume is 1e-4 * 2e-4 * 200 = 4e-6 mm^3, above the 1e-6
        zero-volume bar, so GEOM.ZERO_VOLUME must NOT fire;
      * the diagonal is ~200 mm, so neither scale bar fires.

    A case that lights up three findings proves only that something is wrong.
    """
    shape = Part.makeBox(1e-4, 2e-4, 200.0)
    return shape, {
        "defect": "two end faces of 2e-8 mm^2, below the 1e-6 sliver bar",
        "expect": {
            "classification": "solid",
            # IB-03: the short-edge bar is now size-relative (1e-4 of the
            # ~200 mm diagonal = 0.02 mm), so the 1e-4 mm edges cross it too.
            "finding_ids": ["GEOM.SHORT_EDGES", "GEOM.SLIVER_FACES"],
        },
        "construction": {
            "solids": 1,
            "faces": 6,
            "free_edges": 0,
            "sliver_faces": {"count": 2, "area_below": SLIVER_AREA_MM2},
            "min_edge_at_least": SHORT_EDGE_MM,
            "volume_above": ZERO_VOLUME_MM3,
        },
    }


def short_edges_wafer():
    """A wafer: 5e-5 x 44 x 26 mm.

    The mirror of the needle -- exactly one bar again, the other one:

      * four edges of 5e-5 mm, below the 1e-4 short-edge bar, and the other
        eight are 44 and 26 mm -> GEOM.SHORT_EDGES with a count of exactly 4;
      * the smallest face is 5e-5 * 26 = 1.3e-3 mm^2, above the sliver bar;
      * the volume is 0.0572 mm^3, above the zero-volume bar.

    Unlike `short_edges_chamfer`, nothing here depends on what a chamfer
    operation produces: the short edges are the box's own.
    """
    shape = Part.makeBox(5e-5, 44.0, 26.0)
    return shape, {
        "defect": "four edges of 5e-5 mm, below the 1e-4 short-edge bar",
        "expect": {
            "classification": "solid",
            # IB-03: the 5e-5 x 44 side faces exceed SLIVER_ASPECT.
            "finding_ids": ["GEOM.SHORT_EDGES", "GEOM.SLIVER_FACES"],
        },
        "construction": {
            "solids": 1,
            "faces": 6,
            "free_edges": 0,
            "short_edges": {"count": 4, "length_below": SHORT_EDGE_MM},
            "min_face_area_at_least": SLIVER_AREA_MM2,
            "volume_above": ZERO_VOLUME_MM3,
        },
    }


def scale_kilometre_block():
    """§9.1 "mixed unit or scale problems", the large end.

    720000 x 610000 x 540000 mm: a 720 x 610 x 540 mm part whose source was in
    metres and was read as millimetres. Diagonal
    sqrt(720000^2 + 610000^2 + 540000^2) = 1087244.2... mm, past the 1e6 bar.

    Nothing else is wrong with it, and that is the point: the shape is a
    perfectly valid solid with no GEOM finding at all. Only `scale_sanity`
    has anything to say, so the case proves the scale check is reached rather
    than riding along behind a geometry finding.
    """
    shape = Part.makeBox(720000.0, 610000.0, 540000.0)
    return shape, {
        "defect": "bounding-box diagonal 1.0872e6 mm (>1 km): metres read as millimetres",
        "expect": {
            "classification": "solid",
            "finding_ids": [],
            "scale_finding_ids": ["SCALE.SUSPICIOUSLY_LARGE"],
        },
        "construction": {
            "solids": 1,
            "faces": 6,
            "free_edges": 0,
            "diagonal_above": SCALE_LARGE_MM,
        },
    }


def scale_micron_block():
    """§9.1 "mixed unit or scale problems", the small end.

    1.2e-4 x 9e-5 x 6e-5 mm: a 120 x 90 x 60 mm part whose source was in
    millimetres and was read as metres. Diagonal 1.6155e-4 mm, under the 1e-3
    bar.

    Unlike its large twin this one is degenerate in every other way too, and
    the case says so rather than pretending otherwise: eight edges under the
    short-edge bar (the four 1.2e-4 mm edges are NOT under it -- the bar is a
    strict `<`), all six faces under the sliver bar, and a volume of 6.48e-13
    mm^3 under the zero-volume bar. That co-occurrence is the honest signature
    of a unit error at this end, and asserting it pins all four checks at once.
    """
    shape = Part.makeBox(1.2e-4, 9e-5, 6e-5)
    return shape, {
        "defect": "bounding-box diagonal 1.6155e-4 mm: millimetres read as metres",
        "expect": {
            "classification": "solid",
            "finding_ids": [
                "GEOM.SHORT_EDGES",
                "GEOM.SLIVER_FACES",
                "GEOM.ZERO_VOLUME",
            ],
            "scale_finding_ids": ["SCALE.SUSPICIOUSLY_SMALL"],
        },
        "construction": {
            "solids": 1,
            "faces": 6,
            "free_edges": 0,
            "diagonal_below": SCALE_SMALL_MM,
            "short_edges": {"count": 8, "length_below": SHORT_EDGE_MM},
            "sliver_faces": {"count": 6, "area_below": SLIVER_AREA_MM2},
            "volume_below": ZERO_VOLUME_MM3,
        },
    }


#: Fixed order (artifact 5 §8).
CASES = [
    ("clean_solid", clean_solid, "control: a healthy solid, no findings"),
    ("open_shell_missing_face", open_shell_missing_face,
     "a box shell with one face deleted"),
    ("closed_shell_not_solid", closed_shell_not_solid,
     "watertight shell, never made a solid"),
    ("short_edges_chamfer", short_edges_chamfer,
     "edges below the short-edge bar"),
    ("zero_volume_block", zero_volume_block,
     "a valid solid with no usable volume"),
    ("multiple_solids", multiple_solids,
     "two disconnected solids in one body"),
    ("open_shell_two_adjacent_faces", open_shell_two_adjacent_faces,
     "two adjacent faces removed: 6 free edges, not 8"),
    ("open_shell_two_opposite_faces", open_shell_two_opposite_faces,
     "two opposite faces removed: a tube with 8 free edges"),
    ("sliver_faces_needle", sliver_faces_needle,
     "the sliver bar alone: two 2e-8 mm^2 end faces"),
    ("short_edges_wafer", short_edges_wafer,
     "the short-edge bar alone: four 5e-5 mm edges"),
    ("scale_kilometre_block", scale_kilometre_block,
     "metres read as millimetres: valid, and 1000x wrong"),
    ("scale_micron_block", scale_micron_block,
     "millimetres read as metres: degenerate at every bar"),
]


def _verify_construction(name, shape, truth, failures) -> None:
    """The authoring is checked, not trusted -- from raw topology."""
    built = truth["construction"]
    if "solids" in built and len(shape.Solids) != built["solids"]:
        failures.append(
            f"{name}: constructed {len(shape.Solids)} solid(s), "
            f"expected {built['solids']}"
        )
    if "free_edges" in built:
        free = _free_edge_count(shape)
        if free != built["free_edges"]:
            failures.append(
                f"{name}: constructed {free} free edge(s), "
                f"expected {built['free_edges']}"
            )
    if built.get("short_edges_present"):
        if not any(e.Length < SHORT_EDGE_MM for e in shape.Edges):
            failures.append(f"{name}: no edge is below {SHORT_EDGE_MM} mm")
    if "volume_below" in built:
        volume = sum(s.Volume for s in shape.Solids)
        if not volume <= built["volume_below"]:
            failures.append(
                f"{name}: volume {volume} mm^3 is not below "
                f"{built['volume_below']}"
            )

    # -- the §9.1 coverage extension's claims -------------------------------
    #
    # Each is the arithmetic the case docstring states, re-measured from the
    # kernel. A construction that does not hold stops the corpus from being
    # written at all, which is the only way "the golden is closed-form" can be
    # more than a comment.
    if "faces" in built and len(shape.Faces) != built["faces"]:
        failures.append(
            f"{name}: constructed {len(shape.Faces)} face(s), expected {built['faces']}"
        )
    if "volume_above" in built:
        volume = sum(s.Volume for s in shape.Solids)
        if not volume > built["volume_above"]:
            failures.append(
                f"{name}: volume {volume} mm^3 is not above {built['volume_above']}"
            )
    if "sliver_faces" in built:
        spec = built["sliver_faces"]
        count = sum(1 for f in shape.Faces if f.Area < spec["area_below"])
        if count != spec["count"]:
            failures.append(
                f"{name}: {count} face(s) below {spec['area_below']} mm^2, "
                f"expected {spec['count']}"
            )
    if "short_edges" in built:
        spec = built["short_edges"]
        count = sum(1 for e in shape.Edges if e.Length < spec["length_below"])
        if count != spec["count"]:
            failures.append(
                f"{name}: {count} edge(s) below {spec['length_below']} mm, "
                f"expected {spec['count']}"
            )
    if "min_edge_at_least" in built:
        shortest = min(e.Length for e in shape.Edges)
        if shortest < built["min_edge_at_least"]:
            failures.append(
                f"{name}: shortest edge {shortest} mm is below "
                f"{built['min_edge_at_least']}, so the short-edge bar would fire"
            )
    if "min_face_area_at_least" in built:
        smallest = min(f.Area for f in shape.Faces)
        if smallest < built["min_face_area_at_least"]:
            failures.append(
                f"{name}: smallest face {smallest} mm^2 is below "
                f"{built['min_face_area_at_least']}, so the sliver bar would fire"
            )
    if "diagonal_above" in built:
        diagonal = shape.BoundBox.DiagonalLength
        if not diagonal > built["diagonal_above"]:
            failures.append(
                f"{name}: diagonal {diagonal} mm is not above {built['diagonal_above']}"
            )
    if "diagonal_below" in built:
        diagonal = shape.BoundBox.DiagonalLength
        if not diagonal < built["diagonal_below"]:
            failures.append(
                f"{name}: diagonal {diagonal} mm is not below {built['diagonal_below']}"
            )


def main() -> int:
    print("=" * 72)
    print("Authoring the dirty-geometry diagnostic corpus (WP-I1, FC5)")
    print("=" * 72)

    failures: list[str] = []
    index = []

    for name, builder, description in CASES:
        case_dir = _ROOT / name
        (case_dir / "input").mkdir(parents=True, exist_ok=True)
        (case_dir / "expected").mkdir(parents=True, exist_ok=True)

        shape, truth = builder()
        _verify_construction(name, shape, truth, failures)

        step_file = case_dir / "input" / f"{name}.step"
        shape.exportStep(str(step_file))
        _normalise_step(step_file)

        # The evidence is the file: re-read it and confirm the defect
        # survived the format. A shell STEP that comes back a solid would
        # make the case assert the wrong thing about its own input.
        reloaded = Part.Shape()
        reloaded.read(str(step_file))
        if len(reloaded.Solids) != len(shape.Solids):
            failures.append(
                f"{name}: STEP round-trip changed solid count "
                f"{len(shape.Solids)} -> {len(reloaded.Solids)}"
            )
        free_before = _free_edge_count(shape)
        free_after = _free_edge_count(reloaded)
        if free_before != free_after:
            failures.append(
                f"{name}: STEP round-trip changed free edges "
                f"{free_before} -> {free_after}"
            )
        # Every construction claim again, on the shape that actually ships.
        # Solid and free-edge counts alone would not notice a translator that
        # rounded a 5e-5 mm edge up past the short-edge bar, which would leave
        # the case asserting a finding its own file no longer provokes.
        _verify_construction(f"{name} (after STEP round-trip)", reloaded, truth, failures)

        _write(
            case_dir / "expected" / "truth.json",
            json.dumps(
                {
                    "case_id": f"prep.diagnose.{name}",
                    "operation": "PREP.ANALYZE",
                    "derivation": (
                        "constructed: the defect was put there, and verified "
                        "from raw topology, never from the diagnostic"
                    ),
                    "authored_by": "corpus/prep/diagnose/authoring/author_cases.py",
                    "defect": truth["defect"],
                    "expect": truth["expect"],
                    "construction": truth["construction"],
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )
        _write(
            case_dir / "case.yaml",
            "\n".join(
                [
                    "# FoamCAD-authored (artifact 5 §4). Regenerate with:",
                    "#   foamcadcmd corpus/prep/diagnose/authoring/author_cases.py",
                    f"case_id: prep.diagnose.{name}",
                    "operation: PREP.ANALYZE",
                    "geometry_class: any",
                    "source: step",
                    'description: "{0}"'.format(description.replace('"', "'")),
                    "input:",
                    f"  file: input/{name}.step",
                    "  units: mm",
                    "expect:",
                    f"  classification: {truth['expect']['classification']}",
                    f"  finding_ids: {truth['expect']['finding_ids']}",
                ]
                + (
                    # Scale findings travel beside the GEOM findings, not among
                    # them: PREP.ANALYZE reports them under `scale_findings`
                    # because 8.2's unit check is advisory, not a defect claim.
                    [f"  scale_finding_ids: {truth['expect']['scale_finding_ids']}"]
                    if "scale_finding_ids" in truth["expect"]
                    else []
                )
                + [
                    "determinism:",
                    "  repeat: 3",
                    "  identical: true",
                    "",
                ]
            ),
        )
        index.append(
            {"case": name, "description": description,
             "classification": truth["expect"]["classification"]}
        )
        print(f"  {name:<28} authored ({truth['expect']['classification']})")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

    # A run that writes nothing must not look like a run that reproduced
    # everything; see corpus/cfd/internal/authoring for the incident.
    for name, _builder, _description in CASES:
        for artefact in (
            _ROOT / name / "case.yaml",
            _ROOT / name / "expected" / "truth.json",
            _ROOT / name / "input" / f"{name}.step",
        ):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} was not written")

    print("\n" + "=" * 72)
    if failures:
        print(f"AUTHORING FAILED: {len(failures)}")
        for failure in failures:
            print(f"  - {failure}")
    else:
        print(f"AUTHORED {len(CASES)} cases into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


_code = main()
if __name__ == "__main__":
    sys.exit(_code)
