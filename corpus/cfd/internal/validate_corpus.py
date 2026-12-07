# SPDX-License-Identifier: LGPL-2.1-or-later
"""Validate the internal-flow corpus (WP-I1; RG4's evidence).

A corpus is only evidence if someone checks that it is what it says it is.
Otherwise it is a directory of files with confident filenames, and the first
thing it certifies is itself.

**This validates the shipped artifact, not the authoring run.** Every check
here re-derives its answer from the exported STEP -- the file a user would
actually receive -- and compares it to what `expected/truth.json` claims. If
STEP export quietly dropped a void, or fattened a 0.100 mm gap, or fused two
solids into one, the authoring script would never know: it measured the shapes
in its own memory and then exported them. This reads the file back.

What it deliberately does *not* do is run an extractor. There isn't one --
`CFD.EXTRACT_INTERNAL` is RG4-gated and unimplemented -- which is exactly why
this corpus can be trusted as a target. Nothing here can be tuned to make an
implementation look right, because there is no implementation to tune against.

Run:  foamcadcmd corpus/cfd/internal/validate_corpus.py
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import Part  # noqa: E402

_ROOT = Path(__file__).resolve().parent

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"

_failures: list[str] = []
#: Things this run could not look at. Reported rather than counted as passes:
#: silence about what was skipped reads as coverage.
_unchecked: set[str] = set()


def check(condition: bool, description: str) -> bool:
    if not condition:
        _failures.append(description)
        print(f"{FAIL} {description}")
    return condition


def _load(path: Path):
    shape = Part.Shape()
    shape.read(str(path))
    return shape


#: "We could not look", which is not the same as "it is fine" and not the same
#: as "it is broken". PyYAML is not part of a FoamCAD runtime's guarantees, and
#: reporting the corpus broken because a library is missing states a different
#: fact than the one the reader needs.
UNCHECKED = object()


def _parse_yaml(path: Path):
    """Parse a case file. Returns the document, None on a parse error, or
    UNCHECKED when there is no parser to ask."""
    try:
        import yaml  # noqa: PLC0415
    except ImportError:
        return UNCHECKED
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - the parse error IS the finding
        print(f"{FAIL} {path.parent.name}: case.yaml does not parse: {exc}")
        return None


def _close(a, b, tol_rel=1e-6) -> bool:
    if b == 0:
        return abs(a) <= tol_rel
    return abs(a - b) / abs(b) <= tol_rel


def _min_distance(first, second) -> float:
    return first.distToShape(second)[0]


def validate(case_dir: Path) -> None:
    name = case_dir.name
    truth_file = case_dir / "expected" / "truth.json"
    step_file = case_dir / "input" / f"{name}.step"

    if not check(truth_file.exists(), f"{name}: expected/truth.json exists"):
        return
    if not check(step_file.exists(), f"{name}: input/{name}.step exists"):
        return

    record = json.loads(truth_file.read_text(encoding="utf-8"))
    truth = record["truth"]
    wall_claim = record["wall"]

    # The case file is the contract. If it does not parse, the case does not
    # exist -- and it will not announce that, it will be skipped by whatever
    # loads the corpus. One description containing a colon was enough to turn a
    # case into a syntax error that read perfectly well to a human.
    case_file = case_dir / "case.yaml"
    if check(case_file.exists(), f"{name}: case.yaml exists"):
        parsed = _parse_yaml(case_file)
        if parsed is UNCHECKED:
            _unchecked.add("case.yaml syntax (PyYAML absent)")
        elif check(parsed is not None, f"{name}: case.yaml parses as YAML"):
            check(
                parsed.get("case_id") == record["case_id"],
                f"{name}: case.yaml case_id agrees with expected/truth.json",
            )
            check(
                parsed.get("operation") == "CFD.EXTRACT_INTERNAL",
                f"{name}: case.yaml names the operation under test",
            )

    shape = _load(step_file)
    solids = shape.Solids

    ok = True
    # -- the file is what it claims to be ------------------------------
    ok &= check(shape.isValid(), f"{name}: the shipped STEP is a valid shape")
    ok &= check(
        len(solids) == wall_claim["solids"],
        f"{name}: {len(solids)} solid(s) in the STEP, truth claims "
        f"{wall_claim['solids']}",
    )

    # The bar is the case's own derived tolerance, not a constant. A flat 1e-6
    # is looser than the noise on a primitive by seven decades and tighter than
    # the noise on a fused intersection -- wrong in both directions at once.
    # See authoring/author_cases.py::_tolerance_from.
    basis = record.get("tolerance_basis", {})
    tol = basis.get("derived_tol_rel", 1e-6)
    volume = sum(solid.Volume for solid in solids)
    ok &= check(
        _close(volume, wall_claim["volume_mm3"], tol),
        f"{name}: wall volume survived STEP export within its derived "
        f"tolerance {tol:.0e} ({volume:.6f} vs {wall_claim['volume_mm3']:.6f} mm^3)",
    )
    ok &= check(
        basis.get("step_roundtrip_rel", 1.0) < tol,
        f"{name}: the declared tolerance {tol:.0e} is above the measured "
        f"round-trip error {basis.get('step_roundtrip_rel')}; a case whose "
        f"tolerance is tighter than its own noise can never pass",
    )

    # -- a sealed cavity must still be a void in the file --------------
    #
    # The load-bearing one. A solid with an enclosed void has more than one
    # shell: an outer skin and one inner skin per cavity. If STEP export lost
    # the void, this is where it shows -- and a corpus whose sealed_void has no
    # void would certify an extractor for finding nothing.
    shells = sum(len(solid.Shells) for solid in solids)
    ok &= check(
        shells == wall_claim["shells"],
        f"{name}: {shells} shell(s), truth claims {wall_claim['shells']} "
        f"(a void is an inner shell)",
    )
    if truth["sealed"]:
        expected_voids = truth["cavities"]
        ok &= check(
            shells == len(solids) + expected_voids,
            f"{name}: sealed, so shells should be solids + {expected_voids} "
            f"cavity void(s); got {shells}",
        )

    # -- a declared gap must be exactly that wide ----------------------
    #
    # By construction it is exact. That is the point: the leak cases are only
    # useful if the defect's size is a fact rather than whatever the kernel
    # rounded to.
    for leak in truth["leaks"]:
        if "gap" not in leak:
            continue
        if not check(
            len(solids) == 2,
            f"{name}: a joint gap needs two solids to measure between "
            f"({len(solids)})",
        ):
            continue
        measured = _min_distance(solids[0], solids[1])
        ok &= check(
            _close(measured, leak["gap"], 1e-4),
            f"{name}: the joint gap measures {measured:.6f} mm, declared "
            f"{leak['gap']} mm",
        )

    # -- a coincident joint must actually be coincident ----------------
    #
    # The false-positive control is worthless if the halves are secretly apart.
    if name == "assembly_sealed_coincident":
        measured = _min_distance(solids[0], solids[1])
        ok &= check(
            measured <= 1e-7,
            f"{name}: the halves must touch exactly; they are {measured:.9f} mm apart",
        )

    # -- the analytic cross-check, re-run on the shipped file ----------
    analytic = truth.get("analytic_volume_mm3")
    if analytic is not None and not truth["sealed"] and not truth["leaks"]:
        pass  # fluid is not in the file; the wall is. Nothing to cross-check.

    if ok:
        print(f"{PASS} {name}")


def main() -> int:
    print("=" * 72)
    print("Validating the internal-flow corpus (RG4 evidence)")
    print("=" * 72)

    index_file = _ROOT / "INDEX.json"
    if not index_file.exists():
        print(f"{FAIL} INDEX.json missing; run authoring/author_cases.py first")
        return 1

    index = json.loads(index_file.read_text(encoding="utf-8"))
    print(f"{INFO} {len(index)} cases declared\n")

    for entry in index:
        case_dir = _ROOT / entry["case"]
        if not case_dir.is_dir():
            check(False, f"{entry['case']}: directory missing")
            continue
        validate(case_dir)

    # -- coverage: RG4 asks for caps, cavities and gaps ----------------
    print()
    with_leaks = [e for e in index if e["leaks"]]
    multi = [e for e in index if e["cavities"] > 1]
    print(f"{INFO} {len(index)} cases: {len(with_leaks)} with leaks, "
          f"{len(multi)} with multiple cavities")
    check(len(index) >= 8, f"artifact 5 §4 wants >= 8 internal-duct cases ({len(index)})")
    check(bool(with_leaks), "the corpus contains leaking cases (RG4 criterion 1)")
    check(bool(multi), "the corpus contains multi-cavity cases (RG4 criterion 2)")

    print("\n" + "=" * 72)
    if _failures:
        print(f"CORPUS VALIDATION: {len(_failures)} FAILED")
        for failure in _failures:
            print(f"  - {failure}")
    else:
        print("CORPUS VALIDATION: ALL CHECKS PASSED")
    for skipped in sorted(_unchecked):
        print(f"  NOT CHECKED: {skipped}")
    print("=" * 72)
    print("\nThe corpus is RG4's required evidence. It does not run an")
    print("extractor: CFD.EXTRACT_INTERNAL is RG4-gated and unimplemented,")
    print("which is why these expectations cannot have been fitted to one.")
    return 1 if _failures else 0


_code = main()
if __name__ == "__main__":
    sys.exit(_code)
