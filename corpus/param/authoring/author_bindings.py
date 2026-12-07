# SPDX-License-Identifier: LGPL-2.1-or-later
"""Author the parameter-binding corpus (Master Plan WP-I1; artifact 5 §4).

Certifies the three §14.1 parameter sources that are not a plain document
property, each in its own subtree:

  corpus/param/bind_sketch      -> PARAM.BIND.SKETCH      (a named sketch dimension)
  corpus/param/bind_spreadsheet -> PARAM.BIND.SPREADSHEET (a spreadsheet alias)
  corpus/param/bind_direct_edit -> PARAM.BIND.DIRECT_EDIT (a Direct Edit Stack
                                   node's Distance, per ADR-RG1-001)

**The goldens are closed-form, not read from the operation.** A binding is only
worth anything if moving the parameter moves the solid, so every accepted case
carries a sweep whose expected volume is arithmetic on the fixture:

  * sketch      -- a rectangle w x h padded by L is a box: V = w * h * L, and
                   driving the named width (or height) constraint to v
                   substitutes v for that factor.
  * spreadsheet -- a box whose driven dimension is an expression on the alias:
                   V = l * w * h with the alias's value substituted.
  * direct edit -- pulling one planar face of an l x w x h box outward by d
                   adds a slab of the face's own area: V = l*w*h + (l*w)*d.

The refusal cases carry no sweep, because there is nothing to sweep: a binding
that names a constraint, an alias, or a property which does not exist must be
refused **at bind time**, since a study that discovers it at design point 1 of
200 discovers it hours after someone set it up. All three kinds carry the same
`expect` block (`_refusal_expect`) for that reason -- the direct-edit binding
used to be the exception, and being the exception was the bug.

Pure Python case specs, executed by Test/param_corpus_check.py.

Run:  python corpus/param/authoring/author_bindings.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _sketch_volume(fixture: dict, drives: str, value: float) -> float:
    """A padded rectangle is a box; the driven constraint replaces one factor."""
    width = value if drives == "width" else fixture["width"]
    height = value if drives == "height" else fixture["height"]
    return float(width * height * fixture["pad_length"])


def _box_volume(fixture: dict, drives: str, value: float) -> float:
    """A box with one dimension driven by the spreadsheet alias."""
    dims = {
        "Length": fixture["length"],
        "Width": fixture["width"],
        "Height": fixture["height"],
    }
    dims[drives] = value
    return float(dims["Length"] * dims["Width"] * dims["Height"])


def _pull_volume(fixture: dict, distance: float) -> float:
    """Pulling the top face out by d adds a slab of that face's own area."""
    base = fixture["length"] * fixture["width"] * fixture["height"]
    area = fixture["length"] * fixture["width"]
    return float(base + area * distance)


#: derived_tol_rel for every sweep here. The closed form and the kernel agree
#: to IEEE-754 rounding on these shapes -- a box's volume is a product of three
#: exactly-representable numbers, and the largest residual measured while
#: authoring was ~3e-16 relative (the spreadsheet path, which routes the value
#: through an expression). 1e-9 is six orders of margin above that and still
#: nine orders below any real geometric error.
_TOL = 1e-09
_TOL_BASIS = (
    "the closed form is a product of exactly-representable dimensions; the "
    "only divergence is IEEE-754 rounding on the kernel's volume integration "
    "(measured <= 3e-16 relative), so 1e-9 relative is margin, not slack"
)


# ---------------------------------------------------------------- bind_sketch

_SKETCH_FIXTURE = {"type": "sketch_pad", "width": 40, "height": 30, "pad_length": 10}

SKETCH_CASES = [
    {
        "name": "named_width_drives_pad_volume",
        "drives": "width",
        "register_name": "Profile width",
        "param": "profile_width",
        "target": "profile_width",
        "sweep": [70, 25],
        "description": "a named sketch width constraint drives the padded volume",
    },
    {
        "name": "named_height_drives_pad_volume",
        "drives": "height",
        "register_name": "Profile height",
        "param": "profile_height",
        "target": "profile_height",
        "sweep": [45, 12],
        "description": "a named sketch height constraint drives the padded volume",
    },
    {
        "name": "unnamed_constraint_refused",
        "drives": None,
        "register_name": "Profile width",
        "param": "profile_width",
        "target": "not_a_named_constraint",
        "sweep": [],
        "description": "binding to a constraint the sketch does not name is refused",
    },
]

