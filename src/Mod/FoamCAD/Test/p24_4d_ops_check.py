# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-D (BUG-2765 Draft half, BUG-3008): the typed ops of the native buttons, headless.

Each op runs through the facade on a real document and the result is checked against expectations written out
here (world coordinates of the working planes, node lists, the packed colour the Annotation Styles editor stores,
cell contents, IFC map entries), not read back from the handler. Refusals are checked to be refusals with a reason.
Every op that changes the model is checked to add exactly one undo step.

Run: FoamCADCmd on this file (it runs at import; FoamCADCmd does not fire __main__).
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

MM = lambda v: Quantity(float(v), "mm")  # noqa: E731
DEG = lambda v: Quantity(float(v), "deg")  # noqa: E731
P = lambda *c: [MM(v) for v in c]  # noqa: E731
results = []
docs = []


def check(label, condition, detail=""):
    results.append({"label": label, "ok": bool(condition), "detail": str(detail)})
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % (detail,)) if detail else ""),
          flush=True)


def fresh(name):
    """A fresh document and facade per case (unique object names, nothing shared between rows)."""
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    docs.append(doc)
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
    return doc, run


def payload(result, kind):
    found = [a.payload for a in result.artifacts if a.kind == kind]
    return found[-1] if found else {}


def near(a, b, tol=1e-6):
    return abs(a - b) <= tol


def vec(v, x, y, z, tol=1e-6):
    return near(v.x, x, tol) and near(v.y, y, tol) and near(v.z, z, tol)


def one_step(doc, before, label):
    check(f"{label}: one undo step", doc.UndoCount == before + 1, (before, doc.UndoCount))


def case(name):
    def wrap(fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - a crash in one case is that case's failure
            import traceback  # noqa: PLC0415

            check(f"{name}: ran", False, f"{type(exc).__name__}: {exc} | "
                  + " / ".join(traceback.format_exc().strip().splitlines()[-6:]))
        return fn
    return wrap


# --------------------------------------------------------------------------------------------- Select Plane


@case("select plane")
def _select_plane():
    doc, run = fresh("P24D_Plane")
    for plane, offset, end in (("XY", None, (10, 5, 0)), ("XZ", None, (10, 0, 5)), ("YZ", None, (0, 10, 5)),
                               ("XZ", 7, (10, -7, 5)), ("xy", 3, (10, 5, 3))):
        extra = {} if offset is None else {"plane_offset": MM(offset)}
        before = doc.UndoCount
        r = run("DRAFT.DRAW", kind="line", points=[P(0, 0), P(10, 5)], plane=plane, **extra)
        obj = doc.getObject(r.created[0].identifier) if r.succeeded and r.created else None
        verts = [v.Point for v in obj.Shape.Vertexes] if obj else []
        start = tuple(c * (offset or 0) for c in {"XY": (0, 0, 1), "XZ": (0, -1, 0), "YZ": (1, 0, 0)}[plane.upper()])
        ok = len(verts) == 2 and any(vec(v, *start) for v in verts) and any(vec(v, *end) for v in verts)
        check(f"line on {plane} offset {offset}: (0,0)->{start}, (10,5)->{end} in world", r.succeeded and ok,
              (r.message, [tuple(round(c, 6) for c in v) for v in verts]))
        if r.succeeded:
            one_step(doc, before, f"line on {plane}")
    r = run("DRAFT.DRAW", kind="wire", points=[P(0, 0), P(10, 0), P(10, 10)], plane="YZ")
    obj = doc.getObject(r.created[0].identifier) if r.succeeded else None
    check("wire on YZ: every node has x = 0 and the shape lies in YZ",
          obj is not None and all(near(v.Point.x, 0) for v in obj.Shape.Vertexes)
          and any(vec(v.Point, 0, 10, 10) for v in obj.Shape.Vertexes), r.message)
    run("CAD.PRIMITIVE.CREATE", kind="box", name="PlaneBox", length=MM(10), width=MM(10), height=MM(10))
    box = doc.getObject("PlaneBox")
    top = next(i for i, f in enumerate(box.Shape.Faces, 1) if near(f.CenterOfMass.z, 10))
    r = run("DRAFT.DRAW", kind="rectangle", points=[P(1, 1)], width=MM(4), height=MM(3), plane=f"PlaneBox.Face{top}",
            plane_offset=MM(2))
    obj = doc.getObject(r.created[0].identifier) if r.succeeded else None
    check("rectangle on the box top face offset 2: every corner at z = 12",
          obj is not None and all(near(v.Point.z, 12) for v in obj.Shape.Vertexes)
          and near(obj.Shape.Area, 12.0), (r.message, obj and [v.Point for v in obj.Shape.Vertexes]))
    check("the artifact names the plane and its normal",
          r.succeeded and payload(r, "draft_draw").get("plane_axis") == [0.0, 0.0, 1.0], payload(r, "draft_draw"))
    run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="PlaneCyl", radius=MM(5), height=MM(10))
    for bad, why in (({"plane": "QQ"}, "plane"), ({"plane_offset": MM(2)}, "plane_offset needs a plane"),
                     ({"plane": "PlaneCyl.Face1"}, "not planar"), ({"plane": "PlaneBox.Face99"}, "no Face99")):
        r = run("DRAFT.DRAW", kind="line", points=[P(0, 0), P(1, 1)], **bad)
        check(f"plane refusal {bad}: refused with '{why}'", not r.succeeded and why in r.message, r.message)
    r = run("DRAFT.DRAW", kind="line", points=[P(0, 0), P(10, 5)])
    obj = doc.getObject(r.created[0].identifier) if r.succeeded else None
    check("without a plane a line is unchanged: world XY, identity rotation",
          obj is not None and obj.Placement.Rotation.Angle < 1e-12
          and any(vec(v.Point, 10, 5, 0) for v in obj.Shape.Vertexes), r.message)


