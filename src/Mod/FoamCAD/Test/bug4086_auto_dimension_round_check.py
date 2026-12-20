# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless check, BUG-3638 / BUG-4086 (PLAN-027 R714): Auto Dimension on a turned flange.

w4-draft-M5: Auto Dimension on the front view of a flanged housing put the flange diameter on the rim seen edge-on,
so TechDraw drew it as a long diagonal leader across the view with its text on the height's text, and it warned
"no round hole faces View" while the sheet's top view shows the bolt holes round. Now:

- the flange diameter and the hole diameters go on the top view, where they are round, and the warning names it;
- every diameter label sits outside the part, apart from the other labels of its view;
- with no view where the rim is round, the rim's diameter stays on the front view, parked beyond the height at the
  rim's own height (so its line runs along the rim, not across the part).

Fixture made here: a raw Part::Feature, flange O120 x 12 with a O70 x 40 hub and four O9 bolt holes on a O95 circle
(cylinders only, so its vertices sit on the seams, as a revolved part's do).

Run: FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

sys.modules["__main__"].App = FoamApp   # TechDraw runs App.getDocument(..) in __main__ (see drawing_ext_native_check)

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

FIRST_ROW_MM = 12.0
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def num(value):
    return float(value.Value) if hasattr(value, "Value") else float(value)


def session():
    doc = FoamApp.newDocument("Ad%s" % uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    return doc, facade


def run(facade, operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def payload(result, kind):
    for item in result.artifacts:
        if item.kind == kind:
            return item.payload
    return {}


def flange(doc):
    body = Part.makeCylinder(60, 12).fuse(Part.makeCylinder(35, 40, FoamApp.Vector(0, 0, 12)))
    for k in range(4):
        a = math.pi / 4 + k * math.pi / 2
        body = body.cut(Part.makeCylinder(4.5, 12, FoamApp.Vector(47.5 * math.cos(a), 47.5 * math.sin(a), 0)))
    obj = doc.addObject("Part::Feature", "Flange")
    obj.Shape = body.removeSplitter()
    doc.recompute()
    return obj


def sheet_with(facade, views):
    sheet = payload(run(facade, "DRAWING.NEW_SHEET", name="Sheet", template="A3_Landscape"), "drawing_sheet")["sheet"]
    for name, direction in views:
        result = run(facade, "DRAWING.VIEW.BASE", sheet=sheet, source="Flange", direction=direction, name=name)
        check("%s view made" % name, result.succeeded, (result.message or "")[:200])
    return sheet


def half_diagonal(view):
    """Half the diagonal of the part as drawn (sheet mm): a label further out than this is off the part."""
    box = view.Source[0].Shape.BoundBox
    d = [num(c) for c in view.Direction]
    x = [num(c) for c in view.XDirection]
    up = [d[1] * x[2] - d[2] * x[1], d[2] * x[0] - d[0] * x[2], d[0] * x[1] - d[1] * x[0]]
    corners = [(px, py, pz) for px in (box.XMin, box.XMax) for py in (box.YMin, box.YMax) for pz in (box.ZMin, box.ZMax)]
    w = max(sum(a * b for a, b in zip(p, x)) for p in corners) - min(sum(a * b for a, b in zip(p, x)) for p in corners)
    h = max(sum(a * b for a, b in zip(p, up)) for p in corners) - min(sum(a * b for a, b in zip(p, up)) for p in corners)
    return math.hypot(w, h) / 2.0 * num(view.Scale), w, h


def case_top_view_carries_the_diameters():
    doc, facade = session()
    flange(doc)
    sheet_with(facade, (("Front", "front"), ("Top", "top")))
    result = run(facade, "DRAWING.DIMENSION.AUTO", view="Front", name="Au")
    check("auto dimension on the front view succeeds", result.succeeded, (result.message or "")[:300])
    p = payload(result, "drawing_auto_dimension")
    rows = list(zip(p.get("created", []), p.get("kinds", []), p.get("views", []), p.get("values_mm", [])))
    print("  dimensions:", rows, flush=True)
    warnings = " | ".join(str(w) for w in (result.warnings or ()))
    print("  warnings:", warnings, flush=True)
    on_front = [r for r in rows if r[2] == "Front"]
    on_top = [r for r in rows if r[2] == "Top"]
    check("no diameter is drawn on the front view, where every circle is edge-on",
          not [r for r in on_front if r[1] == "diameter"], str(on_front))
    check("the front view keeps its overall height 52", any(r[1] == "vertical" and abs(r[3] - 52.0) < 1e-4 for r in on_front),
          str(on_front))
    top_values = sorted(round(r[3], 4) for r in on_top if r[1] == "diameter")
    check("the top view carries the flange O120 and the bolt hole O9", 120.0 in top_values and 9.0 in top_values,
          str(top_values))
    check("the warning names the view the holes face", "Top" in warnings and "no round hole faces Front" in warnings,
          warnings)
    top = doc.getObject("Top")
    _reach, w, h = half_diagonal(top)
    half = (w / 2.0 * num(top.Scale), h / 2.0 * num(top.Scale))
    spots = [(num(doc.getObject(r[0]).X), num(doc.getObject(r[0]).Y)) for r in on_top]
    check("every diameter label on the top view is off the part (M7 D-B073-5: just past its left edge)",
          all(abs(s[0]) > half[0] or abs(s[1]) > half[1] for s in spots), "half %s, spots %s" % (half, spots))
    gaps = [math.hypot(a[0] - b[0], a[1] - b[1]) for i, a in enumerate(spots) for b in spots[i + 1:]]
    check("the top view's labels are apart (5 mm or more)", all(g >= 5.0 for g in gaps), str(gaps))
    for name, _kind, _view, _value in rows:
        state = list(doc.getObject(name).State or ())
        check("%s recomputes cleanly" % name, "Invalid" not in state, str(state))
    again = run(facade, "DRAWING.DIMENSION.AUTO", view="Front", name="Au2")
    check("a second run adds nothing", again.succeeded and payload(again, "drawing_auto_dimension").get("created") == [],
          str(payload(again, "drawing_auto_dimension")))


def case_front_only_keeps_the_rim_readable():
    doc, facade = session()
    flange(doc)
    sheet_with(facade, (("Front", "front"),))
    result = run(facade, "DRAWING.DIMENSION.AUTO", view="Front", name="Fo")
    check("auto dimension on a lone front view succeeds", result.succeeded, (result.message or "")[:300])
    p = payload(result, "drawing_auto_dimension")
    rows = list(zip(p.get("created", []), p.get("kinds", []), p.get("views", []), p.get("values_mm", [])))
    print("  dimensions:", rows, flush=True)
    front = doc.getObject("Front")
    _reach, w, h = half_diagonal(front)
    scale = num(front.Scale)
    rim = [r for r in rows if r[1] == "diameter"]
    check("the flange O120 is dimensioned on the front view", len(rim) == 1 and abs(rim[0][3] - 120.0) < 1e-4, str(rim))
    if rim:
        dim = doc.getObject(rim[0][0])
        x, y = num(dim.X), num(dim.Y)
        check("its label is beyond the height's, not on it (BUG-4086)", x > w / 2.0 * scale + FIRST_ROW_MM + 5.0,
              "x %.2f, height at %.2f" % (x, w / 2.0 * scale + FIRST_ROW_MM))
        check("its label is at a rim's height, so the line runs along the rim",
              min(abs(y - v) for v in (-h / 2.0 * scale, (-h / 2.0 + 12.0) * scale)) < 1e-6,
              "y %.4f, rims at %.4f / %.4f" % (y, -h / 2.0 * scale, (-h / 2.0 + 12.0) * scale))
    warnings = " | ".join(str(w) for w in (result.warnings or ()))
    check("it says no view shows the holes round", "or another view of it" in warnings, warnings)


def main():
    for step in (case_top_view_carries_the_diameters, case_front_only_keeps_the_rim_readable):
        try:
            step()
        except Exception as exc:  # a crash is a failure, not a silent skip
            import traceback

            traceback.print_exc()
            check("%s did not raise" % step.__name__, False, repr(exc))
    print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
    if failed or not passed:
        raise SystemExit(1)


main()
