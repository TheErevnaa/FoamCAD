# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: features on a sketch inside a moved, turned App::Part (BUG-2487).

The App::Part `Asm` sits at (100, 50, 20), turned 35 deg about (1, 1, 0). For each case its sketch (and solid)
are inside `Asm`:

- Pad, Revolve, Pocket and Groove on the Body path (body=True / groove): the new Body is made inside `Asm` (as a
  stock PartDesign Body made in an active Part), the sketch moves from `Asm` into the Body.
- Pad, Revolve, Pocket, Loft and Sweep on the Part path: the result (and the Pocket's tool) is put in `Asm`.

Each case commits in one undo step (undo leaves `Asm` as it was, redo brings the result back), the result sits in
`Asm`, its world bound box is the analytic one (the local box corners -- or, for a ring, its end circles --
taken through the Part's placement) and its volume is the analytic one. A save, reopen and recompute keeps
each result's BREP digest and world box. A Body asked for a sketch inside a non-Part group is refused in plain
words naming the sketch and the group.

BUG-2491: Transform, Deform, Trim and Project (direction and curve mode) with ``frame="world"`` on one target in
`Asm` and one at the top level match the op run per target with hand-converted numbers; without the key they are
unchanged. A later result joining `Asm` leaves the earlier mixed result and its top-level target where they are.

BUG-2493 / 2494 / 2495 (`frame_round6`): Extend up to a face or vertex of an object in another container stops
where that face is seen; Curve Trim (point), Curve Offset (normal; a curve and a face in different containers),
Deviation (points; a reference in another container) and Fill (points) read world numbers with
``frame="world"`` and keep the target frame without it; a Fill whose links sit in different frames is refused,
and one in a Part (typed points included) is held in that Part; a Move typed along the world axes
(`surface_params.in_target_frame`) moves a body in the turned Part along the world axes. Each case also shows
the old reading (raw frames) is off, so it fails on the code before the fix.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/body_in_part_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

_HERE = Path(__file__).resolve().parents[1]
if not os.environ.get("FOAMCAD_FROM_BUILD"):
    sys.path.insert(0, str(_HERE))
    for _name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
        del sys.modules[_name]  # test-hygiene-ok: a development run swaps in this tree's foamcad

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
FRAME = FoamApp.Placement(V(100, 50, 20), FoamApp.Rotation(V(1, 1, 0), 35))
passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
    return bool(condition)


def mm(v):
    return Quantity(float(v), "mm")


def point(x, y=0.0, z=0.0):
    return [mm(x), mm(y), mm(z)]


class Session:
    def __init__(self, name, doc=None):
        self.doc = doc if doc is not None else FoamApp.newDocument(name)
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
        register_all(self.facade)

    def run(self, operation, **params):
        return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head,
                                           uuid4().hex, params))

    def rect(self, name, x0, x1, z0=0.0, z1=10.0):
        """A closed rectangle in the XZ plane: sketch x is X, sketch y is Z (in the sketch's container)."""
        self.run("CAD.SKETCH.CREATE", name=name, plane="XZ", position=point(0))
        corners = [(x0, z0), (x1, z0), (x1, z1), (x0, z1)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            self.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=(mm(a[0]), mm(a[1])),
                     end=(mm(b[0]), mm(b[1])))
        return name


def digest(shape):
    """The BREP digest without the TShape flag lines (seven 0/1 digits: Free, Modified, Checked...): a shape
    rebuilt after a reopen differs from the one built in session only in the Free bit (0100000 / 1100000)."""
    if shape is None:
        return None
    lines = [line for line in shape.exportBrepToString().splitlines() if not re.fullmatch(r"[01]{7}", line)]
    return hashlib.sha1("\n".join(lines).encode()).hexdigest()[:16]


def world_box(obj):
    """`obj`'s shape (in its container's frame) bound box in the world."""
    shape = obj.Shape.copy()
    shape.Placement = obj.getGlobalPlacement().multiply(obj.Placement.inverse()).multiply(shape.Placement)
    return shape.BoundBox


def box_of(points):
    xs, ys, zs = zip(*((p.x, p.y, p.z) for p in points))
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def mapped_box(x0, y0, z0, x1, y1, z1):
    """The analytic world box of the local box (x0..x1, y0..y1, z0..z1) inside `Asm`."""
    return box_of([FRAME.multVec(V(x, y, z)) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)])


def mapped_ring(radius, z0, z1):
    """The analytic world box of a ring of outer `radius` about the local Z axis, z0..z1, inside `Asm`: each end
    circle reaches radius * sqrt(1 - a_i^2) along world axis i, a being the turned Z axis."""
    a = FRAME.Rotation.multVec(V(0, 0, 1))
    reach = [radius * math.sqrt(max(0.0, 1.0 - c * c)) for c in (a.x, a.y, a.z)]
    ends = [FRAME.multVec(V(0, 0, z)) for z in (z0, z1)]
    return (min(e.x for e in ends) - reach[0], min(e.y for e in ends) - reach[1], min(e.z for e in ends) - reach[2],
            max(e.x for e in ends) + reach[0], max(e.y for e in ends) + reach[1], max(e.z for e in ends) + reach[2])


def same_box(box, want, tol=1e-6):
    got = (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax)
    return max(abs(g - w) for g, w in zip(got, want)) <= tol


def text(box):
    return "(%s)" % ", ".join("%.4f" % c for c in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax))


def one(se):
    return [se.rect("S", 40, 50)]


def two(se):
    se.rect("S", 40, 50)
    se.run("CAD.SKETCH.CREATE", name="S2", plane="XZ", position=point(0, -30, 0))
    corners = [(40, 0), (50, 0), (50, 10), (40, 10)]
    for a, b in zip(corners, corners[1:] + corners[:1]):
        se.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="S2", geometry="line", start=(mm(a[0]), mm(a[1])),
               end=(mm(b[0]), mm(b[1])))
    return ["S", "S2"]


def swept(se):
    se.rect("S", 40, 50)
    se.run("CAD.SKETCH.CREATE", name="Path", plane="XY", position=point(0))
    se.run("CAD.SKETCH.GEOMETRY.CREATE", sketch="Path", geometry="line", start=(mm(45), mm(0)), end=(mm(45), mm(-30)))
    return ["S", "Path"]


def block(se):
    se.rect("S", 42, 48, 2, 8)
    se.run("CAD.PRIMITIVE.CREATE", kind="box", name="Blk", length=mm(20), width=mm(20), height=mm(20))
    se.doc.getObject("Blk").Placement = FoamApp.Placement(V(35, -10, -5), FoamApp.Rotation())
    return ["S", "Blk"]


def groove_volume():
    """The Groove's volume built at the top level (no Part): the reference a Part placement must not change."""
    se = Session("BodyInPartGrooveRef")
    try:
        block(se)
        se.doc.recompute()
        r = se.run("CAD.REVOLVE", profile="S", base="Blk", axis="Z", groove=True, name="Groove")
        return se.doc.getObject("Groove").getParentGeoFeatureGroup().Shape.Volume if r.succeeded else float("nan")
    finally:
        FoamApp.closeDocument(se.doc.Name)


PAD_BOX = mapped_box(40, -10, 0, 50, 0, 10)
BLOCK_BOX = mapped_box(35, -10, -5, 55, 10, 15)
LOFT_BOX = mapped_box(40, -30, 0, 50, 0, 10)
RING = math.pi * (50 ** 2 - 40 ** 2) * 10
CASES = (
    # label, op, builder, params, result to judge (the Body on the Body path), analytic box, volume
    ("Pad (Body)", "CAD.PAD", one, dict(profile="S", length=mm(10), body=True, name="Pad"), "Body", PAD_BOX, 1000.0),
    ("Pad (Part)", "CAD.PAD", one, dict(profile="S", length=mm(10), body=False, name="Pad"), "Pad", PAD_BOX, 1000.0),
    ("Revolve (Body)", "CAD.REVOLVE", one, dict(profile="S", axis="Z", body=True, name="Rev"), "Body",
     mapped_ring(50, 0, 10), RING),
    ("Revolve (Part)", "CAD.REVOLVE", one, dict(profile="S", axis="Z", name="Rev"), "Rev", mapped_ring(50, 0, 10), RING),
    ("Pocket (Body)", "CAD.POCKET", block, dict(profile="S", base="Blk", depth=mm(5), body=True, name="Pocket"),
     "Body", BLOCK_BOX, 8000.0 - 6 * 6 * 5),
    ("Pocket (Part)", "CAD.POCKET", block, dict(profile="S", base="Blk", depth=mm(5), body=False, name="Pocket"), "Pocket",
     BLOCK_BOX, 8000.0 - 6 * 6 * 5),
    ("Groove (Body)", "CAD.REVOLVE", block, dict(profile="S", base="Blk", axis="Z", groove=True, name="Groove"),
     "Body", BLOCK_BOX, None),
    ("Loft (Part)", "CAD.LOFT", two, dict(sections=["S", "S2"], solid=True, name="Loft"), "Loft", LOFT_BOX, 3000.0),
    ("Sweep (Part)", "CAD.SWEEP", swept, dict(profile="S", path="Path", solid=True, name="Sweep"), "Sweep",
     LOFT_BOX, 3000.0),
)


