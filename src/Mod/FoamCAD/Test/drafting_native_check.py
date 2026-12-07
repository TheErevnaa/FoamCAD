# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: parity-completion C1 (DR-6, the Drafting tab's facade operations).

DRAFT.DRAW / DRAFT.MODIFY / DRAFT.SKETCH.BRIDGE / DRAFT.LAYER / DRAFT.HATCH on the stock Draft workbench.
Expected numbers are closed-form and written out here. Run under FoamCADCmd.
"""
from __future__ import annotations

import math
import os
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if os.environ.get("C1_USE_SRC") == "1":  # the source tree instead of the build copy (the build is what the product runs)
    for _name in [m for m in sys.modules if m == "foamcad" or m.startswith("foamcad.")]:
        del sys.modules[_name]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if os.environ.get("C1_USE_SRC") == "1":
    sys.path.remove(str(HERE))
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

MM = lambda v: Quantity(v, "mm")  # noqa: E731
DEG = lambda v: Quantity(v, "deg")  # noqa: E731
pt = lambda x, y, z=None: [MM(x), MM(y)] + ([MM(z)] if z is not None else [])  # noqa: E731
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def close(a, b, tol=1e-6):
    return abs(a - b) <= tol


def session():
    doc = FoamApp.newDocument("C1%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    return doc, facade


def runner(facade):
    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
    return run


def made(result, kind):
    for item in result.artifacts:
        if item.kind == kind:
            return item.payload
    return {}


def main():
    doc, facade = session()
    run = runner(facade)

    # --- DRAW: every kind, with the number the geometry must have
    r = run("DRAFT.DRAW", kind="line", points=[pt(0, 0), pt(30, 40)])
    check("draw line succeeds", r.succeeded, r.message)
    line = doc.getObject(made(r, "draft_draw")["objects"][0]) if r.succeeded else None
    check("line length 50", line is not None and close(line.Shape.Length, 50.0))

    r = run("DRAFT.DRAW", kind="rectangle", points=[pt(0, 0)], width=MM(20), height=MM(10), name="Plate2D")
    rect = doc.getObject(made(r, "draft_draw")["objects"][0]) if r.succeeded else None
    check("draw rectangle succeeds", r.succeeded, r.message)
    check("rectangle area 200 and labelled", rect is not None and close(rect.Shape.Area, 200.0) and rect.Label == "Plate2D")

    r = run("DRAFT.DRAW", kind="circle", points=[pt(5, 5)], radius=MM(3))
    circ = doc.getObject(made(r, "draft_draw")["objects"][0]) if r.succeeded else None
    check("circle circumference 6 pi", circ is not None and close(circ.Shape.Length, 6 * math.pi, 1e-4), r.message)

    r = run("DRAFT.DRAW", kind="wire", points=[pt(0, 0), pt(10, 0), pt(10, 10)], closed=True)
    wire = doc.getObject(made(r, "draft_draw")["objects"][0]) if r.succeeded else None
    check("closed wire perimeter 20 + 10 sqrt 2", wire is not None and close(wire.Shape.Length, 20 + 10 * math.sqrt(2), 1e-4), r.message)

    r = run("DRAFT.DRAW", kind="arc", points=[pt(10, 0), pt(0, 10), pt(-10, 0)])
    arc = doc.getObject(made(r, "draft_draw")["objects"][0]) if r.succeeded else None
    check("three-point arc half circle 10 pi", arc is not None and close(arc.Shape.Length, 10 * math.pi, 1e-4), r.message)

    r = run("DRAFT.DRAW", kind="polygon", points=[pt(0, 0)], sides=6, radius=MM(10))
    poly = doc.getObject(made(r, "draft_draw")["objects"][0]) if r.succeeded else None
    check("hexagon perimeter 60", poly is not None and close(poly.Shape.Length, 60.0, 1e-4), r.message)

    r = run("DRAFT.DRAW", kind="ellipse", points=[pt(0, 0)], radius=MM(10), radius2=MM(10))
    ell = doc.getObject(made(r, "draft_draw")["objects"][0]) if r.succeeded else None
    check("ellipse with equal radii is a circle 20 pi", ell is not None and close(ell.Shape.Length, 20 * math.pi, 1e-3), r.message)

    r = run("DRAFT.DRAW", kind="bspline", points=[pt(0, 0), pt(10, 5), pt(20, 0)])
    check("bspline succeeds", r.succeeded, r.message)
    r = run("DRAFT.DRAW", kind="point", points=[pt(1, 2, 3)])
    check("point succeeds", r.succeeded, r.message)
    r = run("DRAFT.DRAW", kind="text", points=[pt(0, 0)], text="NOTE 1\nSECOND")
    txt = doc.getObject(made(r, "draft_draw")["objects"][0]) if r.succeeded else None
    check("text carries both lines", txt is not None and list(txt.Text) == ["NOTE 1", "SECOND"], r.message)
    r = run("DRAFT.DRAW", kind="dimension", points=[pt(0, 0), pt(30, 40), pt(15, 30)])
    dim = doc.getObject(made(r, "draft_draw")["objects"][0]) if r.succeeded else None
    check("dimension measures 50", dim is not None and close(float(dim.Distance), 50.0, 1e-4), r.message)

    # --- DRAW refusals are actionable
    for label, params, needle in (
        ("unknown kind", dict(kind="spiral", points=[pt(0, 0)]), "kind must be one of"),
        ("zero-length line", dict(kind="line", points=[pt(1, 1), pt(1, 1)]), "two different points"),
        ("rectangle without width", dict(kind="rectangle", points=[pt(0, 0)], height=MM(5)), "width"),
        ("polygon with 2 sides", dict(kind="polygon", points=[pt(0, 0)], sides=2, radius=MM(5)), "sides must be an integer"),
        ("circle of radius 0", dict(kind="circle", points=[pt(0, 0)], radius=MM(0)), "greater than zero"),
    ):
        r = run("DRAFT.DRAW", **params)
        check("refuses %s" % label, (not r.succeeded) and needle in r.message, r.message)

    # --- MODIFY
    r = run("DRAFT.MODIFY", action="move", objects=[rect.Name], delta=[MM(5), MM(0), MM(0)])
    check("move succeeds", r.succeeded, r.message)
    check("moved in place by 5 in x", close(rect.Shape.BoundBox.XMin, 5.0))
    n_before = len(doc.Objects)
    r = run("DRAFT.MODIFY", action="move", objects=[rect.Name], delta=[MM(0), MM(7), MM(0)], copy=True)
    check("move copy adds one object", r.succeeded and len(doc.Objects) == n_before + 1, r.message)
    check("original stays where it was", close(rect.Shape.BoundBox.YMin, 0.0))
    r = run("DRAFT.MODIFY", action="rotate", objects=[line.Name], angle=DEG(90), center=[MM(0), MM(0)])
    check("rotate succeeds", r.succeeded, r.message)
    check("line (0,0)-(30,40) turned 90 deg ends at (-40,30)",
          close(line.Shape.BoundBox.XMin, -40.0, 1e-4) and close(line.Shape.BoundBox.YMax, 30.0, 1e-4),
          str(line.Shape.BoundBox))
    r = run("DRAFT.MODIFY", action="scale", objects=[circ.Name], factor=2, center=[MM(5), MM(5)])
    check("scale succeeds", r.succeeded, r.message)
    check("circle scaled x2 has circumference 12 pi", close(circ.Shape.Length, 12 * math.pi, 1e-3), "%s" % circ.Shape.Length)
    r = run("DRAFT.MODIFY", action="offset", objects=[wire.Name], distance=MM(2), copy=True)
    check("offset copy succeeds", r.succeeded, r.message)
    off = doc.getObject(made(r, "draft_modify")["objects"][0]) if r.succeeded else None
    check("offset copy is a different, smaller outline (left of a CCW triangle is inward)",
          off is not None and off.Name != wire.Name and off.Shape.Length < wire.Shape.Length - 1.0,
          "%s vs %s" % (off.Shape.Length if off else None, wire.Shape.Length))
    r = run("DRAFT.MODIFY", action="mirror", objects=[rect.Name], mirror_line=[pt(0, 0), pt(0, 10)])
    mirrored = doc.getObject(made(r, "draft_modify")["objects"][0]) if r.succeeded else None
    check("mirror about the Y axis puts the copy at negative x", mirrored is not None and mirrored.Shape.BoundBox.XMax <= 1e-6, r.message)
    r = run("DRAFT.MODIFY", action="clone", objects=[rect.Name])
    check("clone succeeds", r.succeeded, r.message)
    r = run("DRAFT.MODIFY", action="array_ortho", objects=[poly.Name], delta=[MM(30), MM(0), MM(0)], count=3, rows=2,
            row_delta=[MM(0), MM(30), MM(0)])
    arr = doc.getObject(made(r, "draft_modify")["objects"][0]) if r.succeeded else None
    check("orthogonal 3x2 array has 6 copies", arr is not None and len(arr.Shape.Edges) == 6 * len(poly.Shape.Edges), r.message)
    r = run("DRAFT.MODIFY", action="array_polar", objects=[circ.Name], count=4, angle=DEG(360), center=[MM(0), MM(0)])
    check("polar array succeeds", r.succeeded, r.message)
    for label, params, needle in (
        ("zero move", dict(action="move", objects=[rect.Name], delta=[MM(0), MM(0), MM(0)]), "must not be zero"),
        ("scale 0", dict(action="scale", objects=[rect.Name], factor=0), "greater than zero"),
        ("offset of two objects", dict(action="offset", objects=[rect.Name, line.Name], distance=MM(1)), "one object"),
        ("unknown action", dict(action="shear", objects=[rect.Name]), "action must be one of"),
        ("missing object", dict(action="move", objects=["Nope"], delta=[MM(1), MM(0), MM(0)]), "Nope"),
    ):
        r = run("DRAFT.MODIFY", **params)
        check("refuses %s" % label, (not r.succeeded) and needle in r.message, r.message)

    # --- BRIDGE: Draft -> Sketch and back
    r = run("DRAFT.SKETCH.BRIDGE", direction="to_sketch", objects=[rect.Name, wire.Name])
    sketch_name = (made(r, "draft_bridge").get("objects") or [None])[0]
    sketch = doc.getObject(sketch_name) if sketch_name else None
    check("to_sketch succeeds", r.succeeded and sketch is not None and sketch.TypeId == "Sketcher::SketchObject", r.message)
    check("rectangle (4) + closed triangle (3) = 7 sketch geometries", sketch is not None and sketch.GeometryCount == 7,
          "%s" % (sketch.GeometryCount if sketch else None))
    r = run("DRAFT.SKETCH.BRIDGE", direction="to_draft", objects=[sketch.Name])
    back = [doc.getObject(n) for n in made(r, "draft_bridge").get("objects", [])]
    check("to_draft succeeds with Draft objects", r.succeeded and back and all(o.Name != sketch.Name for o in back), r.message)
    check("round trip keeps the total length", back and close(sum(o.Shape.Length for o in back),
                                                              rect.Shape.Length + wire.Shape.Length, 1e-3),
          "%s vs %s" % (sum(o.Shape.Length for o in back), rect.Shape.Length + wire.Shape.Length))
    r = run("DRAFT.SKETCH.BRIDGE", direction="to_sketch", objects=[sketch.Name])
    check("to_sketch refuses a sketch", (not r.succeeded) and "to_draft" in r.message, r.message)
    r = run("DRAFT.SKETCH.BRIDGE", direction="to_draft", objects=[rect.Name])
    check("to_draft refuses a Draft object", (not r.succeeded) and "sketches only" in r.message, r.message)

    # --- LAYER
    # BUG-2913: colours and width live on the view provider, which a headless session has not; they are refused
    # here with the reason instead of being accepted and lost.
    r = run("DRAFT.LAYER", action="create", name="Styled", line_color=[1.0, 0.0, 0.0], line_width=3)
    check("headless layer styling is refused with the reason",
          (not r.succeeded) and "GUI session" in r.message, r.message)
    r = run("DRAFT.LAYER", action="create", name="Dims")
    layer = doc.getObject(made(r, "draft_layer")["objects"][0]) if r.succeeded else None
    check("layer create succeeds", r.succeeded and layer is not None, r.message)
    r = run("DRAFT.LAYER", action="add", layer=layer.Name, objects=[rect.Name, line.Name])
    check("layer add succeeds", r.succeeded, r.message)
    check("both objects are in the layer", rect in layer.Group and line in layer.Group, str([o.Name for o in layer.Group]))
    r = run("DRAFT.LAYER", action="create", name="Bad", line_color=[2, 0, 0])
    # PLAN-024 W4-D: the facade's typed spec refuses it before the handler ("a number (>= 0, <= 1)")
    check("layer refuses a colour above 1", (not r.succeeded) and "line_color" in r.message
          and ("between 0 and 1" in r.message or "(>= 0, <= 1)" in r.message), r.message)
    r = run("DRAFT.LAYER", action="add", layer=rect.Name, objects=[line.Name])
    check("layer add refuses a non-layer", (not r.succeeded) and "not a Draft layer" in r.message, r.message)

    # --- HATCH
    r = run("DRAFT.HATCH", object=rect.Name, pattern="crosshatch", scale=2)
    check("hatch succeeds on a closed rectangle", r.succeeded, r.message)
    # BUG-3197: as the stock Draft Hatch, the hatched base stays shown
    check("hatch leaves its base shown (stock Draft Hatch)", bool(rect.Visibility), str(rect.Visibility))
    r = run("DRAFT.HATCH", object=line.Name)
    check("hatch refuses a line (no face)", (not r.succeeded) and "no face" in r.message, r.message)

    # --- one undo step per operation
    steps_before = len(doc.Objects)
    r = run("DRAFT.DRAW", kind="line", points=[pt(0, 0), pt(1, 1)])
    r2 = facade.execute(Command("DOC.HISTORY.UNDO", Actor.USER, Source.API, facade.head, uuid4().hex, {}))
    check("one undo removes one drawn line", r2.succeeded and len(doc.Objects) == steps_before, "%s vs %s: %s" % (len(doc.Objects), steps_before, r2.message))

    print("DRAFTING NATIVE CHECK: %d passed, %d failed" % (passed, failed))


if __name__ in ("__main__", "drafting_native_check"):
    try:
        main()
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        failed += 1
        print("DRAFTING NATIVE CHECK: %d passed, %d failed" % (passed, failed))
    if failed:  # the runner reads the exit code as the check's own verdict
        sys.exit(1)
