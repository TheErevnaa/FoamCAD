# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the internal-flow corpus (Master Plan WP-I1; artifact 5 §4).

RG4's required evidence is "an internal-flow corpus with caps, cavities, and
gaps". This script is where that corpus comes from. Artifact 5 §4 permits
exactly this: every file is CC0, permissive, **or FoamCAD-authored**. Authoring
is the intended method, not a substitute for one.

**The ground truth is constructed, not measured from an extractor.**

That is the whole point of authoring this now. Each case is built the other way
round from how it will be solved: the fluid is modelled *first*, as a solid, and
the duct wall is derived by subtracting it from a blank. So the fluid volume,
the cavity count, and every leak's position are known because we put them there
-- not because something reported them.

If the golden values were recorded from `CFD.EXTRACT_INTERNAL`, the corpus would
certify whatever that extractor happens to do as correct by definition, which is
the exact inverse of §6.8. `CFD.EXTRACT_INTERNAL` does not exist yet (it is
RG4-gated), so right now that contamination is not merely avoided -- it is
impossible. This is the only moment when that is true, which is a good reason to
do it now rather than later.

The simple cases are cross-checked against closed-form formulae as well, so the
construction itself is verified rather than trusted: a pipe's fluid is
pi*r^2*L, and if the constructed solid disagrees, the *authoring* is wrong.

Determinism (artifact 5 §8): every dimension is an integer or an exact binary
fraction of a millimetre, nothing is random, and case order is fixed. Re-running
this script reproduces the corpus.

Run:  foamcadcmd corpus/cfd/internal/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import math
import re
import sys
from pathlib import Path

import FoamApp  # noqa: E402
import Part  # noqa: E402

_ROOT = Path(__file__).resolve().parents[1]

#: Where a cap must be built, as a plane the fluid is cut off by. Recorded by
#: construction: we know where we opened the duct.
#:
#: RG4 criterion 3 is that cap faces become *named boundary surfaces with
#: lineage*, so the corpus has to say which openings exist and where, or there
#: is nothing to check the naming against.


def _v(x, y, z):
    return FoamApp.Vector(x, y, z)


def _pipe(radius, length, base=(0.0, 0.0, 0.0), direction=(0.0, 0.0, 1.0)):
    return Part.makeCylinder(radius, length, _v(*base), _v(*direction))


# ---------------------------------------------------------------- cases
#
# Each builder returns (wall, truth). `wall` is what ships as input -- the
# solid an analyst would receive. `truth` is what the extractor must recover.


def straight_pipe():
    """The archetype: a tube open at both ends.

    Two openings, one cavity, no leak. If an extractor cannot do this one,
    nothing else in the corpus matters.
    """
    fluid = _pipe(20.0, 200.0)
    wall = _pipe(30.0, 200.0).cut(fluid)
    truth = {
        "cavities": 1,
        "sealed": False,
        "caps": [
            {"centre": [0.0, 0.0, 0.0], "normal": [0.0, 0.0, -1.0], "radius": 20.0},
            {"centre": [0.0, 0.0, 200.0], "normal": [0.0, 0.0, 1.0], "radius": 20.0},
        ],
        "leaks": [],
        # Closed form: the construction is checked, not trusted.
        "analytic_volume": math.pi * 20.0**2 * 200.0,
    }
    return wall, fluid, truth


def reducer():
    """A cone: two openings of different diameter.

    Included because a cap is not always the same size as its opposite number,
    and an extractor that assumes a duct has one characteristic diameter passes
    straight_pipe and fails here.
    """
    fluid = Part.makeCone(25.0, 10.0, 150.0)
    wall = Part.makeCone(35.0, 20.0, 150.0).cut(fluid)
    truth = {
        "cavities": 1,
        "sealed": False,
        "caps": [
            {"centre": [0.0, 0.0, 0.0], "normal": [0.0, 0.0, -1.0], "radius": 25.0},
            {"centre": [0.0, 0.0, 150.0], "normal": [0.0, 0.0, 1.0], "radius": 10.0},
        ],
        "leaks": [],
        # Frustum: (pi h / 3)(R^2 + R r + r^2)
        "analytic_volume": (math.pi * 150.0 / 3.0) * (25.0**2 + 25.0 * 10.0 + 10.0**2),
    }
    return wall, fluid, truth


