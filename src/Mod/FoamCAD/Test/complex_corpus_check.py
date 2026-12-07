# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify complex-PartDesign and surface-only corpus classes (§20.1).

  corpus/cad/complex -> CAD.LOFT / CAD.SWEEP / (pad+hole chain)
  corpus/cad/surface -> CAD.SURFACE.FILL / CAD.SURFACE.SEW

Each golden is a closed-form value (prismatoid volume, swept area*perimeter,
padded-minus-drilled volume, filled/sewn area) authored independently of the
operation. Judged by [PASS]/[FAIL] lines.

Run:  foamcadcmd src/Mod/FoamCAD/Test/complex_corpus_check.py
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
import Part  # noqa: E402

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
    doc = FoamApp.newDocument(f"complex_{_counter[0]}")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cad(facade)

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key=f"cx-{_counter[0]}", params=params))
    return doc, run


def _q(v):
    return Quantity(v, "mm")


def _vol(doc, ident):
    o = doc.getObject(ident)
    return o.Shape.Volume if (o and hasattr(o, "Shape") and not o.Shape.isNull()) else None


def _area(doc, ident):
    o = doc.getObject(ident)
    return o.Shape.Area if (o and hasattr(o, "Shape") and not o.Shape.isNull()) else None


def _run_loft(run, p):
    a = run("CAD.SKETCH.CONSTRAIN", name="LA", plane="XY", width=_q(p["a"]), height=_q(p["a"]))
    b = run("CAD.SKETCH.CONSTRAIN", name="LB", plane="XY", offset=_q(p["h"]), width=_q(p["b"]), height=_q(p["b"]))
    return run("CAD.LOFT", name="Lofted", sections=[a.created[0].identifier, b.created[0].identifier])


def _run_sweep(run, p):
    path = run("CAD.SKETCH.CONSTRAIN", name="Path", plane="XY", width=_q(p["W"]), height=_q(p["H"]))
    prof = run("CAD.SKETCH.CONSTRAIN", name="SP", plane="YZ",
               position=(_q(-p["W"] / 2.0), _q(-p["H"] / 2.0), _q(0)), width=_q(p["pw"]), height=_q(p["ph"]))
    return run("CAD.SWEEP", name="Swept", profile=prof.created[0].identifier, path=path.created[0].identifier)


def _run_revolve(run, p):
    # A rectangle centred at radius cx (size w x h) on the XZ plane, revolved
    # 360 deg about Z, is a ring of volume 2*pi*cx*w*h.
    prof = run("CAD.SKETCH.CONSTRAIN", name="RP", plane="XZ",
               position=(_q(p["cx"]), _q(0), _q(0)), width=_q(p["w"]), height=_q(p["h"]))
    return run("CAD.REVOLVE", name="Rev", profile=prof.created[0].identifier,
               angle=Quantity(360, "deg"), axis="Z")


def _run_pad_hole(run, p):
    sk = run("CAD.SKETCH.CONSTRAIN", name="Prof", plane="XY", width=_q(p["w"]), height=_q(p["h"]))
    pad = run("CAD.PAD", name="Plate", profile=sk.created[0].identifier, length=_q(p["length"]))
    return run("CAD.HOLE", base=pad.created[0].identifier, diameter=_q(p["d"]), through=True, axis="Z",
               position=(_q(0), _q(0), _q(0)), name="Bored")


def certify_complex():
    corpus = find_corpus("cad", "complex")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 8, f"corpus/cad/complex present with {len(cases)} case(s)")
    runners = {"loft": _run_loft, "sweep": _run_sweep, "pad_hole": _run_pad_hole, "revolve": _run_revolve}
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        golden = truth["analytic"]["volume_mm3"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        # A recipe this section has no runner for is an uncertified case, and
        # must say so: indexing `runners` blind turned it into a KeyError that
        # took the rest of the file down with it.
        runner = runners.get(truth["recipe"])
        if not check(runner is not None,
                     f"complex {case.name}: recipe {truth['recipe']!r} has a runner"):
            continue
        doc, run = _facade()
        try:
            r = runner(run, truth["params"])
            if not check(r.succeeded, f"complex {case.name}: {truth['recipe']} executed"):
                print(f"{INFO} {r.message}")
                continue
            vol = _vol(doc, r.created[0].identifier)
            if check(vol is not None, f"complex {case.name}: measured"):
                rel = abs(vol - golden) / golden
                check(rel <= tol, f"complex {case.name}: V {vol:.4f} vs closed-form {golden:.4f} (rel {rel:.2e})")
        finally:
            FoamApp.closeDocument(doc.Name)


def certify_surface():
    corpus = find_corpus("cad", "surface")
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= 4, f"corpus/cad/surface present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        golden = truth["analytic"]["area_mm2"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        p = truth["params"]
        doc, run = _facade()
        try:
            if truth["recipe"] == "fill":
                bnd = run("CAD.SKETCH.CONSTRAIN", name="Bnd", plane="XY", width=_q(p["w"]), height=_q(p["h"]))
                r = run("CAD.SURFACE.FILL", name="Cap", boundary=bnd.created[0].identifier)
            else:  # sew
                names = []
                for i in range(p["n"]):
                    f = doc.addObject("Part::Feature", f"F{i}")
                    f.Shape = Part.makePlane(p["w"], p["h"], FoamApp.Vector(i * (p["w"] + 5), 0, 0))
                    names.append(f.Name)
                doc.recompute()
                r = run("CAD.SURFACE.SEW", name="Shell", sources=names)
            if not check(r.succeeded, f"surface {case.name}: {truth['recipe']} executed"):
                print(f"{INFO} {r.message}")
                continue
            ar = _area(doc, r.created[0].identifier)
            if check(ar is not None, f"surface {case.name}: measured"):
                rel = abs(ar - golden) / golden
                check(rel <= tol, f"surface {case.name}: A {ar:.4f} vs closed-form {golden:.4f} (rel {rel:.2e})")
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
    print("FoamCAD complex / surface corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)
    _section("[complex] corpus/cad/complex", certify_complex)
    _section("[surface] corpus/cad/surface", certify_surface)

    print("\n" + "=" * 72)
    if _failures:
        print(f"COMPLEX/SURFACE CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("COMPLEX/SURFACE CORPUS CHECK: ALL CHECKS PASSED")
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
