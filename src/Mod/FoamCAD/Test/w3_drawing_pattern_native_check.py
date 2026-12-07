# SPDX-License-Identifier: LGPL-2.1-or-later
"""N9-18a / PLAN-015 W3: a drawing dimension on one member of a repeated pattern (C3-identity peers), headless.

Fixture: a raw Part::Feature plate 150 x 50 x 10 with two through holes (diameter 10) at x = 40 and x = 110, so a
hole circle has an exact look-alike. The dimension measures the x = 110 hole. Expected numbers are the fixture's own.

* the hole is removed (only the x = 40 hole is left): the dimension must be marked dangling or under review and must
  NOT be re-attached to the surviving look-alike (the BUG-1600 failure, drawing side);
* the whole part moves +20 in x (pattern intact): the dimension follows its hole (ok, still 10, on the moved hole);
* the pitch changes (second hole at x = 130): the pattern changed, so the dimension is blocked (review), not followed;
* save + reopen keeps the repeat pattern, so the same removal is blocked after reopen.

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

WORK = Path(tempfile.mkdtemp(prefix="foamcad_w3_pattern_"))
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def plate(holes, shift=0.0):
    solid = Part.makeBox(150, 50, 10)
    for x in holes:
        solid = solid.cut(Part.makeCylinder(5, 10, FoamApp.Vector(x, 25, 0)))
    solid.translate(FoamApp.Vector(shift, 0, 0))
    return solid


def hole_edge(obj, x):
    """Name of the top circle (z = 10) of the hole centred at x (searched by geometry)."""
    for index, e in enumerate(obj.Shape.Edges, start=1):
        if type(e.Curve).__name__ != "Circle":
            continue
        c = e.Curve.Center
        if abs(c.x - x) < 1e-6 and abs(c.z - 10) < 1e-6:
            return "Edge%d" % index
    return None


def run(facade, operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def main():
    import os
    if os.environ.get("W3_RED"):  # red run: forget the repeat pattern, as before the C3-identity wiring
        from foamcad.drawing import model as _m
        _orig = _m.ends_json
        _m.ends_json = lambda *a, peers=None, **k: _orig(*a, **k)
        print("RED RUN: ends_json drops the peers", flush=True)
    doc = FoamApp.newDocument("Pat%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    raw = doc.addObject("Part::Feature", "Raw")
    raw.Shape = plate((40, 110))
    doc.recompute()
    run(facade, "DRAWING.NEW_SHEET", name="Sheet")
    run(facade, "DRAWING.VIEW.BASE", sheet="Sheet", source="Raw", direction="top", name="Top")
    e = hole_edge(raw, 110)
    check("fixture: the x=110 hole circle is found by geometry", e is not None, str(e))
    r = run(facade, "DRAWING.DIMENSION", view="Top", edge="Raw." + e, kind="diameter", name="D")
    check("dimension created", r.succeeded, (r.message or "")[:200])
    dim = doc.getObject("D")
    check("dimension reads 10", abs(dim.getRawValue() - 10.0) < 1e-6, str(dim.getRawValue()))
    check("the repeat pattern is remembered (one look-alike hole circle each side)", '"pe"' in dim.FcEnds, dim.FcEnds[:160])

    path = WORK / "pattern.FCStd"
    doc.saveAs(str(path))

    # pattern intact, part moved: followed
    raw.Shape = plate((40, 110), shift=20.0)
    doc.recompute()
    check("part translated with its pattern: the dimension follows (ok, 10)",
          dim.FcStatus == "ok" and abs(dim.getRawValue() - 10.0) < 1e-6, "%s %s" % (dim.FcStatus, dim.FcReason))

    # the member is removed: blocked, never re-attached to the sibling
    raw.Shape = plate((40,))
    doc.recompute()
    sibling = hole_edge(raw, 40)
    check("hole removed: the dimension is NOT ok (dangling or review)", dim.FcStatus in ("dangling", "review"),
          "%s %s" % (dim.FcStatus, dim.FcReason))
    check("hole removed: it is not re-attached to the surviving look-alike hole",
          dim.FcStatus != "ok" and not any(sub == sibling for _o, subs in dim.References3D for sub in subs),
          str(dim.References3D))
    check("hole removed: the reason is stated", bool(dim.FcReason), dim.FcReason)

    # reopen keeps the pattern
    FoamApp.closeDocument(doc.Name)
    doc2 = FoamApp.openDocument(str(path))
    raw2, dim2 = doc2.getObject("Raw"), doc2.getObject("D")
    check("reopened: the pattern is still recorded", '"pe"' in dim2.FcEnds)
    raw2.Shape = plate((40, 130))
    doc2.recompute()
    check("pitch changed (x=110 -> 130, from the saved state): not silently followed", dim2.FcStatus in ("review", "dangling"),
          "%s %s" % (dim2.FcStatus, dim2.FcReason))
    raw2.Shape = plate((40, 110))
    doc2.recompute()
    check("original geometry restores the dimension", dim2.FcStatus == "ok", "%s %s" % (dim2.FcStatus, dim2.FcReason))
    raw2.Shape = plate((40,))
    doc2.recompute()
    check("reopened: the same removal is blocked", dim2.FcStatus in ("dangling", "review"),
          "%s %s" % (dim2.FcStatus, dim2.FcReason))
    FoamApp.closeDocument(doc2.Name)


try:
    main()
except Exception as exc:  # a crash is a failure, not a silent skip
    import traceback
    traceback.print_exc()
    check("main did not raise", False, repr(exc))

print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
if failed:
    raise SystemExit(1)