def mitre_elbow():
    """A right-angle bend, made of two cylinders rather than a swept torus.

    Deliberately a mitre and not a smooth bend: the corpus is about extraction,
    not about surfacing, and its ground truth is a fuse of primitives whose
    volume the kernel can state exactly.

    The corner is a sphere joint, and that is a correction rather than a
    flourish. Built as two bare perpendicular cylinders, nothing covered the
    bore above the corner (x<0, z=100): the upright leg's bore came out of the
    top of the elbow, so the case had *three* openings while its truth declared
    two, and the truth did not describe its own geometry.

    Nothing caught it. Volume, shell count and gap width were all exactly as
    claimed, so `validate_corpus.py` passed it every time; only capping the two
    declared openings and finding no enclosed cavity showed it. That is worth
    knowing about the validator: it checks what a case says about itself, not
    whether the case is the thing it meant to be.
    """
    corner = _v(0.0, 0.0, 100.0)
    leg_z = _pipe(20.0, 100.0, base=(0.0, 0.0, 0.0), direction=(0.0, 0.0, 1.0))
    leg_x = _pipe(20.0, 100.0, base=(0.0, 0.0, 100.0), direction=(1.0, 0.0, 0.0))
    fluid = leg_z.fuse(leg_x).fuse(Part.makeSphere(20.0, corner)).removeSplitter()

    shell_z = _pipe(30.0, 100.0, base=(0.0, 0.0, 0.0), direction=(0.0, 0.0, 1.0))
    shell_x = _pipe(30.0, 100.0, base=(0.0, 0.0, 100.0), direction=(1.0, 0.0, 0.0))
    outer = (
        shell_z.fuse(shell_x).fuse(Part.makeSphere(30.0, corner)).removeSplitter()
    )
    wall = outer.cut(fluid)

    truth = {
        "cavities": 1,
        "sealed": False,
        "caps": [
            {"centre": [0.0, 0.0, 0.0], "normal": [0.0, 0.0, -1.0], "radius": 20.0},
            {"centre": [100.0, 0.0, 100.0], "normal": [1.0, 0.0, 0.0], "radius": 20.0},
        ],
        "leaks": [],
        "analytic_volume": None,  # a fuse of overlapping cylinders; measured
    }
    return wall, fluid, truth


def tee_junction():
    """Three openings, one cavity.

    Enumeration is not the interesting part here -- the branch count is. An
    extractor that seeds from one opening and walks must still find all three
    caps, and must not report the junction as three cavities.
    """
    run = _pipe(20.0, 200.0, base=(0.0, 0.0, 0.0), direction=(1.0, 0.0, 0.0))
    branch = _pipe(15.0, 100.0, base=(100.0, 0.0, 0.0), direction=(0.0, 0.0, 1.0))
    fluid = run.fuse(branch).removeSplitter()

    run_shell = _pipe(30.0, 200.0, base=(0.0, 0.0, 0.0), direction=(1.0, 0.0, 0.0))
    branch_shell = _pipe(25.0, 100.0, base=(100.0, 0.0, 0.0), direction=(0.0, 0.0, 1.0))
    wall = run_shell.fuse(branch_shell).removeSplitter().cut(fluid)

    truth = {
        "cavities": 1,
        "sealed": False,
        "caps": [
            {"centre": [0.0, 0.0, 0.0], "normal": [-1.0, 0.0, 0.0], "radius": 20.0},
            {"centre": [200.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0], "radius": 20.0},
            {"centre": [100.0, 0.0, 100.0], "normal": [0.0, 0.0, 1.0], "radius": 15.0},
        ],
        "leaks": [],
        "analytic_volume": None,
    }
    return wall, fluid, truth


def blind_pocket():
    """A duct with a dead end.

    One cavity, two caps -- the pocket is not an opening. An extractor that
    treats every branch as needing a cap invents a boundary here, and an
    invented inlet is a boundary condition nobody asked for.
    """
    run = _pipe(20.0, 200.0, base=(0.0, 0.0, 0.0), direction=(1.0, 0.0, 0.0))
    pocket = _pipe(12.0, 40.0, base=(100.0, 0.0, 0.0), direction=(0.0, 0.0, 1.0))
    fluid = run.fuse(pocket).removeSplitter()

    shell = _pipe(30.0, 200.0, base=(0.0, 0.0, 0.0), direction=(1.0, 0.0, 0.0))
    pocket_shell = _pipe(22.0, 60.0, base=(100.0, 0.0, 0.0), direction=(0.0, 0.0, 1.0))
    wall = shell.fuse(pocket_shell).removeSplitter().cut(fluid)

    truth = {
        "cavities": 1,
        "sealed": False,
        "caps": [
            {"centre": [0.0, 0.0, 0.0], "normal": [-1.0, 0.0, 0.0], "radius": 20.0},
            {"centre": [200.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0], "radius": 20.0},
        ],
        "leaks": [],
        "analytic_volume": None,
    }
    return wall, fluid, truth


