# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: BUG-4102 / BUG-4103, the seam line and the grey wedge on a revolved flange.

The owner's route through the facade ops the GUI runs: an L profile sketched on XZ, its region synced (Draw makes
Sketch_Surface), CAD.REVOLVE 360 deg about the sketch's V_Axis in a Body, CAD.FILLET of the hub-flange corner, four
counterbored CAD.HOLEs, one of them centred on the sketch plane (the revolve's seam), and the same on the Part path.

- Topology: one face per wall (6 after the revolve, 7 after the fillet, 19 after the holes), every solid valid by
  check(True) (BOPCheck included), one closed shell with no free edge (no gap); each periodic face has its one
  seam edge; the hole on the seam plane is one face per wall like the others.
- The line and the wedge were Sketch_Surface: shown, it lies in the seam plane inside the solid. It is hidden by
  the revolve (Body and Part path, picked as the sketch or as its region); an older model that still shows it is
  found by `consumed_region_surfaces` (what the GUI hides on open); a sketch no feature uses keeps its region.
- The display mesh (Part.buildDisplayMesh, what the view draws) has one line slot per edge, and a seam edge's slot
  is zero length, its first point twice (not drawn; BUG-4124: never one point); every other edge is drawn.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/bug4102_revolve_seam_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path
from uuid import uuid4

_HERE = Path(__file__).resolve().parents[1]
if not os.environ.get("FOAMCAD_FROM_BUILD"):
    sys.path.insert(0, str(_HERE))
    for _name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
        del sys.modules[_name]  # test-hygiene-ok: a development run swaps in this tree's foamcad

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.cad.region_surfaces import consumed_region_surfaces  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

PROFILE = [(10, 0), (40, 0), (40, 10), (20, 10), (20, 40), (10, 40)]  # bore 10, flange 40 x 10, hub 20 x 40
HOLES = [(30, 0, 10), (0, 30, 10), (-30, 0, 10), (0, -30, 10)]  # the first is centred on the seam plane
passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)
    return bool(condition)


def mm(v):
    return Quantity(float(v), "mm")


class Session:
    def __init__(self, name):
        self.doc = FoamApp.newDocument(name)
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
        register_all(self.facade)

    def run(self, operation, **params):
        result = self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head, uuid4().hex,
                                             params))
        if not getattr(result, "succeeded", False):
            print("  %s refused: %s" % (operation, result.message), flush=True)
        return result

    def sketch(self, name="L"):
        self.run("CAD.SKETCH.CREATE", name=name, plane="XZ", position=[mm(0)] * 3)
        for a, b in zip(PROFILE, PROFILE[1:] + PROFILE[:1]):
            self.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=(mm(a[0]), mm(a[1])),
                     end=(mm(b[0]), mm(b[1])))
        return self.run("CAD.SKETCH.REGION.SYNC", source=name)  # what Draw runs when the sketch is finished

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def seams(face):
    return [e for e in face.Edges if e.isSeam(face)]


def topology(shape, label, faces):
    check("%s: %d faces (one per wall), got %d" % (label, faces, len(shape.Faces)), len(shape.Faces) == faces)
    problems = shape.check(True) if shape.isValid() else "isValid() is False"
    check("%s: one valid solid, check(True) with BOPCheck clean (%s)" % (label, problems or "ok"),
          len(shape.Solids) == 1 and shape.isValid() and not problems)
    shells = shape.Solids[0].Shells if shape.Solids else []
    # a free edge bounds one face only, and not as that face's seam (a seam is both sides of its one face)
    free = [e for e in shape.Edges
            if len(shape.ancestorsOfType(e, Part.Face)) < 2
            and not all(e.isSeam(f) for f in shape.ancestorsOfType(e, Part.Face))]
    check("%s: one closed shell, %d free edges (no gap)" % (label, len(free)),
          len(shells) == 1 and shells[0].isClosed() and not free)
    periodic = [f for f in shape.Faces if type(f.Surface).__name__ in ("Cylinder", "Toroid", "Cone", "Sphere")]
    check("%s: each of %d periodic faces has exactly one seam edge, no planar face has one"
          % (label, len(periodic)),
          all(len(seams(f)) == 1 for f in periodic)
          and not any(seams(f) for f in shape.Faces if type(f.Surface).__name__ == "Plane"))


def drawn_lines(shape):
    """(slots, drawn, short): the display mesh's line slots, the edge numbers drawn with a segment of two distinct
    points, and the slots under two indices (BUG-4124: Coin reads two per polyline, a one-point slot crashed picks)."""
    blob = Part.buildDisplayMesh(shape)
    counts = struct.unpack("<5Q", blob[32:72])
    offset = 72 + 4 * sum(counts[:4])
    line = struct.unpack("<%di" % counts[4], blob[offset:offset + 4 * counts[4]])
    slots, drawn, short, run = 0, set(), 0, []
    for value in line:
        if value < 0:
            slots += 1
            if len(set(run)) >= 2:
                drawn.add(slots)
            short += len(run) < 2
            run = []
        else:
            run.append(value)
    return slots, drawn, short


def display(shape, label):
    slots, drawn, short = drawn_lines(shape)
    seam_numbers = {i for i, e in enumerate(shape.Edges, 1)
                    if all(e.isSeam(f) for f in shape.ancestorsOfType(e, Part.Face))}
    edges = len(shape.Edges)
    check("%s: one line slot per edge (%d slots, %d edges), so edge numbers keep their picks"
          % (label, slots, edges), slots == edges)
    check("%s: BUG-4124 every line slot has two indices or more (%d short), as Coin's SoIndexedLineSet needs"
          % (label, short), short == 0)
    check("%s: the %d seam edges are not drawn, the other %d edges are (%d drawn)"
          % (label, len(seam_numbers), edges - len(seam_numbers), len(drawn)),
          seam_numbers and not (drawn & seam_numbers) and drawn == set(range(1, edges + 1)) - seam_numbers)


