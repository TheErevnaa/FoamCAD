# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify the multiple-unit-systems corpus (§20.1) against corpus/unit.

Creates the same box with its dimensions given in mm / cm / m / inch / foot and
confirms the measured volume equals the exact converted value in mm^3. The
golden is the conversion arithmetic, not a reading of the operation.

Judged by [PASS]/[FAIL] lines.

Run:  foamcadcmd src/Mod/FoamCAD/Test/unit_corpus_check.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _evidence import find_corpus  # noqa: E402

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


def certify_units():
    corpus = find_corpus("unit")
    if corpus is None:
        print(f"{INFO} corpus/unit not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 5, f"corpus/unit present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        unit = truth["unit"]
        l, w, h = truth["dims"]
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        doc = FoamApp.newDocument(f"unit_{_counter[0]}")
        _counter[0] += 1
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_cad(facade)
        try:
            r = facade.execute(Command(command_id="CAD.PRIMITIVE.CREATE", actor=Actor.USER,
                                       source=Source.GUI, expected_revision=graph.head,
                                       idempotency_key=f"u{_counter[0]}",
                                       params=dict(kind="box", name="Box",
                                                   length=Quantity(l, unit), width=Quantity(w, unit),
                                                   height=Quantity(h, unit))))
            if not check(r.succeeded, f"unit {case.name}: box created in {unit}"):
                print(f"{INFO} {r.message}")
                continue
            vol = doc.getObject(r.created[0].identifier).Shape.Volume
            rel = abs(vol - golden) / golden
            check(rel <= tol, f"unit {case.name}: {unit} -> V {vol:.4f} mm^3 vs exact {golden:.4f} (rel {rel:.2e})")
        finally:
            FoamApp.closeDocument(doc.Name)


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
    print("FoamCAD unit-systems corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)

    _section("[1] Certify CAD.PRIMITIVE.CREATE unit handling against corpus/unit",
             certify_units)

    print("\n" + "=" * 72)
    if _failures:
        print(f"UNIT CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("UNIT CORPUS CHECK: ALL CHECKS PASSED")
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