def sealed_void():
    """A cavity with no openings at all.

    No caps are needed and none may be invented. This is the case that
    separates "find the enclosed fluid" from "cap the holes and fill".
    """
    fluid = Part.makeSphere(20.0, _v(50.0, 50.0, 50.0))
    wall = Part.makeBox(100.0, 100.0, 100.0).cut(fluid)
    truth = {
        "cavities": 1,
        "sealed": True,
        "caps": [],
        "leaks": [],
        "analytic_volume": (4.0 / 3.0) * math.pi * 20.0**3,
    }
    return wall, fluid, truth


def two_disconnected_chambers():
    """RG4 criterion 2: multiple cavities, enumerated for include/exclude.

    Two voids that do not touch. They are two fluid regions, not one, and
    reporting a single volume of the right total would be wrong in the way that
    matters -- the analyst would never see that there are two.
    """
    left = Part.makeSphere(15.0, _v(30.0, 50.0, 50.0))
    right = Part.makeSphere(20.0, _v(120.0, 50.0, 50.0))
    fluid = Part.makeCompound([left, right])
    wall = Part.makeBox(160.0, 100.0, 100.0).cut(left).cut(right)
    truth = {
        "cavities": 2,
        "sealed": True,
        "caps": [],
        "leaks": [],
        "analytic_volume": (4.0 / 3.0) * math.pi * (15.0**3 + 20.0**3),
        "cavity_volumes": [
            (4.0 / 3.0) * math.pi * 15.0**3,
            (4.0 / 3.0) * math.pi * 20.0**3,
        ],
    }
    return wall, fluid, truth


def connected_chambers():
    """Two chambers joined by a throat: one cavity, not two.

    The counterpart to two_disconnected_chambers. An extractor that splits on
    narrow passages reports two here and is wrong; one that merges everything
    reports one there and is also wrong. Both cases are needed or neither
    proves anything.
    """
    left = Part.makeSphere(20.0, _v(40.0, 50.0, 50.0))
    right = Part.makeSphere(20.0, _v(120.0, 50.0, 50.0))
    throat = _pipe(4.0, 80.0, base=(40.0, 50.0, 50.0), direction=(1.0, 0.0, 0.0))
    fluid = left.fuse(right).fuse(throat).removeSplitter()
    wall = Part.makeBox(160.0, 100.0, 100.0).cut(fluid)
    truth = {
        "cavities": 1,
        "sealed": True,
        "caps": [],
        "leaks": [],
        "analytic_volume": None,  # overlapping fuse; measured
    }
    return wall, fluid, truth


def leak_pinhole():
    """RG4 criterion 1: a leak, detected *and located*.

    A sealed chamber with a 0.5 mm hole to the outside. "This model leaks" is
    not an answer -- on a real assembly it means opening the part and hunting.
    The corpus therefore records where the hole is, so a check can assert that
    the extractor points at it.
    """
    chamber = Part.makeSphere(20.0, _v(50.0, 50.0, 50.0))
    hole = _pipe(0.5, 60.0, base=(50.0, 50.0, 50.0), direction=(0.0, 0.0, 1.0))
    wall = Part.makeBox(100.0, 100.0, 100.0).cut(chamber).cut(hole)
    truth = {
        "cavities": 1,
        "sealed": False,
        "caps": [],
        "leaks": [
            {
                # Where the hole breaks the outer surface.
                "location": [50.0, 50.0, 100.0],
                "hydraulic_diameter": 1.0,
                "kind": "pinhole",
            }
        ],
        "analytic_volume": None,
        "note": "the chamber is open to atmosphere; extraction must refuse or "
                "report the leak, never return the sphere volume",
    }
    return wall, chamber, truth


