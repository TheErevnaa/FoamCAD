# SPDX-License-Identifier: LGPL-2.1-or-later
"""Certify imported STEP assemblies and large assemblies (§20.1).

  corpus/import/assembly -> "Imported STEP assemblies"
  corpus/perf/large       -> "Large assemblies"

Each fixture is a multi-solid STEP compound. The golden total volume (sum of the
boxes) and part count are closed-form. `Part.insert` may split a STEP compound
into one object per solid, so this sums volume and counts solids across every
object the import created, skipping assembly containers (App::Part / groups)
whose Shape is only the compound of their children (structured import is the STEP default).

Judged by [PASS]/[FAIL] lines.

Run:  foamcadcmd src/Mod/FoamCAD/Test/assembly_corpus_check.py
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

from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402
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
    doc = FoamApp.newDocument(f"asm_{_counter[0]}")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_prep(facade)

    def run(cid, **params):
        _counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key=f"asm-{_counter[0]}", params=params))
    return doc, run


def _totals(doc, result):
    """Sum volume and solid count across every object the import produced."""
    vol = 0.0
    solids = 0
    idents = [c.identifier for c in result.created] if result.created else []
    for ident in idents:
        obj = doc.getObject(ident)
        if obj is None or not hasattr(obj, "Shape") or obj.Shape.isNull():
            continue
        if "Group" in obj.PropertiesList:
            continue  # an assembly container's Shape is its children's compound: count the leaf bodies once
        vol += obj.Shape.Volume
        n = len(obj.Shape.Solids)
        solids += n if n else (1 if obj.Shape.ShapeType == "Solid" else 0)
    return vol, solids


def _box(objects):
    """World bounding box of *objects* (groups and links through their placements)."""
    box = None
    for obj in objects:
        if obj is None:
            continue
        shape = Part.getShape(obj)
        if shape.isNull():
            continue
        if box is None:
            box = shape.BoundBox
        else:
            box.add(shape.BoundBox)
    return box


def _corners(box):
    return (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)


def certify(subpath, label, minimum):
    corpus = find_corpus(*subpath)
    if corpus is None:
        print(f"{INFO} not found; skipping")
        return
    cases = sorted(p for p in corpus.iterdir() if (p / "expected" / "truth.json").exists())
    check(len(cases) >= minimum, f"corpus/{'/'.join(subpath)} present with {len(cases)} case(s)")
    for case in cases:
        truth = json.loads((case / "expected" / "truth.json").read_text(encoding="utf-8"))
        golden_v = truth["analytic"]["total_volume_mm3"]
        golden_n = truth["analytic"]["solids"]
        tol = truth["tolerance_basis"]["derived_tol_rel"]
        ref = case / "input" / Path(truth["reference_file"]).name
        if not check(ref.exists(), f"{label}/{case.name}: STEP present"):
            continue
        doc, run = _facade()
        try:
            r = run("DOC.IMPORT.STEP", path=str(ref))
            if not check(r.succeeded, f"{label}/{case.name}: DOC.IMPORT.STEP executed"):
                print(f"{INFO} {r.message}")
                continue
            vol, solids = _totals(doc, r)
            flat_box = _box(doc.getObject(c.identifier) for c in r.created or ())
            rel = abs(vol - golden_v) / golden_v if golden_v else abs(vol)
            check(rel <= tol, f"{label}/{case.name}: total V {vol:.3f} vs closed-form {golden_v:.3f} (rel {rel:.2e})")
            check(solids == golden_n, f"{label}/{case.name}: {solids} solids == {golden_n}")
        finally:
            FoamApp.closeDocument(doc.Name)
        # TI-D-005 / ISSUE-22: with the assembly structure kept, the groups
        # carry the file's placements and repeated parts are App::Links; the
        # tree placed in the world is the same geometry as the flat read.
        doc, run = _facade()
        try:
            r = run("DOC.IMPORT.STEP", path=str(ref), structure=True)
            if not check(r.succeeded, f"{label}/{case.name}: structured DOC.IMPORT.STEP executed"):
                print(f"{INFO} {r.message}")
                continue
            report = next(a.payload for a in r.artifacts if a.kind == "import_report")
            roots = [doc.getObject(n["name"]) for n in report.get("structure", [])]
            shapes = [Part.getShape(o) for o in roots]
            vol = sum(s.Volume for s in shapes)
            solids = sum(len(s.Solids) for s in shapes)
            rel = abs(vol - golden_v) / golden_v if golden_v else abs(vol)
            check(rel <= tol and solids == golden_n,
                  f"{label}/{case.name}: structured V {vol:.3f}, {solids} solids match the flat golden")
            box = _box(roots)
            check(bool(roots) and box is not None and flat_box is not None
                  and all(abs(a - b) <= 1e-6 * max(1.0, flat_box.DiagonalLength)
                          for a, b in zip(_corners(box), _corners(flat_box))),
                  f"{label}/{case.name}: product tree kept, placed where the flat read puts it")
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
    print("FoamCAD assembly corpus certification")
    print(f"runtime: {'.'.join(FoamApp.Version()[0:3])}")
    print("=" * 72)
    _section("[assembly] corpus/import/assembly", certify, ("import", "assembly"), "assembly", 8)
    _section("[large] corpus/perf/large", certify, ("perf", "large"), "large", 4)
    _section("[metadata] corpus/import/metadata", certify, ("import", "metadata"), "metadata", 5)

    print("\n" + "=" * 72)
    if _failures:
        print(f"ASSEMBLY CORPUS CHECK: FAILED ({len(_failures)} checks)")
        for f in _failures:
            print(f"  - {f}")
        return 1
    print("ASSEMBLY CORPUS CHECK: ALL CHECKS PASSED")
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
