# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-31-4: parts of two files whose bodies have the same names keep their own shape, names, colours and boundaries.

PartA and PartB (one volume, other sizes) are linked into an assembly of a third file, which holds a body of its own
that has the same name and carries the named regions. What each written file holds is compared with the model, for
bodies of the same names and, as the control, for bodies of different names.

Run: Distribution/run_checks.py --filter p38_same_names_export_native_check
"""
import json
import os
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from p38_export_cases import Model, at, check, finish, ifc_box, ifc_file, part, span  # noqa: E402
from p38_world import watchdog  # noqa: E402

import FoamApp  # noqa: E402
import Import  # noqa: E402
import Mesh  # noqa: E402

RED, BLUE, GREEN = (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)
SIZES = {"A": (60, 20, 10), "B": (30, 20, 20), "Own": (25, 10, 10)}
#: Where each stands in the assembly's file.
PLACES = {"A": 0, "B": 200, "Own": 400}
WHERE = {(PLACES[n], 0, 0, PLACES[n] + x, y, z): n for n, (x, y, z) in SIZES.items()}
FOLDER = tempfile.mkdtemp(prefix="p38_")


def body(doc, name, size, component=False, **attributes):
    obj = doc.addObject("Part::Box", name)
    obj.Length, obj.Width, obj.Height = size
    kinds = {"FileColours": "App::PropertyColorList", "FileFaceNames": "App::PropertyStringList",
             "Layer": "App::PropertyString", "Number": "App::PropertyString"}
    for key, value in attributes.items():
        obj.addProperty(kinds[key], key)
        setattr(obj, key, value)
    if component:
        obj = part(doc, "Component", at(), obj)
    doc.recompute()
    return obj


class World(Model):
    def __init__(self, same, attributes=({}, {}), own=True, component=False, order="AB"):
        self.sources = []
        for label, given in zip("AB", attributes):
            source = Model()
            obj = body(source.doc, "Body" if same else "Body" + label, SIZES[label], component, **given)
            if component and not same:
                obj.Label = "Component" + label
            source.doc.saveAs(os.path.join(FOLDER, "%s.FCStd" % source.doc.Name))
            self.sources.append((source, obj))
        super().__init__()
        self.doc.saveAs(os.path.join(FOLDER, "%s.FCStd" % self.doc.Name))
        self.asm = self.made("CAD.ASSEMBLY.CREATE", name="Asm")
        for label in order:
            source, obj = self.sources["AB".index(label)]
            link = self.made("CAD.ASSEMBLY.INSERT", assembly=self.asm.Name, source=obj.Name,
                             source_document=source.doc.Name, name="Of" + label, fix_first=False)
            link.Placement = at(PLACES[label])
        self.own = None
        if own:
            self.own = body(self.doc, "Body", SIZES["Own"])
            self.own.Placement = at(PLACES["Own"])
        self.doc.recompute()

    def region(self, name, obj, faces):
        result = self.run("SEM.SURFACE.CREATE", name=name, role="wall",
                          members=["%s.Face%d" % (obj.Name, n) for n in faces])
        if not result.succeeded:
            raise RuntimeError(result.message)

    def close(self):
        super().close()
        for source, _obj in self.sources:
            source.close()


def bounds(shape):
    box = shape.BoundBox
    return tuple(round(v) for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax))


def read(path):
    """{"A"|"B"|"Own"|bounds: (face names, colours)} of a STEP or IGES file, with the bodies where they stand."""
    doc = FoamApp.newDocument("Back", hidden=True, temp=True)
    try:
        info = {row[0].Name: row for row in Import.insert(str(path), doc.Name, merge=False, useLinkGroup=False, mode=0,
                                                          faceNames=True) or ()}
        doc.recompute()
        found = {}
        for obj in doc.Objects:
            if obj.isDerivedFrom("Part::Feature") and not obj.Shape.isNull():
                shape = obj.Shape.copy()
                shape.Placement = obj.getGlobalPlacement()
                row = info.get(obj.Name)
                key = WHERE.get(bounds(shape), bounds(shape))
                found["%s twice" % (key,) if key in found else key] = (
                    sorted({n for n in row[2] if n}) if row else [],
                    sorted({tuple(round(float(v)) for v in c[:3]) for c in row[1]}) if row else [])
        return found
    finally:
        FoamApp.closeDocument(doc.Name)


def read_glb(path):
    """{part: primitive names} by the size of each mesh in its node's place."""
    import struct

    raw = Path(path).read_bytes()
    tree = json.loads(raw[20:20 + struct.unpack("<I", raw[12:16])[0]])
    found = {}

    def walk(index, moved):
        node = tree["nodes"][index]
        if "matrix" in node:
            moved = moved + 1000 * node["matrix"][12]
        moved += 1000 * node.get("translation", (0,))[0]
        if "mesh" in node:
            rows = tree["meshes"][node["mesh"]]["primitives"]
            corners = [c for r in rows for c in (tree["accessors"][r["attributes"]["POSITION"]][k] for k in ("min", "max"))]
            low_high = span([(1000 * x, -1000 * z, 1000 * y) for x, y, z in corners])
            low_high[0] += moved
            low_high[3] += moved
            key = tuple(round(v) for v in low_high)
            found[WHERE.get(key, key)] = sorted({r.get("extras", {}).get("name") for r in rows} - {None})
        for child in node.get("children", ()):
            walk(child, moved)

    for root in tree["scenes"][0]["nodes"]:
        walk(root, 0.0)
    return found


