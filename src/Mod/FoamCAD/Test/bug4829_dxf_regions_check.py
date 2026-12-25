# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: DXF regions, settings and limits (PLAN-037 lane c2).

BUG-4829: the region number of the dialog names the same region on every plane and face.
BUG-4847: a solid of chosen or overlapping regions follows its sketch (edit, reopen, Update from File, undo).
BUG-4864: layers that are off, and a damaged constraint record, are said.
BUG-4762: Update from File starts from the settings of the import.
BUG-4865: the exported drawing limits are in the sketch's own frame.

Run: Distribution/run_checks.py --only bug4829_dxf_regions_check.py. Expected numbers are worked out by hand.
"""

from __future__ import annotations

import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402

import dxf_corpus as C  # noqa: E402
import w4_n926_lib as L  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402

V = FoamApp.Vector
WORK = Path(tempfile.mkdtemp(prefix="foamcad_dxf_regions_"))
failed = []
count = [0]


def check(ok, label, detail=""):
    count[0] += 1
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, " -- %s" % (detail,) if detail != "" else ""), flush=True)
    if not ok:
        failed.append(label)


def mm(value):
    return Quantity(float(value), "mm")


def rect(x0, y0, x1, y1, layer="0"):
    return [C.line(layer, x0, y0, x1, y0), C.line(layer, x1, y0, x1, y1), C.line(layer, x1, y1, x0, y1),
            C.line(layer, x0, y1, x0, y0)]


def write(name, entities, **options):
    path = WORK / (name + ".dxf")
    path.write_text(C.dxf(entities, **options), encoding="utf-8")
    return str(path)


def session():
    doc = FoamApp.newDocument("Regions")
    doc.UndoMode = 1
    return doc, L.facade_for(doc)


def must(facade, operation, **params):
    result = L.execute(facade, operation, **params)
    if not result.succeeded:
        raise AssertionError("%s: %s" % (operation, result.message))
    return result


def report(result, kind="dxf_import"):
    return next(a.payload for a in result.artifacts if a.kind == kind)


def import_one(facade, path, regions, **params):
    return report(must(facade, "SKETCH.IMPORT.DXF", file=path, extrude=True, extrude_distance=mm(10),
                       extrude_regions=regions, sync_regions=False, **params))


def local_box(sketch, shape):
    """The shape's box in the sketch's own frame, (x0, y0, x1, y1)."""
    turned = shape.copy()
    turned.Placement = sketch.Placement.inverse().multiply(turned.Placement)
    box = turned.BoundBox
    return tuple(round(v, 4) + 0.0 for v in (box.XMin, box.YMin, box.XMax, box.YMax))


def region_numbers():
    row = write("row", rect(0, 0, 10, 10) + rect(20, 0, 30, 10) + rect(40, 0, 50, 10))
    column = write("column", rect(0, 0, 10, 10) + rect(0, 20, 10, 30) + rect(0, 40, 10, 50))
    places = [("plane " + p, {"plane": p}) for p in ("XY", "XZ", "YZ")]
    places += [("box face %d" % n, {"support": "Block", "support_face": n, "extrude_direction": "normal"})
               for n in range(1, 7)]
    for name, path, axis in (("row", row, 0), ("column", column, 1)):
        for label, where in places:
            for number in range(3):
                doc, facade = session()
                block = doc.addObject("Part::Box", "Block")
                block.Length = block.Width = block.Height = 100
                doc.recompute()
                info = import_one(facade, path, [number], **where)
                got = local_box(doc.getObject(info["sketch"]), doc.getObject(info["extrusion"]).Shape)
                want = [0, 0, 10, 10]
                want[axis] += 20 * number
                want[axis + 2] += 20 * number
                check(got == tuple(want), "BUG-4829: %s on %s: region %d is square %d of the drawing"
                      % (name, label, number + 1, number + 1), got)
                FoamApp.closeDocument(doc.Name)


def corner(sketch, x, y):
    """(geometry, point) of a corner of the sketch at (x, y)."""
    for index, line in enumerate(sketch.Geometry):
        for pos, point in ((1, line.StartPoint), (2, line.EndPoint)):
            if abs(point.x - x) < 1e-6 and abs(point.y - y) < 1e-6:
                return index, pos
    raise AssertionError("no corner at %s, %s" % (x, y))


def move(sketch, corners):
    for (x, y), (to_x, to_y) in corners:
        index, pos = corner(sketch, x, y)
        moved = getattr(sketch, "moveGeometry", None) or sketch.movePoint
        moved(index, pos, V(to_x, to_y, 0), False)
    sketch.Document.recompute()


def follows():
    two = write("two", rect(0, 0, 40, 20) + rect(60, 0, 80, 20))
    for place in ({"plane": "XY"}, {"plane": "XZ"}):
        doc, facade = session()
        info = import_one(facade, two, [1], **place)
        sketch, solid = doc.getObject(info["sketch"]), doc.getObject(info["extrusion"])
        name = "one of two on %s" % place["plane"]
        check(abs(solid.Shape.Volume - 4000) < 1e-3, "%s: 20 x 20 x 10 is extruded" % name, solid.Shape.Volume)
        # wider than the other one: the order by size turns round
        move(sketch, [((80, 0), (130, 0)), ((80, 20), (130, 20))])
        check(abs(solid.Shape.Volume - 14000) < 1e-3 and local_box(sketch, solid.Shape) == (60, 0, 130, 20),
              "BUG-4847: %s: widened to 70, the solid follows" % name, (solid.Shape.Volume, local_box(sketch, solid.Shape)))
        move(sketch, [((60, 0), (160, 0)), ((60, 20), (160, 20)), ((130, 0), (180, 0)), ((130, 20), (180, 20))])
        check(local_box(sketch, solid.Shape) == (160, 0, 180, 20), "BUG-4847: %s: moved well away, the solid follows"
              % name, local_box(sketch, solid.Shape))
        move(sketch, [((160, 0), (60, 0)), ((160, 20), (60, 20)), ((180, 0), (80, 0)), ((180, 20), (80, 20))])
        path = str(WORK / ("two_%s.foamcad" % place["plane"]))
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        sketch, solid = doc.getObject(info["sketch"]), doc.getObject(info["extrusion"])
        move(sketch, [((80, 0), (90, 0)), ((80, 20), (90, 20))])
        check(abs(solid.Shape.Volume - 6000) < 1e-3, "BUG-4847: %s: still follows after save and reopen" % name,
              solid.Shape.Volume)
        FoamApp.closeDocument(doc.Name)

    # Update from File: the lines are all new and come in another order
    doc, facade = session()
    info = import_one(facade, two, [1])
    changed = write("two_changed", rect(60, 0, 130, 20) + rect(0, 0, 40, 20))
    must(facade, "DOC.REIMPORT.DXF", target=info["sketch"], file=changed)
    solid = doc.getObject(info["extrusion"])
    check(abs(solid.Shape.Volume - 14000) < 1e-3, "BUG-4847: Update from File: the solid follows", solid.Shape.Volume)
    FoamApp.closeDocument(doc.Name)

    # a chosen region that moved clear of its old place in the file: said, never left behind in silence
    three = write("three", rect(0, 0, 40, 20) + rect(60, 0, 80, 20) + rect(100, 0, 110, 20))
    clear = write("three_clear", rect(0, 0, 40, 20) + rect(300, 0, 320, 20) + rect(100, 0, 115, 20))
    for chosen, volume, words in (([1], 4000, "keeps its old shape"), ([1, 2], 3000, "left out")):
        doc, facade = session()
        info = import_one(facade, three, chosen)
        result = must(facade, "DOC.REIMPORT.DXF", target=info["sketch"], file=clear)
        solid = doc.getObject(info["extrusion"])
        said = [w for w in result.warnings if solid.Label in w and "(70, 10)" in w and words in w]
        check(len(said) == 1 and abs(solid.Shape.Volume - volume) < 1e-3,
              "BUG-4847: Update from File: regions %s, the one that moved clear is named (%s)" % (chosen, words),
              (solid.Shape.Volume, result.warnings))
        check(report(result, "reimport_report").get("left_behind"), "the card's report carries it")
        FoamApp.closeDocument(doc.Name)
    doc, facade = session()
    info = import_one(facade, three, [0, 2])
    result = must(facade, "DOC.REIMPORT.DXF", target=info["sketch"], file=clear)
    check(not report(result, "reimport_report").get("left_behind")
          and abs(doc.getObject(info["extrusion"]).Shape.Volume - 11000) < 1e-3,
          "nothing is said when every chosen region is found", result.warnings)
    FoamApp.closeDocument(doc.Name)

    # overlapping outlines: three regions, a (40 x 20 less the overlap), b, and the overlap 10 x 10
    over = write("over", rect(0, 0, 40, 20) + rect(30, 10, 60, 40))
    doc, facade = session()
    info = import_one(facade, over, [2])
    sketch, solid = doc.getObject(info["sketch"]), doc.getObject(info["extrusion"])
    check(abs(solid.Shape.Volume - 1000) < 1e-3, "overlap: the shared 10 x 10 is region 3", solid.Shape.Volume)
    move(sketch, [((40, 0), (50, 0)), ((40, 20), (50, 20))])
    check(abs(solid.Shape.Volume - 2000) < 1e-3, "BUG-4847: overlap: the shared area grows to 20 x 10",
          solid.Shape.Volume)
    FoamApp.closeDocument(doc.Name)
    doc, facade = session()
    before = len(doc.Objects)
    info = report(must(facade, "SKETCH.IMPORT.DXF", file=over, extrude=True, extrude_distance=mm(10)))
    sketch, solid = doc.getObject(info["sketch"]), doc.getObject(info["extrusion"])
    check(abs(solid.Shape.Volume - 16000) < 1e-3, "overlap, all ticked: 800 + 900 - 100 mm2", solid.Shape.Volume)
    move(sketch, [((40, 0), (50, 0)), ((40, 20), (50, 20))])
    check(abs(solid.Shape.Volume - 17000) < 1e-3, "BUG-4847: overlap, all ticked: 1000 + 900 - 200 mm2",
          solid.Shape.Volume)
    # an outline opened while it is edited keeps the last solid
    line = corner(sketch, 0, 0)[0]
    kept = sketch.Geometry[line]
    sketch.delGeometry(line)
    doc.recompute()
    check(solid.Shape.Volume > 1000 and solid.isValid(), "an opened outline leaves a valid solid", solid.Shape.Volume)
    sketch.addGeometry(kept, False)
    doc.recompute()
    check(abs(solid.Shape.Volume - 17000) < 1e-3, "closed again, the solid is whole", solid.Shape.Volume)
    FoamApp.closeDocument(doc.Name)
    doc, facade = session()
    import_one(facade, over, [2])
    must(facade, "DOC.HISTORY.UNDO")
    check(len(doc.Objects) == before, "one undo takes the import back", [o.Name for o in doc.Objects])
    FoamApp.closeDocument(doc.Name)


def off_layers():
    from foamcad.cad.dxf_import import preview_dxf

    text = C.dxf(rect(0, 0, 40, 20, "PLATE") + rect(60, 0, 80, 20, "NOTES") + rect(100, 0, 110, 20, "COLD"),
                 layers=("PLATE", "NOTES", "COLD"))
    text = text.replace("NOTES\n 70\n0\n 62\n7\n", "NOTES\n 70\n0\n 62\n-7\n", 1)
    text = text.replace("COLD\n 70\n0\n", "COLD\n 70\n1\n", 1)
    path = WORK / "off.dxf"
    path.write_text(text, encoding="utf-8")
    seen = preview_dxf(str(path))
    check(seen.get("hidden_layers") == ["COLD", "NOTES"], "BUG-4864: the preview names the layers off or frozen",
          seen.get("hidden_layers"))
    doc, facade = session()
    result = must(facade, "SKETCH.IMPORT.DXF", file=str(path))
    check(any("COLD, NOTES" in w for w in result.warnings), "BUG-4864: importing them is said", result.warnings)
    result = must(facade, "SKETCH.IMPORT.DXF", file=str(path), layers=["PLATE"])
    check(not any("COLD" in w for w in result.warnings), "without them there is nothing to say", result.warnings)
    must(facade, "CAD.SKETCH.CONSTRAINT.ADD", sketch=result.created[0].identifier, constraint="distance",
         geometry=0, value=mm(40))
    out = str(WORK / "record.dxf")
    must(facade, "SKETCH.EXPORT.DXF", sketch=result.created[0].identifier, file=out)
    broken = Path(out).read_text(encoding="cp1252").replace("FCC0:{", "FCC0:<", 1)
    check("FCC0:<" in broken, "the exported file holds a constraint record")
    Path(out).write_text(broken, encoding="cp1252")
    check(bool(preview_dxf(out).get("notes")), "BUG-4864: the preview carries the reader's note", preview_dxf(out).get("notes"))
    result = must(facade, "SKETCH.IMPORT.DXF", file=out)
    check(any("constraint record is damaged" in w for w in result.warnings), "BUG-4864: the import says it too",
          result.warnings)
    FoamApp.closeDocument(doc.Name)


def settings():
    first = write("set", rect(0, 0, 40, 20, "A") + rect(60, 0, 80, 20, "B"), layers=("A", "B"))
    second = write("set2", rect(0, 0, 50, 20, "A") + rect(60, 0, 80, 20, "B"), layers=("A", "B"))
    doc, facade = session()
    info = report(must(facade, "SKETCH.IMPORT.DXF", file=first, scale=2.0, anchor="center", layers=["A"],
                       origin=[mm(5), mm(0)]))
    sketch = doc.getObject(info["sketch"])
    must(facade, "DOC.REIMPORT.DXF", target=sketch.Name, file=second)
    box = sketch.Shape.BoundBox
    got = [round(v, 4) for v in (box.XMin, box.YMin, box.XMax, box.YMax)]
    check(got == [-45, -20, 55, 20], "BUG-4762: an update without settings uses those of the import", got)
    must(facade, "DOC.REIMPORT.DXF", target=sketch.Name, file=first, scale=1.0, layers=["A", "B"], anchor="origin",
         origin=[mm(0), mm(0)])
    box = sketch.Shape.BoundBox
    got = [round(v, 4) for v in (box.XMin, box.YMin, box.XMax, box.YMax)]
    check(got == [0, 0, 80, 20], "given settings still win", got)
    FoamApp.closeDocument(doc.Name)


def limits():
    source = write("limits", rect(0, 0, 40, 20))
    for plane in ("XY", "XZ", "YZ"):
        doc, facade = session()
        info = report(must(facade, "SKETCH.IMPORT.DXF", file=source, plane=plane, offset=mm(100), sync_regions=False))
        out = str(WORK / ("limits_%s.dxf" % plane))
        payload = report(must(facade, "SKETCH.EXPORT.DXF", sketch=info["sketch"], file=out), "dxf_export")
        tags = [line.strip() for line in Path(out).read_text(encoding="cp1252").splitlines()]
        got = []
        for name in ("$EXTMIN", "$EXTMAX"):
            at = tags.index(name)
            got += [float(tags[at + 2]), float(tags[at + 4])]
        check(got == [0, 0, 40, 20], "BUG-4865: %s sketch 100 mm off its plane: limits 40 x 20" % plane, got)
        check([round(v, 6) for v in payload["bbox_mm"]] == [0, 0, 40, 20], "BUG-4865: %s: the report's box" % plane,
              payload["bbox_mm"])
        FoamApp.closeDocument(doc.Name)


for step in (region_numbers, follows, off_layers, settings, limits):
    try:
        step()
    except Exception as exc:  # noqa: BLE001 - a crash is a failure, not a silent skip
        traceback.print_exc()
        check(False, "%s ran to its end" % step.__name__, repr(exc))
print("RESULT: %d passed, %d failed" % (count[0] - len(failed), len(failed)), flush=True)
if failed:
    raise SystemExit(1)
