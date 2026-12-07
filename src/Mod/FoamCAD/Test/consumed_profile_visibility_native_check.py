"""Headless native check: Part-level Pad/Revolve/Sweep/Loft hide the sketches they consume (BUG-053).

The PartDesign path hid its profile, but the Part-level features left every
profile, path and loft section drawn over the solid, so views and isolate
captures showed a wire cage over the model.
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
    doc = FoamApp.newDocument("ConsumedProfiles")
    try:
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        counter = [0]

        def run(operation, **params):
            counter[0] += 1
            result = facade.execute(Command(
                command_id=operation, actor=Actor.USER, source=Source.API,
                expected_revision=graph.head,
                idempotency_key=f"consumed-{counter[0]}", params=params))
            assert result.succeeded, f"{operation}: {result.status.value}: {result.message}"
            return result

        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        at = lambda x, y, z=0: [mm(x), mm(y), mm(z)]  # noqa: E731
        xy = lambda x, y: [mm(x), mm(y)]  # noqa: E731

        def circle(name, plane, cx, r, z=0):
            run("CAD.SKETCH.CREATE", name=name, plane=plane, position=at(0, 0, z))
            run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="circle",
                center=xy(cx, 0), radius=mm(r))
            return name

        def shown(name):
            return bool(doc.getObject(name).Visibility)

        run("CAD.PAD", profile=circle("PadSk", "XY", 0, 5), length=mm(10), name="PadSolid",
            body=False)  # BUG-3023: the Part-level pad (body left out builds a Body)
        check("CAD.PAD hides its profile sketch", not shown("PadSk"))
        run("CAD.REVOLVE", profile=circle("RevSk", "XZ", 20, 3), axis="Z", name="RevSolid")
        check("CAD.REVOLVE hides its profile sketch", not shown("RevSk"))
        run("CAD.SKETCH.CREATE", name="PathSk", plane="XZ", position=at(0, 0, 0))
        run("CAD.SKETCH.GEOMETRY.CREATE", sketch="PathSk", geometry="line",
            start=xy(0, 0), end=xy(0, 30))
        run("CAD.SWEEP", profile=circle("SweepSk", "XY", 0, 2), path="PathSk", name="SweepSolid")
        check("CAD.SWEEP hides its profile and path",
              not shown("SweepSk") and not shown("PathSk"))
        run("CAD.LOFT", sections=[circle("LoftA", "XY", 0, 6, z=50), circle("LoftB", "XY", 0, 3, z=70)],
            name="LoftSolid")
        check("CAD.LOFT hides its sections", not shown("LoftA") and not shown("LoftB"))
        check("the four solids stay visible",
              all(shown(n) for n in ("PadSolid", "RevSolid", "SweepSolid", "LoftSolid")))
    finally:
        FoamApp.closeDocument(doc.Name)
    print("CONSUMED PROFILE VISIBILITY: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