def named(names):
    return ["%s%d" % (names, n) for n in range(1, 7)]


WAYS = (("STEP", "step", {}), ("STEP in inches", "step", {"unit": "INCH"}), ("STEP in a frame", "step", {"frame": "Frame"}),
        ("IGES", "igs", {}))


def both(run):
    """*run* for bodies of different names (the control) and of the same names."""
    def part_():
        for same in (False, True):
            run("same names" if same else "control: other names", same)
    part_.__name__ = run.__name__
    return part_


@both
def shapes(title, same):
    """Two parts of one volume: each stands in its place, in every format."""
    for order in ("AB", "BA"):
        world = World(same, order=order, own=False)
        world.doc.addObject("App::Part", "Frame")
        for label, ext, params in WAYS:
            result, path = world.export(ext, objects=[world.asm.Name], **params)
            found = sorted(read(path), key=str) if result.succeeded else result.message
            if ext == "igs" and result.succeeded:  # the file holds faces
                import Part
                faces = Part.read(str(path)).Faces
                found = [WHERE.get(k, k) for k in (bounds(Part.makeCompound([f for f in faces if test(f.BoundBox.XMax)]))
                                                   for test in (lambda x: x < 100, lambda x: x > 100))]
            check("%s, %s first: %s" % (title, order[0], label), found == ["A", "B"], found)
        result, path = world.export("glb", objects=[world.asm.Name])
        found = sorted(read_glb(path), key=str) if result.succeeded else result.message
        check("%s, %s first: glTF" % (title, order[0]), found == ["A", "B"], found)
        for ext in ("stl", "obj", "3mf", "ply"):
            result, path = world.export(ext, objects=[world.asm.Name])
            found = ([sorted((WHERE.get(k, k) for k in (tuple(round(v) for v in (
                b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax)) for b in (
                    m.BoundBox for m in Mesh.Mesh(str(path)).getSeparateComponents()))), key=str)]
                     if result.succeeded else result.message)
            check("%s, %s first: %s" % (title, order[0], ext), found == [["A", "B"]], found)
        world.close()


