"""Headless native check: a loft/pad over a self-crossing section names that section (BUG-065).

An airfoil with a negative trailing-edge thickness crossed itself at the tail;
the sketch accepted it and CAD.LOFT reported only "produced an invalid shape",
leaving the author to guess which section was wrong.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def main():
    doc = FoamApp.newDocument("LoftCrossing")
    try:
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        counter = [0]

        def run(operation, **params):
            counter[0] += 1
            return facade.execute(Command(
                command_id=operation, actor=Actor.USER, source=Source.API,
                expected_revision=graph.head,
                idempotency_key=f"crossing-{counter[0]}", params=params))

        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

        def section(name, z, points):
            run("CAD.SKETCH.CREATE", name=name, plane="XY", position=[mm(0), mm(0), mm(z)])
            for a, b in zip(points, points[1:] + points[:1]):
                run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line",
                    start=[mm(a[0]), mm(a[1])], end=[mm(b[0]), mm(b[1])])
            return name

        good = [(0, 0), (20, 0), (20, 10), (0, 10)]
        bow = [(0, 0), (20, 10), (20, 0), (0, 10)]  # crosses itself at (10, 5)
        result = run("CAD.LOFT", sections=[section("GoodSk", 0, good), section("BowSk", 30, bow)],
                     solid=True, name="BadLoft")
        message = result.message or ""
        check("a loft over a self-crossing section is refused (%s)" % result.status.value,
              not result.succeeded)
        check("the refusal names the crossing section and not the good one: %s" % message,
              "BowSk" in message and "cross" in message and "GoodSk" not in message)
        result = run("CAD.LOFT", sections=[section("GoodA", 0, good), section("GoodB", 30, good)],
                     solid=True, name="GoodLoft")
        check("a loft over clean sections still succeeds (%s)" % result.status.value,
              result.succeeded)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("LOFT CROSSING SECTION: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
