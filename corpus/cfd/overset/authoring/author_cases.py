# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the overset-region corpus (Master Plan §11, §17.5; artifact 5 §4).

Certifies CFD.OVERSET_REGION: a component (chimera) region placed over a
background domain, which **overlaps** it rather than cutting it. The overlap is
where the two grids exchange their solution, so it is the operation's purpose
and never an error. Two things about it are findings, and both are geometry:

  * a region whose bounding box misses the background is refused -- it has no
    donor cells and nothing to interpolate from;
  * a region that leaves the background has cells with nothing behind them, and
    that volume is measured and reported rather than judged.

**The goldens are closed-form, not read from the operation.** Every solid here
is an axis-aligned box, so all three volumes are products of chosen integers.
For a body whose bounding box is `b` and a background box `B`, with flow-named
margins resolved onto the axes by `flow_axis`/`up_axis` (upstream is behind the
fluid's travel, so with "+x" it lands on the -X face):

    region  = [bx0 - upstream, bx1 + downstream]
            x [by0 - side,     by1 + side]
            x [bz0 - bottom,   bz1 + top]
    overlap = region n B          per axis: [max(lo), min(hi)]
    outside = volume(region) - volume(overlap)

The intersection of two axis-aligned boxes is another axis-aligned box, which is
why `outside` is exact rather than a difference of two measurements: no boolean
is involved in deriving it.

`background_volume_mm3` is carried so the check can hold the background to §3.8.
This operation adds a solid and moves no material; the background must come out
of it the volume it went in as, compared as *material* (`abs`) rather than as
OCCT's signed volume.

Pure Python (no CAD kernel). Deterministic: byte-identical across runs.

Run:  python corpus/cfd/overset/authoring/author_cases.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]

#: The background domain every case is placed over. One box for all of them so
#: that a difference between two cases is a difference in the region, not in
#: what it was measured against.
BACKGROUND = {"length": 400, "width": 300, "height": 200, "position": (0, 0, 0)}

# (name, scenario, body(l,w,h), body position, margins, description)
#
# The three scenarios are the three answers the operation can give, and each is
# certified: a region wholly inside the background, one that leaves it (reported,
# not refused), and one that misses it (refused). A corpus that only ever showed
# the happy path would certify nothing about the refusal, which is the half of
# this operation that protects a case.
CASES = [
    ("overset_contained_component", "contained", (40, 30, 20), (100, 100, 60),
     {"upstream": 20, "downstream": 40, "side": 15, "top": 10, "bottom": 12},
     "a component region wholly inside the background domain"),
    ("overset_contained_deep_wake", "contained", (50, 36, 24), (60, 90, 40),
     {"upstream": 30, "downstream": 90, "side": 22, "top": 16, "bottom": 20},
     "a component region with a long downstream run, still inside the background"),
    ("overset_protruding_downstream", "protruding", (60, 40, 30), (320, 120, 50),
     {"upstream": 25, "downstream": 60, "side": 20, "top": 15, "bottom": 18},
     "a region whose wake margin runs out through the background's +X wall"),
    ("overset_protruding_corner", "protruding", (30, 24, 20), (360, 260, 170),
     {"upstream": 10, "downstream": 30, "side": 25, "top": 20, "bottom": 14},
     "a region leaving the background on three axes at once"),
    ("overset_disjoint_component", "disjoint", (40, 30, 20), (500, 100, 60),
     {"upstream": 20, "downstream": 30, "side": 15, "top": 10, "bottom": 10},
     "a component placed clear of the background: refused, having no donor cells"),
]

#: Every case uses the default axes. Stated rather than implied: `upstream`
#: lands on -X only because the fluid travels +X, and a case that left the axes
#: unsaid would be certifying an assumption.
FLOW_AXIS = "+x"
UP_AXIS = "+z"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _box(size, position):
    """(min, max) of an axis-aligned box, as plain floats."""
    low = [float(p) for p in position]
    high = [float(p + s) for p, s in zip(position, size)]
    return low, high