def in_part():
    groove = groove_volume()
    for label, op, nested, params, judged, want_box, volume in CASES:
        volume = groove if volume is None else volume
        se = Session("BodyInPart" + "".join(c for c in label if c.isalnum()))
        try:
            part = se.doc.addObject("App::Part", "Asm")
            part.Placement = FRAME
            for name in nested(se):
                part.addObject(se.doc.getObject(name))
            se.doc.recompute()
            group0 = sorted(o.Name for o in part.Group)
            undo0 = se.doc.UndoCount
            r = se.run(op, **params)
            result = se.doc.getObject(judged)
            check("%s on a sketch in the moved Part commits in one undo step (%s; %d step(s))"
                  % (label, r.message, se.doc.UndoCount - undo0), r.succeeded and se.doc.UndoCount - undo0 == 1)
            if result is None:
                check("%s: the result %s exists" % (label, judged), False)
                continue
            parent = result.getParentGeoFeatureGroup()
            outside = [o.Name for o in result.OutListRecursive if o.isDerivedFrom("App::GeoFeature")
                       and o.getParentGeoFeatureGroup() is None and o.TypeId != "App::Part"]
            check("%s: %s sits in Asm (in %s) with every input inside it too (top-level inputs: %s)"
                  % (label, judged, parent.Name if parent else "the top level", outside),
                  parent == part and not outside)
            box = world_box(result)
            shape = result.Shape
            before = digest(shape)  # as built; an undo / redo restores an equal shape with its locations split
            check("%s: world box %s is the analytic %s; volume %.4f (analytic %.4f), one valid solid"
                  % (label, text(box), tuple(round(c, 4) for c in want_box), shape.Volume, volume),
                  same_box(box, want_box) and abs(shape.Volume - volume) <= 1e-6 * volume
                  and shape.isValid() and len(shape.Solids) == 1)
            se.doc.undo()
            se.doc.recompute()
            check("%s: undo leaves Asm as it was (%s) and removes %s"
                  % (label, sorted(o.Name for o in part.Group), judged),
                  sorted(o.Name for o in part.Group) == group0 and se.doc.getObject(judged) is None)
            se.doc.redo()
            se.doc.recompute()
            result = se.doc.getObject(judged)
            check("%s: redo brings %s back in Asm at the same world box"
                  % (label, judged), result is not None and result.getParentGeoFeatureGroup() == part
                  and same_box(world_box(result), want_box))
            path = str(Path(tempfile.mkdtemp(prefix="bug2487_")) / "inpart.FCStd")
            se.doc.saveAs(path)
            FoamApp.closeDocument(se.doc.Name)
            doc = FoamApp.openDocument(path)
            se.doc = doc
            for obj in doc.Objects:
                obj.touch()
            doc.recompute()
            result = doc.getObject(judged)
            check("%s: save, reopen and recompute keep the digest %s (%s) and the world box %s"
                  % (label, before, digest(result.Shape) if result else None, text(world_box(result)) if result else None), result is not None and digest(result.Shape) == before
                  and same_box(world_box(result), want_box))
        finally:
            FoamApp.closeDocument(se.doc.Name)


def plain_refusal():
    """A Body cannot go into a non-Part container: the refusal names the sketch and the container."""
    se = Session("BodyInPartRefusal")
    try:
        se.rect("S", 40, 50)
        sketch = se.doc.getObject("S")
        grp = se.doc.addObject("App::GeometryPython", "Frame")  # a container that is not an App::Part
        grp.addExtension("App::GeoFeatureGroupExtensionPython")
        grp.addObject(sketch)
        se.doc.recompute()
        r = se.run("CAD.PAD", profile="S", length=mm(10), body=True, name="Pad")
        message = str(r.message)
        check("a sketch in a plain GeoFeatureGroup is refused in plain words naming it and the group (%s)"
              % message, not r.succeeded and "S" in message and "Frame" in message
              and "single GeoFeatureGroup" not in message)
        check("the refusal leaves no Body behind (%s)" % [o.Name for o in se.doc.Objects],
              not [o.Name for o in se.doc.Objects if o.TypeId == "PartDesign::Body"])
    finally:
        FoamApp.closeDocument(se.doc.Name)


def pick_frames():
    """BUG-2487 item 3: a view pick on an object nested in a moved Part (and in a moved Body in it) is taken to the
    world (`_pick_geometry_of`: the element through `container_frame`) and back into the frame the object's Shape
    is in (`into_frame(container_frame(obj), ...)`: what a field targeting that object fills, `pick_targets`); a
    top-level object's frame is the identity."""
    from foamcad.cad.partdesign import container_frame, into_frame

    se = Session("BodyInPartPicks")
    try:
        part = se.doc.addObject("App::Part", "Asm")
        part.Placement = FRAME
        blk = se.doc.addObject("Part::Box", "Blk")
        blk.Placement = FoamApp.Placement(V(5, 6, 7), FoamApp.Rotation(V(0, 0, 1), 20))
        part.addObject(blk)
        body = se.doc.addObject("PartDesign::Body", "Inner")
        body.Placement = FoamApp.Placement(V(-30, 10, 0), FoamApp.Rotation(V(1, 0, 0), 50))
        part.addObject(body)
        cube = se.doc.addObject("PartDesign::AdditiveBox", "Cube")
        body.addObject(cube)
        top = se.doc.addObject("Part::Box", "Top")
        se.doc.recompute()
        for obj in (blk, cube, top):
            frame = container_frame(obj)
            own = obj.Placement
            local_vertex = own.inverse().multVec(obj.Shape.Vertex1.Point)  # in the object's own coordinates
            truth = obj.getGlobalPlacement().multVec(local_vertex)
            edge = obj.getSubObject("Edge1")
            moved = edge.transformed(frame.toMatrix()) if not frame.isIdentity() else edge
            vertex = obj.getSubObject("Vertex1")
            world = (vertex.transformed(frame.toMatrix()) if not frame.isIdentity() else vertex).Point
            tangent = moved.tangentAt(moved.FirstParameter)
            back, turned = into_frame(frame, (world.x, world.y, world.z), (tangent.x, tangent.y, tangent.z))
            shape_tangent = obj.Shape.Edge1.tangentAt(obj.Shape.Edge1.FirstParameter)
            gap = (world - truth).Length
            home = (V(*back) - obj.Shape.Vertex1.Point).Length
            spin = (V(*turned) - shape_tangent).Length
            check("%s (in %s): the picked vertex reaches the world %.2e mm from the truth, and comes back into its "
                  "Shape frame %.2e mm off with its edge direction %.2e off; frame identity %s"
                  % (obj.Name, (obj.getParentGeoFeatureGroup() or obj).Name, gap, home, spin, frame.isIdentity()),
                  gap < 1e-9 and home < 1e-9 and spin < 1e-12 and frame.isIdentity() == (obj is top))
    finally:
        FoamApp.closeDocument(se.doc.Name)


def body_feature_delete():
    """BUG-2487 item 2: CAD.DELETE of a Body feature in the middle of its history, as a stock PartDesign delete:
    the next feature is relinked to what came before, one undo step, undo restores it."""
    se = Session("BodyFeatureDelete")
    try:
        se.rect("A", 0, 10)
        se.run("CAD.PAD", profile="A", length=mm(10), body=True, name="First")
        body = se.doc.getObject("First").getParentGeoFeatureGroup()
        se.rect("B", 20, 30)
        se.run("CAD.PAD", profile="B", length=mm(10), body=body.Name, name="Second")
        undo0 = se.doc.UndoCount
        r = se.run("CAD.DELETE", objects=["First"])
        second = se.doc.getObject("Second")
        check("deleting the first Pad of %s commits in one undo step (%s; %d); Second now builds on %s, the Body "
              "is Second alone (volume %.4f, tip %s)" % (body.Name, r.message, se.doc.UndoCount - undo0,
                                                       getattr(second.BaseFeature, "Name", None),
                                                       body.Shape.Volume, body.Tip.Name),
              r.succeeded and se.doc.UndoCount - undo0 == 1 and se.doc.getObject("First") is None
              and second.BaseFeature is None and abs(body.Shape.Volume - 1000.0) < 1e-6 and body.Tip == second)
        se.doc.undo()
        se.doc.recompute()
        check("undo restores First under Second (volume %.4f)" % body.Shape.Volume,
              se.doc.getObject("First") is not None and second.BaseFeature == se.doc.getObject("First")
              and abs(body.Shape.Volume - 2000.0) < 1e-6)
        r = se.run("CAD.DELETE", objects=["A"])
        check("deleting a sketch a Pad still uses is refused in plain words (%s)" % r.message,
              not r.succeeded and "A is used by First" in str(r.message))
    finally:
        FoamApp.closeDocument(se.doc.Name)


