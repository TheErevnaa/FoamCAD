# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 2A.6 (BUG-2339): DIRECT.PULL.UP_TO to any face, headless. Run: FoamCADCmd Test/pull_up_to_any_check.py

A 20 x 20 box top face (z = 10) is pulled up to faces of other bodies: B a sphere (r 60, centre z 150), C a plane
tilted 20 deg about X through z 60, each also with offset 5 mm; D a tilted plane inside a taller box pulls its top
face in (a cut); E a parallel plane keeps the Planar Pull node. Each commits one stack node whose volume change
matches the integral of the gap over the face, and the new top lies on the target surface (offset: that far off).
F: the node recomputes after save and reopen. G: result_policy new_body and join make a PullResult up to the
sphere that follows the target when it moves.
"""
import math
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.facade import Facade, Command, Actor, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402
from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.direct.handlers import register_all as register_direct  # noqa: E402
from foamcad.direct.stack import outward_normal  # noqa: E402

failures = []


def check(label, ok, detail=""):
    if not ok:
        failures.append(label)
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)


def integral(height, half=10.0, n=200):
    """Midpoint-rule volume under height(x, y) over the 20 x 20 face."""
    step = 2 * half / n
    return sum(height(-half + (i + 0.5) * step, -half + (j + 0.5) * step)
               for i in range(n) for j in range(n)) * step * step


def scene(top_z):
    doc = FoamApp.newDocument("UpTo")
    facade = Facade(graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(), document=doc)
    register_all(facade)
    register_direct(facade)
    block = doc.addObject("Part::Feature", "Block")
    block.Shape = Part.makeBox(20, 20, top_z, FoamApp.Vector(-10, -10, 0))
    doc.recompute()
    return doc, facade, block


def add(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def face_index(shape, key):
    return max(range(len(shape.Faces)), key=lambda k: key(shape.Faces[k])) + 1


def pull(facade, doc, block, target, target_face, offset, label, expected, on_surface):
    top = face_index(block.Shape, lambda f: f.CenterOfMass.z)
    params = {"base": block.Name, "faces": [top], "target": target.Name, "target_face": target_face}
    if offset:
        params["offset"] = Quantity(offset, "mm")
    before, names = abs(block.Shape.Volume), [o.Name for o in doc.Objects]
    result = facade.execute(Command(command_id="DIRECT.PULL.UP_TO", actor=Actor.USER, source=Source.GUI,
                                    expected_revision=facade.head, idempotency_key=uuid4().hex, params=params))
    added = [o for o in doc.Objects if o.Name not in names]
    status = result.status.value
    if status != "COMMITTED" or not added:
        check("%s commits" % label, False, "(%s: %s)" % (status, result.message))
        return None
    node = added[-1]
    grown = abs(node.Shape.Volume) - before
    check("%s commits one valid node (%s, kind %s)" % (label, node.Name, getattr(node, "EditKind", "?")),
          len(added) == 1 and node.Shape.isValid() and len(node.Shape.Solids) == 1)
    check("%s volume change %.3f, expected %.3f" % (label, grown, expected),
          abs(grown - expected) <= 1e-3 * abs(expected) + 1e-6)
    # the end of the pull: the result's vertices off the old top and bottom planes lie on the target (+ offset)
    old_top = block.Shape.BoundBox.ZMax
    ends = [v.Point for v in node.Shape.Vertexes if abs(v.Point.z - old_top) > 1e-6 and abs(v.Point.z) > 1e-6]
    gaps = [on_surface(p) for p in ends]
    check("%s end lies %.3g mm off the target surface" % (label, offset),
          bool(gaps) and all(abs(g - offset) < 1e-4 for g in gaps), "(gaps %s)" % [round(g, 6) for g in gaps[:6]])
    return node


tan20 = math.tan(math.radians(20.0))

for offset in (0.0, 5.0):
    # B: up to a sphere (curved target, another body)
    doc, facade, block = scene(10.0)
    dome = add(doc, "Dome", Part.makeSphere(60, FoamApp.Vector(0, 0, 150)))
    radius = 60 + offset
    pull(facade, doc, block, dome, 1, offset, "B sphere offset %g" % offset,
         integral(lambda x, y: 150 - math.sqrt(radius ** 2 - x * x - y * y) - 10),
         lambda p: (p - FoamApp.Vector(0, 0, 150)).Length - 60.0)
    FoamApp.closeDocument(doc.Name)

    # C: up to a plane tilted 20 deg about X through (0, 0, 60)
    doc, facade, block = scene(10.0)
    tilt = add(doc, "Tilt", Part.makeBox(60, 60, 5, FoamApp.Vector(-30, -30, 60)).rotated(
        FoamApp.Vector(0, 0, 60), FoamApp.Vector(1, 0, 0), 20))
    low = face_index(tilt.Shape, lambda f: -outward_normal(f).z)  # the face looking down at the block
    plane = tilt.Shape.Faces[low - 1]
    on_plane = lambda p, n=outward_normal(plane), q=plane.CenterOfMass: float((p - q).dot(n))  # noqa: E731
    # z = 60 + y tan20 over the symmetric face: the mean gap is 50; an offset is 1/cos20 of it in z
    pull(facade, doc, block, tilt, low, offset, "C tilted plane offset %g" % offset,
         400.0 * (50.0 - offset / math.cos(math.radians(20.0))), on_plane)
    FoamApp.closeDocument(doc.Name)

# D: the target lies inside the body: the top face is pulled in, a cut
doc, facade, block = scene(40.0)
cutter = add(doc, "Inner", Part.makeBox(60, 60, 5, FoamApp.Vector(-30, -30, 20)).rotated(
    FoamApp.Vector(0, 0, 20), FoamApp.Vector(1, 0, 0), 20))
upper = face_index(cutter.Shape, lambda f: outward_normal(f).z)  # the face looking up at the block's top
plane = cutter.Shape.Faces[upper - 1]
# z = 20 + 5/cos20 + y tan20: the mean depth of the cut is 40 - 20 - 5/cos20
pull(facade, doc, block, cutter, upper, 0.0, "D tilted plane inside the body (cut)",
     -400.0 * (20.0 - 5.0 / math.cos(math.radians(20.0))),
     lambda p, n=outward_normal(plane), q=plane.CenterOfMass: float((p - q).dot(n)))
FoamApp.closeDocument(doc.Name)

# E: a parallel plane stays a Planar Pull node with the gap as its Distance
doc, facade, block = scene(10.0)
lid = add(doc, "Lid", Part.makeBox(40, 40, 2, FoamApp.Vector(-20, -20, 30)))
bottom = face_index(lid.Shape, lambda f: -f.CenterOfMass.z)
node = pull(facade, doc, block, lid, bottom, 4.0, "E parallel plane offset 4", 400.0 * 16.0,
            lambda p: 30.0 - p.z)
check("E keeps the planar-pull node with Distance 16", node is not None and node.EditKind == "pull_planar"
      and abs(node.Distance.Value - 16.0) < 1e-9)
FoamApp.closeDocument(doc.Name)

# F: the up-to node recomputes from its saved link after save and reopen
doc, facade, block = scene(10.0)
dome = add(doc, "Dome", Part.makeSphere(60, FoamApp.Vector(0, 0, 150)))
node = pull(facade, doc, block, dome, 1, 0.0, "F sphere before save",
            integral(lambda x, y: 150 - math.sqrt(3600 - x * x - y * y) - 10),
            lambda p: (p - FoamApp.Vector(0, 0, 150)).Length - 60.0)
if node is not None:
    path = os.path.join(tempfile.mkdtemp(prefix="upto_"), "upto.FCStd")
    volume, name = node.Shape.Volume, node.Name
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    again = doc.getObject(name)
    again.touch()
    doc.recompute()
    check("F reopened node recomputes to the same volume (%s)" % again.State,
          "Invalid" not in again.State and abs(again.Shape.Volume - volume) < 1e-6 * volume)
FoamApp.closeDocument(doc.Name)

# G: result_policy new_body / join: a PullResult feature up to the sphere (offset 5), recomputed from its link
dome_gap = integral(lambda x, y: 150 - math.sqrt(65 ** 2 - x * x - y * y) - 10)
for policy in ("new_body", "join"):
    doc, facade, block = scene(10.0)
    dome = add(doc, "Dome", Part.makeSphere(60, FoamApp.Vector(0, 0, 150)))
    top = face_index(block.Shape, lambda f: f.CenterOfMass.z)
    params = {"base": block.Name, "faces": [top], "target": dome.Name, "target_face": 1,
              "offset": Quantity(5.0, "mm"), "result_policy": policy}
    if policy == "join":
        params["target_body"] = block.Name
    names = [o.Name for o in doc.Objects]
    result = facade.execute(Command(command_id="DIRECT.PULL.UP_TO", actor=Actor.USER, source=Source.GUI,
                                    expected_revision=facade.head, idempotency_key=uuid4().hex, params=params))
    added = [o for o in doc.Objects if o.Name not in names]
    node = added[-1] if added else None
    expected = dome_gap + (4000.0 if policy == "join" else 0.0)
    volume = abs(node.Shape.Volume) if node is not None else 0.0
    check("G %s up to the sphere offset 5 commits a PullResult (%s: %s)" % (policy, result.status.value, result.message),
          result.status.value == "COMMITTED" and node is not None and getattr(node, "UpToFace", "") == "Face1")
    check("G %s volume %.3f, expected %.3f" % (policy, volume, expected), abs(volume - expected) <= 1e-3 * expected)
    if node is not None:
        dome.Placement.Base = FoamApp.Vector(0, 0, 10)  # the target moves up 10 mm: the result follows it
        doc.recompute()
        moved = integral(lambda x, y: 160 - math.sqrt(65 ** 2 - x * x - y * y) - 10) + (
            4000.0 if policy == "join" else 0.0)
        check("G %s follows the moved target (%.3f, expected %.3f)" % (policy, abs(node.Shape.Volume), moved),
              abs(abs(node.Shape.Volume) - moved) <= 1e-3 * moved)
    FoamApp.closeDocument(doc.Name)

print("RESULT: %s (%d failure(s))" % ("OK" if not failures else "FAILED", len(failures)), flush=True)
raise SystemExit(1 if failures else 0)
