"""Headless native check: preview_only metrics (SM-50).

``mode=preview_only`` on an admitted in-document operation runs the command
on a disposable clone and returns a ``preview_metrics`` artifact. The check
confirms:

- a positive preview reports validity, tight and loose bounds, volume, area
  and cost, and the source document, revision head and undo stack are
  unchanged;
- a preview of an edit that would fail reports the failure and its rollback
  findings, still without touching the source;
- committing with the preview's parent revision succeeds when nothing changed
  in between and is refused when the model moved on;
- an operation outside the admission list stays a bare CANCELLED.
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, ExecutionMode, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic.ids import SemanticId  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def fingerprint(doc):
    return sorted((o.Name, round(o.Shape.Volume, 6) if hasattr(o, "Shape") and not o.Shape.isNull() else None,
                   len(o.Shape.Edges) if hasattr(o, "Shape") and not o.Shape.isNull() else None)
                  for o in doc.Objects)


def main():
    doc = FoamApp.newDocument("PreviewMetrics")
    doc.UndoMode = 1
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, mode=ExecutionMode.EXECUTE, expected=None, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API,
                                      SemanticId.parse(expected) if expected else facade.head,
                                      uuid4().hex, params, mode=mode))

    def metrics(result):
        found = [a.payload for a in result.artifacts if a.kind == "preview_metrics"]
        return found[0] if found else None

    try:
        box = run("CAD.PRIMITIVE.CREATE", kind="box", name="Base",
                  length=mm(20), width=mm(10), height=mm(5)).created[0].identifier
        head, before, undo = graph.head, fingerprint(doc), doc.UndoCount

        # Positive preview.
        result = run("CAD.FILLET", mode=ExecutionMode.PREVIEW_ONLY, base=box, edges=[1], radius=mm(1))
        m = metrics(result)
        print("  metrics: %s" % m, flush=True)
        check("a positive preview is CANCELLED with metrics (%s)" % result.message,
              result.status.value == "CANCELLED" and m is not None and m["would_succeed"])
        obj = m["objects"][0] if m and m["objects"] else {}
        check("the created object is valid with one solid", obj.get("valid") and obj.get("solids") == 1)
        check("volume is below the box (%s)" % obj.get("volume"), obj.get("volume") and obj["volume"] < 1000.0)
        check("tight and loose bounds are reported",
              obj.get("bounds_tight") and obj.get("bounds_loose") and len(obj["bounds_tight"]) == 6)
        check("tight bounds lie inside loose bounds",
              obj.get("bounds_tight") and all(t >= l - 1e-6 for t, l in zip(obj["bounds_tight"][:3], obj["bounds_loose"][:3]))
              and all(t <= l + 1e-6 for t, l in zip(obj["bounds_tight"][3:], obj["bounds_loose"][3:])))
        check("area and preview cost are reported", obj.get("area", 0) > 0 and m["preview_s"] > 0)
        dev = obj.get("deviation") or {}
        check("deviation from the base is bidirectional and about the 1 mm fillet (%s)" % dev,
              dev.get("against") == box and dev.get("evidence") == "bidirectional"
              and 0.1 < dev.get("max_mm", 0) < 1.0)
        check("continuity readings are listed (none for a fillet)", m.get("continuity") == [])
        check("parent_revision is the current head", m["parent_revision"] == str(head))
        check("source unchanged: objects, head, undo",
              fingerprint(doc) == before and graph.head == head and doc.UndoCount == undo)
        check("no preview document is left open",
              not [n for n in FoamApp.listDocuments() if n.startswith("FoamCADPreview")])

        # Failing preview.
        result = run("CAD.FILLET", mode=ExecutionMode.PREVIEW_ONLY, base=box, edges=[1], radius=mm(50))
        m = metrics(result)
        check("a failing preview reports would_succeed False (%s)" % (m and m["message"]),
              result.status.value == "CANCELLED" and m is not None and not m["would_succeed"])
        check("source unchanged after a failing preview",
              fingerprint(doc) == before and graph.head == head and doc.UndoCount == undo)

        # Preview then commit, nothing in between.
        result = run("CAD.FILLET", mode=ExecutionMode.PREVIEW_ONLY, base=box, edges=[1], radius=mm(1))
        preview = metrics(result)
        check("a repeated preview is measured again (%s)" % result.message, preview is not None)
        committed = run("CAD.FILLET", expected=preview["parent_revision"], base=box, edges=[1], radius=mm(1))
        check("commit at the preview's parent revision succeeds (%s)" % (committed.message or "ok"),
              committed.succeeded)
        made = doc.getObject(committed.created[0].identifier) if committed.succeeded else None
        check("the committed volume matches the preview (%.4f vs %.4f)"
              % (made.Shape.Volume if made else -1, preview["objects"][0]["volume"]),
              made is not None and abs(made.Shape.Volume - preview["objects"][0]["volume"]) < 1e-6)

        # Preview, an intervening edit, then a stale commit.
        preview = metrics(run("CAD.PRIMITIVE.CREATE", mode=ExecutionMode.PREVIEW_ONLY, kind="box", name="Late",
                              length=mm(1), width=mm(1), height=mm(1)))
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Between", length=mm(2), width=mm(2), height=mm(2))
        stale = run("CAD.PRIMITIVE.CREATE", expected=preview["parent_revision"], kind="box", name="Late",
                    length=mm(1), width=mm(1), height=mm(1))
        check("a commit at a stale parent revision is refused (%s)" % stale.message, not stale.succeeded)

        # A batch is measured whole and matches its commit.
        children = [{"id": "a", "operation": "CAD.PRIMITIVE.CREATE",
                     "params": {"kind": "box", "name": "BatchA", "length": mm(4), "width": mm(4), "height": mm(4)}},
                    {"id": "b", "operation": "CAD.PRIMITIVE.CREATE",
                     "params": {"kind": "box", "name": "BatchB", "length": mm(2), "width": mm(2), "height": mm(8)}},
                    {"id": "u", "operation": "CAD.BOOLEAN.FUSE",
                     "params": {"base": "BatchA", "tool": "BatchB", "name": "BatchU"}}]
        before, undo = fingerprint(doc), doc.UndoCount
        result = run("CAD.BATCH", mode=ExecutionMode.PREVIEW_ONLY, steps=children)
        m = metrics(result)
        fused = next((o for o in (m or {}).get("objects", []) if o["object"] == "BatchU"), {})
        check("a batch preview is measured whole (%s)" % (m and [o["object"] for o in m["objects"]]),
              m is not None and m["would_succeed"] and fused.get("valid") and fused.get("solids") == 1)
        check("source unchanged after a batch preview", fingerprint(doc) == before and doc.UndoCount == undo)
        committed = run("CAD.BATCH", expected=m["parent_revision"] if m else None, steps=children)
        made = doc.getObject("BatchU") if committed.succeeded else None
        check("the committed batch matches its preview (%s vs %s)"
              % (made and made.Shape.Volume, fused.get("volume")),
              made is not None and abs(made.Shape.Volume - fused.get("volume", -1)) < 1e-6)

        # Outside the admission list.
        result = run("CAD.MEASURE", mode=ExecutionMode.PREVIEW_ONLY, target=box)
        check("an unadmitted op stays a bare CANCELLED (%s)" % result.message,
              result.status.value == "CANCELLED" and metrics(result) is None)
    finally:
        FoamApp.closeDocument(doc.Name)

    print("PREVIEW METRICS: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