def leak_gap_at_joint():
    """Two halves that do not meet: a 0.100 mm slot along a joint.

    The realistic leak. Nothing here is malformed -- both solids are valid, and
    the assembly looks closed at any sensible zoom. The gap is the whole defect,
    and its size is exact by construction rather than by tolerance luck.
    """
    lower = Part.makeBox(100.0, 100.0, 50.0)
    # The upper half starts 0.1 mm above the lower half's top face.
    upper = Part.makeBox(100.0, 100.0, 50.0, _v(0.0, 0.0, 50.1))
    bore_lower = _pipe(20.0, 50.0, base=(50.0, 50.0, 0.0))
    bore_upper = _pipe(20.0, 50.0, base=(50.0, 50.0, 50.1))
    wall = Part.makeCompound(
        [lower.cut(bore_lower), upper.cut(bore_upper)]
    )
    truth = {
        "cavities": 1,
        "sealed": False,
        "caps": [],
        "leaks": [
            {
                "location": [50.0, 50.0, 50.05],
                "gap": 0.1,
                "kind": "joint_gap",
            }
        ],
        "analytic_volume": None,
        "note": "two valid solids; the assembly is not closed",
    }
    return wall, None, truth


def assembly_sealed_coincident():
    """The false-positive control: two halves meeting exactly.

    Coincident faces, zero gap. An extractor that treats every assembly joint as
    a suspected leak reports one here, and a leak detector that cries wolf on
    every two-part assembly is one whose warnings get skipped on the day it is
    right. Nothing in this corpus proves detection works until something proves
    it stays quiet.
    """
    lower = Part.makeBox(100.0, 100.0, 50.0)
    upper = Part.makeBox(100.0, 100.0, 50.0, _v(0.0, 0.0, 50.0))
    bore_lower = _pipe(20.0, 50.0, base=(50.0, 50.0, 0.0))
    bore_upper = _pipe(20.0, 50.0, base=(50.0, 50.0, 50.0))
    wall = Part.makeCompound([lower.cut(bore_lower), upper.cut(bore_upper)])
    fluid = _pipe(20.0, 100.0, base=(50.0, 50.0, 0.0))
    truth = {
        "cavities": 1,
        "sealed": False,
        "caps": [
            {"centre": [50.0, 50.0, 0.0], "normal": [0.0, 0.0, -1.0], "radius": 20.0},
            {"centre": [50.0, 50.0, 100.0], "normal": [0.0, 0.0, 1.0], "radius": 20.0},
        ],
        "leaks": [],
        "analytic_volume": math.pi * 20.0**2 * 100.0,
        "note": "coincident joint faces are not a leak",
    }
    return wall, fluid, truth


def leak_wide_gap():
    """A 2 mm gap: the same defect as leak_gap_at_joint, an order up.

    Two sizes of the same failure, because a detector tuned to one tolerance
    passes exactly one of them and the corpus must be able to tell.
    """
    lower = Part.makeBox(100.0, 100.0, 50.0)
    upper = Part.makeBox(100.0, 100.0, 50.0, _v(0.0, 0.0, 52.0))
    bore_lower = _pipe(20.0, 50.0, base=(50.0, 50.0, 0.0))
    bore_upper = _pipe(20.0, 50.0, base=(50.0, 50.0, 52.0))
    wall = Part.makeCompound([lower.cut(bore_lower), upper.cut(bore_upper)])
    truth = {
        "cavities": 1,
        "sealed": False,
        "caps": [],
        "leaks": [
            {"location": [50.0, 50.0, 51.0], "gap": 2.0, "kind": "joint_gap"}
        ],
        "analytic_volume": None,
    }
    return wall, None, truth


#: Fixed order: the corpus must reproduce byte-for-byte (artifact 5 §8).
CASES = [
    ("straight_pipe", straight_pipe, "the archetype: tube open both ends"),
    ("reducer", reducer, "two openings of different diameter"),
    ("mitre_elbow", mitre_elbow, "a right-angle bend"),
    ("tee_junction", tee_junction, "three openings, one cavity"),
    ("blind_pocket", blind_pocket, "a dead end is not an opening"),
    ("sealed_void", sealed_void, "an enclosed cavity, no openings"),
    ("two_disconnected_chambers", two_disconnected_chambers, "two cavities, enumerated"),
    ("connected_chambers", connected_chambers, "one cavity through a throat"),
    ("assembly_sealed_coincident", assembly_sealed_coincident, "coincident joint is not a leak"),
    ("leak_pinhole", leak_pinhole, "a 0.5 mm hole to atmosphere, located"),
    ("leak_gap_at_joint", leak_gap_at_joint, "a 0.1 mm joint gap"),
    ("leak_wide_gap", leak_wide_gap, "a 2 mm joint gap"),
]


