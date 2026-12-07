# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify CAD.MEASURE against the corpus/measure/* goldens (Master Plan 6.7).

WHAT THIS ADDS
--------------
`cad_corpus_check.py` certifies CAD.MEASURE's volume and surface area against
corpus/cad/measure. The operation reports more than those two numbers, and 6.7
asks for more: it also returns the centre of mass, a bounding box, the solid,
face, edge and vertex counts, and the validity and closure flags. None of those
had a golden, so a regression in any of them would have been invisible.

This check supplies one for every property the operation actually reports, on
five primitives and four composites:

    volume            6.7 "Volume"
    area              6.7 "Surface area"
    center_of_mass    6.7 "Center of mass"
    bounding_box      6.7 "Bounding dimensions" and "Coordinate readout"
    faces/edges/verts the topology that makes the areas checkable at all
    is_valid/closed   the precondition every other number depends on

Every golden is closed-form construction arithmetic authored by a pure-Python
script (corpus/measure/authoring/author_cases.py) that never invokes a CAD
kernel. Composite centres of mass are first moments over the construction
operands, not centroids read back from the kernel:

    com = (sum_i m_i * c_i) / (sum_i m_i)     m_i signed: added or removed

A CASE MAY DECLARE A PROPERTY UNCERTIFIED
-----------------------------------------
The torus case sets `bounding_box_certified: false`. OCCT bounds a toroidal
face by the control polygon of its rational spline form, so the reported box
exceeds the true extent radially by 1/cos(pi/8). Asserting the reported number
would certify the approximation as though it were the answer, and asserting the
true one would fail. The case therefore records the closed form, asserts every
other property, and this check prints the discrepancy as an INFO line so it
stays visible rather than silently absent. See KNOWN ISSUES in the report.

Judged by [PASS]/[FAIL] lines (the release-evidence runner greps them).

Run:  foamcadcmd src/Mod/FoamCAD/Test/measure_corpus_check.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for helpers

from _evidence import find_corpus  # noqa: E402
from _geometry_fixtures import FixtureBuilder  # noqa: E402

import FoamApp  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

INFO = "     ->"
_failures = []
_counter = [0]


def check(condition, description):
    print(f"  [{'PASS' if condition else 'FAIL'}] {description}")
    if not condition:
        _failures.append(description)
    return condition


def _facade():
    doc = FoamApp.newDocument("measure_corpus")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(
        graph=graph,
        regions=RegionTable(),
        capabilities=CapabilityRegistry.from_csv(),
        journal=OperationJournal(),
        document=doc,
    )
    register_cad(facade)
    return doc, graph, facade


def _runner(facade, graph):
    def run(command_id, **params):
        _counter[0] += 1
        return facade.execute(
            Command(
                command_id=command_id,
                actor=Actor.USER,
                source=Source.GUI,
                expected_revision=graph.head,
                idempotency_key=f"measurecorpus-{_counter[0]}",
                params=params,
            )
        )
    return run


def _cases(corpus, operation):
    if corpus is None or not corpus.is_dir():
        return []
    found = []
    for path in sorted(corpus.iterdir()):
        truth_path = path / "expected" / "truth.json"
        if not truth_path.exists():
            continue
        truth = json.loads(truth_path.read_text(encoding="utf-8"))
        if truth.get("operation") == operation:
            found.append((path, truth))
    return found


def _close(actual, golden, tol_rel):
    if golden == 0:
        return abs(actual) <= 1e-9
    return abs(actual - golden) / abs(golden) <= tol_rel


def _vectors_close(actual, golden, tol_abs):
    """Absolute comparison: a centroid component is legitimately zero.

    A relative tolerance on a coordinate that the construction places exactly
    at the origin can never be satisfied, so coordinates get an absolute
    tolerance and the case declares it.
    """
    if actual is None or len(actual) != len(golden):
        return False
    return all(abs(float(a) - float(g)) <= tol_abs for a, g in zip(actual, golden))