@both
def attributes(title, same):
    """Face names, colours, layers and user properties stay with their part; a coloured body has one colour or several."""
    several = [RED, RED, GREEN, GREEN, GREEN, GREEN]
    for what, a, b, wanted in (
            ("one colour each", [RED], [BLUE], ([(1, 0, 0)], [(0, 0, 1)])),
            ("several colours", several, [BLUE] * 6, ([(0, 1, 0), (1, 0, 0)], [(0, 0, 1)]))):
        world = World(same, ({"FileColours": a, "FileFaceNames": named("a"), "Layer": "LA"},
                             {"FileColours": b, "FileFaceNames": named("b"), "Layer": "LB"}), own=False)
        world.doc.addObject("App::Part", "Frame")
        for label, ext, params in WAYS:
            result, path = world.export(ext, objects=[world.asm.Name], **params)
            found = read(path) if result.succeeded else result.message
            if ext == "igs" and result.succeeded:
                text = "".join(line[:64] for line in open(path, encoding="latin-1") if line[72:73] == "P")
                found = [name for name in named("a") + named("b") if name not in text]
                check("%s, %s: %s: every face name" % (title, what, label), not found, found)
                continue
            check("%s, %s: %s" % (title, what, label), found == {"A": (named("a"), wanted[0]), "B": (named("b"), wanted[1])},
                  found)
            if result.succeeded:
                text = Path(path).read_text(encoding="latin-1")
                layers = sorted(set(re.findall(r"PRESENTATION_LAYER_ASSIGNMENT\('(\w+)'", text)))
                check("%s, %s: %s: the layers" % (title, what, label), layers == ["LA", "LB"], layers)
        result, path = world.export("glb", objects=[world.asm.Name])
        found = read_glb(path) if result.succeeded else result.message
        check("%s, %s: glTF" % (title, what), found == {"A": named("a"), "B": named("b")}, found)
        world.close()


@both
def alone_and_lent(title, same):
    """One part is a single named face (written as a shell), the other a body: neither takes the other's treatment."""
    from foamcad.publish import handlers as H

    world = World(same, ({"FileFaceNames": named("a")}, {}), own=False)
    faces = [(obj, [], named("a")) for _source, obj in world.sources[:1]]
    lone, located = H._lone_named_faces(faces), H._located_named_faces(faces)
    with H._framed_copies([world.asm], faces, (), None, 1.0, lone, located) as (copies, new_faces, _styles):
        found = [WHERE.get(bounds(copy.Shape)) for copy, _colours, _names in new_faces]
    check("%s: loose copies: the names go to A" % title, found == ["A"], found)
    world.close()


@both
def properties(title, same):
    """A user property goes to the product of its own part, or is named as not written."""
    world = World(same, ({"Number": "A-1"}, {"Number": "B-1"}), own=False)
    result, path = world.export("step", objects=[world.asm.Name])
    rows = result.artifacts[-1].payload["user_properties"] if result.succeeded else {}
    found = sorted(r["value"] for r in rows.get("carried", ())) if rows else result.message
    lost = len(rows.get("not_carried", ()))
    check("%s: both properties are in the file, or named as lost" % title,
          found == ["A-1", "B-1"] or (same and lost == 2 and not found), (found, lost))
    world.close()


