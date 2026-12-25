"""Headless native check: replacing every loft section rebuilds the loft once (BUG-083).

A propeller blade lofted over eight sections took 30-60 s per
CAD.SKETCH.GEOMETRY.REPLACE in the full quadcopter: each section edit rebuilt
the loft and everything downstream, and the loft in between mixed a two-edge
B-spline section with 33-edge ones, which OCC lofts slowly. This check builds
an eight-section loft with a boolean downstream and compares:

- per section: eight REPLACE commands, eight loft rebuilds, and the mixed
  topology warning while the sections disagree;
- batch: one REPLACE with ``replacements`` -- one loft rebuild, one revision;
- Hold Rebuild (the GUI route; `Gui/commands_rebuild.py` sets the same
  ``RecomputesFrozen`` flag): eight native sketch edits, each sketch
  recomputed alone, then one release rebuild -- one loft rebuild.
"""

from __future__ import annotations

import math
import sys
import time
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
SECTIONS = 8
EDGES = 33


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


class Counter:
    def __init__(self):
        self.counts = {}

    def slotRecomputedObject(self, obj):  # noqa: N802 - FoamCAD API
        self.counts[obj.Name] = self.counts.get(obj.Name, 0) + 1


def mm(v):
    return Quantity(float(v), "mm")


def polygon(chord):
    """A 33-edge closed polygon, like the original biarc sections."""
    pts = [(chord * 0.5 * math.cos(2 * math.pi * k / EDGES), chord * 0.12 * math.sin(2 * math.pi * k / EDGES))
           for k in range(EDGES)]
    return [dict(geometry="line", start=[mm(a[0]), mm(a[1])], end=[mm(b[0]), mm(b[1])])
            for a, b in zip(pts, pts[1:] + pts[:1])]


def lens(chord):
    """Two edges: an upper B-spline and a flat lower line."""
    h = chord * 0.5
    return [dict(geometry="bspline", points=[[mm(-h), mm(0)], [mm(0), mm(chord * 0.12)], [mm(h), mm(0)]]),
            dict(geometry="line", start=[mm(h), mm(0)], end=[mm(-h), mm(0)])]


def build(name):
    doc = FoamApp.newDocument(name)
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    sketches = []
    for i in range(SECTIONS):
        result = run("CAD.SKETCH.CREATE", name=f"Sec{i}", plane="XY", position=[mm(0), mm(0), mm(10 * i)])
        sketch = result.created[0].identifier
        for item in polygon(30 - i):
            run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sketch, **item)
        sketches.append(sketch)
    loft = run("CAD.LOFT", sections=sketches, solid=True, name="Blade")
    if not loft.succeeded:
        raise RuntimeError(loft.message)
    loft = doc.getObject(loft.created[0].identifier)
    hub = doc.addObject("Part::Cylinder", "Hub")
    hub.Radius, hub.Height = 4, 80
    fused = doc.addObject("Part::MultiFuse", "BladeHub")
    fused.Shapes = [loft, hub]
    doc.recompute()
    return doc, graph, run, sketches, loft, fused