# ----------------------------------------------------------- bind_spreadsheet

SPREADSHEET_CASES = [
    {
        "name": "alias_drives_box_length",
        "fixture": {"type": "spreadsheet_box", "length": 50, "width": 20, "height": 5},
        "drives": "Length",
        "alias": "plate_len",
        "register_name": "Plate len",
        "param": "plate_len",
        "sweep": [80, 35],
        "description": "a spreadsheet alias drives the box length through an expression",
    },
    {
        "name": "alias_drives_box_width",
        "fixture": {"type": "spreadsheet_box", "length": 25, "width": 40, "height": 8},
        "drives": "Width",
        "alias": "rib_wid",
        "register_name": "Rib wid",
        "param": "rib_wid",
        "sweep": [30, 60],
        "description": "a spreadsheet alias drives the box width through an expression",
    },
    {
        "name": "missing_alias_refused",
        "fixture": {"type": "spreadsheet_box", "length": 50, "width": 20, "height": 5},
        "drives": "Length",
        "alias": "plate_len",
        "register_name": "Plate len",
        "param": "plate_len",
        "target_override": "no_such_alias",
        "sweep": [],
        "description": "binding to an alias the sheet does not carry is refused",
    },
]

# ----------------------------------------------------------- bind_direct_edit

DIRECT_EDIT_CASES = [
    {
        "name": "pull_distance_drives_volume",
        "fixture": {"type": "direct_edit_pull", "length": 40, "width": 30, "height": 20,
                    "authored_distance": 5},
        "register_name": "Pull distance",
        "param": "pull_distance",
        "target": "Distance",
        "sweep": [12, 3],
        "description": "a parameter around a Direct Edit Stack pull drives its distance",
    },
    {
        "name": "pull_distance_thin_plate",
        "fixture": {"type": "direct_edit_pull", "length": 50, "width": 20, "height": 10,
                    "authored_distance": 4},
        "register_name": "Plate pull",
        "param": "plate_pull",
        "target": "Distance",
        "sweep": [6, 15],
        "description": "the same binding on a thinner plate; the slab is the face's own area",
    },
    {
        "name": "unknown_property_refused_at_bind",
        "fixture": {"type": "direct_edit_pull", "length": 40, "width": 30, "height": 20,
                    "authored_distance": 5},
        "register_name": "Bogus pull",
        "param": "bogus_pull",
        "target": "NoSuchProperty",
        "sweep": [],
        "description": ("a binding naming a property the edit node does not carry "
                        "is refused at bind time, not at the first design point"),
    },
    {
        "name": "misspelled_distance_refused_at_bind",
        "fixture": {"type": "direct_edit_pull", "length": 50, "width": 20, "height": 10,
                    "authored_distance": 4},
        "register_name": "Typo pull",
        "param": "typo_pull",
        "target": "Distanc",
        "sweep": [],
        "description": ("the realistic failure: one letter short of the property "
                        "the node does carry, refused with the same rule"),
    },
]


def _refusal_expect() -> dict:
    """What every refusal case expects, for every binding kind.

    One helper rather than three literals because the uniformity *is* the
    claim. §14.1 lists four places a parameter may come from; a study cannot be
    asked to remember that three of them fail fast and one fails four hours in.
    `refused_at: "bind"` is written down so that a regression back to a
    deferred refusal has to change a golden, not merely change behaviour.
    """
    return {"bound": False, "geometry_unchanged": True, "refused_at": "bind"}


def _yaml_expect(expect: dict) -> str:
    return "".join(f"  {k}: {json.dumps(v)}\n" for k, v in expect.items())


