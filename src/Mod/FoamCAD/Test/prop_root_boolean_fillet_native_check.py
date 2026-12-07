"""Headless native check: propeller hub/blade FUSE and root FILLET (BUG-056, BUG-057).

The quadcopter propeller (Plan/artifacts/quadcopter-benchmark-20260930,
parts_PROP.py) fuses a d16 hub cylinder with three lofted B-spline blades.

BUG-056: with the cylinder's seam at +X it runs through blade 1's root, and
the refined fuse is invalid. CAD.BOOLEAN.FUSE now turns the cylinder about
its own axis until the seam clears the blades and keeps the refined result.

BUG-057: a root fillet over the hub face failed "BRep_API: command not done"
with no hint, the face's seam was part of the selection, and inspection gave
B-spline edges no position. The seam is now left out (and refused when picked),
the failure names the edges and a size that works, and every edge descriptor
carries midpoint/start/end points.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.inspection import inspect_document  # noqa: E402
from foamcad.cad import register_all  # noqa: E402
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
    doc = FoamApp.newDocument("PropRoot")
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
                idempotency_key=f"prop-root-{counter[0]}", params=params))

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
        blades = doc.getObject("Blades")

        def hub(name, angle):
            return run("CAD.PRIMITIVE.CREATE", kind="cylinder", name=name, radius=mm(8),
                       height=mm(5), position=[mm(0), mm(0), mm(38)], rotation=deg(angle), axis="Z")

        # ------------------------------------------------------------ BUG-056
        # The fixture must reproduce: a plain refined MultiFuse with the seam at
        # +X (through blade 1's root) is invalid.
        # (A Part::Feature holding makeCylinder() fuses valid: the primitive's
        # own parameterisation is what puts the seam in the way.)
        raw = doc.addObject("Part::Cylinder", "RawHub")
        raw.Radius, raw.Height = 8, 5
        raw.Placement.Base = FoamApp.Vector(0, 0, 38)
        plain = doc.addObject("Part::MultiFuse", "PlainFuse")
        plain.Shapes = [raw, blades]
        plain.Refine = True
        doc.recompute()
        # BUG-2531: since the BUG-2478 Part patch the feature keeps the valid unrefined result and says so with
        # RefineSkipped instead of going invalid; either way the refine is unsound here without the repair
        check("fixture: refined fuse with the seam on blade 1 cannot refine without the repair "
              "(RefineSkipped=%s, valid=%s)" % (getattr(plain, "RefineSkipped", None), plain.Shape.isValid()),
              getattr(plain, "RefineSkipped", False) is True or not plain.Shape.isValid()
              or "Invalid" in plain.State)
        if getattr(plain, "RefineSkipped", False):
            plain_hub = [f for f in plain.Shape.Faces
                         if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - 8) < 1e-6]
            check("fixture: ... and its hub stays split (%d cylindrical faces)" % len(plain_hub), len(plain_hub) > 1)
        reference_volume = None
        doc.removeObject("PlainFuse")
        doc.removeObject("RawHub")
        doc.recompute()

        hub("HubRef", 60)
        result = run("CAD.BOOLEAN.FUSE", base="HubRef", tools=["Blades"], name="FuseRef", refine=True)
        check("reference fuse (seam turned 60 deg by hand) commits clean: %s %s"
              % (result.message, result.warnings), result.succeeded and not result.warnings)
        reference_volume = doc.getObject("FuseRef").Shape.Volume
        # Reuse the blades: undo-free, build a second pattern for the repaired fuse.
        result = run("CAD.PATTERN.CIRCULAR", base="Blade1", count=3, angle=deg(360), axis="Z",
                     name="Blades2")
        check("second blade pattern commits (%s)" % result.message, result.succeeded)

        hub("Hub", 0)
        before = doc.getObject("Hub").Shape.Volume
        result = run("CAD.BOOLEAN.FUSE", base="Hub", tools=["Blades2"], name="Fused", refine=True)
        fused = doc.getObject("Fused")
        check("CAD.BOOLEAN.FUSE with the seam on the blade root commits (%s)" % result.message,
              result.succeeded)
        repairs = [a.payload for a in result.artifacts if a.kind == "boolean_repair"]
        print("     warnings: %s" % result.warnings, flush=True)
        print("     boolean_repair: %s" % repairs, flush=True)
        check("evidence names the seam-shift strategy",
              repairs and repairs[0]["strategy"] == "seam_shift" and repairs[0]["object"] == "Hub")
        check("a warning says the hub was turned and why",
              any("seam of Hub" in w and "turned" in w for w in result.warnings))
        check("the result stays refined and parametric (Part::MultiFuse, Refine=True)",
              fused is not None and fused.TypeId == "Part::MultiFuse" and fused.Refine)
        check("the result is valid with one solid",
              fused is not None and fused.Shape.isValid() and len(fused.Shape.Solids) == 1)
        hubobj = doc.getObject("Hub")
        check("the hub's own geometry is unchanged (volume %.6f -> %.6f)"
              % (before, hubobj.Shape.Volume), abs(hubobj.Shape.Volume - before) < 1e-6)
        check("fused volume %.4f matches the hand-turned reference %.4f"
              % (fused.Shape.Volume, reference_volume),
              abs(fused.Shape.Volume - reference_volume) < 1e-3 * reference_volume)

        # ------------------------------------------------------------ BUG-057
        shape = fused.Shape
        hub_faces = [i for i, f in enumerate(shape.Faces, 1)
                     if type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - 8) < 1e-6]
        check("the fused hub has a cylindrical face (%s)" % hub_faces, len(hub_faces) == 1)
        face = shape.Faces[hub_faces[0] - 1]
        index = {i: e for i, e in enumerate(shape.Edges, 1)}

        def edge_index(edge):
            return next(i for i, e in index.items() if e.isSame(edge))

        seam = [edge_index(e) for e in face.Edges if e.isSeam(face)]
        junction = [edge_index(e) for e in face.Edges
                    if type(e.Curve).__name__ == "BSplineCurve"]
        check("hub face has one seam %s and three B-spline junction edges %s" % (seam, junction),
              len(seam) == 1 and len(junction) == 3)

        # Inspection: every edge has a position, B-spline junctions included.
        data = next(o for o in inspect_document(doc, facade)["objects"] if o["id"] == "Fused")
        edges = {e["reference"]: e for e in data["edges"]}
        missing = [ref for ref, e in edges.items() if "midpoint_mm" not in e]
        check("every edge descriptor carries midpoint_mm (missing: %s)" % missing, not missing)
        mids = [edges[f"Edge{i}"].get("midpoint_mm") for i in junction]
        print("     junction midpoints: %s" % mids, flush=True)
        on_edge = all(index[i].distToShape(Part.Vertex(FoamApp.Vector(*m)))[0] < 1e-4
                      for i, m in zip(junction, mids))
        distinct = len({tuple(round(v, 3) for v in m) for m in mids}) == 3
        check("junction midpoints lie on their edges and tell the three apart",
              on_edge and distinct)
        check("junction descriptors carry start/end points and length",
              all({"start_mm", "end_mm", "length_mm"} <= set(edges[f"Edge{i}"]) for i in junction))

        # A seam picked explicitly is refused by name.
        result = run("CAD.FILLET", base="Fused", edges=seam, radius=mm(0.3), name="SeamFil")
        check("a fillet on the seam edge is refused naming it: %s" % result.message,
              not result.succeeded and f"Edge{seam[0]}" in result.message
              and "seam" in result.message)

        # The benchmark's request: round the hub face's edges (r 0.6).
        result = run("CAD.FILLET", base="Fused", faces=hub_faces, radius=mm(0.6), name="RootFil")
        message = result.message or ""
        print("     face fillet r0.6: %s" % message, flush=True)
        check("hub-face fillet r0.6 still fails (OCCT corner limit) ...", not result.succeeded)
        check("... and the failure names edges and coordinates, not only 'command not done'",
              "Edge" in message.split("command not done", 1)[-1] and "mid (" in message
              or " at (" in message)
        check("... the seam is not part of the selection",
              f"Edge{seam[0]} " not in message and f"Edge{seam[0]}+" not in message
              and f"+Edge{seam[0]} " not in message)

        # The junction edges on their own are the root fillet proper.
        result = run("CAD.FILLET", base="Fused", edges=junction, radius=mm(0.6), name="JunctionFil")
        print("     junction fillet r0.6: %s %s" % (result.status.value, result.message), flush=True)
        fil = doc.getObject("JunctionFil")
        check("the three side junction edges fillet at r0.6 and the result is valid",
              result.succeeded and fil is not None and fil.Shape.isValid())
        if fil is not None:
            # Booleans, not Volume: GProp integration on these B-spline solids
            # scatters by ~2 mm3, more than the fillet adds.
            added, removed = fil.Shape.cut(shape).Volume, shape.cut(fil.Shape).Volume
            check("the concave root fillet only adds material (+%.4f / -%.4f mm3)"
                  % (added, removed), added > 0.1 and removed < 1e-3)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("PROP ROOT BOOLEAN/FILLET: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
