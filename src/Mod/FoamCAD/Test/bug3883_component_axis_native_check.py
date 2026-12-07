# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check, BUG-3883 (owner decision D16, replay R515): a Circular Pattern of an assembly component
turns about an edge or face picked on a component.

The GUI now names such a pick through the component ("Hinge.Shaft.Edge1": the component, then the path in its
part), because the resolved pick names the part's own object in the part's file. This check builds a part in its
own document, a rotated assembly holding a link to it, and reads axes through the link the way the facade's
`_world_edge` does: a circular edge (its circle's axis), a cylindrical face (its axis) and a straight edge, in world
coordinates, with the link's and the assembly's placements applied. On 1cdc81ad5e a circular edge or a face was
refused ("is not a straight edge").

Run: FoamCADCmd Test/bug3883_component_axis_native_check.py (or run_checks.py --only bug3883_component_axis_native_check)
"""

from __future__ import annotations

import sys
import types
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (": " + detail) if detail else ""), flush=True)


def close(a, b, tol=1e-6):
    return (a - b).Length < tol


def main():
    from foamcad.cad import features  # noqa: PLC0415
    from foamcad.cad.handlers import GeometryError  # noqa: PLC0415

    V = FoamApp.Vector
    part_doc = FoamApp.newDocument("Bug3883Part")
    doc = FoamApp.newDocument("Bug3883Assembly")
    try:
        shaft = part_doc.addObject("Part::Cylinder", "Shaft")  # axis +Z through (10, 0, 0) in the part
        shaft.Radius, shaft.Height = 5, 20
        shaft.Placement.Base = V(10, 0, 0)
        box = part_doc.addObject("Part::Box", "Block")
        part_doc.recompute()
        import os  # noqa: PLC0415
        import tempfile  # noqa: PLC0415

        folder = tempfile.mkdtemp(prefix="bug3883-")
        part_doc.saveAs(os.path.join(folder, "Bug3883Part.foamcad"))  # a link to another file needs both saved
        doc.saveAs(os.path.join(folder, "Bug3883Assembly.foamcad"))
        try:
            assembly = doc.addObject("Assembly::AssemblyObject", "A1_Assembly")
        except Exception as exc:  # noqa: BLE001 - a build without the Assembly module
            check("Assembly module available", False, str(exc))
            return 1
        assembly.Placement = FoamApp.Placement(V(0, 0, 50), FoamApp.Rotation(V(0, 0, 1), 90))
        hinge = doc.addObject("App::Link", "Hinge")
        hinge.LinkedObject = shaft
        hinge.Placement.Base = V(100, 0, 0)
        assembly.addObject(hinge)
        block = doc.addObject("App::Link", "BlockLink")
        block.LinkedObject = box
        assembly.addObject(block)
        doc.recompute()
        ctx = types.SimpleNamespace(document=doc, command=types.SimpleNamespace(
            command_id="CAD.PATTERN.CIRCULAR", params={}))

        # the cylinder's axis in the world: the link's placement (100,0,0) stands in for the part's own (10,0,0)
        # (App::Link, LinkTransform off), then the assembly turns it 90 deg about Z and lifts it 50: (0, 100), along Z
        expected = 110 if hinge.LinkTransform else 100
        circle = next(i for i, e in enumerate(shaft.Shape.Edges, 1) if e.Curve.TypeId == "Part::GeomCircle")
        face = next(i for i, f in enumerate(shaft.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")
        for ref in ("Hinge.Edge%d" % circle, "Hinge.Face%d" % face):
            try:
                direction, point = features._world_edge(ctx, ref)
                on_axis = close(V(point.x, point.y, 0), V(0, expected, 0))
                check("%s gives the shaft's world axis" % ref,
                      abs(abs(direction.z) - 1) < 1e-9 and on_axis, "dir %s point %s" % (direction, point))
            except GeometryError as exc:
                check("%s gives the shaft's world axis" % ref, False, str(exc))

        # a straight edge still works, through the assembly's rotation: Block Edge1 runs along +Z at the origin
        line = next(i for i, e in enumerate(box.Shape.Edges, 1) if e.Curve.TypeId == "Part::GeomLine")
        local = box.Shape.Edges[line - 1]
        start = assembly.Placement.multVec(local.Vertexes[0].Point)
        end = assembly.Placement.multVec(local.Vertexes[-1].Point)
        direction, point = features._world_edge(ctx, "BlockLink.Edge%d" % line)
        check("a straight component edge keeps its world line",
              close(direction, (end - start).normalize()) and close(point, start), "dir %s point %s" % (direction, point))

        # a flat face is no axis
        flat = next(i for i, f in enumerate(box.Shape.Faces, 1) if type(f.Surface).__name__ == "Plane")
        try:
            features._world_edge(ctx, "BlockLink.Face%d" % flat)
            check("a flat component face is refused", False)
        except GeometryError as exc:
            check("a flat component face is refused", "cylindrical face" in str(exc), str(exc))

        # the GUI reads the pick through the link the same way (Part.getShape on the component, no Shape property)
        import Part  # noqa: PLC0415

        element = Part.getShape(hinge, "Edge%d" % circle, needSubElement=True)
        check("the component's picked edge reads through the link", element.Curve.TypeId == "Part::GeomCircle")
    finally:
        for name in (doc.Name, part_doc.Name):
            FoamApp.closeDocument(name)
    print("BUG-3883 COMPONENT AXIS: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(
        a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
