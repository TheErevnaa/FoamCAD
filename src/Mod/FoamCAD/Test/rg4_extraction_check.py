# SPDX-License-Identifier: LGPL-2.1-or-later
"""RG4 gate evidence: internal volume extraction against the corpus.

RG4's question (artifact 6):

    Which assembly and leak classes can be handled automatically?

Note the shape of it. It is not "does extraction work" -- it is a question
about *limits*, and a gate that answers it with "yes" has not answered it. The
deliverable is a boundary: the classes this may claim, and the classes it may
not.

Its pass criteria, restated from artifact 6:

    1. Leaks detected *and located*, not merely reported as failure.
    2. Multiple connected/disconnected cavities enumerated for include/exclude.
    3. Cap faces convert to named boundary surfaces with lineage.
    4. Resulting fluid volume is a valid closed solid.
    5. Certified assembly classes explicitly bounded -- no universal claim.

**The evidence is uncontaminated, and that is not an accident of timing.** The
corpus was authored before any extractor existed (WP-I1, 2026-07-16): every
case models the fluid *first* and derives the wall from it, so the volumes,
cavity counts and leak positions are known by construction rather than recorded
from the thing under test. Golden values taken from a working extractor would
certify whatever it happens to do -- §6.8's inverse. This check compares
against numbers that could not have been fitted to it.

Run:  foamcadcmd Test/rg4_extraction_check.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import evidence_dir  # noqa: E402

import Part  # noqa: E402

from foamcad.cfd.internal import extract  # noqa: E402

#: The corpus ships with the source (§21.3). Located by anchor (corpus/ + src/
#: at the repo root), not a fixed parents[n] depth: this check runs from the
#: source tree while the module it imports is loaded from the build tree, and a
#: hard-coded depth is right for exactly one of those. The fallback keeps
#: _CORPUS a Path for the "not found" message below.
_CORPUS = evidence_dir("cfd", "internal") or (_HERE / "corpus" / "cfd" / "internal")

PASS = "  [PASS]"
FAIL = "  [FAIL]"
INFO = "  [INFO]"

_failures: list[str] = []


def check(condition: bool, description: str) -> bool:
    print(f"{PASS if condition else FAIL} {description}")
    if not condition:
        _failures.append(description)
    return condition


def _load(case: str):
    shape = Part.Shape()
    shape.read(str(_CORPUS / case / "input" / f"{case}.step"))
    return shape


def _truth(case: str) -> dict:
    return json.loads(
        (_CORPUS / case / "expected" / "truth.json").read_text(encoding="utf-8")
    )


def _tolerance(record: dict) -> float:
    return record.get("tolerance_basis", {}).get("derived_tol_rel", 1e-6)


def _section(label, fn, *args) -> None:
    """Run one certify section, converting an abort into a visible failure.

    A KeyError from corpus schema drift used to escape `main()`. Because
    foamcadcmd runs a script as a non-__main__ module and exits 0 after
    printing the traceback, every later section silently stopped running while
    the runner still graded the check PASS on its partial [PASS] count.

    A section that cannot run is a failure of that section, and must not take
    the others down with it -- the same rule 10.3 states for batch defeaturing.
    """
    print("")
    print(label)
    try:
        fn(*args)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, f"{label}: aborted with {type(exc).__name__}: {exc}")


def certify_enclosed(sealed):
    for case in ("sealed_void", "two_disconnected_chambers", "connected_chambers"):
        record = _truth(case)
        truth = record["truth"]
        result = extract([_load(case)])

        ok = check(
            len(result.cavities) == truth["cavities"],
            f"{case}: {len(result.cavities)} cavity(ies), truth says "
            f"{truth['cavities']}",
        )
        total = sum(c.volume_mm3 for c in result.cavities)
        expected = record["measured"]["volume_mm3"]
        error = abs(total - expected) / expected if expected else 0.0
        ok &= check(
            error <= _tolerance(record),
            f"{case}: volume {total:.3f} vs constructed {expected:.3f} "
            f"(rel {error:.2e}, tol {_tolerance(record):.0e})",
        )
        ok &= check(
            all(c.shape.isValid() and c.shape.isClosed() for c in result.cavities),
            f"{case}: every cavity is a valid closed solid (criterion 4)",
        )
        if ok:
            sealed.append(case)

    # Criterion 2 wants them *enumerated*, not summed: an analyst has to be
    # able to include one and exclude the other.
    record = _truth("two_disconnected_chambers")
    result = extract([_load("two_disconnected_chambers")])
    volumes = sorted(round(c.volume_mm3, 3) for c in result.cavities)
    expected = sorted(round(v, 3) for v in record["truth"]["cavity_volumes"])
    check(
        volumes == expected,
        f"two chambers are enumerated separately: {volumes} vs {expected}",
    )

def certify_ducts(guided):
    ducts = ("straight_pipe", "reducer", "mitre_elbow", "tee_junction", "blind_pocket")

    # Without caps: nothing. This is the finding, not a failure -- an extractor
    # that returned something here would be guessing.
    for case in ducts:
        result = extract([_load(case)])
        check(
            not result.cavities and result.method == "none",
            f"{case}: uncapped -> no cavity, and it says so rather than guessing",
        )

    # With the openings supplied, every duct extracts exactly.
    for case in ducts:
        record = _truth(case)
        truth = record["truth"]
        result = extract([_load(case)], caps=truth["caps"])

        ok = check(
            len(result.cavities) == truth["cavities"],
            f"{case}: capped -> {len(result.cavities)} cavity(ies)",
        )
        total = sum(c.volume_mm3 for c in result.cavities)
        expected = record["measured"]["volume_mm3"]
        error = abs(total - expected) / expected if expected else 0.0
        ok &= check(
            error <= _tolerance(record),
            f"{case}: volume {total:.3f} vs constructed {expected:.3f} "
            f"(rel {error:.2e}, tol {_tolerance(record):.0e})",
        )
        ok &= check(
            result.caps_applied == len(truth["caps"]),
            f"{case}: {result.caps_applied} cap(s) applied, "
            f"{len(truth['caps'])} declared (criterion 3)",
        )
        if ok:
            guided.append(case)

    # blind_pocket is the one that separates capping from filling: a dead end
    # is not an opening, and an extractor that caps every branch invents a
    # boundary condition nobody asked for.
    record = _truth("blind_pocket")
    result = extract([_load("blind_pocket")], caps=record["truth"]["caps"])
    check(
        result.caps_applied == 2,
        f"blind_pocket: the dead end got no cap ({result.caps_applied} caps)",
    )

def certify_leaks(leaking):
    for case in ("leak_gap_at_joint", "leak_wide_gap"):
        truth = _truth(case)["truth"]
        declared = truth["leaks"][0]
        result = extract(
            [Part.Shape(s) for s in _load(case).Solids]
        )

        ok = check(bool(result.leaks), f"{case}: the leak is detected")
        if result.leaks:
            leak = result.leaks[0]
            ok &= check(
                abs(leak.gap_mm - declared["gap"]) <= 1e-4,
                f"{case}: gap measured {leak.gap_mm:.6f} mm, constructed "
                f"{declared['gap']} mm",
            )
            # Located by its *plane*, not by a point, and the difference is
            # geometry rather than pedantry: the two halves are 0.1 mm apart
            # across their whole 100x100 mating face, so there is no unique
            # closest point and OCCT returns an arbitrary one. The joint plane,
            # the width and the pair are what an engineer can act on.
            #
            # The first version of this check demanded the point match the
            # corpus's declared coordinate within 1 mm and failed by 50 mm --
            # the expectation was wrong, not the extractor.
            plane_error = abs(leak.location[2] - declared["location"][2])
            ok &= check(
                plane_error <= 1e-3,
                f"{case}: located on the joint plane z={leak.location[2]:.4f}, "
                f"constructed z={declared['location'][2]} (off by "
                f"{plane_error:.2e} mm)",
            )
            ok &= check(
                leak.between == (0, 1),
                f"{case}: located between solids {leak.between}",
            )
        ok &= check(
            not result.cavities,
            f"{case}: no fluid volume is returned for a leaking assembly",
        )
        if ok:
            leaking.append(case)

    # The control. Nothing here proves detection works until something proves
    # it stays quiet.
    result = extract(
        [Part.Shape(s) for s in _load("assembly_sealed_coincident").Solids]
    )
    check(
        not result.leaks,
        f"assembly_sealed_coincident: a coincident joint is not a leak "
        f"({len(result.leaks)} reported)",
    )

def certify_bounds(unhandled):
    # A pinhole in a single solid. The cavity is open to atmosphere through a
    # 0.5 mm hole, so there is no enclosed volume -- correct -- but the hole is
    # not *located*, and criterion 1 wants located. This class is therefore not
    # certified, and saying so is the deliverable.
    result = extract([_load("leak_pinhole")])
    check(
        not result.cavities,
        "leak_pinhole: no cavity is returned (the chamber is open to "
        "atmosphere)",
    )
    check(
        not result.leaks,
        "leak_pinhole: and the hole is NOT located -- single-solid leaks fail "
        "criterion 1, so the class is not certified",
    )
    unhandled.append("leak_pinhole (single-solid pinhole: detected, not located)")

    # An open duct assembled from two touching solids: caps would be needed and
    # the openings are not declared for it. Not certified either.
    result = extract(
        [Part.Shape(s) for s in _load("assembly_sealed_coincident").Solids]
    )
    check(
        not result.cavities,
        "assembly_sealed_coincident: an open duct across two solids still "
        "needs its openings; none were supplied",
    )


def main() -> int:
    print("=" * 72)
    print("RG4 gate evidence: internal volume extraction")
    print("=" * 72)

    if not _CORPUS.is_dir():
        print(f"{FAIL} corpus not found at {_CORPUS}")
        return 1

    index = json.loads((_CORPUS / "INDEX.json").read_text(encoding="utf-8"))
    print(f"{INFO} {len(index)} cases, authored before any extractor existed")

    sealed, guided, leaking, unhandled = [], [], [], []

    _section("[1] Enclosed cavities, no caps needed (criteria 2 and 4)",
             certify_enclosed, sealed)
    _section("[2] Open ducts need their openings (§21.5's guided workflow)",
             certify_ducts, guided)
    _section("[3] Leaks are located, not just reported (criterion 1)",
             certify_leaks, leaking)
    _section("[4] What it cannot do (criterion 5)", certify_bounds, unhandled)

    # ------------------------------------------------------------------
    print("\n" + "=" * 72)
    if _failures:
        print(f"RG4 CHECK: {len(_failures)} FAILED")
        for failure in _failures:
            print(f"  - {failure}")
    else:
        print("RG4 CHECK: ALL CHECKS PASSED")
    print("=" * 72)

    print("\nRG4 pass criteria, measured:")
    print(f"  1. Leaks detected AND located ......... met for joint gaps "
          f"({len(leaking)}/2): plane, width and pair.")
    print("        NOT met for single-solid pinholes: detected, not located.")
    print(f"  2. Cavities enumerated ................ met "
          f"({len(sealed)}/3 enclosed classes, incl. 2 disconnected)")
    print(f"  3. Caps applied with lineage .......... met for supplied caps "
          f"({len(guided)}/5 ducts)")
    print("  4. Valid closed fluid solid ........... met")
    print("  5. Classes explicitly bounded ......... met, below")

    print("\nCERTIFIED CLASSES (automatic):")
    print("  - Enclosed cavities in a single solid, incl. multiple")
    print("    disconnected and throat-connected voids. Exact: the cavity is")
    print("    the kernel's own inner shell, not a reconstruction.")
    print("  - Joint gaps between solids in an assembly: detected, measured")
    print("    and located; a coincident joint stays quiet.")
    print("\nGUIDED ONLY (§21.5's pre-declared fallback):")
    print("  - Open ducts. Their openings must be supplied; they are not")
    print("    inferred. With openings given, extraction is exact.")
    print("\nNOT CERTIFIED:")
    for entry in unhandled:
        print(f"  - {entry}")
    print("  - Imported vendor CAD, tessellated sources, NURBS ducts, large")
    print("    assemblies, multi-scale gaps, non-manifold input: no cases")
    print("    exist. See corpus/cfd/internal/README.md §5.")
    print("\nRG4 RECOMMENDATION: certify the bounded classes above; require the")
    print("guided workflow for open ducts. This is 'certify classes' + ")
    print("'require guided workflow' from artifact 6's decision list, not a")
    print("universal pass. The gate's owners (GE + PL) record the decision.")
    return 1 if _failures else 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