def main():
    timings = {}
    # Per section.
    doc, graph, run, sketches, loft, fused = build("PerSection")
    try:
        counter = Counter()
        FoamApp.addDocumentObserver(counter)
        start, warned = time.perf_counter(), []
        try:
            for i, sketch in enumerate(sketches):
                result = run("CAD.SKETCH.GEOMETRY.REPLACE", sketch=sketch, geometry=list(range(EDGES)),
                             items=lens(30 - i))
                check(f"per-section replace {sketch} commits ({result.message or 'ok'})", result.succeeded)
                warned.append(any("different edge counts" in w for w in result.warnings))
        finally:
            FoamApp.removeDocumentObserver(counter)
        timings["per_section"] = time.perf_counter() - start
        check("per section: the loft rebuilt once per section (%s)" % counter.counts.get(loft.Name),
              counter.counts.get(loft.Name) == SECTIONS)
        check("per section: every replace but the last warns about mixed section topology (%s)" % warned,
              warned == [True] * (SECTIONS - 1) + [False])
    finally:
        FoamApp.closeDocument(doc.Name)

    # Batch.
    doc, graph, run, sketches, loft, fused = build("Batch")
    try:
        head = graph.head
        counter = Counter()
        FoamApp.addDocumentObserver(counter)
        start = time.perf_counter()
        try:
            result = run("CAD.SKETCH.GEOMETRY.REPLACE", replacements=[
                dict(sketch=sketch, geometry=list(range(EDGES)), items=lens(30 - i))
                for i, sketch in enumerate(sketches)])
        finally:
            FoamApp.removeDocumentObserver(counter)
        timings["batch"] = time.perf_counter() - start
        check("batch replace commits (%s)" % (result.message or "ok"), result.succeeded)
        check("batch: the loft rebuilt once (%s)" % counter.counts.get(loft.Name),
              counter.counts.get(loft.Name) == 1)
        check("batch: one revision", graph.get(graph.head).parent == head)
        check("batch: no mixed topology warning (%s)" % result.warnings,
              not any("different edge counts" in w for w in result.warnings))
        check("batch: every section has two edges",
              all(len(doc.getObject(s).Shape.Edges) == 2 for s in sketches))
        check("batch: loft and fuse are valid solids",
              loft.Shape.isValid() and len(fused.Shape.Solids) == 1)
    finally:
        FoamApp.closeDocument(doc.Name)

    # SM-04: a batch whose one entry breaks the loft rolls back with a finding
    # naming the broken object, its chain from the edited sketch and the entry.
    doc, graph, run, sketches, loft, fused = build("BatchBroken")
    try:
        head = graph.head
        open_wire = [dict(geometry="line", start=[mm(-5), mm(0)], end=[mm(5), mm(0)])]
        result = run("CAD.SKETCH.GEOMETRY.REPLACE", replacements=[
            dict(sketch=sketch, geometry=list(range(EDGES)), items=open_wire if i == 3 else lens(30 - i))
            for i, sketch in enumerate(sketches)])
        check("broken batch rolls back (%s)" % result.status.value, not result.succeeded and graph.head == head)
        found = [f for a in result.artifacts if a.kind == "rollback_diagnostics" for f in a.payload["findings"]]
        print("  findings: %s" % found, flush=True)
        check("broken batch: a finding names the loft or its dependent",
              any(f["object"] in (loft.Name, fused.Name) for f in found))
        check("broken batch: the loft finding's chain starts at an edited sketch",
              any(f["object"] != sketches[0] for f in found)
              and all(f["chain"] and f["chain"][0] in sketches for f in found if f["object"] != sketches[0]))
        check("broken batch: every entry the loft depends on is listed as a batch child",
              any(f["object"] == loft.Name for f in found)
              and all(f["batch_children"] == list(range(SECTIONS)) for f in found if f["object"] == loft.Name))
        check("broken batch: the document is back to eight 33-edge sections",
              all(len(doc.getObject(s).Shape.Edges) == EDGES for s in sketches))
    finally:
        FoamApp.closeDocument(doc.Name)

    # Hold Rebuild (the GUI route), App side.
    doc, graph, run, sketches, loft, fused = build("Held")
    try:
        counter = Counter()
        FoamApp.addDocumentObserver(counter)
        start = time.perf_counter()
        try:
            doc.RecomputesFrozen = True
            for i, sketch in enumerate(sketches):
                sk = doc.getObject(sketch)
                sk.delGeometries(list(range(EDGES)))
                sk.addGeometry([Part.LineSegment(FoamApp.Vector(-5, 0, 0), FoamApp.Vector(5, 0, 0)),
                                Part.ArcOfCircle(FoamApp.Vector(5, 0, 0), FoamApp.Vector(0, 2, 0),
                                                 FoamApp.Vector(-5, 0, 0))], False)
                doc.recompute()  # what closing a Sketcher edit runs: skipped while held
                sk.recompute()  # what Hold Rebuild's sketch-close observer runs
            held = counter.counts.get(loft.Name, 0)
            doc.RecomputesFrozen = False
            doc.recompute()
        finally:
            doc.RecomputesFrozen = False
            FoamApp.removeDocumentObserver(counter)
        timings["held"] = time.perf_counter() - start
        check("held: no loft rebuild while held (%s)" % held, held == 0)
        check("held: the release rebuilt the loft once (%s)" % counter.counts.get(loft.Name),
              counter.counts.get(loft.Name) == 1)
        check("held: loft valid after the release", loft.Shape.isValid() and "Invalid" not in loft.State)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("timings: " + ", ".join(f"{k} {v:.2f}s" for k, v in timings.items()), flush=True)
    print("LOFT SECTION BATCH REPLACE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