# ---------------------------------------------------------------------------------------------- Draft Edit


@case("draft edit")
def _draft_edit():
    doc, run = fresh("P24D_Edit")
    r = run("DRAFT.DRAW", kind="wire", points=[P(0, 0), P(10, 0), P(10, 10)], name="EditWire")
    wire = doc.getObject(r.created[0].identifier)
    before = doc.UndoCount
    r = run("DRAFT.EDIT", object=wire.Name, index=1, point=P(20, 0))
    nodes = [wire.Placement.multVec(p) for p in wire.Points]
    check("move node 1 to (20, 0)", r.succeeded and vec(nodes[1], 20, 0, 0) and len(nodes) == 3,
          (r.message, nodes))
    one_step(doc, before, "draft edit move")
    check("the wire's length follows the node: 20 + hypot(10, 10)",
          near(wire.Shape.Length, 20 + (100 + 100) ** 0.5, 1e-6), wire.Shape.Length)
    r = run("DRAFT.EDIT", object=wire.Name, action="insert", index=1, point=P(5, 5))
    nodes = [wire.Placement.multVec(p) for p in wire.Points]
    check("insert (5, 5) before node 1: 4 nodes, new node 1", r.succeeded and len(nodes) == 4
          and vec(nodes[1], 5, 5, 0) and vec(nodes[2], 20, 0, 0), (r.message, nodes))
    r = run("DRAFT.EDIT", object=wire.Name, action="delete", index=0)
    nodes = [wire.Placement.multVec(p) for p in wire.Points]
    check("delete node 0: 3 nodes starting at (5, 5)", r.succeeded and len(nodes) == 3 and vec(nodes[0], 5, 5, 0),
          (r.message, nodes))
    run("DRAFT.EDIT", object=wire.Name, action="delete", index=0)
    r = run("DRAFT.EDIT", object=wire.Name, action="delete", index=0)
    check("a 2-node wire keeps its 2 nodes (refused)", not r.succeeded and "at least 2" in r.message, r.message)
    r = run("DRAFT.EDIT", object=wire.Name, index=9, point=P(1, 1))
    check("an index past the end refused with the range", not r.succeeded and "0 to 1" in r.message, r.message)
    r = run("DRAFT.EDIT", object=wire.Name, index=0)
    check("move without a point refused", not r.succeeded and "point" in r.message, r.message)
    r = run("DRAFT.EDIT", object=wire.Name, index=0, point=P(*[(p.x, p.y) for p in wire.Points][1]))
    check("a move onto the other node refused", not r.succeeded and "same point" in r.message, r.message)
    r = run("DRAFT.DRAW", kind="circle", points=[P(0, 0)], radius=MM(5))
    r = run("DRAFT.EDIT", object=r.created[0].identifier, index=0, point=P(1, 1))
    check("a circle is refused with the CAD.FEATURE.SET pointer", not r.succeeded and "CAD.FEATURE.SET" in r.message,
          r.message)
    r = run("DRAFT.DRAW", kind="wire", points=[P(0, 0), P(10, 0)], plane="XZ", name="EditWireXZ")
    w2 = doc.getObject(r.created[0].identifier)
    r = run("DRAFT.EDIT", object=w2.Name, index=1, point=P(10, 0, 4))
    end = w2.Placement.multVec(w2.Points[1])
    check("a node of a wire on XZ moves to the world point (10, 0, 4)", r.succeeded and vec(end, 10, 0, 4),
          (r.message, end))


