# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check: a deleted assembly part takes its groundings and joints along (BUG-5008, PLAN-037 d2).

CAD.DELETE and CAD.ASSEMBLY.DELETE.OCCURRENCE, on grounded and mated parts: one undo step, the result names what went
along, Undo brings everything back. A part something else is built on stays refused, and so does a replaced one.

    python Distribution/run_checks.py --filter bug5008_delete_part_check --no-units
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.cad import assembly_operations as AO  # noqa: E402
from mate_bench import BOTTOM, FAILED, RESULTS, TOP, Bench, box, check, mm  # noqa: E402

WAYS = {"CAD.DELETE": lambda bench, name: bench.execute("CAD.DELETE", objects=[name]),
        "DELETE.OCCURRENCE": lambda bench, name: bench.execute("CAD.ASSEMBLY.DELETE.OCCURRENCE", assembly="Asm", target=name)}


def ground(bench):
    return next((o.Name for o in bench.doc.Objects if getattr(o, "ObjectToGround", None) is not None), None)


def mated():
    """A grounded, B at 5 above it."""
    bench = Bench(box, box, (3, 5, 37))
    bench.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Distance", reference1=TOP, reference2=BOTTOM,
              distance=mm(5), name="Gap")
    return bench


def everything(bench):
    return {o.Name: ([round(v, 6) for v in o.Placement.toMatrix().A] if hasattr(o, "Placement") else None,
                     getattr(getattr(o, "ObjectToGround", None), "Name", None),
                     [str(getattr(o, "Reference%d" % n, None)) for n in (1, 2)]) for o in bench.doc.Objects}


def goes(label, bench, ask, gone, stays, asked=1):
    was, undo = everything(bench), bench.doc.UndoCount
    labels = [bench.doc.getObject(n).Label for n in gone[asked:]]
    result = ask()
    said = " ".join(map(str, result.warnings))
    deleted = {str(ref.identifier) for ref in result.deleted}
    now = everything(bench)
    check(f"BUG-5008 {label}: {', '.join(gone)} go", result.succeeded and set(was) - set(now) == set(gone) == deleted
          and all(now[n][0] == was[n][0] for n in stays), f"{result.message} {sorted(set(was) - set(now))} deleted {sorted(deleted)}")
    if not result.succeeded:
        return
    check("  named, one undo step", all(text in said for text in labels) and bench.doc.UndoCount == undo + 1
          and ("no component is grounded now" in said) == any(n.startswith("GroundedJoint") and ground(bench) is None for n in gone), f"{said!r}")
    bench.doc.undo()
    check("  Undo brings all back, in place and held", everything(bench) == was and int(bench.doc.Asm.solve(False)) == 0
          and not AO.relation_errors(bench.doc.Asm) and everything(bench) == was, everything(bench) == was)
    bench.doc.redo()
    check("  Redo", set(everything(bench)) == set(now))


def refused(label, bench, ask, word):
    was, undo = everything(bench), bench.doc.UndoCount
    result = ask()
    check(f"BUG-5008 {label}: refused, nothing changed", not result.succeeded and word in result.message
          and everything(bench) == was and bench.doc.UndoCount == undo, result.message)


def parts():
    for way, ask in WAYS.items():
        bench = Bench(box, box)
        goes(f"{way} of a grounded part", bench, lambda: ask(bench, "A"), ["A", ground(bench)], ["B", "SrcA"])
        bench = mated()
        goes(f"{way} of a mated part", bench, lambda: ask(bench, "B"), ["B", bench.joint().Name], ["A", "SrcB", ground(bench)])
        bench = mated()
        goes(f"{way} of a grounded and mated part", bench, lambda: ask(bench, "A"), ["A", ground(bench), bench.joint().Name], ["B"])
        bench = mated()
        cut = bench.doc.addObject("Part::Compound", "Built")
        cut.Links = [bench.doc.A]
        bench.doc.recompute()
        refused(f"{way} of a part something is built on", bench, lambda: ask(bench, "A"), "Built")
    bench = mated()
    goes("CAD.DELETE of both parts", bench, lambda: bench.execute("CAD.DELETE", objects=["A", "B"]),
         ["A", "B", ground(bench), bench.joint().Name], ["SrcA"], 2)
    bench = mated()
    goes("CAD.DELETE of a part with its joint", bench, lambda: bench.execute("CAD.DELETE", objects=["B", bench.joint().Name]),
         ["B", bench.joint().Name], ["A"], 2)
    bench = mated()
    goes("CAD.DELETE of a grounded part, operands too", bench, lambda: bench.execute("CAD.DELETE", objects=["A"], operands=True),
         ["A", ground(bench), bench.joint().Name], ["B", "SrcA"])


def bodies():
    """A body that stands in the assembly itself, not a link."""
    bench = Bench(box, box)
    body = box(bench.doc, "Own")
    bench.doc.Asm.addObject(body)
    bench.doc.recompute()
    bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target="Own")
    joint = next(o.Name for o in bench.doc.Objects if getattr(o, "ObjectToGround", None) is body)
    goes("CAD.DELETE of a grounded body", bench, lambda: bench.execute("CAD.DELETE", objects=["Own"]), ["Own", joint], ["A", "B"])
    bench = mated()
    box(bench.doc, "New")
    bench.doc.recompute()
    refused("a mated part replaced by another object", bench,
            lambda: bench.execute("CAD.DELETE", objects=["B"], replace_with="New"), "is used by")


code = 1
try:
    for part in (parts, bodies):
        part()
    code = 0 if all(RESULTS) else 1
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    check(f"exception: {exc}", False)
print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
for line in FAILED:
    print("  failed:", line)
print("DELETE_PART_DONE", code)