def find(shape, kind, pred):
    items = shape.Edges if kind == "Edge" else shape.Faces
    return next(i for i, item in enumerate(items, 1) if pred(item))


def flange(se, base_name, body):
    """Fillet and four counterbored holes on `base_name`; returns the final feature."""
    base = se.doc.getObject(base_name)
    corner = find(base.Shape, "Edge", lambda e: isinstance(e.Curve, Part.Circle) and abs(e.Curve.Radius - 20) < 1e-6
                  and abs(e.BoundBox.ZMin - 10) < 1e-6)
    se.run("CAD.FILLET", base=base_name, edges=[corner], radius=mm(3), name="Fil")
    current = se.doc.getObject("Fil")
    topology(current.Shape, "%s revolve + fillet" % body, 7)
    for k, point in enumerate(HOLES):
        face = find(current.Shape, "Face", lambda f: type(f.Surface).__name__ == "Plane"
                    and abs(f.BoundBox.ZMin - 10) < 1e-6 and f.BoundBox.XMax > 39)
        se.run("CAD.HOLE", base=current.Name, face="Face%d" % face, position=[mm(v) for v in point],
               hole_type="counterbore", diameter=mm(6), cbore_diameter=mm(11), cbore_depth=mm(3), name="H%d" % k)
        current = [o for o in se.doc.Objects
                   if not getattr(o, "Shape", Part.Shape()).isNull() and o.Shape.Solids][-1]
    return current


def hole_on_seam(shape, label):
    """The counterbored hole centred on the seam plane: its bore and its counterbore are one face each."""
    walls = [f for f in shape.Faces if type(f.Surface).__name__ == "Cylinder"
             and abs(f.Surface.Center.x - 30) < 1e-6 and abs(f.Surface.Center.y) < 1e-6]
    radii = sorted(round(f.Surface.Radius, 6) for f in walls)
    check("%s: the hole on the seam plane has one bore face and one counterbore face (radii %s), each a full "
          "cylinder with its own seam" % (label, radii),
          radii == [3.0, 5.5] and all(len(seams(f)) == 1 for f in walls))


def body_route(profile):
    se = Session("Bug4102Body")
    try:
        r = se.sketch()
        surface = se.doc.getObject("L_Surface")
        check("the finished sketch has its region surface L_Surface, shown (%s)" % (r.message or "ok"),
              surface is not None and surface.Visibility)
        se.run("CAD.REVOLVE", profile=profile, axis="V_Axis", body=True, name="Rev")
        rev = se.doc.getObject("Rev")
        check("Body route (picked %s): Revolve 360 is a PartDesign Revolution" % profile,
              rev is not None and rev.TypeId == "PartDesign::Revolution")
        topology(rev.Shape, "Body revolve 360", 6)
        check("Body route (picked %s): the revolve hid the sketch and L_Surface (L %s, L_Surface %s)"
              % (profile, se.doc.getObject("L").Visibility, surface.Visibility),
              not se.doc.getObject("L").Visibility and not surface.Visibility)
        final = flange(se, "Rev", "Body")
        topology(final.Shape, "Body revolve + fillet + 4 counterbored holes", 19)
        hole_on_seam(final.Shape, "Body")
        display(final.Shape, "Body flange display mesh")
        check("Body route: L_Surface is still hidden after the fillet and holes", not surface.Visibility)
        check("nothing shown is a consumed region surface (%s)" % [o.Name for o in consumed_region_surfaces(se.doc)],
              not consumed_region_surfaces(se.doc))
        surface.Visibility = True  # a model saved before this fix
        check("a model saved before the fix: its shown L_Surface is found for hiding on open",
              [o.Name for o in consumed_region_surfaces(se.doc)] == ["L_Surface"])
    finally:
        se.close()


def part_route():
    se = Session("Bug4102Part")
    try:
        se.sketch()
        se.run("CAD.REVOLVE", profile="L", axis="Z", name="Rev")
        rev = se.doc.getObject("Rev")
        check("Part route: Revolve 360 is a Part revolution", rev is not None and rev.TypeId == "Part::Revolution")
        topology(rev.Shape, "Part revolve 360", 6)
        display(rev.Shape, "Part revolve display mesh")
        check("Part route: the revolve hid L_Surface", not se.doc.getObject("L_Surface").Visibility)
        final = flange(se, "Rev", "Part")
        topology(final.Shape, "Part revolve + fillet + 4 counterbored holes", 19)
        hole_on_seam(final.Shape, "Part")
    finally:
        se.close()


def unused_sketch_keeps_region():
    se = Session("Bug4102Unused")
    try:
        se.sketch()
        check("a sketch no feature uses keeps its region shown (Draw's pull target)",
              se.doc.getObject("L_Surface").Visibility and not consumed_region_surfaces(se.doc))
    finally:
        se.close()


def plain_shapes():
    """Seams of plain solids: a box has none (every edge drawn), a cylinder's one seam is not drawn."""
    box = Part.makeBox(10, 10, 10)
    slots, drawn, _short = drawn_lines(box)
    check("a box: all 12 edges drawn (%d slots, %d drawn)" % (slots, len(drawn)), slots == 12 and len(drawn) == 12)
    display(Part.makeCylinder(5, 10), "a cylinder")


try:
    body_route("L_Surface")
    body_route("L")
    part_route()
    unused_sketch_keeps_region()
    plain_shapes()
except Exception:  # noqa: BLE001 - reported as a failure
    import traceback

    traceback.print_exc()
    check("the check ran to the end", False)
print("BUG-4102 REVOLVE SEAM: %d pass, %d fail" % (passed, failed), flush=True)