def world_pick(obj, sub):
    """What a view pick on `obj`.`sub` gives (`options_host._pick_geometry_of`): the element taken through the
    containers above `obj` -- a vertex's point, an edge's start point and direction -- in the world."""
    from foamcad.cad.partdesign import container_frame

    frame = container_frame(obj)
    element = obj.getSubObject(sub)
    if not frame.isIdentity():
        element = element.transformed(frame.toMatrix())
    if sub.startswith("Vertex"):
        return element.Point, None
    return element.Vertexes[0].Point, element.tangentAt(element.FirstParameter)


def mapped(frame, point, direction=None):
    """`pick_frame`'s numbers: the world pick in `frame` (as `options_host.target_frame` / `body_pick` do)."""
    from foamcad.cad.partdesign import into_frame

    return into_frame(frame, tuple(point), tuple(direction) if direction is not None else None)


def tup(v):
    return tuple(float(c) for c in v)


def close(a, b, tol=1e-6):
    return a is not None and b is not None and max(abs(x - y) for x, y in zip(a, b)) <= tol


def inside_world(obj, world, tol=1e-7):
    """Whether the world point lies in `obj`'s solid (its Shape is in the frame of the containers above it)."""
    from foamcad.cad.partdesign import container_frame

    return obj.Shape.isInside(container_frame(obj).inverse().multVec(world), tol, True)


def line(doc, name, start, end, part=None):
    obj = doc.addObject("Part::Line", name)
    if part is not None:  # the line's own numbers in the Part's frame, so it sits at start..end in the world
        start, end = FRAME.inverse().multVec(start), FRAME.inverse().multVec(end)
        part.addObject(obj)
    obj.X1, obj.Y1, obj.Z1 = start.x, start.y, start.z
    obj.X2, obj.Y2, obj.Z2 = end.x, end.y, end.z
    return obj


def marker(doc, name, at, part=None):
    obj = doc.addObject("Part::Vertex", name)
    if part is not None:
        at = FRAME.inverse().multVec(at)
        part.addObject(obj)
    obj.X, obj.Y, obj.Z = at.x, at.y, at.z
    return obj


def where(inner):
    return ("in Asm", "at the top level") if inner else ("at the top level", "in Asm")


def pick_targets():
    """BUG-2487 item 3: a pick fills a field in the frame its facade op reads it in -- the TARGET's -- not the
    picked reference's. One mixed case per consumer family, each both ways (target in the moved Part with the
    reference at the top level, and the reverse), run through the op and judged in the world:
    Body frame (Revolve axis: `body_pick`), one target's Shape frame (Hole centre, Draft pull, Extend to_point:
    `target_frame`), all targets' Shape frame (Transform / Deform / Project / Trim: `target_frame(picks)`) and
    the world (Helix: no target)."""
    from foamcad.cad.partdesign import container_frame, into_body_frame, shared_frame

    # -- Body frame: CAD.REVOLVE's axis_base and direction (the sketch's Body, made in its Part)
    for inner in (True, False):
        se = Session("PickRevolve%s" % inner)
        try:
            part = se.doc.addObject("App::Part", "Asm")
            part.Placement = FRAME
            se.rect("S", 40, 50)
            if inner:  # the profile in the moved Part, the axis line at the top level on the Part's Z axis
                part.addObject(se.doc.getObject("S"))
                ref = line(se.doc, "AxisLine", FRAME.multVec(V(0, 0, 0)), FRAME.multVec(V(0, 0, 20)))
                want = mapped_ring(50, 0, 10)
            else:  # the profile at the top level, the axis line in the moved Part on the world Z axis
                ref = line(se.doc, "AxisLine", V(0, 0, 0), V(0, 0, 20), part)
                want = (-50.0, -50.0, 0.0, 50.0, 50.0, 10.0)
            se.doc.recompute()
            world, direction = world_pick(ref, "Edge1")
            base, turned = into_body_frame(se.doc.getObject("S"), None, tup(world), tup(direction))
            stale = mapped(container_frame(ref), world, direction)
            r = se.run("CAD.REVOLVE", profile="S", axis=list(turned), axis_base=point(*base), body=True, name="Rev")
            body = se.doc.getObject("Rev").getParentGeoFeatureGroup() if se.doc.getObject("Rev") else None
            box = world_box(body) if body is not None else None
            check("Revolve, profile %s, axis edge %s: the pick in the Body's frame is %s along %s (the picked "
                  "line's frame gave %s); the revolution (%s) is the analytic ring %s"
                  % (where(inner) + (tuple(round(c, 6) for c in base), tuple(round(c, 6) for c in turned),
                                     tuple(round(c, 3) for c in stale[0]), r.message, text(box) if box else None)),
                  r.succeeded and close(base, (0, 0, 0)) and close(turned, (0, 0, 1)) and not close(stale[0], base)
                  and box is not None and same_box(box, want))
        finally:
            FoamApp.closeDocument(se.doc.Name)

    # -- one target's Shape frame: CAD.HOLE's position (Part hole and PartDesign hole alike)
    for inner in (True, False):
        for body in (False, True):
            se = Session("PickHole%s%s" % (inner, body))
            try:
                part = se.doc.addObject("App::Part", "Asm")
                part.Placement = FRAME
                blk = se.doc.addObject("Part::Box", "Blk")
                blk.Length, blk.Width, blk.Height = 20, 20, 10
                blk.Placement = FoamApp.Placement(V(5, 6, 7), FoamApp.Rotation(V(0, 0, 1), 20))
                if inner:
                    part.addObject(blk)
                se.doc.recompute()
                top = blk.Placement.Rotation.multVec(V(0, 0, 1))
                face = next(i + 1 for i, f in enumerate(blk.Shape.Faces) if (f.normalAt(0, 0) - top).Length < 1e-9)
                on = blk.Placement.multVec(V(7, 8, 10))  # on the top face, in Blk's Shape frame
                world = container_frame(blk).multVec(on)
                ref = marker(se.doc, "Mark", world, None if inner else part)
                se.doc.recompute()
                picked = world_pick(ref, "Vertex1")[0]
                centre = mapped(shared_frame([blk]), picked)[0]
                stale = mapped(container_frame(ref), picked)[0]
                params = dict(base="Blk", face="Face%d" % face, position=point(*centre), diameter=mm(4),
                              end_condition="through_all", name="Hole")
                if body:
                    params["body"] = True
                r = se.run("CAD.HOLE", **params)
                hole = se.doc.getObject("Hole")
                result = hole.getParentGeoFeatureGroup() if body and hole is not None else hole
                down = container_frame(blk).Rotation.multVec(top)
                inside = world - down * 5
                aside = inside + container_frame(blk).Rotation.multVec(blk.Placement.Rotation.multVec(V(1, 0, 0))) * 4
                check("Hole (%s), Blk %s, centre vertex %s: the centre in Blk's Shape frame %s (the vertex's frame "
                      "gave %s); %s: the hole is drilled through the picked point (in it: %s, 4 mm aside: %s)"
                      % (("PartDesign" if body else "Part",) + where(inner)
                         + (tuple(round(c, 6) for c in centre), tuple(round(c, 3) for c in stale), r.message,
                            inside_world(result, inside) if result else None,
                            inside_world(result, aside) if result else None)),
                      r.succeeded and result is not None and close(centre, tup(on)) and not close(stale, centre)
                      and not inside_world(result, inside) and inside_world(result, aside))
            finally:
                FoamApp.closeDocument(se.doc.Name)

    # -- all targets' Shape frame: CAD.SURFACE.TRANSFORM's axis and centre (Deform, Project, Trim read alike)
    for inner in (True, False):
        se = Session("PickTransform%s" % inner)
        try:
            part = se.doc.addObject("App::Part", "Asm")
            part.Placement = FRAME
            blk = se.doc.addObject("Part::Box", "Blk")
            blk.Placement = FoamApp.Placement(V(5, 6, 7), FoamApp.Rotation(V(0, 0, 1), 20))
            if inner:
                part.addObject(blk)
            start = V(30, -20, 40)
            ref = line(se.doc, "AxisLine", start, start + V(1, 2, 2) * 10, None if inner else part)
            se.doc.recompute()
            world, direction = world_pick(ref, "Edge1")
            centre, axis = mapped(shared_frame([blk]), world, direction)
            stale = mapped(container_frame(ref), world, direction)
            frame = container_frame(blk)
            turn = FoamApp.Rotation(direction, 90)
            want = box_of([world + turn.multVec(frame.multVec(v.Point) - world) for v in blk.Shape.Vertexes])
            r = se.run("CAD.SURFACE.TRANSFORM", source=["Blk"], mode="rotate", angle=Quantity(90.0, "deg"), axis=list(axis),
                       center=point(*centre), copy=True, name="Turned")
            turned = se.doc.getObject("Turned")
            box = world_box(turned) if turned is not None else None
            check("Transform, Blk %s, axis edge %s: axis and centre in Blk's Shape frame %s / %s (the line's frame "
                  "gave %s); the rotated copy (%s) sits at the analytic world box %s: %s"
                  % (where(inner) + (tuple(round(c, 4) for c in centre), tuple(round(c, 4) for c in axis),
                                     tuple(round(c, 3) for c in stale[0]), r.message,
                                     tuple(round(c, 4) for c in want), text(box) if box else None)),
                  r.succeeded and box is not None and same_box(box, want) and not close(stale[0], centre))
            if inner:
                other = se.doc.addObject("Part::Box", "Other")
                se.doc.recompute()
                check("targets in different frames (Blk in Asm, Other at the top level) have no single frame: "
                      "shared_frame is None and the pick stays in the world", shared_frame([blk, other]) is None)
        finally:
            FoamApp.closeDocument(se.doc.Name)

    # -- the world: CAD.CURVE.CREATE helix (a new top-level curve; no target)
    se = Session("PickHelix")
    try:
        part = se.doc.addObject("App::Part", "Asm")
        part.Placement = FRAME
        start = V(30, -20, 40)
        ref = line(se.doc, "AxisLine", start, start + V(1, 2, 2) * 10, part)
        se.doc.recompute()
        world, direction = world_pick(ref, "Edge1")
        base, axis = mapped(shared_frame([]), world, direction)
        stale = mapped(container_frame(ref), world, direction)
        r = se.run("CAD.CURVE.CREATE", kind="helix", radius=mm(5), pitch=mm(2), height=mm(10), axis=list(axis),
                   position=point(*base), name="Helix")
        helix = se.doc.getObject("Helix")
        along = helix.Placement.Rotation.multVec(V(0, 0, 1)) if helix else None
        check("Helix, axis edge in Asm: the axis stays in the world %s through %s (the line's frame gave %s); the "
              "helix (%s) is at the top level on that axis (%s at %s)"
              % (tuple(round(c, 4) for c in axis), tuple(round(c, 4) for c in base),
                 tuple(round(c, 4) for c in stale[1]), r.message, tup(along) if along else None,
                 tup(helix.Placement.Base) if helix else None),
              r.succeeded and helix is not None and helix.getParentGeoFeatureGroup() is None
              and close(tup(along), tup(V(direction).normalize())) and close(tup(helix.Placement.Base), tup(world))
              and not close(stale[1], axis))
    finally:
        FoamApp.closeDocument(se.doc.Name)