#: The timestamp every regenerated STEP header carries.
#:
#: OCCT stamps FILE_NAME with the moment of export, so re-authoring an
#: unchanged corpus rewrites all twelve files and git reports twelve changed
#: inputs that are geometrically identical. Artifact 5 §8 lists timestamps as a
#: source of nondeterminism "to control"; this is controlling it rather than
#: agreeing to ignore it. A corpus whose files churn is one whose diffs stop
#: being read.
EPOCH = "1970-01-01T00:00:00"


def _write(path: Path, text: str) -> None:
    """Write LF, on every platform.

    Not Python's default. `write_text` translates "\\n" to os.linesep, so the
    same authoring run produces CRLF on Windows and LF on Linux -- and the
    corpus's byte-for-byte guarantee (§8) would quietly mean "byte-for-byte on
    the machine that wrote it". These files are evidence; they should be the
    same bytes wherever they are read. `.gitattributes` stops git rewriting
    them back.
    """
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _normalise_step(path: Path) -> None:
    """Freeze the export timestamp in a STEP header, and settle its endings.

    Only the FILE_NAME timestamp, and only in the header: the replacement is
    anchored to `FILE_NAME('...','<here>'` and the file's DATA section is never
    examined, so nothing geometric can be caught by it.
    """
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


def _round(value, places=9):
    return round(float(value), places)


#: The tightest tolerance any case may declare.
#:
#: Not zero, and not the measured noise either. Below this we would be
#: certifying floating-point reduction order rather than geometry.
TOLERANCE_FLOOR = 1.0e-9


def _tolerance_from(roundtrip_error: float) -> float:
    """Pick a case's volume tolerance from measured STEP fidelity.

    Artifact 5 §7.3: thresholds are established from evidence, and inventing
    numbers is false precision. This is that rule applied to a number that
    would otherwise be taste.

    A blanket tolerance is wrong in both directions at once, which the corpus
    demonstrated the first time it was validated. Measured round-trip error:

        primitives (pipe, sphere, cone, box)         ~1e-13
        fused curved solids (elbow, chambers)        ~3e-9
        cylinder-cylinder intersections (tee, pocket) ~1e-6

    A flat 1e-6 is seven orders of magnitude looser than the noise on a
    straight pipe -- it would wave through an extractor that got the volume
    wrong by a part in ten thousand -- and *tighter* than the noise on the tee,
    which makes that case unpassable however correct the extractor is. A case
    that can never pass is worse than no case: it gets waived, and the waiver
    outlives the reason.

    So the bar is one decade above what the file format itself costs for that
    shape. That is a statement about STEP and OCCT, not about the extractor --
    it is measured before any extractor exists, and cannot be tuned to flatter
    one.
    """
    if roundtrip_error <= 0.0:
        return TOLERANCE_FLOOR
    decade = 10.0 ** math.ceil(math.log10(roundtrip_error) + 1.0)
    return max(TOLERANCE_FLOOR, decade)


def _measure(fluid):
    """Ground truth from the constructed fluid, not from an extractor.

    Summed over solids rather than read off the shape: a fuse or a compound has
    no single centre of mass, and the disconnected-cavity cases are compounds by
    construction. The centroid is volume-weighted, which is the only definition
    that agrees with the single-solid case.
    """
    if fluid is None:
        return {}
    solids = fluid.Solids or []
    volume = sum(solid.Volume for solid in solids)
    if volume <= 0.0:
        return {"volume_mm3": 0.0, "solids": len(solids)}

    centroid = [0.0, 0.0, 0.0]
    for solid in solids:
        centre = solid.CenterOfMass
        for axis, value in enumerate((centre.x, centre.y, centre.z)):
            centroid[axis] += value * solid.Volume
    centroid = [component / volume for component in centroid]

    return {
        "volume_mm3": _round(volume, 6),
        "centroid_mm": [_round(component, 6) for component in centroid],
        "solids": len(solids),
    }


