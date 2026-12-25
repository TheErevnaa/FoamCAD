# SPDX-License-Identifier: LGPL-2.1-or-later
"""Models with calculated places and own file readers for the PLAN-038 export checks (p38_export_*_check, p38_ifc_*,
p38_handover_*): one body in every kind of container, and what a written file holds, in model millimetres."""
import itertools
import json
import struct
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if (HERE / "foamcad").is_dir() and str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Mesh  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V, R = FoamApp.Vector, FoamApp.Rotation
SIZE = (100, 50, 40)
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += bool(condition)
    failed += not condition
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, "" if condition or not detail else ": %s" % (detail,)),
          flush=True)


def finish(parts):
    """Run *parts*; the exit code: 1 when a line failed or a part broke off."""
    import traceback

    for part_ in parts:
        try:
            part_()
        except Exception:  # noqa: BLE001 - reported, and the other parts still run
            check("%s ran to the end" % part_.__name__, False, traceback.format_exc())
    print("%d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


def mm(v):
    return Quantity(float(v), "mm")


def at(x=0, y=0, z=0, axis=None, angle=0):
    return FoamApp.Placement(V(x, y, z), R(V(*axis), angle) if axis else R())


class Model:
    """A new document with a facade; ``build`` (document -> {object name: calculated box}) fills it."""
    count = 0

    def __init__(self, build=None):
        Model.count += 1
        self.doc = FoamApp.newDocument("P38x%d" % Model.count)
        self.graph, self.n = RevisionGraph(root_actor="user"), 0
        self.regions = RegionTable()
        self.facade = Facade(graph=self.graph, regions=self.regions, capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_families(self.facade)
        self.truth = build(self.doc) if build else {}
        self.doc.recompute()

    def run(self, op, /, **params):
        self.n += 1
        return self.facade.execute(Command(
            command_id=op, actor=Actor.USER, source=Source.API, expected_revision=self.graph.head,
            idempotency_key="p38-%s-%d" % (self.doc.Name, self.n), params=params))

    def made(self, op, /, **params):
        """The object *op* makes; the check's part ends when it makes none."""
        result = self.run(op, **params)
        if not result.succeeded or not result.created:
            raise RuntimeError("%s: %s" % (op, result.message))
        return self.doc.getObject(result.created[0].identifier)

    def wall(self, start=(0, 0, 0), end=(4000, 0, 0), **params):
        return self.made("CAD.BIM.WALL", start=[mm(v) for v in start], end=[mm(v) for v in end], **params)

    def export(self, ext, **params):
        """(result, path) of a default export to a new file; pass ``objects`` for picked ones."""
        path = Path(tempfile.mkdtemp()) / ("f." + ext)
        return self.run(OPERATIONS[ext], path=str(path), **params), path

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


OPERATIONS = {"step": "DOC.EXPORT.STEP", "igs": "DOC.EXPORT.IGES", "glb": "DOC.EXPORT.GLTF", "brep": "DOC.EXPORT.BREP",
              "stl": "DOC.EXPORT.STL", "obj": "DOC.EXPORT.OBJ", "3mf": "DOC.EXPORT.3MF", "ply": "DOC.EXPORT.PLY",
              "ifc": "PUB.IFC_EXPORT"}


# ------------------------------------------------------------------ calculated places

def span(points):
    return [f(p[i] for p in points) for f in (min, max) for i in range(3)]


def place(size, *placements):
    """The box round a body of *size* that stands in the *placements*, the outermost first."""
    points = []
    for corner in itertools.product(*[(0, d) for d in size]):
        point = V(*corner)
        for placement in reversed(placements):
            point = placement.multVec(point)
        points.append(point)
    return span(points)


def around(boxes):
    boxes = list(boxes)
    return [min(b[i] for b in boxes) for i in range(3)] + [max(b[i] for b in boxes) for i in range(3, 6)]


def near(found, wanted, tolerance=0.2):
    return (isinstance(found, (list, tuple)) and len(found) == 6
            and all(abs(a - b) <= tolerance for a, b in zip(found, wanted)))


def short(box):
    return [round(v, 1) for v in box] if isinstance(box, (list, tuple)) else box


# ------------------------------------------------------------------ models

def box(doc, name, placement=None, size=SIZE):
    obj = doc.addObject("Part::Box", name)
    obj.Length, obj.Width, obj.Height = size
    obj.Placement = placement or at()
    return obj


def body(doc, name, placement):
    obj = doc.addObject("PartDesign::Body", name)
    feature = obj.newObject("PartDesign::AdditiveBox", "In" + name)
    feature.Length, feature.Width, feature.Height = SIZE
    obj.Placement = placement
    return obj


def part(doc, name, placement, *members, kind="App::Part"):
    obj = doc.addObject(kind, name)
    for member in members:
        obj.addObject(member)
    obj.Placement = placement
    return obj


def link(doc, name, target, placement, scale=None):
    obj = doc.addObject("App::Link", name)
    obj.LinkedObject, obj.Placement = target, placement
    if scale:
        obj.ScaleVector = V(*scale)
    return obj


TURNED, TIPPED = at(1000, 0, 50, (0, 0, 1), 90), at(0, 200, 0, (1, 0, 0), 90)
SHIFTED, FAR = at(20), at(3000, 0, 100)


def loose(doc):
    box(doc, "A", TURNED)
    return {"A": place(SIZE, TURNED)}


def still_part(doc):
    part(doc, "P", at(), box(doc, "A", TURNED))
    return {"A": place(SIZE, TURNED)}


def moved_part(doc):
    part(doc, "P", FAR, box(doc, "A"))
    return {"A": place(SIZE, FAR)}


def turned_part(doc):
    part(doc, "P", TURNED, box(doc, "A", SHIFTED))
    return {"A": place(SIZE, TURNED, SHIFTED)}


def nested_parts(doc):
    part(doc, "Q", TURNED, part(doc, "P", TIPPED, box(doc, "A", SHIFTED)))
    return {"A": place(SIZE, TURNED, TIPPED, SHIFTED)}


def moved_body(doc):
    body(doc, "A", TURNED)
    return {"A": place(SIZE, TURNED)}


def body_in_part(doc):
    part(doc, "P", TURNED, body(doc, "A", SHIFTED))
    return {"A": place(SIZE, TURNED, SHIFTED)}


def assembly(doc):
    part(doc, "P", TURNED, box(doc, "A", SHIFTED), kind="Assembly::AssemblyObject")
    return {"A": place(SIZE, TURNED, SHIFTED)}


def two_parts(doc):
    other = (30, 20, 10)  # another size, so no region of one body fits the other
    part(doc, "P", TURNED, box(doc, "A"))
    part(doc, "Q", FAR, box(doc, "B", size=other))
    return {"A": place(SIZE, TURNED), "B": place(other, FAR)}


CONTAINERS = {f.__name__.replace("_", " "): f for f in (
    loose, still_part, moved_body, moved_part, turned_part, nested_parts, body_in_part, assembly, two_parts)}


def linked(doc):
    link(doc, "L", box(doc, "A"), TURNED)
    return {"L": place(SIZE, TURNED)}


def linked_scaled(doc):
    link(doc, "L", box(doc, "A"), TURNED, (1, 2, 3))
    return {"L": place((100, 100, 120), TURNED)}


def linked_in_part(doc):
    source = box(doc, "A")
    part(doc, "P", TURNED, source, link(doc, "L", source, TIPPED))
    return {"A": place(SIZE, TURNED), "L": place(SIZE, TURNED, TIPPED)}


def linked_scaled_in_part(doc):
    source = box(doc, "A")
    part(doc, "P", TIPPED, source, link(doc, "L", source, TURNED, (2, 2, 2)))
    return {"A": place(SIZE, TIPPED), "L": place((200, 100, 80), TIPPED, TURNED)}


def linked_part(doc):
    link(doc, "L", part(doc, "P", SHIFTED, box(doc, "A")), TURNED)
    return {"L": place(SIZE, TURNED)}


#: Picked by name only: a default export writes the original beside the link.
LINKS = {f.__name__.replace("_", " "): f for f in (
    linked, linked_scaled, linked_in_part, linked_scaled_in_part, linked_part)}


# ------------------------------------------------------------------ what a file holds

def _glb_points(path):
    raw = path.read_bytes()
    tree = json.loads(raw[20:20 + struct.unpack("<I", raw[12:16])[0]])
    points = []

    def matrix(node):
        if "matrix" in node:
            return FoamApp.Matrix(*[node["matrix"][c * 4 + r] for r in range(4) for c in range(4)])
        scale = FoamApp.Matrix()
        scale.scale(V(*node.get("scale", (1, 1, 1))))
        return FoamApp.Placement(V(*node.get("translation", (0, 0, 0))),
                                 R(*node.get("rotation", (0, 0, 0, 1)))).toMatrix().multiply(scale)

    def walk(index, outer):
        node = tree["nodes"][index]
        here = outer.multiply(matrix(node))
        for primitive in tree["meshes"][node["mesh"]]["primitives"] if "mesh" in node else ():
            low_high = tree["accessors"][primitive["attributes"]["POSITION"]]
            for corner in itertools.product(*zip(low_high["min"], low_high["max"])):
                point = here.multVec(V(*corner))
                points.append((1000 * point.x, -1000 * point.z, 1000 * point.y))  # glTF is in metres, Y up
        for child in node.get("children", ()):
            walk(child, here)

    for root in tree["scenes"][tree.get("scene", 0)]["nodes"]:
        walk(root, FoamApp.Matrix())
    return points


def file_box(path):
    """The box round everything in the file, in its own numbers (glTF: back in mm, Z up)."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext == ".glb":
        return span(_glb_points(path))
    if ext == ".obj":
        return span([tuple(map(float, line.split()[1:4])) for line in open(path) if line.startswith("v ")])
    bounds = (Mesh.Mesh(str(path)) if ext in (".stl", ".3mf", ".ply") else Part.read(str(path))).BoundBox
    return [bounds.XMin, bounds.YMin, bounds.ZMin, bounds.XMax, bounds.YMax, bounds.ZMax]


def file_volume(path):
    path = Path(path)
    if path.suffix.lower() == ".stl":
        return Mesh.Mesh(str(path)).Volume
    return sum(s.Volume for s in Part.read(str(path)).Solids)


def ifc_file(path):
    import ifcopenshell  # noqa: PLC0415

    return ifcopenshell.open(str(path))


def ifc_box(element):
    """The box of one IFC element in model mm, through every placement and shared shape above it."""
    import ifcopenshell.geom  # noqa: PLC0415

    settings = ifcopenshell.geom.settings()
    settings.set("use-world-coords", True)
    shape = ifcopenshell.geom.create_shape(settings, element)  # kept: its geometry dies with it
    numbers = [1000 * n for n in shape.geometry.verts]
    return span(list(zip(numbers[0::3], numbers[1::3], numbers[2::3])))
