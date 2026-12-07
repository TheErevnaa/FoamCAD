# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless check of the facade dispatch fixes (A4 infra-dispatch, parity completion 2026-10-20).

  BUG-572  Facade.execute on a closed document returns a refusal naming the cause, no exception
  BUG-543  CAD.ANALYZE.CONTINUITY is read-only (no revision, no undo entry), stored or not
  BUG-652  document_signatures carries each face's bbox, equal to the face's own bounding box
           (a reconcile re-sign no longer overwrites the bbox attached when a region was named)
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
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.dispatch import document_signatures  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""),
          flush=True)


def make():
    doc = FoamApp.newDocument("Infra_%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    box = doc.addObject("Part::Box", "Box")
    box.Length, box.Width, box.Height = 20, 10, 5
    doc.recompute()
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)
    return doc, facade


def run(facade, op, **params):
    return facade.execute(Command(op, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def main():
    # BUG-543
    doc, facade = make()
    head, undo = facade.head, doc.UndoCount
    r = run(facade, "CAD.ANALYZE.CONTINUITY", target="Box", store=False)
    check("continuity store=false succeeds", r.succeeded, r.message[:120])
    check("continuity store=false leaves the head alone", facade.head == head)
    check("continuity store=false adds no undo entry", doc.UndoCount == undo,
          "%s -> %s" % (undo, doc.UndoCount))
    r = run(facade, "CAD.ANALYZE.CONTINUITY", target="Box")
    check("continuity with the default store succeeds", r.succeeded, r.message[:120])
    check("continuity with the default store leaves the head alone", facade.head == head)
    check("the report was stored on the document", bool(getattr(doc, "FoamCADQualityReports", "")))

    # BUG-652
    sigs = document_signatures(doc)
    check("signatures exist for the box", bool(sigs) and len(sigs) == 6, "n=%s" % (len(sigs or {})))
    box = doc.getObject("Box")
    ok = True
    for key, sig in (sigs or {}).items():
        sub = key.rsplit(".", 1)[1]
        bb = box.Shape.getElement(sub).BoundBox
        want = (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)
        ok = ok and sig.bbox is not None and all(abs(a - b) < 1e-6 for a, b in zip(sig.bbox, want))
    check("every re-signed face carries its bbox", ok)
    FoamApp.closeDocument(doc.Name)

    # BUG-572
    doc, facade = make()
    FoamApp.closeDocument(doc.Name)
    try:
        r = run(facade, "CAD.ANALYZE.CONTINUITY", target="Box")
        check("execute on a closed document does not succeed", not r.succeeded)
        check("the refusal says the document was closed",
              "closed" in r.message.lower() and "reopen" in r.recovery.guidance.lower(), r.message[:140])
    except Exception as exc:  # noqa: BLE001
        check("execute on a closed document returns a refusal instead of raising", False,
              "%s: %s" % (type(exc).__name__, str(exc)[:140]))

    print("infra_dispatch_native_check: %d pass / %d fail" % (passed, failed))
    return 1 if failed else 0


if __name__ in ("__main__", "infra_dispatch_native_check"):
    code = main()
    if code:
        sys.exit(code)