@both
def boundaries(title, same):
    """The regions of the file's own body stay on it: no part of another file takes them."""
    world = World(same)
    if not same:
        world.own.Label = "Body of its own"
    world.region("inlet", world.own, [1])
    world.region("outlet", world.own, [2])
    regions = ["inlet", "outlet"]
    world.doc.addObject("App::Part", "Frame")
    for label, ext, params in WAYS[:3]:
        result, path = world.export(ext, **params)
        found = {k: v[0] for k, v in read(path).items()} if result.succeeded else result.message
        check("%s: %s" % (title, label), found == {"A": [], "B": [], "Own": regions}, found)
        for picked in ([world.asm.Name],):
            result, path = world.export(ext, objects=picked, **params)
            found = {k: v[0] for k, v in read(path).items()} if result.succeeded else result.message
            check("%s: %s, the assembly alone" % (title, label), found == {"A": [], "B": []}, found)
    result, path = world.export("glb")
    found = read_glb(path) if result.succeeded else result.message
    check("%s: glTF" % title, found == {"A": [], "B": [], "Own": regions}, found)
    result, path = world.export("stl")
    solids = {}
    if result.succeeded:
        for name, text in re.findall(r"solid (\S+)(.*?)endsolid", Path(path).read_text(), re.S):
            xs = [float(v) for v in re.findall(r"vertex (\S+)", text)]
            solids[name] = (min(xs), max(xs))
    found = {n: solids.get(n) for n in regions}
    check("%s: STL" % title, result.succeeded and all(v and v[0] >= PLACES["Own"] for v in found.values()), solids or result.message)

    # the hand-overs: every outer face has a name
    world.region("rest", world.own, [3, 4, 5, 6])
    for name in ("OfA", "OfB"):
        world.region("skin" + name, world.doc.getObject(name), range(1, 7))
    result = world.run("SEM.VOLUME.CREATE", name="fluid", members=[world.own.Name], role="fluid_volume")
    for op in ("PUB.CFD_GEOMETRY", "PUB.FOAMMESH_SECTION", "PUB.GENERATE_EXACT"):
        folder = Path(tempfile.mkdtemp())
        result = world.run(op, output_dir=str(folder))
        if not result.succeeded:
            check("%s: %s" % (title, op), False, result.message)
            continue
        wrong, files = [], [p for p in sorted(folder.rglob("*")) if p.suffix in (".stl", ".step")]
        for path in files:
            if path.suffix == ".step":
                size = 1.0
                for key, (names, _colours) in read(path).items():
                    if key != "Own" and set(names) & {"inlet", "outlet", "rest"}:
                        wrong.append((path.name, key, names))
            else:
                box = Mesh.Mesh(str(path)).BoundBox
                size = 1000.0 if box.XMax < 10 else 1.0
                if path.stem in ("inlet", "outlet", "rest") and size * box.XMin < PLACES["Own"] - 1:
                    wrong.append((path.name, box.XMin * size))
        check("%s: %s" % (title, op), files and not wrong, wrong or "no files")
    world.close()


@both
def levels(title, same):
    """IFC: a level with a linked component of each file holds both, each in its place."""
    world = World(same, own=False, component=True)
    level = world.made("CAD.BIM.LEVEL", label="Ground")
    for name in ("OfA", "OfB"):
        link = world.doc.getObject(name)
        world.asm.removeObject(link)
        level.addObject(link)
        link.Placement = at(PLACES[name[-1]])
    world.doc.recompute()
    for label, params in (("the whole model", {}), ("the level picked", {"objects": [level.Name]})):
        result, path = world.export("ifc", **params)
        found = (sorted((WHERE.get(k, k) for k in (tuple(round(v) for v in ifc_box(e))
                                                   for e in ifc_file(path).by_type("IfcElement"))), key=str)
                 if result.succeeded else result.message)
        check("%s: IFC, %s" % (title, label), found == ["A", "B"], found)
    world.close()


def answers():
    """What a walk over the parts meets: both, although they have one name."""
    from foamcad.publish import handlers as H
    from foamcad.publish.model_bodies import Survey

    world = World(True, component=True, own=False)
    for _source, obj in world.sources:
        obj.Group[0].Visibility = False
    hidden = sorted(o.Document.Name for o in Survey([world.asm]).hidden if o.Name == "Body")
    check("same names: both hidden bodies are met", len(hidden) == 2, hidden)
    import Part
    poles = [[FoamApp.Vector(10 * i, 10 * j, 3 * ((i + j) % 2)) for j in range(4)] for i in range(4)]
    surface = Part.BSplineSurface()
    surface.interpolate(poles)
    solid = Part.OffsetSurface(surface, 2.0).toShape().extrude(FoamApp.Vector(0, 0, 30))
    for source, _obj in world.sources:
        curved = source.doc.addObject("Part::Feature", "Curved")
        curved.Shape = solid
        source.doc.getObject("Component").addObject(curved)
    world.doc.recompute()
    owners = sorted(o.Document.Name for o in H._offset_surface_owners([world.asm]) if o.Name == "Curved")
    check("same names: both bodies with an offset surface are met", len(owners) == 2, owners)
    world.close()


if __name__ in ("__main__", "p38_same_names_export_native_check"):
    watchdog(170)
    raise SystemExit(finish((shapes, attributes, alone_and_lent, properties, boundaries, levels, answers)))