def vec(v):
    return [float(c) for c in v]


def world_shape(obj):
    """`obj`'s shape in the world (its Shape is in the frame of the containers above it)."""
    from foamcad.cad.partdesign import container_frame

    shape = obj.Shape.copy()
    frame = container_frame(obj)
    if not frame.isIdentity():
        shape.transformShape(frame.toMatrix(), True)
    return shape


def measure(shape):
    return (shape.Volume if shape.Solids else 0.0) + (shape.Area if shape.Faces else 0.0) \
        + (shape.Length if shape.Edges and not shape.Faces else 0.0)


def same_geometry(shape, parts, tol=1e-4):
    """(ok, worst distance, measures): `shape` is the pieces `parts` together, all world shapes -- every vertex of
    one within `tol` of the other both ways, and the same total volume + area (+ length for curves)."""
    import Part

    if shape is None or shape.isNull() or any(p is None or p.isNull() for p in parts):
        return False, None, None
    union = Part.Compound(parts)
    worst = max([union.distToShape(Part.Vertex(v.Point))[0] for v in shape.Vertexes]
                + [shape.distToShape(Part.Vertex(v.Point))[0] for v in union.Vertexes])
    got, want = measure(shape), sum(measure(p) for p in parts)
    return worst <= tol and abs(got - want) <= 1e-6 * max(1.0, want), worst, (round(got, 6), round(want, 6))


def placed(doc, type_id, name, world_placement, part=None):
    """A new `type_id` object at `world_placement` in the world (its own numbers in `Asm`'s frame when inside)."""
    obj = doc.addObject(type_id, name)
    if part is not None:
        part.addObject(obj)
        obj.Placement = FRAME.inverse().multiply(world_placement)
    else:
        obj.Placement = world_placement
    return obj


def bspline_patch(doc, name, corner, part=None):
    """A Part::Feature holding one untrimmed non-rational B-spline face, 40 x 40 at `corner` (world), with its
    poles written in `Asm`'s frame when inside (no Location: Deform reads the poles)."""
    import Part

    to_local = FRAME.inverse() if part is not None else FoamApp.Placement()
    rows = [[to_local.multVec(corner + V(20 * i, 20 * j, 3.0 * ((i + j) % 2))) for j in range(3)] for i in range(3)]
    surface = Part.BSplineSurface()
    surface.buildFromPolesMultsKnots(rows, [3, 3], [3, 3], [0.0, 1.0], [0.0, 1.0], False, False, 2, 2)
    obj = doc.addObject("Part::Feature", name)
    if part is not None:
        part.addObject(obj)
    obj.Shape = surface.toShape()
    return obj