def certify_measure(builder, run):
    corpus = find_corpus("measure")
    cases = _cases(corpus, "CAD.MEASURE")
    if not cases:
        print(f"{INFO} corpus/measure not found; skipping")
        return
    check(len(cases) >= 8, f"corpus/measure present with {len(cases)} case(s)")

    for case, truth in cases:
        name = case.name
        analytic = truth["analytic"]
        basis = truth["tolerance_basis"]
        tol = basis["derived_tol_rel"]
        tol_mm = basis["coordinate_tol_abs_mm"]
        formulas = analytic["formulas"]

        try:
            target = builder.build(truth["fixture"])
        except Exception as exc:  # noqa: BLE001 - a fixture failure is this check's
            check(False, f"measure {name}: fixture built")
            print(f"{INFO} {exc}")
            continue

        result = run("CAD.MEASURE", target=target)
        if not check(result.succeeded and result.artifacts,
                     f"measure {name}: CAD.MEASURE executed"):
            print(f"{INFO} {result.message}")
            continue
        props = result.artifacts[0].payload

        # -- 6.7 Volume
        check(_close(props["volume_mm3"], analytic["volume_mm3"], tol),
              f"measure {name}: V {props['volume_mm3']:.6f} == closed-form "
              f"{formulas['volume']} = {analytic['volume_mm3']:.6f} mm3")

        # -- 6.7 Surface area
        check(_close(props["area_mm2"], analytic["area_mm2"], tol),
              f"measure {name}: A {props['area_mm2']:.6f} == closed-form "
              f"{formulas['area']} = {analytic['area_mm2']:.6f} mm2")

        # -- 6.7 Center of mass
        com = props.get("center_of_mass_mm")
        if check(com is not None, f"measure {name}: a centre of mass was reported"):
            check(_vectors_close(com, analytic["center_of_mass_mm"], tol_mm),
                  f"measure {name}: com {com} == closed-form "
                  f"{analytic['center_of_mass_mm']} ({formulas['com']})")

        # -- 6.7 Bounding dimensions and coordinate readout
        box = props["bounding_box_mm"]
        if analytic["bounding_box_certified"]:
            golden = analytic["bounding_box_mm"]
            check(_vectors_close(box["min"], golden["min"], tol_mm)
                  and _vectors_close(box["max"], golden["max"], tol_mm),
                  f"measure {name}: bbox {box['min']}-{box['max']} == closed-form "
                  f"{formulas['bbox']}")
            dims = [b - a for a, b in zip(box["min"], box["max"])]
            golden_dims = [b - a for a, b in zip(golden["min"], golden["max"])]
            check(_vectors_close(dims, golden_dims, tol_mm),
                  f"measure {name}: bounding dimensions {[round(d, 6) for d in dims]} "
                  f"== closed-form {[round(d, 6) for d in golden_dims]} mm")
        else:
            # Declared uncertified by the case. Print what the operation says
            # against what construction says, so the gap stays visible in the
            # evidence rather than being silently skipped.
            closed = analytic["bounding_box_closed_form_mm"]
            print(f"{INFO} measure {name}: bounding box NOT certified -- "
                  f"reported {box['min']}-{box['max']}, closed form "
                  f"{closed['min']}-{closed['max']}")
            print(f"{INFO} reason: {analytic['bounding_box_uncertified_reason']}")

        # -- topology: what makes the areas checkable at all
        counts = analytic["counts"]
        check(props["solids"] == counts["solids"],
              f"measure {name}: {props['solids']} solid(s) == closed-form "
              f"{counts['solids']}")
        check(props["faces"] == counts["faces"],
              f"measure {name}: {props['faces']} face(s) == closed-form "
              f"{counts['faces']} ({formulas['counts']})")
        if "edges" in counts:
            check(props["edges"] == counts["edges"],
                  f"measure {name}: {props['edges']} edge(s) == closed-form "
                  f"{counts['edges']}")
        if "vertices" in counts:
            check(props["vertices"] == counts["vertices"],
                  f"measure {name}: {props['vertices']} vertex/vertices == "
                  f"closed-form {counts['vertices']}")

        # -- the precondition every number above depends on
        check(props["is_valid"] is analytic["is_valid"]
              and props["is_closed"] is analytic["is_closed"],
              f"measure {name}: one valid closed solid")

        # -- 6.7 measurement is inspection, not modelling
        check(not result.created and not result.modified,
              f"measure {name}: measurement is semantically inert")


def certify_determinism(builder, run):
    """Every case declares `determinism: repeat 3, identical`. Honour it.

    A measurement that drifted between identical calls would make every golden
    above a coincidence. Repeating one representative composite is enough to
    catch a non-deterministic path without tripling the check's runtime.
    """
    corpus = find_corpus("measure")
    cases = _cases(corpus, "CAD.MEASURE")
    if not cases:
        return
    composites = [(c, t) for c, t in cases
                  if t["fixture"]["builder"] != "primitive"]
    if not composites:
        return
    case, truth = composites[0]
    try:
        target = builder.build(truth["fixture"])
    except Exception as exc:  # noqa: BLE001
        check(False, f"determinism {case.name}: fixture built")
        print(f"{INFO} {exc}")
        return

    readings = []
    for _ in range(3):
        result = run("CAD.MEASURE", target=target)
        if not result.succeeded or not result.artifacts:
            check(False, f"determinism {case.name}: repeated measurement executed")
            return
        p = result.artifacts[0].payload
        readings.append((p["volume_mm3"], p["area_mm2"],
                         tuple(p.get("center_of_mass_mm") or ())))
    check(len(set(readings)) == 1,
          f"determinism {case.name}: three measurements of one shape are "
          f"bit-identical")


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


def main() -> int:
    print("=" * 72)
    print("FoamCAD inspection corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    doc, graph, facade = _facade()
    run = _runner(facade, graph)
    builder = FixtureBuilder(run, Quantity, doc)

    _section("[1] Certify CAD.MEASURE against corpus/measure",
             certify_measure, builder, run)
    _section("[2] Certify measurement determinism (corpus determinism block)",
             certify_determinism, builder, run)
    FoamApp.closeDocument(doc.Name)

    print("\n" + "=" * 72)
    if _failures:
        print(f"MEASURE CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("MEASURE CORPUS CHECK: ALL CHECKS PASSED")
    print("=" * 72)
    return 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
