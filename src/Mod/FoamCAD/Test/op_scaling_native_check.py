"""Headless native check (BUG-074): a cheap op must not slow down as the model grows.

The quadcopter bodywork build went from ~0.1 s per op in a small document to
9-11 s per op once it held large lofted and shelled solids. The Facade itself
stays flat; the time was the history observer's snapshot, which every governed
command takes on its way out of `suspend` (GUI commands and live agent steps
alike) and which exported every shape in the document to BREP text each time.

This builds a document with several large lofted + shelled solids and times a
one-line sketch edit, run the way the GUI runs it (inside the history
observer's `suspend`), before and after the big geometry exists. It also
checks the memoised snapshot still sees what the uncached one saw: the same
digests, a native move, and a native rebuild.
"""

from __future__ import annotations

import hashlib
import math
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

import Gui.history_observer as history  # noqa: E402
from Gui.history_observer import HistoryObserver, snapshot  # noqa: E402
from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.observer import diff  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0

LOFTS = 8          # large solids
SECTIONS = 4       # loft sections per solid
SIDES = 24         # line segments per section
SAMPLES = 7        # cheap ops timed at each end


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def main():
    doc = FoamApp.newDocument("OpScaling")
    try:
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        observer = HistoryObserver(lambda _document: facade)
        observer.state(doc)
        counter = [0]
        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

        def run(operation, **params):
            counter[0] += 1
            result = facade.execute(Command(
                command_id=operation, actor=Actor.USER, source=Source.API,
                expected_revision=graph.head,
                idempotency_key=f"scaling-{counter[0]}", params=params))
            assert result.succeeded, f"{operation}: {result.status.value}: {result.message}"
            return result

        def governed(operation, **params):
            """One op the way a GUI command or live agent step runs it; seconds."""
            start = time.perf_counter()
            with observer.suspend(doc):
                run(operation, **params)
            return time.perf_counter() - start

        def cheap_ops(sketch, x):
            run("CAD.SKETCH.CREATE", name=sketch, plane="XY", position=[mm(x), mm(0), mm(0)])
            return [governed("CAD.SKETCH.GEOMETRY.CREATE", sketch=sketch, geometry="line",
                             start=[mm(0), mm(i)], end=[mm(5), mm(i)])
                    for i in range(SAMPLES)]

        def section(name, x, z, radius):
            run("CAD.SKETCH.CREATE", name=name, plane="XY", position=[mm(x), mm(0), mm(z)])
            points = [(radius * math.cos(2 * math.pi * i / SIDES)
                       * (1 + 0.3 * math.sin(6 * math.pi * i / SIDES)),
                       0.6 * radius * math.sin(2 * math.pi * i / SIDES)) for i in range(SIDES)]
            for a, b in zip(points, points[1:] + points[:1]):
                run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line",
                    start=[mm(a[0]), mm(a[1])], end=[mm(b[0]), mm(b[1])])
            return name

        early = cheap_ops("EarlySk", -400)
        for k in range(LOFTS):
            sections = [section(f"L{k}S{j}", 150 * k, 40 * j, 30 + 5 * j)
                        for j in range(SECTIONS)]
            run("CAD.LOFT", sections=sections, solid=True, name=f"Loft{k}")
            top = len(doc.getObject(f"Loft{k}").Shape.Faces)
            run("CAD.SHELL", base=f"Loft{k}", faces=[top], thickness=mm(1.5), name=f"Shell{k}")
        faces = sum(len(doc.getObject(f"Shell{k}").Shape.Faces) for k in range(LOFTS))
        print(f"model: {counter[0]} ops, {len(doc.Objects)} objects, "
              f"{LOFTS} shelled lofts with {faces} faces", flush=True)

        late = cheap_ops("LateSk", -600)
        e, l = statistics.median(early), statistics.median(late)
        print(f"cheap op (sketch line, governed): early median {e * 1000:.1f} ms, "
              f"late median {l * 1000:.1f} ms, ratio {l / e:.1f}x", flush=True)

        # The uncached cost the old snapshot paid on every command.
        start = time.perf_counter()
        for obj in doc.Objects:
            shape = getattr(obj, "Shape", None)
            if shape is not None and not shape.isNull():
                shape.exportBrepToString()
        full = time.perf_counter() - start
        start = time.perf_counter()
        snapshot(doc)
        memo = time.perf_counter() - start
        print(f"whole-model BREP export {full * 1000:.1f} ms; memoised snapshot "
              f"{memo * 1000:.1f} ms", flush=True)

        check("the late cheap op stays within 3x the early one (+50 ms timer allowance): "
              f"{l * 1000:.1f} ms vs {e * 1000:.1f} ms", l <= 3 * e + 0.05)
        check(f"the late cheap op is under 1 s ({l:.3f} s)", l < 1.0)

        # The memo must see exactly what the uncached snapshot saw.
        taken = snapshot(doc)
        shell = doc.getObject("Shell0")
        digest = hashlib.sha256(shell.Shape.exportBrepToString().encode("utf-8")).hexdigest()
        check("a memoised shape digest equals the digest of its BREP text",
              taken.objects["Shell0"].shape_hash == digest)

        before = len(facade.journal)
        observer.reconcile(doc, "idle")
        check("no native change: reconcile records nothing", len(facade.journal) == before)

        moved = FoamApp.Placement(shell.Placement)
        moved.Base = moved.Base + FoamApp.Vector(0, 0, 7)
        shell.Placement = moved
        doc.recompute()
        changes = observer.reconcile(doc, "native move")
        check("a native move is still detected (%d change(s))" % len(changes),
              any(c.object_name == "Shell0" for c in changes) and len(facade.journal) == before + 1)

        old_value = snapshot(doc).objects["Shell1"].shape_hash
        old_shape = doc.getObject("Shell1").Shape.copy()
        doc.getObject("Shell1").Value = 2.5  # Part::Thickness wall; a rebuilt shape
        doc.recompute()
        changes = observer.reconcile(doc, "native rebuild")
        check("a native rebuild is still detected (%d change(s))" % len(changes),
              any(c.object_name == "Shell1" for c in changes) and len(facade.journal) == before + 2)
        # W7-X35: a rebuild that changes the topology gets a new token instead of the export; one that keeps it is
        # exported again. Either way the old value is not reused.
        rebuilt = doc.getObject("Shell1").Shape
        value = snapshot(doc).objects["Shell1"].shape_hash
        expected = (value.startswith(history._COLD_PREFIX) if history._other_topology(old_shape, rebuilt)
                    else value == hashlib.sha256(rebuilt.exportBrepToString().encode("utf-8")).hexdigest())
        check("a rebuilt shape's digest is read again, not reused", value != old_value and expected)
        memoised = snapshot(doc)
        history._BREPS.clear()
        # BUG-1655: an uncached (cold) baseline carries tokens, not digests, so it is compared with the next
        # snapshot of the same cache and with the memoised one by object set; a rebuild still reads as a change above.
        cold = snapshot(doc)
        check("a cold baseline names the same objects as the memoised snapshot",
              sorted(cold.objects) == sorted(memoised.objects))
        check("the next snapshot agrees with the cold baseline on every object",
              not diff(cold, snapshot(doc)))
    finally:
        FoamApp.closeDocument(doc.Name)
    print("OP SCALING: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