def world_frame_ops():
    """BUG-2491: CAD.SURFACE.TRANSFORM, DEFORM, TRIM and CAD.CURVE.PROJECT (direction and curve mode) on two
    targets -- one in the moved, turned Asm, one at the top level -- with ONE set of
    world numbers and frame="world": each result, judged in the world, is the same op run per target with the
    numbers converted by hand into that target's frame (the Asm one on inputs inside Asm). F-21-1: the result
    belongs to the part of the first input, and without a frame key every input stands where the model shows it
    and the numbers are read in that part; both are compared with the shape calculated from the world shapes."""
    import Part
    from foamcad.cad import curve_ext
    from foamcad.cad import surface_deform as sd
    from foamcad.cad.partdesign import into_frame

    def local(p=None, d=None):
        return into_frame(FRAME, tup(p) if p is not None else None, tup(d) if d is not None else None)

    def turned(p=None, d=None):
        """The world point and direction that the numbers `p` and `d` mean in Asm."""
        return (FRAME.multVec(p) if p is not None else None,
                FRAME.Rotation.multVec(d) if d is not None else None)

    def judge(se, label, world_name, singles, default_name, calculated, home):
        """`world_name` vs the per-target results `singles` and `calculated(True)`; `default_name` vs
        `calculated(False)` (the numbers read in the first input's part). Both are held in `home` (None: the top
        level)."""
        def held(obj):
            return getattr(obj.getParentGeoFeatureGroup(), "Name", None)

        got = se.doc.getObject(world_name)
        ok, worst, sizes = same_geometry(world_shape(got) if got is not None else None,
                                         [world_shape(se.doc.getObject(n)) if se.doc.getObject(n) else None
                                          for n in singles])
        exact, gap, _ = same_geometry(world_shape(got) if got is not None else None, [calculated(True)], 1e-6)
        top = se.doc.getObject("B").getParentGeoFeatureGroup() is None
        check("%s, frame=world on [in Asm, top level]: the result (%s, held in %s, want %s, Frame=%s) is the op run "
              "per target with hand-converted numbers (worst vertex gap %s mm, measure %s) and the calculated shape "
              "(gap %s mm); the per-target result joining Asm left the top-level target B at the top level (%s)"
              % (label, world_name, held(got) if got else None, home,
                 getattr(got, "Frame", None) if got else None, worst, sizes, gap, top),
              ok and exact and held(got) == home and got.Frame == "world" and top)
        default = se.doc.getObject(default_name)
        same, gap, sizes = same_geometry(world_shape(default) if default else None, [calculated(False)], 1e-6)
        check("%s, no frame key: no Frame property (%s), held in %s (want %s), and the shape is the one calculated "
              "from the world shapes with the numbers read in the first input's part (gap %s mm, measure %s)"
              % (label, "Frame" not in default.PropertiesList if default else None, held(default) if default else None,
                 home, gap, sizes),
              default is not None and "Frame" not in default.PropertiesList and held(default) == home and same)

    # world numbers
    c, d = V(10, 5, 2), V(1, 2, 2)

    # -- Transform: rotate both blocks 90 deg about one world axis through one world centre
    se = Session("WorldTransform")
    try:
        part = se.doc.addObject("App::Part", "Asm")
        part.Placement = FRAME
        placed(se.doc, "Part::Box", "A", FoamApp.Placement(V(20, 0, 0), FoamApp.Rotation(V(0, 0, 1), 20)), part)
        placed(se.doc, "Part::Box", "B", FoamApp.Placement(V(-30, 10, 5), FoamApp.Rotation()))
        se.doc.recompute()
        lc, ld = local(c, d)
        common = dict(mode="rotate", angle=Quantity(90.0, "deg"), copy=True)
        r = [se.run("CAD.SURFACE.TRANSFORM", source=["A", "B"], axis=vec(d), center=point(*tup(c)), frame="world",
                    name="W", **common),
             se.run("CAD.SURFACE.TRANSFORM", source=["A"], axis=list(ld), center=point(*lc), name="RA", **common),
             se.run("CAD.SURFACE.TRANSFORM", source=["B"], axis=vec(d), center=point(*tup(c)), name="RB", **common),
             se.run("CAD.SURFACE.TRANSFORM", source=["A", "B"], axis=vec(d), center=point(*tup(c)), name="D",
                    **common)]
        check("Transform: the four runs succeed (%s)" % [x.message for x in r], all(x.succeeded for x in r))

        def rotated(world):
            at, about = (c, d) if world else turned(c, d)
            both = Part.Compound([world_shape(se.doc.getObject(n)) for n in "AB"])
            both.rotate(at, about, 90.0)
            return both

        judge(se, "Transform", "W", ("RA", "RB"), "D", rotated, "Asm")
    finally:
        FoamApp.closeDocument(se.doc.Name)

    # -- Deform: twist both B-spline patches about one world axis through one world centre
    se = Session("WorldDeform")
    try:
        part = se.doc.addObject("App::Part", "Asm")
        part.Placement = FRAME
        bspline_patch(se.doc, "A", V(-20, -20, 0), part)
        bspline_patch(se.doc, "B", V(-20, -20, -30))
        se.doc.recompute()
        axis, centre = V(0, 0, 1), V(0, 0, -15)
        lc, ld = local(centre, axis)
        common = dict(mode="twist", angle=Quantity(30.0, "deg"), length=mm(40))
        r = [se.run("CAD.SURFACE.DEFORM", source=["A", "B"], axis=vec(axis), center=point(*tup(centre)),
                    frame="world", name="W", **common),
             se.run("CAD.SURFACE.DEFORM", source=["A"], axis=list(ld), center=point(*lc), name="RA", **common),
             se.run("CAD.SURFACE.DEFORM", source=["B"], axis=vec(axis), center=point(*tup(centre)), name="RB",
                    **common),
             se.run("CAD.SURFACE.DEFORM", source=["A", "B"], axis=vec(axis), center=point(*tup(centre)), name="D",
                    **common)]
        check("Deform: the four runs succeed (%s)" % [x.message for x in r], all(x.succeeded for x in r))

        def twisted(world):
            at, about = (centre, axis) if world else turned(centre, axis)
            faces = [f for n in "AB" for f in world_shape(se.doc.getObject(n)).Faces]
            return sd.deform(faces, sd.deform_options(dict(axis=list(about), center=point(*tup(at)), **common)))[0]

        judge(se, "Deform", "W", ("RA", "RB"), "D", twisted, "Asm")
    finally:
        FoamApp.closeDocument(se.doc.Name)

    # -- Trim: two plates cut by one top-level box (a copy of it in Asm for the Asm plate alone); keep the piece
    #    at one world point on each plate
    se = Session("WorldTrim")
    try:
        part = se.doc.addObject("App::Part", "Asm")
        part.Placement = FRAME
        for name, z, inner in (("A", 0.0, True), ("B", -20.0, False)):
            plate = placed(se.doc, "Part::Plane", name, FoamApp.Placement(V(-20, -20, z), FoamApp.Rotation()),
                           part if inner else None)
            plate.Length, plate.Width = 40, 40
        for name, inner in (("Cutter", False), ("CutterA", True)):
            box = placed(se.doc, "Part::Box", name, FoamApp.Placement(V(-5, -30, -30), FoamApp.Rotation()),
                         part if inner else None)
            box.Length, box.Width, box.Height = 10, 60, 60
        se.doc.recompute()
        pa, pb = V(12, 3, 0), V(12, 3, -20)
        la = local(pa)[0]
        r = [se.run("CAD.SURFACE.TRIM", target=["A", "B"], tool=["Cutter"], keep=[point(*tup(pa)), point(*tup(pb))],
                    frame="world", name="W"),
             se.run("CAD.SURFACE.TRIM", target=["A"], tool=["CutterA"], keep=[point(*la)], name="RA"),
             se.run("CAD.SURFACE.TRIM", target=["B"], tool=["Cutter"], keep=[point(*tup(pb))], name="RB"),
             se.run("CAD.SURFACE.TRIM", target=["A", "B"], tool=["Cutter"],
                    keep=[point(*la), point(*local(pb)[0])], name="D")]
        check("Trim: the four runs succeed (%s)" % [x.message for x in r], all(x.succeeded for x in r))
        # what is kept is x 5..20 of either plate (the box covers x -5..5): D's two points are the same two places,
        # given in Asm's numbers
        judge(se, "Trim", "W", ("RA", "RB"), "D", lambda _world: Part.Compound(
            [Part.makePlane(15, 40, V(5, -20, z)) for z in (0, -20)]), "Asm")
    finally:
        FoamApp.closeDocument(se.doc.Name)

    # -- Project (direction): one top-level line onto two plates along one world direction (a copy of the line
    #    in Asm for the Asm plate alone). BUG-3810 (PLAN-027): a direction projection keeps the curves the line of
    #    sight reaches first, so the plates sit side by side (A at x -20..20, z 0; B at x 40..80, z -20) and the
    #    line spans both: neither plate hides the other's piece, as two stacked plates would
    se = Session("WorldProject")
    try:
        part = se.doc.addObject("App::Part", "Asm")
        part.Placement = FRAME
        for name, x, z, inner in (("A", -20.0, 0.0, True), ("B", 40.0, -20.0, False)):
            plate = placed(se.doc, "Part::Plane", name, FoamApp.Placement(V(x, -20, z), FoamApp.Rotation()),
                           part if inner else None)
            plate.Length, plate.Width = 40, 40
        for name, inner in (("Ring", False), ("RingA", True)):
            ring = placed(se.doc, "Part::Line", name, FoamApp.Placement(V(0, 0, 30), FoamApp.Rotation()),
                          part if inner else None)
            ring.X1, ring.Y1, ring.Z1, ring.X2, ring.Y2, ring.Z2 = -10, 0, 0, 70, 0, 0
        se.doc.recompute()
        along = V(0.1, 0.2, -1)
        ld = local(None, along)[1]
        r = [se.run("CAD.CURVE.PROJECT", source="Ring", targets=["A", "B"], direction=vec(along), frame="world",
                    name="W"),
             se.run("CAD.CURVE.PROJECT", source="RingA", targets=["A"], direction=list(ld), name="RA"),
             se.run("CAD.CURVE.PROJECT", source="Ring", targets=["B"], direction=vec(along), name="RB"),
             se.run("CAD.CURVE.PROJECT", source="Ring", targets=["A", "B"], direction=vec(along), name="D")]
        check("Project: the four runs succeed (%s)" % [x.message for x in r], all(x.succeeded for x in r))


        def shadow(_world):
            """The line x -10..70 at z 30 seen along `along` on z 0 (x -20..20) and z -20 (x 40..80)."""
            def on(x, z):
                t = (30.0 - z) / -along.z
                return V(x + t * along.x, t * along.y, z)

            return Part.Compound([Part.makeLine(on(-10, 0), V(20, 6, 0)), Part.makeLine(V(40, 10, -20), on(70, -20))])

        # the first input, the line, is at the top level: its numbers are the world's with and without the key
        judge(se, "Project (direction)", "W", ("RA", "RB"), "D", shadow, None)
    finally:
        FoamApp.closeDocument(se.doc.Name)

    # -- Project (curve mode): source line in Asm, target line at the top level, each swept along a world direction
    se = Session("WorldProjectCurve")
    try:
        part = se.doc.addObject("App::Part", "Asm")
        part.Placement = FRAME
        line(se.doc, "Src", V(-20, 0, 0), V(20, 0, 10), part)
        line(se.doc, "SrcTop", V(-20, 0, 0), V(20, 0, 10))
        line(se.doc, "Tgt", V(0, -20, 30), V(5, 20, 30))
        line(se.doc, "TgtA", V(0, -20, 30), V(5, 20, 30), part)
        se.doc.recompute()
        sweep, tsweep = V(0, 0, 1), V(1, 0, 0)
        lsw, ltsw = local(None, sweep)[1], local(None, tsweep)[1]
        r = [se.run("CAD.CURVE.PROJECT", mode="curve", source="Src", target="Tgt", direction=vec(sweep),
                    target_direction=vec(tsweep), frame="world", name="W"),
             se.run("CAD.CURVE.PROJECT", mode="curve", source="Src", target="TgtA", direction=list(lsw),
                    target_direction=list(ltsw), name="RA"),
             se.run("CAD.CURVE.PROJECT", mode="curve", source="SrcTop", target="Tgt", direction=vec(sweep),
                    target_direction=vec(tsweep), name="RB"),
             se.run("CAD.CURVE.PROJECT", mode="curve", source="Src", target="Tgt", direction=vec(sweep),
                    target_direction=vec(tsweep), name="D")]
        w, ra, rb = (se.doc.getObject(n) for n in ("W", "RA", "RB"))
        ok, worst, sizes = same_geometry(world_shape(w) if w else None, [world_shape(ra) if ra else None])
        twin, _, _ = same_geometry(world_shape(ra) if ra else None, [world_shape(rb) if rb else None])
        check("Project (curve), source in Asm, target at the top level, frame=world (%s): the curve is the one of "
              "both lines inside Asm with hand-converted directions (%s, gap %s mm, %s) and of both at the top "
              "level with the world ones (%s: %s); Data records frame world (%s)"
              % (r[0].message, r[1].message, worst, sizes, r[2].message, twin, w.Data if w else None),
              all(x.succeeded for x in r[:3]) and ok and twin and '"frame": "world"' in w.Data)
        src, tgt = se.doc.getObject("Src"), se.doc.getObject("Tgt")
        d_obj = se.doc.getObject("D")
        want = curve_ext.project_curves(world_shape(src).Edges[0], turned(None, sweep)[1], world_shape(tgt).Edges[0],
                                        turned(None, tsweep)[1])[0]
        same, gap, sizes = same_geometry(world_shape(d_obj) if d_obj else None, [want], 1e-6)
        check("Project (curve), no frame key (%s): no frame in Data (%s) and the curve calculated from both lines in "
              "the world with the directions read in Asm, the source's part (gap %s mm, length %s)"
              % (r[3].message, d_obj.Data if d_obj else None, gap, sizes),
              d_obj is not None and "frame" not in d_obj.Data and same)
    finally:
        FoamApp.closeDocument(se.doc.Name)

    # -- a bad frame value is refused in plain words, naming the choices
    se = Session("WorldRefusal")
    try:
        se.doc.addObject("Part::Box", "B")
        se.doc.recompute()
        r = se.run("CAD.SURFACE.TRANSFORM", source=["B"], mode="move", offset=point(1, 0, 0), frame="local")
        check("frame='local' is refused, naming target and world (%s)" % r.message,
              not r.succeeded and "target" in r.message and "world" in r.message)
    finally:
        FoamApp.closeDocument(se.doc.Name)


