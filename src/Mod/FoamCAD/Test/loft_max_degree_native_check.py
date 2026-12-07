"""Headless native check: CAD.LOFT max_degree (ISSUE-31).

Part::Loft's MaxDegree stayed at its default of 5: CAD.LOFT had no way to set
it and CAD.FEATURE.SET refused its PropertyIntegerConstraint. Lofting eight
circles shows the effect in the surface itself: the blend's V degree follows
the cap (2 at max_degree=2, 7 at max_degree=8, 3 at the default).
"""

from __future__ import annotations

import math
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
    doc = FoamApp.newDocument("LoftMaxDegree")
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
                idempotency_key=f"maxdeg-{counter[0]}", params=params))

        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

        def sections(tag):
            names = []
            for k in range(8):
                name = f"{tag}{k}"
                run("CAD.SKETCH.CREATE", name=name, plane="XY", position=[mm(0), mm(0), mm(15 * k)])
                run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="circle",
                    center=[mm(0), mm(0)], radius=mm(10 + 4 * math.sin(k)))
                names.append(name)
            return names

        def v_degree(obj):
            return obj.Shape.Faces[0].Surface.VDegree

        def loft(tag, **extra):
            result = run("CAD.LOFT", sections=sections(tag), solid=True, name=tag + "Loft", **extra)
            obj = doc.getObject(result.created[0].identifier) if result.succeeded else None
            return result, obj

        result, default = loft("D")
        check("default loft commits (%s), MaxDegree 5, V degree %s"
              % (result.status.value, default and v_degree(default)),
              result.succeeded and default.MaxDegree == 5 and v_degree(default) == 3)
        result, high = loft("H", max_degree=8)
        check("max_degree=8 commits (%s), MaxDegree %s, V degree %s, valid %s"
              % (result.status.value, high and high.MaxDegree, high and v_degree(high),
                 high and high.Shape.isValid()),
              result.succeeded and high.MaxDegree == 8 and v_degree(high) == 7
              and high.Shape.isValid())
        result, low = loft("L", max_degree=2, ruled=False, closed=False)
        check("max_degree=2 commits with V degree %s" % (low and v_degree(low)),
              result.succeeded and low.MaxDegree == 2 and v_degree(low) == 2)
        check("the degree changes the solid (volumes %.3f / %.3f / %.3f)"
              % (default.Shape.Volume, high.Shape.Volume, low.Shape.Volume),
              abs(high.Shape.Volume - default.Shape.Volume) > 1e-3
              and abs(low.Shape.Volume - default.Shape.Volume) > 1e-3)

        before = len(doc.Objects)
        for bad in (1, 26, 6.5):
            result = run("CAD.LOFT", sections=sections(f"B{counter[0]}_"), solid=True,
                         max_degree=bad)
            check("max_degree=%r is refused (%s: %s)" % (bad, result.status.value,
                                                          (result.message or "")[:90]),
                  not result.succeeded and "max_degree" in (result.message or ""))
        # The refused lofts roll back; only their (committed) sketches remain.
        check("no refused loft is left in the document",
              not [o for o in doc.Objects[before:] if o.TypeId == "Part::Loft"])

        head = graph.head
        result = run("CAD.FEATURE.SET", object=default.Name, property="MaxDegree", value=8)
        check("CAD.FEATURE.SET MaxDegree=8 commits (%s: %s), V degree now %s"
              % (result.status.value, (result.message or "")[:80], v_degree(default)),
              result.succeeded and default.MaxDegree == 8 and v_degree(default) == 7
              and graph.head != head)
        result = run("CAD.FEATURE.SET", object=default.Name, property="MaxDegree", value=40)
        check("CAD.FEATURE.SET MaxDegree=40 is refused, not clamped (%s: %s); MaxDegree %s"
              % (result.status.value, (result.message or "")[:80], default.MaxDegree),
              not result.succeeded and default.MaxDegree == 8)
        result = run("CAD.FEATURE.SET", object=default.Name, property="Ruled", value=True)
        check("CAD.FEATURE.SET Ruled=True commits (%s)" % result.status.value,
              result.succeeded and default.Ruled is True)

        from foamcad.cad.browser import build  # noqa: PLC0415

        node = build(doc).get(default.Name)
        names = {p.name: p for p in (node.parameters if node else [])}
        check("the feature browser lists MaxDegree, Ruled, Closed (%s)" % sorted(names),
              {"MaxDegree", "Ruled", "Closed"} <= set(names)
              and names["MaxDegree"].type_id == "App::PropertyIntegerConstraint")
    finally:
        FoamApp.closeDocument(doc.Name)
    print("LOFT MAX DEGREE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