# ---------------------------------------------------------------------------------------- Annotation Styles


@case("annotation styles")
def _styles():
    doc, run = fresh("P24D_Style")
    before = doc.UndoCount
    r = run("DRAFT.ANNOTATION_STYLE", name="Arch50", font_size=MM(5), line_color=[1, 0, 0], decimals=1,
            arrow_type_start="Tick")
    stored = json.loads(doc.Meta.get("Draft_Style_Arch50", "{}"))
    check("create: the style is saved in the document Meta as the editor saves it",
          r.succeeded and stored.get("FontSize") == 5.0 and stored.get("LineColor") == 0xFF0000FF
          and stored.get("Decimals") == 1 and stored.get("ArrowTypeStart") == 3, (r.message, stored))
    check("create: the keys not given take Draft's defaults (all 19 keys stored)", len(stored) == 19, sorted(stored))
    check("create: a document Meta edit, not an undo step (the stock editor opens no transaction either); the "
          "facade journals it as a revision", doc.UndoCount == before and r.new_revision is not None, (before, doc.UndoCount))
    r = run("DRAFT.ANNOTATION_STYLE", name="Arch50")
    check("create a style that exists refused", not r.succeeded and "exists" in r.message, r.message)
    r = run("DRAFT.ANNOTATION_STYLE", action="update", name="Arch50", decimals=3, show_unit=False)
    stored = json.loads(doc.Meta.get("Draft_Style_Arch50", "{}"))
    check("update: decimals 3, show_unit false, font size kept",
          r.succeeded and stored.get("Decimals") == 3 and stored.get("ShowUnit") is False
          and stored.get("FontSize") == 5.0, (r.message, stored))
    r = run("DRAFT.ANNOTATION_STYLE", action="rename", name="Arch50", new_name="Arch100")
    check("rename: Arch100 saved, Arch50 gone", r.succeeded and "Draft_Style_Arch100" in doc.Meta
          and "Draft_Style_Arch50" not in doc.Meta, (r.message, sorted(doc.Meta)))
    r = run("DRAFT.DRAW", kind="dimension", points=[P(0, 0), P(10, 0), P(5, 5)])
    dim = r.created[0].identifier if r.succeeded else None
    r = run("DRAFT.ANNOTATION_STYLE", action="apply", name="Arch100", objects=[dim])
    check("apply headless refused: a display property", not r.succeeded and "GUI session" in r.message, r.message)
    r = run("DRAFT.ANNOTATION_STYLE", action="update", name="Arch100", line_color=[2, 0, 0])
    check("a colour outside 0..1 refused", not r.succeeded, r.message)
    r = run("DRAFT.ANNOTATION_STYLE", action="delete", name="Arch100")
    check("delete: the style is gone", r.succeeded and not any(k.startswith("Draft_Style_") for k in doc.Meta),
          (r.message, sorted(doc.Meta)))
    r = run("DRAFT.ANNOTATION_STYLE", action="delete", name="Nope")
    check("delete a missing style refused", not r.succeeded and "Nope" in r.message, r.message)


# -------------------------------------------------------------------------------------------- Copy / Paste