def artifact(result, kind):
    return next((a.payload for a in getattr(result, "artifacts", ()) if a.kind == kind), {})


def near_geometry(a, b, tol, rel):
    """(ok, worst vertex gap, measures) for two world shapes: vertices within `tol` both ways, measure within `rel`."""
    import Part

    if a is None or b is None or a.isNull() or b.isNull():
        return False, None, None
    worst = max([b.distToShape(Part.Vertex(v.Point))[0] for v in a.Vertexes]
                + [a.distToShape(Part.Vertex(v.Point))[0] for v in b.Vertexes])
    got, want = measure(a), measure(b)
    return worst <= tol and abs(got - want) <= rel * max(1.0, want), worst, (round(got, 6), round(want, 6))


def edge_at(obj, x):
    """The 'EdgeN' of `obj` whose world midpoint has x == `x` (a plate's edge facing +X)."""
    from foamcad.cad.partdesign import container_frame

    frame = container_frame(obj)
    for i, e in enumerate(obj.Shape.Edges, 1):
        mid = frame.multVec(e.valueAt(0.5 * (e.FirstParameter + e.LastParameter)))
        if abs(mid.x - x) < 1e-6:
            return "Edge%d" % i
    return None


def frame_round6():
    """BUG-2493 Extend to_face / to_point across containers; BUG-2494 frame on Curve Trim, Curve Offset, Deviation,
    Fill; BUG-2495 the GUI's world Move offset in a turned Part. Each judged in the world against a twin at the
    top level (or the analytic answer), with the old raw-frame reading shown to be off."""
    import Part
    from foamcad.cad import curve_ext
    from foamcad.cad import surface_utils as su
    from foamcad.cad.partdesign import container_frame, into_frame, shared_frame

    def local(p=None, d=None):
        return into_frame(FRAME, tup(p) if p is not None else None, tup(d) if d is not None else None)

    def plate(doc, name, corner, part=None, size=40):
        obj = placed(doc, "Part::Plane", name, FoamApp.Placement(corner, FoamApp.Rotation()), part)
        obj.Length, obj.Width = size, size
        return obj

    def asm(se):
        part = se.doc.addObject("App::Part", "Asm")
        part.Placement = FRAME
        return part

    # -- BUG-2493: Extend a plate in Asm up to a wall face (and a vertex) at the top level
    se = Session("ExtendFrames")
    try:
        part = asm(se)
        plate(se.doc, "A", V(-20, -20, 0), part)
        plate(se.doc, "T", V(-20, -20, 0))
        wall = placed(se.doc, "Part::Box", "Wall", FoamApp.Placement(V(50, -60, -60), FoamApp.Rotation()))
        wall.Length, wall.Width, wall.Height = 10, 120, 120
        marker(se.doc, "Mark", V(50, 0, 0))
        se.doc.recompute()
        wall_face = next("Face%d" % i for i, f in enumerate(wall.Shape.Faces, 1)
                         if abs(f.CenterOfMass.x - 50) < 1e-6)
        ea, et = edge_at(se.doc.getObject("A"), 20), edge_at(se.doc.getObject("T"), 20)
        r = [se.run("CAD.SURFACE.EXTEND", edge="A." + ea, to_face="Wall." + wall_face, name="EA"),
             se.run("CAD.SURFACE.EXTEND", edge="T." + et, to_face="Wall." + wall_face, name="ET"),
             se.run("CAD.SURFACE.EXTEND", edge="A." + ea, to_point="Mark.Vertex1", name="EP")]
        lengths = [artifact(x, "extend_report").get("solved_length_mm") for x in r]
        check("Extend: the three runs succeed (%s)" % [x.message for x in r], all(x.succeeded for x in r))
        got = [se.doc.getObject(n) for n in ("EA", "ET", "EP")]
        ok, worst, sizes = near_geometry(world_shape(got[0]) if got[0] else None,
                                         world_shape(got[1]) if got[1] else None, 1e-4, 1e-6)
        check("Extend to_face, plate in Asm, wall at the top level: solved length %s mm (the wall is 30 mm away in the "
              "world); the result is the top-level twin's (gap %s mm, %s)" % (lengths[0], worst, sizes),
              lengths[0] is not None and abs(lengths[0] - 30.0) < 1e-3 and abs(lengths[1] - 30.0) < 1e-3 and ok)
        check("Extend to_point Mark.Vertex1 (top level) from the plate in Asm: solved length %s mm (30 in the world)"
              % lengths[2], lengths[2] is not None and abs(lengths[2] - 30.0) < 1e-3)
        a = se.doc.getObject("A")
        edge = a.Shape.getElement(ea)
        face = next(f for f in a.Shape.Faces if any(edge.isSame(e) for e in f.Edges))
        try:
            raw = su.extend_length_to(face, edge, "natural", wall.Shape.getElement(wall_face), "target face")
        except Exception as exc:  # noqa: BLE001
            raw = exc
        check("Extend: the old reading (the wall face in its own frame against the plate's Asm-local face) is off "
              "(%s), so this case fails before the fix" % raw,
              isinstance(raw, Exception) or abs(raw - 30.0) > 1.0)
    finally:
        FoamApp.closeDocument(se.doc.Name)

    # -- BUG-2494: Curve Trim keep 'point' -- curve in Asm, cutter at the top level, one world point
    se = Session("CurveTrimFrames")
    try:
        part = asm(se)
        line(se.doc, "Src", V(-20, 0, 0), V(20, 0, 0), part)
        line(se.doc, "SrcTop", V(-20, 0, 0), V(20, 0, 0))
        line(se.doc, "Bnd", V(0, -20, 0), V(0, 20, 0))
        line(se.doc, "BndA", V(0, -20, 0), V(0, 20, 0), part)
        se.doc.recompute()
        p = V(10, 0, 0)
        lp = local(p)[0]
        r = [se.run("CAD.CURVE.TRIM", source="Src", boundary="Bnd", keep="point", point=point(*tup(p)), frame="world",
                    name="W"),
             se.run("CAD.CURVE.TRIM", source="Src", boundary="BndA", keep="point", point=point(*lp), name="RA"),
             se.run("CAD.CURVE.TRIM", source="SrcTop", boundary="Bnd", keep="point", point=point(*tup(p)),
                    name="RB"),
             se.run("CAD.CURVE.TRIM", source="Src", boundary="Bnd", keep="point", point=point(*lp), name="D")]
        w, ra, rb = (se.doc.getObject(n) for n in ("W", "RA", "RB"))
        ok, worst, sizes = same_geometry(world_shape(w) if w else None, [world_shape(ra) if ra else None])
        twin, _, _ = same_geometry(world_shape(w) if w else None, [world_shape(rb) if rb else None])
        box = world_shape(w).BoundBox if w else None
        check("Curve Trim, curve in Asm, cutter at the top level, frame=world (%s): the kept piece is x 0..20 in the "
              "world (%s), the per-target run's in Asm (%s: gap %s mm, %s) and the top-level twin's (%s: %s); "
              "Data records frame world" % (r[0].message, (round(box.XMin, 6), round(box.XMax, 6)) if box else None,
                                            r[1].message, worst, sizes, r[2].message, twin),
              all(x.succeeded for x in r[:3]) and ok and twin and abs(box.XMin) < 1e-6 and abs(box.XMax - 20) < 1e-6
              and '"frame": "world"' in w.Data)
        d_obj = se.doc.getObject("D")
        same, gap, sizes = same_geometry(world_shape(d_obj) if d_obj else None, [Part.makeLine(V(), V(20, 0, 0))], 1e-6)
        check("Curve Trim, no frame key, the point given in Asm's numbers (%s): no frame in Data and the kept piece is "
              "the line x 0..20 (gap %s mm, length %s)" % (r[3].message, gap, sizes),
              d_obj is not None and "frame" not in d_obj.Data and same)
    finally:
        FoamApp.closeDocument(se.doc.Name)

    # -- BUG-2494: Curve Offset -- planar with a world normal; on a top-level face for a curve in Asm
    se = Session("CurveOffsetFrames")
    try:
        part = asm(se)
        line(se.doc, "Src", V(-10, 0, 0), V(10, 0, 0), part)
        line(se.doc, "SrcTop", V(-10, 0, 0), V(10, 0, 0))
        plate(se.doc, "P", V(-20, -20, 0))
        se.doc.recompute()
        n = V(0, 0, 1)
        ln = local(None, n)[1]
        r = [se.run("CAD.CURVE.OFFSET", source="Src", distance=mm(5), normal=vec(n), frame="world", name="W"),
             se.run("CAD.CURVE.OFFSET", source="Src", distance=mm(5), normal=list(ln), name="RA"),
             se.run("CAD.CURVE.OFFSET", source="SrcTop", distance=mm(5), normal=vec(n), name="RB"),
             se.run("CAD.CURVE.OFFSET", source="Src", distance=mm(5), normal=vec(n), name="D"),
             se.run("CAD.CURVE.OFFSET", source="Src", face="P.Face1", mode="surface", distance=mm(5), frame="world",
                    name="SW"),
             se.run("CAD.CURVE.OFFSET", source="SrcTop", face="P.Face1", mode="surface", distance=mm(5), name="SB"),
             se.run("CAD.CURVE.OFFSET", source="Src", face="P.Face1", mode="surface", distance=mm(5), name="SD")]
        w, ra, rb, d_obj, sw, sb = (se.doc.getObject(n) for n in ("W", "RA", "RB", "D", "SW", "SB"))
        ok, worst, sizes = same_geometry(world_shape(w) if w else None, [world_shape(ra) if ra else None])
        twin, _, _ = same_geometry(world_shape(w) if w else None, [world_shape(rb) if rb else None])
        check("Curve Offset planar, curve in Asm, world normal +Z with frame=world (%s): the per-target run with the "
              "hand-converted normal (%s: gap %s mm, %s) and the top-level twin (%s: %s); Data records frame world"
              % (r[0].message, r[1].message, worst, sizes, r[2].message, twin),
              all(x.succeeded for x in r[:3]) and ok and twin and '"frame": "world"' in w.Data)
        try:
            want = curve_ext.offset_curve(se.doc.getObject("Src").Shape.Edges[0], 5.0, None, n)[0]
        except Exception as exc:  # noqa: BLE001
            want = exc
        same, gap, _ = same_geometry(d_obj.Shape if d_obj else None, [want], 1e-7) \
            if not isinstance(want, Exception) else (False, None, None)
        off, _, _ = same_geometry(world_shape(d_obj) if d_obj else None, [world_shape(ra) if ra else None])
        check("Curve Offset planar, no frame key (%s): unchanged -- no frame in Data, the kernel's curve on the own "
              "Shape (gap %s mm); the normal read in Asm's frame lands elsewhere than the world one (%s), the old "
              "and default reading" % (r[3].message, gap, not off),
              r[3].succeeded and "frame" not in d_obj.Data and same and not off)
        ok, worst, sizes = same_geometry(world_shape(sw) if sw else None, [world_shape(sb) if sb else None])
        check("Curve Offset on a top-level face, curve in Asm, frame=world (%s): the top-level twin's curve on the "
              "same face (%s: gap %s mm, %s)" % (r[4].message, r[5].message, worst, sizes),
              r[4].succeeded and r[5].succeeded and ok)
        sd = se.doc.getObject("SD")
        side = world_shape(sb).BoundBox.YMin if sb else 5.0  # 5 mm to either side; both runs must take the same one
        same_sd, gap, sizes = same_geometry(world_shape(sd) if sd else None,
                                            [Part.makeLine(V(-10, side, 0), V(10, side, 0))], 1e-6)
        check("Curve Offset on a face, no frame key (%s): the line 5 mm beside the curve on the face, y %s (gap %s mm, "
              "length %s), also with the face outside the curve's part" % (r[6].message, side, gap, sizes),
              same_sd and abs(abs(side) - 5.0) < 1e-6)
    finally:
        FoamApp.closeDocument(se.doc.Name)

    # -- BUG-2494: Deviation points; BUG-2493 class: a reference in another container
    se = Session("DeviationFrames")
    try:
        part = asm(se)
        plate(se.doc, "A", V(-20, -20, 0), part)
        plate(se.doc, "R", V(-20, -20, 3))
        se.doc.recompute()
        pts = [V(0, 0, 2), V(5, 5, 2), V(-5, 3, 2)]
        local_pts = [point(*local(p)[0]) for p in pts]
        world_pts = [point(*tup(p)) for p in pts]
        r = [se.run("CAD.SURFACE.DEVIATION", target="A", points=world_pts, frame="world"),
             se.run("CAD.SURFACE.DEVIATION", target="A", points=local_pts),
             se.run("CAD.SURFACE.DEVIATION", target="A", points=world_pts),
             se.run("CAD.SURFACE.DEVIATION", target="A", reference="R"),
             se.run("CAD.SURFACE.DEVIATION", target="R", reference="A")]
        got = [artifact(x, "surface_deviation_report").get("max_mm") for x in r]
        check("Deviation points 2 mm above the plate in Asm: frame=world with world points %s mm, no key with "
              "hand-converted points %s mm (both 2); world points without the key %s mm (the target frame, as "
              "recorded) -- %s" % (got[0], got[1], got[2], [x.message for x in r[:3]]),
              all(x.succeeded for x in r[:3]) and abs(got[0] - 2) < 1e-6 and abs(got[1] - 2) < 1e-6
              and abs(got[2] - 2) > 0.1)
        check("Deviation, plate in Asm against a plate 3 mm above it at the top level: %s / %s mm both ways (3 in "
              "the world); the report names A's frame (%s)"
              % (got[3], got[4], artifact(r[3], "surface_deviation_report").get("frame")),
              r[3].succeeded and r[4].succeeded and abs(got[3] - 3) < 1e-6 and abs(got[4] - 3) < 1e-6
              and "A" in str(artifact(r[3], "surface_deviation_report").get("frame")))
        raw = se.doc.getObject("R").Shape.distToShape(se.doc.getObject("A").Shape)[0]
        check("Deviation: the old reading (both Shapes raw) puts the plates %.4g mm apart, not 3" % raw,
              abs(raw - 3) > 0.1)
    finally:
        FoamApp.closeDocument(se.doc.Name)

    # -- BUG-2494: Fill through a point -- boundary square in Asm, one world point
    se = Session("FillFrames")
    try:
        part = asm(se)
        corners = [V(-10, -10, 0), V(10, -10, 0), V(10, 10, 0), V(-10, 10, 0)]
        for i in range(4):
            line(se.doc, "L%d" % i, corners[i], corners[(i + 1) % 4], part)
            line(se.doc, "T%d" % i, corners[i], corners[(i + 1) % 4])
        se.doc.recompute()
        p = V(0, 0, 4)
        inner = ["L%d.Edge1" % i for i in range(4)]
        r = [se.run("CAD.SURFACE.FILL", method="filling", boundaries=inner, points=[point(*tup(p))], frame="world",
                    name="W"),
             se.run("CAD.SURFACE.FILL", method="filling", boundaries=inner, points=[point(*local(p)[0])], name="RA"),
             se.run("CAD.SURFACE.FILL", method="filling", boundaries=["T%d.Edge1" % i for i in range(4)],
                    points=[point(*tup(p))], name="RB"),
             se.run("CAD.SURFACE.FILL", method="filling", boundaries=inner[:3] + ["T3.Edge1"], name="Mixed")]
        w, ra, rb = (se.doc.getObject(n) for n in ("W", "RA", "RB"))
        held = [o is not None and getattr(o.getParentGeoFeatureGroup(), "Name", None) == "Asm" for o in (w, ra)]
        ok, worst, sizes = near_geometry(world_shape(w) if w else None, world_shape(rb) if rb else None, 1e-3, 1e-4)
        ok2, worst2, _ = near_geometry(world_shape(ra) if ra else None, world_shape(rb) if rb else None, 1e-3, 1e-4)
        miss = world_shape(w).distToShape(Part.Vertex(p))[0] if w else None
        check("Fill in Asm through a world point, frame=world (%s) and with the hand-converted point (%s): both held "
              "in Asm (%s), through the point (miss %s mm), the top-level twin's fill (%s; gaps %s / %s mm, %s)"
              % (r[0].message, r[1].message, held, miss, r[2].message, worst, worst2, sizes),
              all(x.succeeded for x in r[:3]) and all(held) and miss < 0.01 and ok and ok2)
        if ra is not None and rb is not None:
            displaced, _, _ = near_geometry(ra.Shape, world_shape(rb), 1e-3, 1e-4)
            check("Fill: the old placement (the fill left at the top level, its Asm-local shape read as world) is "
                  "off the twin (%s), so this case fails before the fix" % (not displaced), not displaced)
        mixed = se.doc.getObject("Mixed")
        square = Part.makePlane(20, 20, V(-10, -10, 0))
        same, gap, sizes = same_geometry(world_shape(mixed) if mixed else None, [square])
        where = getattr(mixed.getParentGeoFeatureGroup(), "Name", None) if mixed else None
        check("Fill with three boundaries in Asm and one at the top level (%s): the flat 20 x 20 square (gap "
              "%s mm, measure %s), held in %s" % (r[3].message, gap, sizes, where), same and where == "Asm")
    finally:
        FoamApp.closeDocument(se.doc.Name)

    # -- BUG-2495: the GUI's Move X typed along the world axis, for a body in the turned Asm
    se = Session("MoveFrames")
    try:
        from Gui import surface_params as sp

        part = asm(se)
        placed(se.doc, "Part::Box", "A", FoamApp.Placement(V(20, 0, 0), FoamApp.Rotation()), part)
        se.doc.recompute()
        before = world_box(se.doc.getObject("A"))
        shared = shared_frame([se.doc.getObject("A")])
        values = {"mode": "Move", "copy": True, "dx": mm(10), "dy": mm(0), "dz": mm(0)}
        payload = sp.in_target_frame(sp.surface_transform([("A", "", None)], values),
                                     lambda pt, d: into_frame(shared, pt, d), vectors=("offset",))
        raw = sp.surface_transform([("A", "", None)], values)
        r = [se.run("CAD.SURFACE.TRANSFORM", name="M", **payload), se.run("CAD.SURFACE.TRANSFORM", name="Raw", **raw)]
        got, old = (world_box(se.doc.getObject(n)) if se.doc.getObject(n) else None for n in ("M", "Raw"))
        want = (before.XMin + 10, before.YMin, before.ZMin, before.XMax + 10, before.YMax, before.ZMax)
        check("Move X 10 in the GUI on a box in the turned Asm (%s, payload %s): the copy sits 10 mm along world X "
              "(%s), no frame key" % (r[0].message, [round(c.value, 6) for c in payload["offset"]], text(got) if got else None),
              r[0].succeeded and got is not None and same_box(got, want, 1e-6) and "frame" not in payload)
        check("Move: the old payload (the offset unmapped) moves along Asm's X instead (%s)"
              % (text(old) if old else None), old is not None and not same_box(old, want, 1e-3))
    finally:
        FoamApp.closeDocument(se.doc.Name)

    # -- lead round 7: the GUI's Rotate axis "+Z" is the world Z, like the Move offset, for a body in the turned Asm
    se = Session("RotateFrames")
    try:
        from Gui import surface_params as sp

        part = asm(se)
        box = placed(se.doc, "Part::Box", "A", FoamApp.Placement(V(20, 0, 0), FoamApp.Rotation()), part)
        se.doc.recompute()
        shared = shared_frame([box])
        world = box.Shape.copy()
        world.Placement = box.getGlobalPlacement()
        centre = container_frame(box).multVec(box.Shape.BoundBox.Center)  # the op turns about the box centre
        world.rotate(centre, V(0, 0, 1), 30)
        want = world.BoundBox
        values = {"mode": "Rotate", "copy": True, "angle": Quantity(30.0, "deg"), "axis": "+Z"}
        payload = sp.in_target_frame(sp.surface_transform([("A", "", None)], values),
                                     lambda pt, d: into_frame(shared, pt, d), vectors=("offset",), directions=("axis",))
        raw = sp.surface_transform([("A", "", None)], values)
        r = [se.run("CAD.SURFACE.TRANSFORM", name="R", **payload), se.run("CAD.SURFACE.TRANSFORM", name="Raw", **raw)]
        got, old = (world_box(se.doc.getObject(n)) if se.doc.getObject(n) else None for n in ("R", "Raw"))
        flat = (want.XMin, want.YMin, want.ZMin, want.XMax, want.YMax, want.ZMax)
        check("Rotate 30 deg about +Z in the GUI on a box in the turned Asm (%s, payload axis %s): the copy is the box "
              "turned about world Z (%s, want %s), no frame key" % (r[0].message, payload["axis"],
                                                                    text(got) if got else None, text(want)),
              r[0].succeeded and got is not None and same_box(got, flat, 1e-6) and "frame" not in payload)
        check("Rotate: the old payload (the axis unmapped) turns about Asm's Z instead (%s)"
              % (text(old) if old else None), old is not None and not same_box(old, flat, 1e-3))
    finally:
        FoamApp.closeDocument(se.doc.Name)


started = time.time()
for step in (in_part, plain_refusal, pick_frames, pick_targets, world_frame_ops, frame_round6, body_feature_delete):
    try:
        step()
    except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line, not a silent stop
        import traceback

        traceback.print_exc()
        check("%s ran without an exception (%s)" % (step.__name__, exc), False)
print("body_in_part_check: %d pass / %d fail (%.1f s)" % (passed, failed, time.time() - started), flush=True)