def _emit(subdir: str, case_id: str, operation: str, description: str,
          truth: dict, geometry_class: str) -> None:
    case_dir = _ROOT / subdir / truth["name"]
    sweep_yaml = ""
    if truth.get("sweep"):
        sweep_yaml = "  sweep:\n" + "".join(
            f"    - {{ value: {p['value']}, volume: {p['volume_mm3']} }}\n"
            for p in truth["sweep"]
        )
    _write(
        case_dir / "case.yaml",
        "# FoamCAD-authored (artifact 5 §4). Golden volumes are closed-form on\n"
        "# the fixture's own dimensions, NOT read from the operation.\n"
        f"case_id: {case_id}\n"
        f"operation: {operation}\n"
        f"geometry_class: {geometry_class}\n"
        "source: native\n"
        f'description: "{description}"\n'
        "input:\n"
        "  units: mm\n"
        f"  fixture: {json.dumps(truth['fixture'])}\n"
        f"  register_name: {truth['register_name']}\n"
        f"  param: {truth['param']}\n"
        f"  target: {truth['target']}\n"
        + sweep_yaml
        + "expect:\n"
        + _yaml_expect(truth["expect"])
        + "tolerance_basis:\n"
        f"  derived_tol_rel: {truth['tolerance_basis']['derived_tol_rel']}\n"
        f'  basis: "{truth["tolerance_basis"]["basis"]}"\n'
        "determinism:\n  repeat: 3\n  identical: true\n",
    )
    _write(
        case_dir / "expected" / "truth.json",
        json.dumps(truth, indent=2, sort_keys=True) + "\n",
    )


def _index(subdir: str, entries: list) -> None:
    _write(_ROOT / subdir / "INDEX.json",
           json.dumps(entries, indent=2, sort_keys=True) + "\n")