@case("object copy")
def _object_copy():
    doc, run = fresh("P24D_Copy")
    run("CAD.PRIMITIVE.CREATE", kind="box", name="CopyBox", length=MM(10), width=MM(20), height=MM(30),
        position=P(5, 0, 0))
    box = doc.getObject("CopyBox")
    before = doc.UndoCount
    r = run("CAD.OBJECT.COPY", objects=["CopyBox"])
    copies = payload(r, "object_copy").get("copies", [])
    copy = doc.getObject(copies[0]) if copies else None
    check("copy + paste of a box: one new box of the same size at the same place",
          r.succeeded and len(copies) == 1 and copy.TypeId == "Part::Box" and near(copy.Shape.Volume, 6000)
          and vec(copy.Placement.Base, 5, 0, 0) and copy.Label != box.Label, (r.message, copies))
    one_step(doc, before, "object copy")
    check("the created list names the copy", [e.identifier for e in r.created] == copies, r.created)
    run("CAD.PRIMITIVE.CREATE", kind="box", name="CutA", length=MM(10), width=MM(10), height=MM(10))
    run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="CutB", radius=MM(2), height=MM(10))
    cut = doc.addObject("Part::Cut", "CopyCut")  # fixture: a dependent object
    cut.Base, cut.Tool = doc.getObject("CutA"), doc.getObject("CutB")
    doc.recompute()
    r = run("CAD.OBJECT.COPY", objects=["CopyCut"])
    copies = payload(r, "object_copy").get("copies", [])
    types = sorted(doc.getObject(n).TypeId for n in copies)
    check("with dependencies (default): the cut and both operands are copied",
          r.succeeded and types == ["Part::Box", "Part::Cut", "Part::Cylinder"], (r.message, types))
    new_cut = next((doc.getObject(n) for n in copies if doc.getObject(n).TypeId == "Part::Cut"), None)
    check("the copied cut uses the copied operands", new_cut is not None and new_cut.Base.Name in copies
          and new_cut.Tool.Name in copies, new_cut and (new_cut.Base.Name, new_cut.Tool.Name))
    r = run("CAD.OBJECT.COPY", objects=["CopyCut"], dependencies=False)
    copies = payload(r, "object_copy").get("copies", [])
    check("dependencies false: only the cut, still on the original operands",
          r.succeeded and len(copies) == 1 and doc.getObject(copies[0]).Base.Name == "CutA", (r.message, copies))
    r = run("CAD.OBJECT.COPY", objects=["Nope"])
    check("copy of a missing object refused", not r.succeeded and "Nope" in r.message, r.message)


@case("sketch copy")
def _sketch_copy():
    doc, run = fresh("P24D_SkCopy")
    run("CAD.SKETCH.CREATE", name="SkA", plane="XY")
    run("CAD.SKETCH.CREATE", name="SkB", plane="XY")
    a, b = doc.getObject("SkA"), doc.getObject("SkB")
    run("CAD.SKETCH.GEOMETRY.CREATE", sketch="SkA", geometry="line", start=P(0, 0), end=P(10, 0))
    run("CAD.SKETCH.GEOMETRY.CREATE", sketch="SkA", geometry="line", start=P(10, 0), end=P(10, 7))
    run("CAD.SKETCH.GEOMETRY.CREATE", sketch="SkA", geometry="circle", center=P(30, 30), radius=MM(2))
    for spec in ({"constraint": "coincident", "geometry": 0, "point": 2, "other_geometry": 1, "other_point": 1},
                 {"constraint": "horizontal", "geometry": 0}, {"constraint": "vertical", "geometry": 1},
                 {"constraint": "radius", "geometry": 2, "value": MM(2)}):
        r = run("CAD.SKETCH.CONSTRAINT.ADD", sketch="SkA", **spec)
        assert r.succeeded, r.message
    kept = len(a.Constraints)
    before = doc.UndoCount
    r = run("CAD.SKETCH.GEOMETRY.COPY", sketch="SkA", geometry=[0, 1])
    new = a.Geometry[3:]
    types = sorted(c.Type for c in a.Constraints[kept:])
    check("copy two lines in the same sketch: 2 new lines at the same coordinates",
          r.succeeded and a.GeometryCount == 5 and vec(new[0].StartPoint, 0, 0, 0) and vec(new[1].EndPoint, 10, 7, 0),
          (r.message, a.GeometryCount))
    check("the constraints among them are copied (coincident, horizontal, vertical), not the circle's radius",
          types == ["Coincident", "Horizontal", "Vertical"], types)
    check("copied constraints reference the new geometry",
          all(c.First >= 3 for c in a.Constraints[kept:]), [(c.Type, c.First, c.Second) for c in a.Constraints[kept:]])
    one_step(doc, before, "sketch copy")
    r = run("CAD.SKETCH.GEOMETRY.COPY", sketch="SkA", geometry=[2], target="SkB", cut=True)
    check("cut the circle into SkB: SkA loses it, SkB has it with its radius constraint",
          r.succeeded and a.GeometryCount == 4 and b.GeometryCount == 1 and near(b.Geometry[0].Radius, 2)
          and [c.Type for c in b.Constraints] == ["Radius"], (r.message, a.GeometryCount, b.GeometryCount))
    check("cut reports both sketches modified", {e.identifier for e in r.modified} >= {"SkA", "SkB"}, r.modified)
    r = run("CAD.SKETCH.GEOMETRY.COPY", sketch="SkA", geometry=[0], cut=True)
    check("cut back into the same sketch refused", not r.succeeded and "another target" in r.message, r.message)
    r = run("CAD.SKETCH.GEOMETRY.COPY", sketch="SkA", geometry=[99])
    check("a geometry index past the end refused", not r.succeeded, r.message)


