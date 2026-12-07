# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q08-lite: a dirty exact-CAD assembly with a thin passage that must survive.

One compound, built from exact solids (no mesh), carrying the defects an
imported assembly really has:

* a plate with a 0.8 mm through-hole -- the **protected passage** -- and a 1.2 mm
  blind hole that is ordinary detail;
* a 0.01 mm chamfer along one plate edge -- a sliver face a neighbour can
  extend over;
* a second block 0.05 mm from the plate -- a **gap** Auto-Prep must report and
  must not close;
* that block **duplicated** as a second identical solid, and a **duplicate
  face** lying loose on its top.

Shared by the headless check, the unit tests that run under FoamCAD, and the
live GUI check, so all three prove the same thing about the same geometry.
"""

from __future__ import annotations

PASSAGE_DIAMETER = 0.8
BLIND_DIAMETER = 1.2
GAP_MM = 0.05
CHAMFER_MM = 0.01
PLATE = (40.0, 20.0, 10.0)
BLOCK = (30.0, 20.0, 10.0)


def build_shape(*, gap: bool = True, duplicates: bool = True, sliver: bool = True):
    """The dirty compound. Flags switch a defect off to make a cleaner variant."""
    import FoamApp
    import Part

    V = FoamApp.Vector
    plate = Part.makeBox(*PLATE)
    plate = plate.cut(Part.makeCylinder(PASSAGE_DIAMETER / 2.0, PLATE[2] + 2.0, V(10, 10, -1)))
    plate = plate.cut(Part.makeCylinder(BLIND_DIAMETER / 2.0, 3.0, V(30, 10, PLATE[2] - 3.0)))
    if sliver:
        edge = next(e for e in plate.Edges
                    if abs(e.BoundBox.XMin) < 1e-9 and abs(e.BoundBox.XMax) < 1e-9
                    and abs(e.BoundBox.ZMin - PLATE[2]) < 1e-9 and abs(e.BoundBox.ZMax - PLATE[2]) < 1e-9)
        plate = plate.makeChamfer(CHAMFER_MM, [edge])
    x0 = PLATE[0] + (GAP_MM if gap else 0.0)
    block = Part.makeBox(*BLOCK, V(x0, 0, 0))
    parts = [plate, block]
    if duplicates:
        parts.append(block.copy())
        top = max(block.Faces, key=lambda f: f.CenterOfMass.z)
        parts.append(top.copy())
    return Part.makeCompound(parts)


def build(doc, name: str = "DirtyAssembly", **flags):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = build_shape(**flags)
    doc.recompute()
    return obj


def passage_face_index(shape) -> int:
    """1-based index of the 0.8 mm bore wall, found by geometry, never by number."""
    for index, face in enumerate(shape.Faces, start=1):
        surface = face.Surface
        if type(surface).__name__ == "Cylinder" and abs(surface.Radius - PASSAGE_DIAMETER / 2.0) < 1e-6:
            return index
    raise LookupError("no 0.8 mm bore in the fixture")