def main() -> int:
    print("=" * 72)
    print("Authoring corpus/param/bind_{sketch,spreadsheet,direct_edit}")
    print("=" * 72)
    authored = 0
    failures: list[str] = []

    # -- sketch ---------------------------------------------------------
    entries = []
    for spec in SKETCH_CASES:
        refusal = not spec["sweep"]
        sweep = [
            {"value": v, "volume_mm3": _sketch_volume(_SKETCH_FIXTURE, spec["drives"], v)}
            for v in spec["sweep"]
        ]
        truth = {
            "case_id": f"param.bind_sketch.{spec['name']}",
            "name": spec["name"],
            "operation": "PARAM.BIND.SKETCH",
            "binding": "sketch",
            "fixture": _SKETCH_FIXTURE,
            "register_name": spec["register_name"],
            "param": spec["param"],
            "target": spec["target"],
            "base_volume_mm3": _sketch_volume(_SKETCH_FIXTURE, "width",
                                              _SKETCH_FIXTURE["width"]),
            "sweep": sweep,
            "expect": _refusal_expect() if refusal else {"bound": True},
            "tolerance_basis": {"derived_tol_rel": _TOL, "basis": _TOL_BASIS},
        }
        _emit("bind_sketch", truth["case_id"], "PARAM.BIND.SKETCH",
              spec["description"], truth, "analytic_solid")
        entries.append({"case": spec["name"], "param": spec["param"],
                        "points": len(sweep)})
        authored += 1
        print(f"  bind_sketch/{spec['name']:<34} {[p['volume_mm3'] for p in sweep]}")
    _index("bind_sketch", entries)

    # -- spreadsheet ----------------------------------------------------
    entries = []
    for spec in SPREADSHEET_CASES:
        refusal = not spec["sweep"]
        sweep = [
            {"value": v, "volume_mm3": _box_volume(spec["fixture"], spec["drives"], v)}
            for v in spec["sweep"]
        ]
        fixture = dict(spec["fixture"])
        fixture["driven_property"] = spec["drives"]
        fixture["alias"] = spec["alias"]
        truth = {
            "case_id": f"param.bind_spreadsheet.{spec['name']}",
            "name": spec["name"],
            "operation": "PARAM.BIND.SPREADSHEET",
            "binding": "spreadsheet",
            "fixture": fixture,
            "register_name": spec["register_name"],
            "param": spec["param"],
            "target": spec.get("target_override", spec["alias"]),
            "base_volume_mm3": float(
                spec["fixture"]["length"] * spec["fixture"]["width"]
                * spec["fixture"]["height"]
            ),
            "sweep": sweep,
            "expect": _refusal_expect() if refusal else {"bound": True},
            "tolerance_basis": {"derived_tol_rel": _TOL, "basis": _TOL_BASIS},
        }
        _emit("bind_spreadsheet", truth["case_id"], "PARAM.BIND.SPREADSHEET",
              spec["description"], truth, "analytic_solid")
        entries.append({"case": spec["name"], "param": spec["param"],
                        "points": len(sweep)})
        authored += 1
        print(f"  bind_spreadsheet/{spec['name']:<29} {[p['volume_mm3'] for p in sweep]}")
    _index("bind_spreadsheet", entries)

    # -- direct edit ----------------------------------------------------
    entries = []
    for spec in DIRECT_EDIT_CASES:
        refusal = not spec["sweep"]
        sweep = [
            {"value": v, "volume_mm3": _pull_volume(spec["fixture"], v)}
            for v in spec["sweep"]
        ]
        fixture = spec["fixture"]
        base = float(fixture["length"] * fixture["width"] * fixture["height"])
        expect: dict = {}
        if refusal:
            # Same three keys as the sketch and spreadsheet refusals, and that
            # sameness is the claim being made.
            #
            # ADR-RG1-001 makes the §14.4 binding target an ordinary document
            # property -- "a property binding, not new machinery" -- so a
            # target the node does not carry is refused by exactly the rule
            # that refuses it for PARAM.BIND.PROPERTY, and it is refused *here*
            # rather than at the first design point.
            #
            # This case previously recorded the opposite: the bind committed
            # and only PARAM.REGENERATE refused. That was a defect, not a
            # design -- a study binds once and sweeps for hours, so a refusal
            # deferred to the first design point arrives after the setup it was
            # meant to catch. `geometry_unchanged` is kept and is now checked
            # twice: the refused bind moves nothing, and a design point
            # requested afterwards still moves nothing, because a refused bind
            # leaves the parameter unbound rather than half-bound.
            expect = _refusal_expect()
        else:
            expect = {"bound": True, "warns_not_recovered_intent": True}
        truth = {
            "case_id": f"param.bind_direct_edit.{spec['name']}",
            "name": spec["name"],
            "operation": "PARAM.BIND.DIRECT_EDIT",
            "binding": "direct_edit",
            "fixture": fixture,
            "register_name": spec["register_name"],
            "param": spec["param"],
            "target": spec["target"],
            "base_volume_mm3": base,
            "pulled_face_area_mm2": float(fixture["length"] * fixture["width"]),
            "authored_volume_mm3": _pull_volume(fixture, fixture["authored_distance"]),
            "sweep": sweep,
            "expect": expect,
            "tolerance_basis": {"derived_tol_rel": _TOL, "basis": _TOL_BASIS},
        }
        _emit("bind_direct_edit", truth["case_id"], "PARAM.BIND.DIRECT_EDIT",
              spec["description"], truth, "analytic_solid")
        entries.append({"case": spec["name"], "param": spec["param"],
                        "points": len(sweep)})
        authored += 1
        print(f"  bind_direct_edit/{spec['name']:<29} {[p['volume_mm3'] for p in sweep]}")
    _index("bind_direct_edit", entries)

    for subdir, specs in (("bind_sketch", SKETCH_CASES),
                          ("bind_spreadsheet", SPREADSHEET_CASES),
                          ("bind_direct_edit", DIRECT_EDIT_CASES)):
        for spec in specs:
            for artefact in (_ROOT / subdir / spec["name"] / "case.yaml",
                             _ROOT / subdir / spec["name"] / "expected" / "truth.json"):
                if not artefact.exists():
                    failures.append(f"{subdir}/{spec['name']}: {artefact.name}")

    print("\n" + "=" * 72)
    print(f"AUTHORED {authored} binding cases into {_ROOT}"
          if not failures else f"FAILED {failures}")
    print("=" * 72)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