@case("auto constraints")
def _auto():
    doc, run = fresh("P24D_Auto")
    run("CAD.SKETCH.CREATE", name="SkAuto", plane="XY")
    sk = doc.getObject("SkAuto")
    run("CAD.SKETCH.GEOMETRY.CREATE", sketch="SkAuto", geometry="line", start=P(0, 0), end=P(10, 0))
    run("CAD.SKETCH.GEOMETRY.CREATE", sketch="SkAuto", geometry="line", start=P(10, 0), end=P(10, 7))
    run("CAD.SKETCH.GEOMETRY.CREATE", sketch="SkAuto", geometry="line", start=P(10, 7), end=P(2, 9))
    before = doc.UndoCount
    r = run("CAD.SKETCH.CONSTRAINT.AUTO", sketch="SkAuto")
    types = sorted(c.Type for c in sk.Constraints)
    check("auto: 2 coincident joints, line 0 horizontal, line 1 vertical, the slanted line left free",
          r.succeeded and types == ["Coincident", "Coincident", "Horizontal", "Vertical"], (r.message, types))
    one_step(doc, before, "auto constraints")
    r = run("CAD.SKETCH.CONSTRAINT.AUTO", sketch="SkAuto")
    check("auto again: nothing missing refused", not r.succeeded and "nothing was added" in r.message, r.message)
    r = run("CAD.SKETCH.CONSTRAINT.AUTO", sketch="SkAuto", kinds=["horizontal_vertical"], angle_tolerance=DEG(20))
    check("a 14 deg line becomes horizontal inside a 20 deg tolerance", r.succeeded
          and sorted(c.Type for c in sk.Constraints).count("Horizontal") == 2, r.message)
    r = run("CAD.SKETCH.CONSTRAINT.AUTO", sketch="SkAuto", kinds=["glue"])
    check("an unknown kind refused", not r.succeeded, r.message)


# --------------------------------------------------------------------------------------------- Spreadsheet


@case("spreadsheet")
def _spreadsheet():
    doc, run = fresh("P24D_Sheet")
    before = doc.UndoCount
    r = run("CAD.SPREADSHEET.CREATE", name="Dims", cells={"A1": "width", "B1": "=40mm", "B2": "=B1*2"},
            aliases={"B1": "width"})
    sheet = doc.getObject(r.created[0].identifier) if r.succeeded else None
    check("new sheet: contents, alias and a formula that follows it",
          sheet is not None and sheet.TypeId == "Spreadsheet::Sheet" and sheet.Label == "Dims"
          and sheet.getAlias("B1") == "width" and near(float(sheet.get("B2").Value), 80.0), r.message)
    one_step(doc, before, "spreadsheet create")
    r = run("CAD.SPREADSHEET.ALIAS", sheet=sheet.Name, cell="B2", alias="double")
    check("set alias B2 = double", r.succeeded and sheet.getAlias("B2") == "double", r.message)
    r = run("CAD.SPREADSHEET.ALIAS", sheet=sheet.Name, cell="A1", alias="width")
    check("an alias another cell has refused", not r.succeeded and "B1" in r.message, r.message)
    r = run("CAD.SPREADSHEET.ALIAS", sheet=sheet.Name, cell="B2", alias="")
    check("an empty alias clears it", r.succeeded and not sheet.getAlias("B2"), r.message)
    r = run("CAD.SPREADSHEET.ALIAS", sheet=sheet.Name, cell="ZZZ9", alias="x")
    check("a bad cell address refused", not r.succeeded and "cell address" in r.message, r.message)
    folder = Path(tempfile.mkdtemp(prefix="p24d_sheet_"))
    src = folder / "dims.csv"
    src.write_text("name,value\nwidth,40\nheight,25\n", encoding="utf-8")
    r = run("CAD.SPREADSHEET.IMPORT", path=str(src), delimiter="comma")
    imported = doc.getObject(r.created[0].identifier) if r.succeeded else None
    check("import a comma file: 3 rows x 2 columns, label from the file name",
          imported is not None and imported.Label == "dims" and str(imported.get("A2")) == "width"
          and near(float(imported.get("B3")), 25.0) and payload(r, "spreadsheet").get("range") == "A1:B3",
          (r.message, payload(r, "spreadsheet")))
    r = run("CAD.SPREADSHEET.IMPORT", path=str(folder / "missing.csv"))
    check("import of a missing file refused", not r.succeeded and "no file" in r.message, r.message)
    r = run("CAD.SPREADSHEET.IMPORT", path=str(src), delimiter="ab")
    check("a two-character delimiter refused", not r.succeeded and "one character" in r.message, r.message)
    out = folder / "out.csv"
    count = len(doc.Objects)
    r = run("CAD.SPREADSHEET.EXPORT", sheet=imported.Name, path=str(out), delimiter=";")
    text = out.read_text(encoding="utf-8") if out.exists() else ""
    check("export with ';': the file holds the cells; the model is unchanged",
          r.succeeded and "width;40" in text and len(doc.Objects) == count, (r.message, text))
    r = run("CAD.SPREADSHEET.EXPORT", sheet=imported.Name, path=str(out))
    check("export over an existing file refused without overwrite", not r.succeeded and "overwrite" in r.message,
          r.message)


