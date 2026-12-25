# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check, PLAN-038 lane 31: 2D drafting and the text of exported drawings.

F-8-6 Offset failed on circles, arcs and splines and left an ellipse unchanged; F-8-9 Join of lines that do not touch
reported success; F-8-11 Delete ignored a locked layer; F-8-8 characters were lost in DXF and PDF without a word.

Run: python Distribution/run_checks.py --filter p38_drafting_text_native_check --no-units
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
from pathlib import Path
from uuid import uuid4

for extra in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402

sys.modules["__main__"].App = FoamApp  # TechDraw removes a view's children with a line run in __main__

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

MM = lambda v: Quantity(float(v), "mm")  # noqa: E731
passed = failed = 0
lines = []  # printed together at the end: the console's recompute progress would push them out of the record


def _too_long():
    print("\n" + "\n".join(lines) + "\nRESULT: time limit reached", flush=True)
    os._exit(9)


watchdog = threading.Timer(170, _too_long)
watchdog.daemon = True
watchdog.start()


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    lines.append("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % (detail,)) if detail != "" else ""))


def new_session():
    doc = FoamApp.newDocument("Dw%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    return doc, facade


def run(facade, operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def must(facade, operation, **params):
    result = run(facade, operation, **params)
    if not result.succeeded:
        raise RuntimeError("%s: %s" % (operation, result.message))
    return result


def payload(result, kind):
    return next((a.payload for a in reversed(result.artifacts) if a.kind == kind), {})


def draw(doc, facade, kind, points, **params):
    before = {o.Name for o in doc.Objects}
    must(facade, "DRAFT.DRAW", kind=kind, points=[[MM(c) for c in p] for p in points], **params)
    return next(o for o in doc.Objects if o.Name not in before and not o.Name.startswith("Layer"))


def size(obj):
    box = obj.Shape.BoundBox
    return tuple(round(v, 3) for v in (obj.Shape.Length, box.XLength, box.YLength))


def offset(doc, facade, obj, distance, copy):
    before = {o.Name for o in doc.Objects}
    result = run(facade, "DRAFT.MODIFY", action="offset", objects=[obj.Name], distance=MM(distance), copy=copy)
    return result, next((o for o in doc.Objects if o.Name not in before), obj)


def case_offset_round():
    """F-8-6: circles and arcs are offset; a curve that cannot be is refused in plain words, never "done" unchanged."""
    round_ones = (("circle", "circle", [[0, 0]], dict(radius=MM(10))),
                  ("circle arc", "circle", [[0, 0]], dict(radius=MM(10), start_angle=Quantity(0.0, "deg"), end_angle=Quantity(90.0, "deg"))),
                  ("arc by three points", "arc", [[10, 0], [7.0710678, 7.0710678], [0, 10]], {}))
    for label, kind, points, params in round_ones:
        for copy in (True, False):
            doc, facade = new_session()
            result, now = offset(doc, facade, draw(doc, facade, kind, points, **params), 2, copy)
            radius = round(now.Shape.Edges[0].Curve.Radius, 3) if result.succeeded else None
            check("F-8-6 %s offset by 2 (%s)" % (label, "copy" if copy else "in place"), radius in (8.0, 12.0), (radius, result.message[:120]))
    curve = [[0, 0], [10, 10], [20, 0], [30, 10]]
    for label, kind, points, params in (("ellipse", "ellipse", [[0, 0]], dict(radius=MM(20), radius2=MM(10))),
                                        ("B-spline", "bspline", curve, {}), ("Bezier", "bezier", curve, {})):
        doc, facade = new_session()
        obj = draw(doc, facade, kind, points, **params)
        was = size(obj)
        result, now = offset(doc, facade, obj, 2, False)
        plain = not any(word in result.message.lower() for word in ("internal", "recompute", "typeerror", "attributeerror"))
        check("F-8-6 %s in place is changed or refused in plain words" % label, size(now) != was if result.succeeded else plain,
              (result.succeeded, result.message[:120], was, size(now)))
    doc, facade = new_session()
    result, now = offset(doc, facade, draw(doc, facade, "rectangle", [[0, 0]], width=MM(40), height=MM(30)), 2, True)
    check("control: rectangle offset by 2", result.succeeded and size(now) in ((156.0, 44.0, 34.0), (124.0, 36.0, 26.0)), size(now))


def case_join():
    """F-8-9: Join says when nothing was joined."""
    for tag, second, joins in (("control: touching lines are joined", [[40, 0], [40, 30]], True),
                               ("F-8-9 lines that do not touch: refused or reported", [[50, 0], [50, 30]], False)):
        doc, facade = new_session()
        names = [draw(doc, facade, "line", p).Name for p in ([[0, 0], [40, 0]], second)]
        result = run(facade, "DRAFT.MODIFY", action="join", objects=names)
        left = sum(1 for o in doc.Objects if hasattr(o, "Points"))
        check(tag, (result.succeeded and left == 1) if joins else (not result.succeeded or result.warnings), (result.message[:120], result.warnings, left))


def case_locked():
    """F-8-11: Delete respects a locked layer."""
    doc, facade = new_session()
    line, other = draw(doc, facade, "line", [[0, 0], [40, 0]]).Name, draw(doc, facade, "line", [[0, 9], [40, 9]]).Name
    must(facade, "DRAFT.LAYER", action="create", name="L1")
    layer = next(o for o in doc.Objects if getattr(getattr(o, "Proxy", None), "Type", "") == "Layer").Name
    must(facade, "DRAFT.LAYER", action="add", layer=layer, objects=[line])
    must(facade, "DRAFT.LAYER", action="lock", layer=layer)
    moved = run(facade, "DRAFT.MODIFY", action="move", objects=[line], delta=[MM(1), MM(0)])
    check("control: Move is refused on the locked layer", not moved.succeeded, moved.message[:120])
    points = [tuple(p) for p in doc.getObject(line).Points]
    edited = run(facade, "DRAFT.EDIT", object=line, index=1, point=[MM(55), MM(0)])
    check("control: Edit is refused on the locked layer", not edited.succeeded and "locked" in edited.message
          and [tuple(p) for p in doc.getObject(line).Points] == points, edited.message[:120])
    gone = run(facade, "CAD.DELETE", objects=[layer])
    check("F-8-11 the locked layer itself is not deleted", not gone.succeeded and doc.getObject(layer) is not None, gone.message[:120])
    result = run(facade, "CAD.DELETE", objects=[line])
    check("F-8-11 Delete is refused on the locked layer", not result.succeeded and doc.getObject(line) is not None, result.message[:120])
    check("control: an object on no locked layer is deleted", run(facade, "CAD.DELETE", objects=[other]).succeeded and doc.getObject(other) is None)


def case_export_text():
    """F-8-8: a character the file cannot hold is written another way or reported, never lost in silence."""
    for tag, text in (("control:", "Plain 45\u00b0"), ("F-8-8", "Uni \u2126 \u2264 \u0416 \u4e2d")):
        doc, facade = new_session()
        must(facade, "CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=MM(100), width=MM(50), height=MM(20))
        sheet = payload(must(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape"), "drawing_sheet")["sheet"]
        must(facade, "DRAWING.VIEW.BASE", sheet=sheet, source=["Plate"], direction="top", name="Front", scale=1.0)
        must(facade, "DRAWING.ANNOTATE", kind="note", sheet=sheet, text=text, x=MM(60), y=MM(60), name="N")
        for kind, kept in (("DXF", rb"\U+2126"), ("PDF", b"/ToUnicode")):
            path = os.path.join(tempfile.mkdtemp(), "a." + kind.lower())
            result = must(facade, "DRAWING.EXPORT." + kind, sheet=sheet, path=path)
            if tag == "control:":
                check("control: %s of a plain note, no warning" % kind, not result.warnings, result.warnings)
            else:
                check("F-8-8 %s keeps the characters or reports them" % kind, kept in Path(path).read_bytes() or result.warnings, result.warnings)


CASES = (case_offset_round, case_join, case_locked, case_export_text)


def main():
    for step in CASES:
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - a crash is a failure, not a silent skip
            check("%s did not raise" % step.__name__, False, repr(exc))
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
    print("\n" + "\n".join(lines))
    print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
    if failed or not passed:
        raise SystemExit(1)


main()
