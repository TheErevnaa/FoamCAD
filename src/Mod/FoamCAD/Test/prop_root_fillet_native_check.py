"""Headless native check: propeller blade-root fillet at the hub (BUG-057, ISSUE-36).

The quadcopter propeller (Plan/artifacts/quadcopter-benchmark-20260930,
parts_PROP.py) fuses a d16 x 5 hub with three lofted blades whose root
section is taller than the hub, so each blade/hub junction is a closed loop
of four concave edges that crosses the hub's top and bottom rims. OCCT's
fillet builder refuses every one of them ("BRep_API: command not done"): the
fillet ball has to ride over the convex rim edge there.

CAD.FILLET now falls back to a rolling-ball fillet for closed concave loops.
This check fillets all twelve junction edges at the benchmark radii 0.6 and
0.3 through the facade (the same handler the GUI Fillet tool calls) and
checks the result is one valid solid that only gains material.
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.cad import rolling_fillet  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0

#: parts_PROP.STATIONS: radius, chord, thickness ratio, pitch angle (deg).
STATIONS = [(7.0, 8.0, 0.20, 40.0), (12.0, 10.0, 0.18, 38.0), (20.0, 13.0, 0.15, 32.0),
            (36.0, 14.0, 0.12, 25.0), (52.0, 11.0, 0.10, 19.0), (68.0, 7.0, 0.09, 14.0),
            (77.6, 4.0, 0.085, 11.0), (80.0, 2.0, 0.08, 10.0)]


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def section_points(c, t, beta, n=24, g=0.12):
    """parts_PROP.blade_section: NACA-like section, TE upper -> LE -> TE lower, pitched."""
    def h(s):
        u = s * s
        f = 0.2969 * s - 0.1260 * u - 0.3516 * u ** 2 + 0.2843 * u ** 3 - 0.1036 * u ** 4
        return 5 * t * c * f + (g / 2.0) * u ** 4
    ss = [i / n for i in range(n + 1)]
    pts = [(c * s * s, h(s)) for s in reversed(ss)] + [(c * s * s, -h(s)) for s in ss[1:]]
    b = math.radians(beta)
    # BUG-4003: the section is (world Z, world Y), as the benchmark built it; since D47 (BUG-3609) a YZ sketch's
    # local (x, y) is world (Y, Z), so the pair is given swapped and the prop stays the solid the checks measured.
    return [(-(x - 0.25 * c) * math.cos(b) + v * math.sin(b),
             (x - 0.25 * c) * math.sin(b) + v * math.cos(b)) for x, v in pts]


def main():
    doc = FoamApp.newDocument("PropRootFillet")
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
                idempotency_key=f"prop-fillet-{counter[0]}", params=params))

        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        deg = lambda v: Quantity(float(v), "deg")  # noqa: E731

        sections = []
        for i, (r, c, t, beta) in enumerate(STATIONS):
            name = f"S{i}"
            run("CAD.SKETCH.CREATE", name=name, plane="YZ", position=[mm(r), mm(0), mm(40.5)])
            pts = section_points(c, t, beta)
            run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="bspline",
                points=[[mm(x), mm(y)] for x, y in pts])
            run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line",
                start=[mm(pts[-1][0]), mm(pts[-1][1])], end=[mm(pts[0][0]), mm(pts[0][1])])
            sections.append(name)
        result = run("CAD.LOFT", sections=sections, solid=True, ruled=False, name="Blade1")
        check("blade loft commits (%s)" % result.message, result.succeeded)
        result = run("CAD.PATTERN.CIRCULAR", base="Blade1", count=3, angle=deg(360), axis="Z",
                     name="Blades")
        check("blade pattern x3 commits (%s)" % result.message, result.succeeded)
        run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Hub", radius=mm(8), height=mm(5),
            position=[mm(0), mm(0), mm(38)], rotation=deg(60), axis="Z")
        result = run("CAD.BOOLEAN.FUSE", base="Hub", tools=["Blades"], name="Fused", refine=True)
        check("hub + blades fuse commits (%s)" % result.message, result.succeeded)
        shape = doc.getObject("Fused").Shape

        # The junction: every concave edge of the fused prop.
        junction = [i for i, e in enumerate(shape.Edges, 1) if rolling_fillet.concave(shape, e)]
        loops = rolling_fillet._loops(shape, [shape.Edges[i - 1] for i in junction])
        check("the junction is 12 concave edges in 3 closed loops of 4 (%s)" % junction,
              len(junction) == 12 and loops is not None and sorted(map(len, loops)) == [4, 4, 4])
        on_top = [i for i in junction
                  if abs(shape.Edges[i - 1].BoundBox.ZMax - 43) < 1e-6
                  and abs(shape.Edges[i - 1].BoundBox.ZMin - 43) < 1e-6]
        check("each loop crosses the hub's top rim (junction edges on the top face: %s)" % on_top,
              loops is not None and all(any(shape.Edges[i - 1].isSame(e) for i in on_top
                                            for e in loop) for loop in loops))

        # The fixture must reproduce: OCCT's own fillet refuses the junction.
        plain = doc.addObject("Part::Fillet", "PlainFillet")
        plain.Base = doc.getObject("Fused")
        plain.Edges = [(i, 0.6, 0.6) for i in junction]
        doc.recompute()
        check("fixture: a stock Part::Fillet of the junction at r0.6 fails (state %s)"
              % plain.State, "Invalid" in plain.State or plain.Shape.isNull())
        doc.removeObject("PlainFillet")
        doc.recompute()

        for radius in (0.6, 0.3):
            name = "RootFil%s" % str(radius).replace(".", "")
            start = time.time()
            result = run("CAD.FILLET", base="Fused", edges=junction, radius=mm(radius), name=name)
            took = time.time() - start
            print("     r%g: %s %s (%.1f s)" % (radius, result.status.value, result.message, took),
                  flush=True)
            print("     warnings: %s" % result.warnings, flush=True)
            fil = doc.getObject(name)
            check("CAD.FILLET of the 12 junction edges at r%g commits" % radius,
                  result.succeeded and fil is not None)
            if fil is None:
                continue
            fallback = [a.payload for a in result.artifacts if a.kind == "blend_fallback"]
            print("     blend_fallback: %s" % fallback, flush=True)
            check("... via the rolling-ball fallback, with evidence and a warning",
                  fallback and fallback[0]["method"] == "rolling_ball"
                  and fallback[0]["edges"] == junction
                  and any("rolling-ball" in w for w in result.warnings))
            check("... as a parametric feature (Base=Fused, Radius=%g)" % radius,
                  fil.Base == doc.getObject("Fused") and abs(fil.Radius.Value - radius) < 1e-9
                  and list(fil.Edges) == junction)
            check("... the result is one valid solid (valid=%s solids=%d faces=%d)"
                  % (fil.Shape.isValid(), len(fil.Shape.Solids), len(fil.Shape.Faces)),
                  fil.Shape.isValid() and len(fil.Shape.Solids) == 1)
            # Booleans, not Volume: GProp integration on these B-spline solids
            # scatters by ~mm3, more than the fillet adds.
            added = fil.Shape.cut(shape)
            removed = shape.cut(fil.Shape).Volume
            # Material added by a concave fillet of radius r along length L is
            # (1 - pi/4) r^2 L per unit dihedral; the root loops are ~3 x 21 mm.
            length = sum(shape.Edges[i - 1].Length for i in junction)
            estimate = (1 - math.pi / 4) * radius * radius * length
            check("... it only adds material: +%.4f mm3 in %d pieces (estimate %.3f for a "
                  "right-angle corner over %.1f mm), -%.6f mm3"
                  % (added.Volume, len(added.Solids), estimate, length, removed),
                  len(added.Solids) == 3 and 0.3 * estimate < added.Volume < 3 * estimate
                  and removed < 1e-3)
            check("... the base stays valid", doc.getObject("Fused").Shape.isValid())
    finally:
        FoamApp.closeDocument(doc.Name)
    print("PROP ROOT FILLET: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


# BUG-3265: FoamCADCmd runs a script as a module named after its file (with a spec), so the stem counts too.
if __name__ in ("__main__", "prop_root_fillet_native_check") or globals().get("__spec__") is None:
    raise SystemExit(main())