# ------------------------------------------------------------------------------------------------------ BIM


@case("bim axes")
def _bim_axes():
    doc, run = fresh("P24D_Axis")
    before = doc.UndoCount
    r = run("CAD.BIM.AXIS", count=4, spacing=MM(2500), length=MM(9000), label="Grid A")
    axis = doc.getObject(r.created[0].identifier) if r.succeeded else None
    check("axis: 4 axes 2500 apart, 9000 long", axis is not None and list(axis.Distances) == [0, 2500, 2500, 2500]
          and near(float(axis.Length), 9000) and axis.Label == "Grid A" and len(axis.Shape.Edges) == 4,
          (r.message, axis and list(axis.Distances)))
    one_step(doc, before, "axis")
    r = run("CAD.BIM.AXIS", distances=P(0, 1000, 3000), angles=[DEG(0), DEG(0), DEG(15)], yaw=DEG(90),
            origin=P(100, 0, 0))
    ax2 = doc.getObject(r.created[0].identifier) if r.succeeded else None
    check("axis by distances and angles, turned 90 deg about Z at (100, 0, 0)",
          ax2 is not None and list(ax2.Distances) == [0, 1000, 3000] and near(list(ax2.Angles)[2], 15)
          and near(ax2.Placement.Rotation.Angle, 1.5707963267948966) and vec(ax2.Placement.Base, 100, 0, 0),
          r.message)
    r = run("CAD.BIM.AXIS", count=2, angles=[DEG(0)])
    check("one angle for two axes refused", not r.succeeded and "one angle per axis" in r.message, r.message)
    r = run("CAD.BIM.AXIS_SYSTEM", axes=[axis.Name, ax2.Name], label="System 1")
    system = doc.getObject(r.created[0].identifier) if r.succeeded else None
    check("axis system over both axis sets", system is not None and [a.Name for a in system.Axes]
          == [axis.Name, ax2.Name] and system.Label == "System 1", r.message)
    run("CAD.PRIMITIVE.CREATE", kind="box", name="NotAxis", length=MM(1), width=MM(1), height=MM(1))
    r = run("CAD.BIM.AXIS_SYSTEM", axes=[axis.Name, "NotAxis"])
    check("an axis system over a box refused", not r.succeeded and "NotAxis" in r.message, r.message)