def _yaml_case(name, description, truth, measured, tolerance, roundtrip) -> str:
    """artifact 5 §3's schema. Written by hand: every value here is a fact we
    chose, and a dumper would reorder them into something no one reads."""
    lines = [
        "# FoamCAD-authored (artifact 5 §4). Regenerate with:",
        "#   foamcadcmd corpus/cfd/internal/authoring/author_cases.py",
        "#",
        "# Expectations are derived by CONSTRUCTION -- the fluid was modelled",
        "# first and the wall cut from it -- never recorded from an extractor.",
        f"case_id: cfd.internal.{name}.extract",
        "operation: CFD.EXTRACT_INTERNAL",
        "geometry_class: analytic_solid",
        "source: step",
        # Quoted: a description containing a colon ("the archetype: tube open
        # both ends") is a YAML mapping, and the file stops parsing. It looked
        # fine and read fine; only a parser noticed.
        'description: "{0}"'.format(description.replace('"', "'")),
        "input:",
        f"  file: input/{name}.step",
        "  units: mm",
        "tolerance_basis:",
        "  # Measured, not chosen: the wall volume was exported to STEP and read",
        "  # back, and this is what the format cost for THIS shape. tol_rel below",
        "  # is one decade above it. Measured before any extractor existed, so it",
        "  # cannot have been fitted to one.",
        f"  step_roundtrip_rel: {roundtrip:.3e}",
        f"  derived_tol_rel: {tolerance:.0e}",
        "expect:",
    ]

    if truth["leaks"]:
        lines.append("  # RG4 criterion 1: located, not merely reported.")
        lines.append("  status: REQUIRES_REVIEW")
        lines.append("  fluid_volume_closed: false")
        lines.append("  leaks:")
        for leak in truth["leaks"]:
            lines.append(f"    - kind: {leak['kind']}")
            lines.append(
                "      location: {{ value: [{0}, {1}, {2}], unit: mm, tol_abs: 1.0 }}".format(
                    *leak["location"]
                )
            )
            if "gap" in leak:
                lines.append(
                    f"      gap: {{ value: {leak['gap']}, unit: mm, tol_rel: 1.0e-4 }}"
                )
            if "hydraulic_diameter" in leak:
                lines.append(
                    f"      hydraulic_diameter: {{ value: {leak['hydraulic_diameter']}, unit: mm }}"
                )
    else:
        lines.append("  status: COMMITTED")
        lines.append("  fluid_volume_closed: true")
        lines.append("  leaks: []")
        if measured.get("volume_mm3") is not None:
            lines.append(
                "  volume: {{ value: {0}, unit: mm^3, tol_rel: {1:.0e} }}".format(
                    measured["volume_mm3"], tolerance
                )
            )

    lines.append(f"  cavities: {truth['cavities']}")
    lines.append(f"  sealed: {str(truth['sealed']).lower()}")
    lines.append(f"  caps: {len(truth['caps'])}")
    if truth["caps"]:
        lines.append("  # RG4 criterion 3: each becomes a named boundary with lineage.")
        lines.append("  cap_faces:")
        for cap in truth["caps"]:
            lines.append(
                "    - {{ centre: [{0}, {1}, {2}], normal: [{3}, {4}, {5}], "
                "radius: {6} }}".format(*cap["centre"], *cap["normal"], cap["radius"])
            )
    if truth.get("note"):
        lines.append(f"  # {truth['note']}")

    lines += [
        "determinism:",
        "  repeat: 3",
        "  identical: true",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    print("=" * 72)
    print("Authoring the internal-flow corpus (WP-I1, RG4 evidence)")
    print("=" * 72)

    failures: list[str] = []
    index = []

    for name, builder, description in CASES:
        case_dir = _ROOT / name
        (case_dir / "input").mkdir(parents=True, exist_ok=True)
        (case_dir / "expected").mkdir(parents=True, exist_ok=True)
        (case_dir / "evidence").mkdir(parents=True, exist_ok=True)

        wall, fluid, truth = builder()

        if not wall.isValid():
            failures.append(f"{name}: the authored wall is not a valid shape")
        measured = _measure(fluid)

        # Cross-check the construction against closed form where one exists.
        # This checks the *authoring*, which is the only thing that could make
        # the ground truth wrong.
        analytic = truth.get("analytic_volume")
        if analytic is not None and measured.get("volume_mm3") is not None:
            error = abs(measured["volume_mm3"] - analytic) / analytic
            status = "ok" if error < 1e-6 else "MISMATCH"
            if error >= 1e-6:
                failures.append(
                    f"{name}: constructed fluid {measured['volume_mm3']} != "
                    f"analytic {analytic} (rel {error:.2e})"
                )
            print(f"  {name:<28} analytic cross-check {status} (rel {error:.2e})")
        else:
            print(f"  {name:<28} constructed (no closed form)")

        step_file = case_dir / "input" / f"{name}.step"
        wall.exportStep(str(step_file))
        _normalise_step(step_file)

        # Read the shipped file back and measure what the format cost. The
        # tolerance is derived from this, not chosen -- see _tolerance_from.
        authored_volume = sum(solid.Volume for solid in wall.Solids)
        reloaded = Part.Shape()
        reloaded.read(str(step_file))
        reloaded_volume = sum(solid.Volume for solid in reloaded.Solids)
        roundtrip = (
            abs(reloaded_volume - authored_volume) / authored_volume
            if authored_volume
            else 0.0
        )
        tolerance = _tolerance_from(roundtrip)
        print(
            f"  {'':<28} STEP round-trip {roundtrip:.2e} -> tol_rel {tolerance:.0e}"
        )
        if roundtrip > 1e-4:
            failures.append(
                f"{name}: STEP export changed the wall volume by {roundtrip:.2e}; "
                f"that is too much to author a case around"
            )

        _write(
            case_dir / "case.yaml",
            _yaml_case(name, description, truth, measured, tolerance, roundtrip),
        )
        _write(
            case_dir / "expected" / "truth.json",
            json.dumps(
                {
                    "case_id": f"cfd.internal.{name}.extract",
                    "derivation": "constructed: fluid modelled first, wall cut from it",
                    "authored_by": "corpus/cfd/internal/authoring/author_cases.py",
                    "truth": {
                        "cavities": truth["cavities"],
                        "sealed": truth["sealed"],
                        "caps": truth["caps"],
                        "leaks": truth["leaks"],
                        "analytic_volume_mm3": analytic,
                        # Per-cavity, where a case has more than one. RG4's
                        # criterion 2 is that cavities are *enumerated* for
                        # include/exclude, and a single total cannot show that:
                        # an extractor returning one blob of the right sum
                        # would pass while hiding that there are two.
                        "cavity_volumes": truth.get("cavity_volumes", []),
                    },
                    "measured": measured,
                    # The wall is what ships. These are recorded so the
                    # validator can re-derive them from the exported STEP and
                    # catch an export that quietly changed the model -- the
                    # corpus's evidence is the file, not this process's memory.
                    "wall": {
                        "solids": len(wall.Solids),
                        "shells": len(wall.Shells),
                        "volume_mm3": _round(authored_volume, 6),
                        "valid": bool(wall.isValid()),
                    },
                    "tolerance_basis": {
                        "step_roundtrip_rel": float(f"{roundtrip:.3e}"),
                        "derived_tol_rel": tolerance,
                        "floor": TOLERANCE_FLOOR,
                        "note": "measured before any extractor existed",
                    },
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )
        index.append({"case": name, "description": description,
                      "leaks": len(truth["leaks"]), "cavities": truth["cavities"]})

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

    # Every case must have produced all three artefacts, and this is checked
    # rather than assumed.
    #
    # It was not, and the omission cost real time. A stray `encoding=` argument
    # made this script raise partway through, so it silently stopped writing --
    # and the determinism check "passed", because a script that writes nothing
    # reproduces byte-for-byte perfectly. The corpus sat stale for a day while
    # every check agreed it was fine. A run that produced nothing must not be
    # able to look like a run that produced the same thing.
    written = 0
    for name, _builder, _description in CASES:
        for artefact in (
            _ROOT / name / "case.yaml",
            _ROOT / name / "expected" / "truth.json",
            _ROOT / name / "input" / f"{name}.step",
        ):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} was not written")
            else:
                written += 1

    print("\n" + "=" * 72)
    if failures:
        print(f"AUTHORING FAILED: {len(failures)}")
        for failure in failures:
            print(f"  - {failure}")
    else:
        print(f"AUTHORED {len(CASES)} cases ({written} files) into {_ROOT}")
    print("=" * 72)
    return 1 if failures else 0


_code = main()
if __name__ == "__main__":
    sys.exit(_code)