def _volume(low, high):
    """Product of the extents; 0.0 if the box is empty on any axis."""
    total = 1.0
    for lo, hi in zip(low, high):
        if hi <= lo:
            return 0.0
        total *= hi - lo
    return total


def _region(body_low, body_high, margins):
    """Body bounding box grown by the flow-named margins, on the default axes.

    Written out per axis rather than by looping over a table: with `flow_axis`
    "+x" and `up_axis` "+z", `upstream` is the -X face and `top` is +Z, and that
    resolution is the thing the goldens have to state independently of the
    implementation that also does it.
    """
    low = [
        body_low[0] - margins["upstream"],
        body_low[1] - margins["side"],
        body_low[2] - margins["bottom"],
    ]
    high = [
        body_high[0] + margins["downstream"],
        body_high[1] + margins["side"],
        body_high[2] + margins["top"],
    ]
    return [float(v) for v in low], [float(v) for v in high]


def _intersection(first, second):
    """Axis-aligned intersection of (low, high) pairs, or None if apart."""
    low = [max(a, b) for a, b in zip(first[0], second[0])]
    high = [min(a, b) for a, b in zip(first[1], second[1])]
    if any(hi <= lo for lo, hi in zip(low, high)):
        return None
    return low, high


def _derive(body_size, body_position, margins):
    """Every golden for one case, from arithmetic on the chosen integers."""
    background = _box(
        (BACKGROUND["length"], BACKGROUND["width"], BACKGROUND["height"]),
        BACKGROUND["position"],
    )
    body = _box(body_size, body_position)
    region = _region(body[0], body[1], margins)
    overlap = _intersection(region, background)

    region_volume = _volume(*region)
    overlap_volume = _volume(*overlap) if overlap is not None else 0.0
    return {
        "background_min_mm": background[0],
        "background_max_mm": background[1],
        "background_volume_mm3": _volume(*background),
        "body_min_mm": body[0],
        "body_max_mm": body[1],
        "region_min_mm": region[0],
        "region_max_mm": region[1],
        "region_volume_mm3": region_volume,
        "overlap_min_mm": overlap[0] if overlap is not None else None,
        "overlap_max_mm": overlap[1] if overlap is not None else None,
        "overlap_volume_mm3": overlap_volume,
        "outside_volume_mm3": region_volume - overlap_volume,
        "overlap_fraction": overlap_volume / region_volume,
        "contained": overlap_volume == region_volume,
        "rule": "region = body bbox + margins on (+x flow, +z up); "
                "overlap = region n background per axis; "
                "outside = volume(region) - volume(overlap)",
    }


