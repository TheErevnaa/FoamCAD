# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check, PLAN-038 lane 31: views that depend on a base view.

F-8-2 a broken view's break, F-8-3 a section's plane and a detail's place stayed at fixed coordinates when the part moved,
without a word; F-8-4 section and detail kept their scale; F-8-5 no projected view after a detail, broken, half, offset or
auxiliary view; F-8-10 a half section only across one axis; F-8-12 the title block's scale was exported out of date;
F-31-1 a half section drew one half of the part; F-31-2 an offset section depended on where the part stands.

Run: python Distribution/run_checks.py --filter p38_drawing_views_native_check --no-units
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path
from uuid import uuid4

for extra in (Path(__file__).resolve().parents[1], Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402
import Part  # noqa: E402

sys.modules["__main__"].App = FoamApp  # TechDraw removes a view's children with a line run in __main__

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.drawing import views_ext as VE  # noqa: E402
from foamcad.drawing.view_place import older_text  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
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


def plate(size=(100, 50, 20), direction="top", at=(0, 0, 0), scale=1.0, hole=False, template="A3_Landscape"):
    """A box (with a hole of 10 mm through its middle) and its base view "Front": (document, facade, sheet)."""
    doc, facade = new_session()
    must(facade, "CAD.PRIMITIVE.CREATE", kind="box", name="Plate", length=MM(size[0]), width=MM(size[1]), height=MM(size[2]))
    name = "Plate"
    if hole:
        must(facade, "CAD.HOLE", base="Plate", face="Face6", position=[MM(size[0] / 2), MM(size[1] / 2), MM(size[2])],
             diameter=MM(10), end_condition="through_all", name="H1", body=False)
        name = "H1"
    if any(at):
        doc.Plate.Placement.Base = V(*at)
        doc.recompute()
    sheet = payload(must(facade, "DRAWING.NEW_SHEET", name="Sheet", template=template), "drawing_sheet")["sheet"]
    must(facade, "DRAWING.VIEW.BASE", sheet=sheet, source=[name], direction=direction, name="Front", scale=scale)
    return doc, facade, sheet


def place(doc, x=0.0, turn=0.0):
    """Every feature without a parent stands ``x`` mm along X and turned about Z (the hole's cutter goes with the box)."""
    for obj in doc.Objects:
        if (obj.isDerivedFrom("Part::Feature") and not obj.isDerivedFrom("Sketcher::SketchObject") and not obj.OutList
                and "Path" not in obj.Name):  # the drawing's own break sketch and cutting line stay
            obj.Placement = FoamApp.Placement(V(x, 0, 0), FoamApp.Rotation(V(0, 0, 1), turn)).multiply(obj.Placement)
    doc.recompute()


def drawn(view):
    """(width, height, edges) of what the view draws, in model mm."""
    boxes = []
    for index in range(3000):
        try:
            boxes.append(view.getEdgeByIndex(index).BoundBox)
        except Exception:  # noqa: BLE001 - past the last edge
            break
    if not boxes:
        return (0.0, 0.0, 0)
    return (round(max(b.XMax for b in boxes) - min(b.XMin for b in boxes), 1),
            round(max(b.YMax for b in boxes) - min(b.YMin for b in boxes), 1), len(boxes))


def told(facade, view):
    """Refresh Drawing's warnings that name the view."""
    return [text for text in must(facade, "DRAWING.REFRESH").warnings if view in str(text)]


def case_broken():
    """F-8-2: the break belongs to the part."""
    doc, facade, _sheet = plate((300, 40, 20), scale=0.5)
    must(facade, "DRAWING.VIEW.BROKEN", base="Front", start=MM(100), end=MM(200), name="Br")
    made = drawn(doc.Br)
    check("control: 300 long, 100 to 200 broken out, gap 10", made[0] == 210.0, made)
    place(doc, x=500)
    must(facade, "DRAWING.REFRESH")
    check("F-8-2 the break goes with a moved part", drawn(doc.Br) == made, drawn(doc.Br))
    place(doc, x=-500)
    must(facade, "DRAWING.REFRESH")
    check("control: moved back", drawn(doc.Br) == made, drawn(doc.Br))
    doc.Plate.Length = 150
    doc.recompute()
    check("F-8-2 a part that ends inside the break is reported", told(facade, "Br"), drawn(doc.Br))


def case_sections():
    """F-8-3: the plane and the detail's place belong to the part, and a plane beside the part is said."""
    doc, facade, _sheet = plate(hole=True)
    must(facade, "DRAWING.VIEW.SECTION", base="Front", axis="x", name="Mid")
    must(facade, "DRAWING.VIEW.SECTION", base="Front", axis="x", offset=MM(80), name="At80")
    must(facade, "DRAWING.VIEW.DETAIL", base="Front", at=[MM(50), MM(25), MM(20)], radius=MM(8), name="Det")
    cut = lambda name: len(VE.cut_faces(doc.getObject(name), float) or ())  # noqa: E731
    made = {name: (drawn(doc.getObject(name)), cut(name)) for name in ("Mid", "At80")}
    detail = drawn(doc.Det)
    check("control: two cut areas through the hole, one beside it", (made["Mid"][1], made["At80"][1]) == (2, 1), made)
    check("control: no warning about a plane in the part", not told(facade, "At80"))
    place(doc, x=300)
    must(facade, "DRAWING.REFRESH")
    for name in ("Mid", "At80"):
        now = (drawn(doc.getObject(name)), cut(name))
        check("F-8-3 %s cuts the moved part at the same place" % name, now == made[name], now)
    check("F-8-3 the detail shows the same place of the moved part", doc.Det.isValid() and drawn(doc.Det) == detail,
          (doc.Det.State, drawn(doc.Det), detail))
    place(doc, x=-300)
    doc.Plate.Length = 40
    doc.recompute()
    check("F-8-3 a plane that no longer meets the part is reported", told(facade, "At80"), cut("At80"))


def case_scale():
    """F-8-4: section and detail follow the scale of their base view."""
    doc, facade, _sheet = plate()
    must(facade, "DRAWING.VIEW.PROJECTED", base="Front", direction="right", name="Side")
    must(facade, "DRAWING.VIEW.SECTION", base="Front", axis="x", name="Sec")
    must(facade, "DRAWING.VIEW.DETAIL", base="Front", at=[MM(50), MM(25), MM(20)], radius=MM(8), name="Det")
    names = ("Side", "Sec", "Det")
    before = [float(doc.getObject(n).Scale) for n in names]
    doc.Front.Scale = 0.5
    doc.recompute()
    must(facade, "DRAWING.REFRESH")
    for name, was in zip(names, before):
        now = float(doc.getObject(name).Scale)
        check("%s %s follows the base scale 0.5" % ("control:" if name == "Side" else "F-8-4", name),
              abs(now - 0.5 * was) < 1e-6, (was, now))
    for name in ("F", "A", "mm", "pi"):  # units and constants of the expressions
        must(facade, "DRAWING.VIEW.BASE", sheet=_sheet, source=["Plate"], direction="top", name=name, scale=0.5)
        try:
            must(facade, "DRAWING.VIEW.PROJECTED", base=name, direction="right", name="Of" + name)
            base, side = doc.getObject(name), doc.getObject("Of" + name)
            base.Label = "Vue > %s" % name
            base.Scale = 0.25
            doc.recompute()
            check("F-8-4 a view of the base view named %s follows its scale" % name, abs(side.Scale - 0.25) < 1e-9, side.Scale)
        except RuntimeError as exc:
            check("F-8-4 a view of the base view named %s follows its scale" % name, False, exc)


def case_projected_after():
    """F-8-5: a projected view can be added whatever else hangs on the base view."""
    points = lambda *rows: [[MM(c) for c in row] for row in rows]  # noqa: E731
    others = (("control:", "SECTION", dict(axis="x")),
              ("F-8-5", "DETAIL", dict(at=[MM(50), MM(25), MM(20)], radius=MM(8))),
              ("F-8-5", "BROKEN", dict(start=MM(30), end=MM(60), hide_base=False)),
              ("F-8-5", "SECTION", dict(kind="half", axis="y")),
              ("F-8-5", "SECTION", dict(kind="offset", points=points((-5, 10, 0), (50, 10, 0), (50, 25, 0), (105, 25, 0)))),
              ("F-8-5", "AUXILIARY", None))
    for tag, operation, params in others:
        doc, facade, _sheet = plate()
        if params is None:
            edge = next(i for i, e in enumerate(doc.Plate.Shape.Edges, 1) if abs(e.Length - 100) < 1e-6)
            params = dict(edge="Plate.Edge%d" % edge)
        must(facade, "DRAWING.VIEW." + operation, base="Front", name="Other", **params)
        result = run(facade, "DRAWING.VIEW.PROJECTED", base="Front", direction="bottom", name="P")
        check("%s projected view after %s %s" % (tag, operation.lower(), params.get("kind", "")), result.succeeded, result.message[:120])


def by_hand(doc, sheet, view, prism):
    """What a plain view of the plate cut by hand draws, looking as the section looks."""
    cut = doc.addObject("Part::Feature", "Ref")
    cut.Shape = doc.Plate.Shape.cut(prism)
    plain = doc.addObject("TechDraw::DrawViewPart", "RefView")
    doc.getObject(sheet).addView(plain)
    plain.Source, plain.Direction, plain.XDirection = [cut], view.Direction, view.XDirection
    plain.ScaleType, plain.Scale = "Custom", view.Scale
    doc.recompute()
    return drawn(plain)


def case_half():
    """F-31-1: a half section draws the whole part, one half of it cut. F-8-10: it is made across either axis."""
    for direction, axis in (("top", "y"), ("front", "z")):
        doc, facade, _sheet = plate(direction=direction, scale=0.5)
        must(facade, "DRAWING.VIEW.SECTION", base="Front", axis=axis, kind="half", name="Half")
        doc.recompute()
        check("F-31-1 half section across %s of the %s view is 100 wide" % (axis, direction), drawn(doc.Half)[0] == 100.0, drawn(doc.Half))
    for tag, direction, axis, works in (("control:", "top", "y", True), ("F-8-10", "top", "x", True), ("F-8-10", "front", "x", True),
                                        ("control:", "left", "x", False)):
        doc, facade, _sheet = plate(direction=direction)
        result = run(facade, "DRAWING.VIEW.SECTION", base="Front", axis=axis, kind="half", name="Half")
        check("%s half section across %s of the %s view is %s" % (tag, axis, direction, "made" if works else "refused"),
              result.succeeded == works, result.message[:140])


def case_offset():
    """F-31-2: an offset section cuts the same wherever the part stands."""
    for tag, at in (("control:", (0, 0, 0)), ("F-31-2", (0, 300, 0)), ("F-31-2", (2000, 1000, 0))):
        doc, facade, sheet = plate((100, 100, 100), at=at, scale=0.5)
        x, y = at[0], at[1]
        line = [V(x - 5, y + 30, 0), V(x + 50, y + 30, 0), V(x + 50, y + 65, 0), V(x + 105, y + 65, 0)]
        must(facade, "DRAWING.VIEW.SECTION", base="Front", kind="offset", side="+", points=[[MM(c) for c in p] for p in line], name="Off")
        doc.recompute()
        away = V(doc.Off.SectionNormal) * 5000
        face = Part.Face(Part.makePolygon(line + [line[-1] + away, line[0] + away, line[0]]))
        face.translate(V(0, 0, -500))
        want = by_hand(doc, sheet, doc.Off, face.extrude(V(0, 0, 1000)))
        check("%s offset section of the part at %s" % (tag, at), drawn(doc.Off) == want, (drawn(doc.Off), want))
    doc, facade, sheet = plate((60, 40, 30), direction="front")
    must(facade, "DRAWING.VIEW.SECTION", base="Front", kind="offset", name="Off",
         points=[[MM(c) for c in p] for p in ((10, 0, 15), (30, 0, 15), (30, 0, 25), (50, 0, 25))])
    check("control: an offset section that fits is not marked", "REVIEW" not in doc.Off.Caption, doc.Off.Caption)


def case_title_block():
    """F-8-12: the sheet's scale is not exported wrong without a word."""
    doc, facade, sheet = plate(scale=2.0, template="A3_Landscape_titleblock")
    text = lambda: doc.getObject(sheet).Template.EditableTexts.get("scale")  # noqa: E731
    check("control: the title block of a 2 : 1 sheet", text() == "2 : 1", text())
    doc.Front.Scale = 0.5
    doc.recompute()
    path = os.path.join(tempfile.mkdtemp(), "a.dxf")
    result = must(facade, "DRAWING.EXPORT.DXF", sheet=sheet, path=path)
    check("F-8-12 the exported scale is right or its age is reported", b"1 : 2" in Path(path).read_bytes() or result.warnings,
          (text(), result.warnings))
    must(facade, "DRAWING.REFRESH")
    check("control: Refresh Drawing writes 1 : 2", text() == "1 : 2", text())


def where(view):
    return [round(c, 4) for c in (*view.SectionOrigin, *view.SectionNormal)]


def case_life():
    """F-8-2 to F-8-4 over turning, undo, redo, save and reopen, a typed scale and the deletion of the base view."""
    doc, facade, sheet = plate(hole=True)
    must(facade, "DRAWING.VIEW.SECTION", base="Front", axis="x", offset=MM(80), name="Sec")
    must(facade, "DRAWING.VIEW.BROKEN", base="Front", start=MM(60), end=MM(80), name="Br", hide_base=False)
    made, broken, at = drawn(doc.Sec), drawn(doc.Br), where(doc.Sec)
    doc.openTransaction("turn")
    place(doc, x=300, turn=90)
    doc.commitTransaction()
    turned = where(doc.Sec)
    check("F-8-3 the section of a part turned by 90 degrees shows the same", drawn(doc.Sec) == made and turned != at, (drawn(doc.Sec), made, turned))
    doc.undo()
    check("undo brings part and plane back", where(doc.Sec) == at and drawn(doc.Sec) == made, (where(doc.Sec), at))
    doc.redo()
    check("redo moves them again", where(doc.Sec) == turned and drawn(doc.Sec) == made, (where(doc.Sec), turned))
    path = os.path.join(tempfile.mkdtemp(), "life.foamcad")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    check("save and reopen change nothing", where(doc.Sec) == turned, where(doc.Sec))
    place(doc, x=-50)
    check("the section goes along after reopening", drawn(doc.Sec) == made and where(doc.Sec) != turned, (drawn(doc.Sec), made))
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    must(facade, "CAD.FEATURE.SET", object="Sec", property="Scale", value=0.25)
    doc.Front.Scale = 0.5
    doc.recompute()
    check("F-8-4 a scale typed on the section stays", abs(float(doc.Sec.Scale) - 0.25) < 1e-9 and abs(float(doc.Br.Scale) - 0.5) < 1e-9,
          (float(doc.Sec.Scale), float(doc.Br.Scale)))
    must(facade, "DRAWING.DELETE", objects=["Front"])
    check("control: the broken view stays when its base view is deleted, the section goes", doc.getObject("Br") is not None
          and doc.getObject("Sec") is None and abs(float(doc.Br.Scale) - 0.5) < 1e-9 and "Invalid" not in doc.Br.State, broken)


def case_older():
    """A drawing saved before the repair (Test/fixtures/bug4092_m7.foamcad): nothing in it is moved, a misfit is only said."""
    path = os.path.join(tempfile.mkdtemp(), "m7.foamcad")
    shutil.copy(Path(__file__).resolve().parent / "fixtures" / "bug4092_m7.foamcad", path)
    doc = FoamApp.openDocument(path)
    views = [o for o in doc.Objects if getattr(o, "FcRole", "") in ("section", "detail")]
    state = lambda: [(v.Name, v.Caption, float(v.Scale), getattr(v, "FcAnchorModel", ""),  # noqa: E731
                      where(v) if v.FcRole == "section" else 0, tuple(v.ExpressionEngine)) for v in views]
    was = state()
    check("control: an older section and detail without a stored place", len(views) == 2 and not any(hasattr(v, "FcPlace") for v in views), was)
    for obj in doc.Objects:
        obj.touch()
    doc.recompute()
    check("an older drawing is not changed by opening and recomputing it", state() == was, state())
    check("an older drawing says that its views follow after one Refresh Drawing", "one Refresh Drawing" in older_text(views), older_text(views))
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    section = next(v for v in views if v.FcRole == "section")
    doc.Body.Placement = FoamApp.Placement(V(5000, 0, 0), FoamApp.Rotation(V(0, 0, 1), 30))
    doc.recompute()
    check("an older section is not moved with its part", [r[4] for r in state()] == [r[4] for r in was], state())
    away = told(facade, section.Label)
    check("an older section that misses its part is named, its caption stays", any("no longer meets" in str(t) for t in away)
          and "REVIEW" not in section.Caption, away)


def case_true_distance():
    doc, facade, sheet = plate(direction="iso", hole=True)
    edges = list(enumerate(doc.H1.Shape.Edges, 1))

    def named(test):
        return ["H1.Edge%d" % i for i, e in edges if test(e)]
    long = named(lambda e: abs(e.Length - 100) < 1e-6 and abs(e.CenterOfMass.z - 20) < 1e-6)
    across = named(lambda e: abs(e.Length - 50) < 1e-6 and abs(e.CenterOfMass.z) < 1e-6)
    circles = named(lambda e: type(e.Curve).__name__ == "Circle")
    for label, pair, wanted in (("two parallel edges", long, 50.0), ("two crossing edges", [long[0], across[0]], 20.0),
                                ("the two rims of a hole", circles, 20.0)):
        got = []
        for measure in ("true", "projected"):
            answer = run(facade, "DRAWING.DIMENSION", view="Front", edge=pair[0], edge2=pair[1], kind="distance", measure=measure)
            got.append(round(doc.getObject(payload(answer, "drawing_dimension")["dimension"]).getRawValue(), 2)
                       if answer.succeeded else answer.message)
        check("F-8-7 the true distance of %s is %g, also in an isometric view" % (label, wanted), got[0] == wanted, got)
    dims = [o for o in doc.Objects if o.TypeId == "TechDraw::DrawViewDimension"]
    said = lambda answer: [str(w) for w in answer.warnings if "real distance" in str(w)]  # noqa: E731
    path = lambda: os.path.join(tempfile.mkdtemp(), "a.dxf")  # noqa: E731
    check("control: a dimension made now is not reported", len(dims) == 6 and not said(must(facade, "DRAWING.EXPORT.DXF", sheet=sheet, path=path())),
          len(dims))
    for dim in dims:
        if hasattr(dim, "FcRealDistance"):
            dim.removeProperty("FcRealDistance")  # as an older version saved them
    for turn in ("first", "second"):
        got = said(must(facade, "DRAWING.EXPORT.DXF", sheet=sheet, path=path()))
        check("the %s export of an older drawing names the old and the new value" % turn, len(got) == 3
              and sum("50 mm; an earlier version showed 0 mm" in t for t in got) == 1
              and sum("20 mm; an earlier version showed 150 mm" in t for t in got) == 1, got)
    got = said(must(facade, "DRAWING.REFRESH", sheet=sheet))
    check("Refresh Drawing names them", len(got) == 3, got)
    again = said(must(facade, "DRAWING.REFRESH", sheet=sheet)) + said(must(facade, "DRAWING.EXPORT.DXF", sheet=sheet, path=path()))
    check("after it neither Refresh nor an export does", not again, again)
    while doc.UndoCount and any(hasattr(d, "FcRealDistance") for d in dims):
        doc.undo()
    check("after undo of the refresh the export names them again", len(said(must(facade, "DRAWING.EXPORT.DXF", sheet=sheet, path=path()))) == 3,
          [hasattr(d, "FcRealDistance") for d in dims])


CASES = (case_true_distance, case_broken, case_sections, case_scale, case_projected_after, case_half, case_offset, case_title_block, case_life, case_older)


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