@case("bim ifc dialogs")
def _bim_ifc():
    doc, run = fresh("P24D_Ifc")
    r = run("CAD.BIM.WALL", start=P(0, 0, 0), end=P(4000, 0, 0), label="W1")
    wall = doc.getObject(r.created[0].identifier)
    r = run("CAD.BIM.STRUCTURE", kind="column", position=P(0, 2000, 0), label="C1")
    column = doc.getObject(r.created[0].identifier)
    before = doc.UndoCount
    r = run("CAD.BIM.CLASSIFICATION", objects=[wall.Name, column.Name], code="Uniclass Pr_20_93")
    check("classification of two elements: StandardCode written on both",
          r.succeeded and wall.StandardCode == "Uniclass Pr_20_93" and column.StandardCode == "Uniclass Pr_20_93",
          r.message)
    one_step(doc, before, "classification")
    r = run("CAD.BIM.CLASSIFICATION", objects=[wall.Name], label="North wall")
    check("classification dialog label edit", r.succeeded and wall.Label == "North wall", r.message)
    r = run("CAD.BIM.CLASSIFICATION", objects=[wall.Name, column.Name], label="X")
    check("a label for two objects refused", not r.succeeded and "single object" in r.message, r.message)
    run("CAD.PRIMITIVE.CREATE", kind="box", name="PlainBox", length=MM(1), width=MM(1), height=MM(1))
    r = run("CAD.BIM.CLASSIFICATION", objects=["PlainBox"], code="X")
    check("a plain box takes no classification (refused)", not r.succeeded and "not a BIM element" in r.message,
          r.message)
    before = doc.UndoCount
    r = run("CAD.BIM.IFC_PROPERTIES", objects=[wall.Name], set=[
        {"name": "FireRating", "pset": "Pset_WallCommon", "type": "IfcLabel", "value": "REI60"},
        {"name": "ThermalTransmittance", "pset": "Pset_WallCommon", "type": "IfcThermalTransmittanceMeasure",
         "value": "0.24"}])
    props = dict(wall.IfcProperties)
    check("IFC properties: two entries in the dialog's encoding",
          r.succeeded and props.get("FireRating;;Pset_WallCommon") == "IfcLabel;;REI60"
          and props.get("ThermalTransmittance;;Pset_WallCommon") == "IfcThermalTransmittanceMeasure;;0.24",
          (r.message, props))
    one_step(doc, before, "ifc properties")
    r = run("CAD.BIM.IFC_PROPERTIES", objects=[wall.Name], set={"name": "FireRating", "pset": "Pset_WallCommon",
                                                                   "type": "IfcLabel", "value": "REI90"},
            remove=["ThermalTransmittance"])
    props = dict(wall.IfcProperties)
    check("change one, remove the other", r.succeeded and props == {"FireRating;;Pset_WallCommon": "IfcLabel;;REI90"},
          (r.message, props))
    r = run("CAD.BIM.IFC_PROPERTIES", objects=[wall.Name], set={"name": "X", "pset": "P", "type": "IfcBanana"})
    check("an IFC type the dialog does not offer refused", not r.succeeded and "IfcBanana" in r.message, r.message)
    r = run("CAD.BIM.IFC_PROPERTIES", objects=[wall.Name], remove="Nope")
    check("removing a missing property refused", not r.succeeded and "Nope" in r.message, r.message)
    import Arch  # noqa: PLC0415 - fixture: an Arch material (no facade op makes one yet)

    material = Arch.makeMaterial("Concrete")
    doc.recompute()
    choices = list(column.getEnumerationsOfProperty("IfcType"))
    target = "Pile" if "Pile" in choices else choices[1]
    before = doc.UndoCount
    r = run("CAD.BIM.IFC_ELEMENTS", elements=[{"object": column.Name, "ifc_type": target, "material": material.Name},
                                              {"object": wall.Name, "material": material.Name}])
    check(f"IFC elements: column filed as {target} with concrete, wall concrete, in one step",
          r.succeeded and column.IfcType == target and column.Material == material and wall.Material == material,
          r.message)
    one_step(doc, before, "ifc elements")
    r = run("CAD.BIM.IFC_ELEMENTS", elements=[{"object": wall.Name, "ifc_type": "Banana"}])
    check("an IFC class the element does not accept refused", not r.succeeded and "Banana" in r.message, r.message)
    r = run("CAD.BIM.IFC_ELEMENTS", elements=[{"object": wall.Name, "material": "PlainBox"}])
    check("a box as material refused", not r.succeeded and "not an Arch material" in r.message, r.message)


# --------------------------------------------------------------------------------------------- Material (BUG-3186)