def main() -> int:
    failures = []
    index = []
    print("=" * 72)
    print("Authoring corpus/cfd/overset")
    print("=" * 72)

    for name, scenario, body_size, body_position, margins, description in CASES:
        analytic = _derive(body_size, body_position, margins)
        refused = scenario == "disjoint"
        if (analytic["overlap_volume_mm3"] == 0.0) != refused:
            # The scenario label and the arithmetic must agree, or the corpus
            # is asserting one thing and demonstrating another.
            failures.append(
                f"{name}: scenario {scenario!r} disagrees with an overlap of "
                f"{analytic['overlap_volume_mm3']} mm^3"
            )
        if scenario == "contained" and not analytic["contained"]:
            failures.append(f"{name}: labelled contained, but part of it is outside")
        if scenario == "protruding" and analytic["outside_volume_mm3"] <= 0.0:
            failures.append(f"{name}: labelled protruding, but nothing is outside")

        case_dir = _ROOT / name
        margins_yaml = "".join(f"    {k}: {v}\n" for k, v in margins.items())
        expect_yaml = (
            "  status: REFUSED\n"
            f"  region_volume: {{ value: {analytic['region_volume_mm3']}, "
            "unit: mm^3, tol_rel: 1e-09 }\n"
            "  reason: no_overlap\n"
            if refused else
            "  status: REVIEW_OR_COMMITTED\n"
            f"  region_volume: {{ value: {analytic['region_volume_mm3']}, "
            "unit: mm^3, tol_rel: 1e-09 }\n"
            f"  overlap_volume: {{ value: {analytic['overlap_volume_mm3']}, "
            "unit: mm^3, tol_rel: 1e-09 }\n"
            f"  outside_volume: {{ value: {analytic['outside_volume_mm3']}, "
            "unit: mm^3, tol_rel: 1e-09 }\n"
            f"  contained: {str(analytic['contained']).lower()}\n"
            "  role: overset_volume\n"
        )
        _write(case_dir / "case.yaml",
               "# FoamCAD-authored (artifact 5 §4). Regenerate with:\n"
               "#   python corpus/cfd/overset/authoring/author_cases.py\n"
               "#\n"
               "# Goldens are closed-form: every solid is an axis-aligned box, so\n"
               "# region, overlap and outside volumes are products of the integers\n"
               "# chosen here. NOT read from CFD.OVERSET_REGION.\n"
               "#\n"
               "# The region overlaps the background by construction -- that is the\n"
               "# point of an overset region, not a defect. The background must be\n"
               "# unchanged by the operation (§3.8).\n"
               f"case_id: cfd.overset.{name}\n"
               "operation: CFD.OVERSET_REGION\n"
               f"scenario: {scenario}\n"
               "geometry_class: analytic_solid\n"
               "source: native\n"
               f'description: "{description}"\n'
               "input:\n"
               "  units: mm\n"
               "  background: { type: box, length: %d, width: %d, height: %d, "
               "position: [%d, %d, %d] }\n"
               % (BACKGROUND["length"], BACKGROUND["width"], BACKGROUND["height"],
                  *BACKGROUND["position"])
               + "  body: { type: box, length: %d, width: %d, height: %d, "
                 "position: [%d, %d, %d] }\n" % (*body_size, *body_position)
               + f'  flow_axis: "{FLOW_AXIS}"\n'
               + f'  up_axis: "{UP_AXIS}"\n'
               + "  margins:\n"
               + margins_yaml
               + "tolerance_basis:\n  derived_tol_rel: 1e-09\n"
               + "expect:\n"
               + expect_yaml
               + "determinism:\n  repeat: 3\n  identical: true\n")

        expect = {"refused": refused, "region_volume_mm3": analytic["region_volume_mm3"]}
        if not refused:
            expect.update({
                "overlap_volume_mm3": analytic["overlap_volume_mm3"],
                "outside_volume_mm3": analytic["outside_volume_mm3"],
                "contained": analytic["contained"],
                "role": "overset_volume",
            })
        _write(case_dir / "expected" / "truth.json", json.dumps(
            {"case_id": f"cfd.overset.{name}",
             "operation": "CFD.OVERSET_REGION",
             "scenario": scenario,
             "background": {"type": "box", **{k: v for k, v in BACKGROUND.items()
                                              if k != "position"},
                            "position": list(BACKGROUND["position"])},
             "body": {"type": "box", "length": body_size[0], "width": body_size[1],
                      "height": body_size[2], "position": list(body_position)},
             "flow_axis": FLOW_AXIS,
             "up_axis": UP_AXIS,
             "margins": margins,
             "analytic": analytic,
             "expect": expect,
             "tolerance_basis": {"derived_tol_rel": 1e-09}},
            indent=2, sort_keys=True) + "\n")

        index.append({"case": name, "scenario": scenario,
                      "region_mm3": analytic["region_volume_mm3"],
                      "overlap_mm3": analytic["overlap_volume_mm3"],
                      "outside_mm3": analytic["outside_volume_mm3"]})
        print(f"  {name:<30} {scenario:<10} region={analytic['region_volume_mm3']:>10.1f}"
              f" overlap={analytic['overlap_volume_mm3']:>10.1f}"
              f" outside={analytic['outside_volume_mm3']:>10.1f}")

        for artefact in (case_dir / "case.yaml", case_dir / "expected" / "truth.json"):
            if not artefact.exists():
                failures.append(f"{name}: {artefact.name} not written")

    _write(_ROOT / "INDEX.json", json.dumps(index, indent=2, sort_keys=True) + "\n")

    print("\n" + "=" * 72)
    print(f"AUTHORED {len(CASES)} cases into {_ROOT}" if not failures
          else f"FAILED: {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
