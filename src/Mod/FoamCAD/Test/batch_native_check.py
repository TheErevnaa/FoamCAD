"""Headless native check: CAD.BATCH (SM-01b).

- Three sketches, twelve sketch edits and a loft as one batch build the same
  loft as the same commands run one by one, with one rebuild for the twelve
  edits, one revision and one undo step; undo and redo round-trip it.
- A dependent chain (box -> sketch on its top face found by a FaceQuery ->
  circle -> pad) resolves the face after the box is built.
- A failing last step, and a sketch edit that breaks the loft at the
  rebuild, each leave the exact pre-batch model, head and undo stack, and
  name the failing step.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.agent.codec import FaceQuery, OutputRef  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def square(half):
    pts = [(-half, -half), (half, -half), (half, half), (-half, half)]
    return [dict(geometry="line", start=[mm(a[0]), mm(a[1])], end=[mm(b[0]), mm(b[1])])
            for a, b in zip(pts, pts[1:] + pts[:1])]


SECTIONS = [(0, 10), (15, 7), (30, 9)]  # (z, half width)


def fingerprint(doc):
    def shape(o):
        s = getattr(o, "Shape", None)
        return None if s is None or s.isNull() else (round(s.Volume, 6), len(s.Faces), len(s.Edges))
    return sorted((o.Name, o.TypeId, shape(o), tuple(o.State)) for o in doc.Objects)


def session(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.AGENT, Source.API, facade.head, uuid4().hex, params))

    return doc, graph, facade, run


def summary(result):
    found = [a.payload for a in result.artifacts if a.kind == "batch"]
    return found[-1] if found else {}


def loft_volume(doc, name):
    obj = doc.getObject(name)
    return obj.Shape.Volume if obj is not None else None


def sequential():
    doc, graph, facade, run = session("BatchSequential")
    started = time.perf_counter()
    names = []
    for i, (z, half) in enumerate(SECTIONS):
        names.append(run("CAD.SKETCH.CREATE", name=f"Sec{i}", plane="XY",
                         position=[mm(0), mm(0), mm(z)]).created[0].identifier)
    for name, (_, half) in zip(names, SECTIONS):
        for item in square(half):
            assert run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, **item).succeeded
    loft = run("CAD.LOFT", sections=names, solid=True, name="Body")
    seconds = time.perf_counter() - started
    return doc, loft.created[0].identifier, seconds, len(graph.history()) if hasattr(graph, "history") else None


def main():
    seq_doc, seq_loft, seq_s, _ = sequential()
    doc, graph, facade, run = session("BatchNative")
    try:
        # --- independent sketch edits feeding a loft -------------------------
        steps = [{"id": f"sk{i}", "operation": "CAD.SKETCH.CREATE",
                  "params": {"name": f"Sec{i}", "plane": "XY", "position": [mm(0), mm(0), mm(z)]}}
                 for i, (z, _) in enumerate(SECTIONS)]
        for i, (_, half) in enumerate(SECTIONS):
            steps += [{"id": f"sk{i}e{k}", "operation": "CAD.SKETCH.GEOMETRY.CREATE",
                       "params": {"sketch": OutputRef(f"sk{i}"), **item}}
                      for k, item in enumerate(square(half))]
        steps.append({"id": "loft", "operation": "CAD.LOFT",
                      "params": {"sections": [OutputRef(f"sk{i}") for i in range(len(SECTIONS))],
                                 "solid": True, "name": "Body"}})
        head, undo, before = graph.head, doc.UndoCount, fingerprint(doc)
        started = time.perf_counter()
        result = run("CAD.BATCH", steps=steps)
        batch_s = time.perf_counter() - started
        s = summary(result)
        check("the loft batch succeeds (%s)" % (result.message or result.status.value), result.succeeded)
        check("all %d steps done" % len(steps),
              [x["status"] for x in s.get("steps", [])] == ["done"] * len(steps))
        check("twelve sketch edits deferred into one rebuild (barriers=%s, deferred=%s)"
              % (s.get("barriers"), s.get("deferred_edits")),
              s.get("barriers") == 1 and s.get("deferred_edits") == 12)
        loft = next((x["created"][0] for x in s.get("steps", []) if x["step"] == "loft"), None)
        v_batch, v_seq = loft_volume(doc, loft), loft_volume(seq_doc, seq_loft)
        check("the batch loft equals the sequential loft (%.6f vs %.6f)" % (v_batch or -1, v_seq or -1),
              v_batch and v_seq and abs(v_batch - v_seq) < 1e-6)
        check("one revision: the new head's parent is the old head",
              graph.get(graph.head).parent == head)
        check("one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
        print("  timing: sequential %.3f s (16 commands), batch %.3f s (1 command); timings %s"
              % (seq_s, batch_s, {k: round(v, 4) for k, v in result.timings.items()}), flush=True)
        after = fingerprint(doc)
        doc.undo()
        check("undo restores the pre-batch model", fingerprint(doc) == before)
        doc.redo()
        doc.recompute()
        check("redo restores the batch result", fingerprint(doc) == after)

        # --- a sketch edit that breaks the loft at the rebuild ----------------
        head, undo, before = graph.head, doc.UndoCount, fingerprint(doc)
        sketch1 = next(x["created"][0] for x in s["steps"] if x["step"] == "sk1")
        broken = run("CAD.BATCH", steps=[
            {"id": "open", "operation": "CAD.SKETCH.GEOMETRY.DELETE", "params": {"sketch": sketch1, "geometry": [0]}},
        ])
        check("a deferred edit that breaks the loft is rolled back (%s)" % broken.message,
              not broken.succeeded and "'open'" in broken.message)
        check("model, head and undo stack unchanged after the rebuild failure",
              fingerprint(doc) == before and graph.head == head and doc.UndoCount == undo)
        if fingerprint(doc) != before or doc.UndoCount != undo:
            print("  diff: %s / %s; undo %d vs %d" % (sorted(set(fingerprint(doc)) - set(before)),
                  sorted(set(before) - set(fingerprint(doc))), doc.UndoCount, undo), flush=True)

        # --- failure of the final child --------------------------------------
        failing = run("CAD.BATCH", steps=[
            {"id": "box", "operation": "CAD.PRIMITIVE.CREATE",
             "params": {"kind": "box", "name": "Extra", "length": mm(4), "width": mm(4), "height": mm(4)}},
            {"id": "round", "operation": "CAD.FILLET",
             "params": {"base": OutputRef("box"), "edges": [1], "radius": mm(50)}},
        ])
        check("a failing last step rolls the batch back (%s)" % failing.message,
              not failing.succeeded and "step 'round' (CAD.FILLET)" in failing.message)
        check("the box from step 1 is gone; model, head and undo stack unchanged",
              fingerprint(doc) == before and graph.head == head and doc.UndoCount == undo)
        statuses = [x["status"] for x in summary(failing).get("steps", [])]
        check("the receipt shows step 1 done and step 2 failed (%s)" % statuses, statuses == ["done", "failed"])

        # --- a dependent chain through a FaceQuery ---------------------------
        chain = run("CAD.BATCH", steps=[
            {"id": "box", "operation": "CAD.PRIMITIVE.CREATE",
             "params": {"kind": "box", "name": "Plate", "length": mm(40), "width": mm(40), "height": mm(5),
                        "position": [mm(100), mm(0), mm(0)]}},
            {"id": "top", "operation": "CAD.SKETCH.CREATE",
             "params": {"name": "OnTop", "support": OutputRef("box"),
                        "support_face": FaceQuery(OutputRef("box"), {"type": "face", "normal": "+z"}, "index")}},
            {"id": "circle", "operation": "CAD.SKETCH.GEOMETRY.CREATE",
             "params": {"sketch": OutputRef("top"), "geometry": "circle",
                        "center": [mm(20), mm(20)], "radius": mm(5)}},
            {"id": "boss", "operation": "CAD.PAD",
             "params": {"profile": OutputRef("top"), "length": mm(3), "name": "Boss",
                        "body": False}},  # BUG-3023: the boss alone, not a Body adopting the plate
        ])
        check("the FaceQuery chain succeeds (%s)" % (chain.message or chain.status.value), chain.succeeded)
        steps_done = summary(chain).get("steps", [])
        boss = next((x["created"][0] for x in steps_done if x["step"] == "boss" and x["created"]), None)
        obj = doc.getObject(boss) if boss else None
        expected = 3.14159265 * 25 * 3
        check("the pad sits on the plate's top face (z max %.3f, volume %.3f vs %.3f)"
              % (obj.Shape.BoundBox.ZMax if obj else -1, obj.Shape.Volume if obj else -1, expected),
              obj is not None and abs(obj.Shape.BoundBox.ZMax - 8.0) < 1e-6
              and abs(obj.Shape.Volume - expected) < 0.05 * expected)
    finally:
        FoamApp.closeDocument(doc.Name)
        FoamApp.closeDocument(seq_doc.Name)

    print("CAD.BATCH NATIVE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