@case("material")
def _material():
    doc, run = fresh("P24D_Material")
    run("CAD.PRIMITIVE.CREATE", kind="box", name="MatBox", length=MM(10), width=MM(10), height=MM(10))
    run("CAD.PRIMITIVE.CREATE", kind="box", name="MatBox2", length=MM(10), width=MM(10), height=MM(10))
    box, box2 = doc.getObject("MatBox"), doc.getObject("MatBox2")
    import Materials  # noqa: PLC0415 - the card the panel would list

    card = next(m for m in Materials.MaterialManager().Materials.values() if m.Name == "Steel-C15")
    before = doc.UndoCount
    r = run("CAD.MATERIAL.SET", objects=["MatBox", "MatBox2"], material="Steel-C15")
    info = payload(r, "material")
    check("Steel-C15 by name on two boxes, as the Material panel writes it",
          r.succeeded and box.ShapeMaterial.UUID == card.UUID and box2.ShapeMaterial.UUID == card.UUID
          and info.get("objects") == ["MatBox", "MatBox2"] and info.get("previous", {}).get("MatBox") == "Default",
          (r.message, info))
    one_step(doc, before, "material")
    check("the modified list names both boxes", sorted(e.identifier for e in r.modified) == ["MatBox", "MatBox2"],
          r.modified)
    doc.undo()
    check("undo puts the Default card back", box.ShapeMaterial.Name == "Default", box.ShapeMaterial.Name)
    r = run("CAD.MATERIAL.SET", objects="MatBox", material=card.UUID)
    check("by UUID", r.succeeded and box.ShapeMaterial.UUID == card.UUID, r.message)
    # PLAN-034 R4b: "Steel" is a name of FoamCAD's earlier table, so it is the library material (name, id and
    # density on the part), not the stock cards that share the name; the card stays as it was.
    r = run("CAD.MATERIAL.SET", objects="MatBox", material="Steel")
    check("an earlier FoamCAD name sets the library material: name, id and density on the part",
          r.succeeded and box.FoamCADMaterial == "Steel" and box.FoamCADMaterialId == "metals_steel"
          and abs(box.FoamCADDensity - 7800.0) < 1e-9 and box.ShapeMaterial.UUID == card.UUID
          and payload(r, "material").get("id") == "metals_steel", (r.message, payload(r, "material")))
    r = run("CAD.MATERIAL.SET", objects="MatBox", material="aluminium_6061_t6")
    check("a library id sets the library material",
          r.succeeded and box.FoamCADMaterialId == "aluminium_6061_t6" and abs(box.FoamCADDensity - 2700.0) < 1e-9,
          (r.message, payload(r, "material")))
    r = run("CAD.MATERIAL.SET", objects="MatBox", material="Unobtainium")
    check("an unknown card refused", not r.succeeded and "Unobtainium" in r.message, r.message)
    r = run("CAD.SPREADSHEET.CREATE", name="MatSheet")
    sheet = r.created[0].identifier if r.succeeded and r.created else "Spreadsheet"
    r = run("CAD.MATERIAL.SET", objects=sheet, material="Steel-C15")
    check("an object without ShapeMaterial (a spreadsheet) refused",
          not r.succeeded and "ShapeMaterial" in r.message, r.message)


# --------------------------------------------------------------------------------------------- BIM element edit (BUG-3162)


@case("bim element edit batch")
def _bim_element_batch():
    """The BIM element edit form's Done (Gui/bim_panel.element_edit_steps): one CAD.BATCH of CAD.FEATURE.SET and
    CAD.BIM.ELEMENT.SET, one undo step (the live bim_element_edit check found the batch refused it)."""
    doc, run = fresh("P24D_BimEdit")
    l1 = run("CAD.BIM.LEVEL", label="L1").created[0].identifier
    l2 = run("CAD.BIM.LEVEL", label="L2", elevation=MM(3000)).created[0].identifier
    wall = run("CAD.BIM.WALL", start=P(0, 0, 0), end=P(4000, 0, 0), height=MM(2500), level=l1,
               label="EditWall").created[0].identifier
    before = doc.UndoCount
    r = run("CAD.BATCH", steps=[
        {"id": "set0", "operation": "CAD.FEATURE.SET", "params": {"object": wall, "property": "Height",
                                                                  "value": MM(2800)}},
        {"id": "element", "operation": "CAD.BIM.ELEMENT.SET", "params": {"element": wall, "level": l2}}])
    w = doc.getObject(wall)
    check("Done's batch: height 2800 and level L2 in one CAD.BATCH",
          r.succeeded and abs(float(w.Height) - 2800.0) < 1e-6 and w in doc.getObject(l2).Group
          and w not in doc.getObject(l1).Group, r.message)
    one_step(doc, before, "bim element edit batch")


failed = [r for r in results if not r["ok"]]
print(f"p24_4d_ops_check: {len(results) - len(failed)} pass / {len(failed)} fail", flush=True)
out = os.environ.get("P24_CHECK_EVIDENCE")
if out:
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / "p24_4d_ops_check.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
for d in docs:
    FoamApp.closeDocument(d.Name)
if failed:
    raise RuntimeError("; ".join(r["label"] for r in failed))
