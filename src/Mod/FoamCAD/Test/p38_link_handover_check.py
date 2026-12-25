# SPDX-License-Identifier: LGPL-2.1-or-later
"""A moved link or assembly component that is the only named body is handed over where it stands (F-11-26).

Run: Distribution/run_checks.py --filter p38_link_handover_check
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, finish, handoff, is_main, mm, watchdog  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

DUCT = Part.makeBox(200, 100, 100).cut(Part.makeCylinder(15, 200, V(50, -50, 50), V(0, 1, 0)))


def world(obj):
    """The faces of `obj` where they stand: [(number, centre)]."""
    shape = Part.getShape(obj, "", needSubElement=False)
    parent = obj.getParentGeoFeatureGroup()
    frame = parent.getGlobalPlacement() if parent is not None else FoamApp.Placement()
    return [(i, frame.multVec(f.CenterOfMass)) for i, f in enumerate(shape.Faces, 1)]


def hand_over(label, case, obj, base):
    """Name `obj`, whose corner stands at `base`, and hand it over."""
    faces = world(obj)
    case.must("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=[obj.Name])
    for name, x in (("inlet", base.x), ("outlet", base.x + 200)):
        case.must("SEM.SURFACE.CREATE", name=name, role=name,
                  members=["%s.Face%d" % (obj.Name, i) for i, c in faces if abs(c.x - x) < 1e-6])
    case.must("SEM.SURFACE.CREATE", name="wall", role="wall", remainder_of=[obj.Name])
    result, written = handoff(case)
    check("%s: handed over" % label, result.succeeded, result.message)
    names = {s["name"] for s in written.get("surfaces", ())}
    check("%s: with its three surfaces" % label, names == {"inlet", "outlet", "wall"}, names)
    folder = tempfile.mkdtemp()
    result = case.run("PUB.FOAMMESH_SECTION", output_dir=folder)
    boxes = []
    for path in sorted(Path(folder).rglob("*")):
        if path.suffix.lower() in (".step", ".stp", ".brep", ".stl"):
            shape = Part.Shape()
            if path.suffix == ".stl":
                import Mesh  # noqa: PLC0415
                box = Mesh.Mesh(str(path)).BoundBox
            else:
                shape.read(str(path))
                box = shape.BoundBox
            scale = 1000 if box.XLength < 1 else 1   # a file in metres
            boxes.append((path.name, [round(v * scale, 1) for v in (box.XMin, box.YMin, box.ZMin)]))
    want = [round(v, 1) for v in base]
    whole = [b for n, b in boxes if not n.lower().endswith(".stl")]
    check("%s: the body stands in the files where it stands in the model" % label,
          whole and all(b == want for b in whole), (want, boxes))


def link(base, label):
    case = Model("Link")
    part = case.feature("PartA", DUCT)
    part.Visibility = False
    copy = case.doc.addObject("App::Link", "Copy")
    copy.LinkedObject = part
    copy.Placement.Base = base
    case.doc.recompute()
    hand_over(label, case, copy, base)


def links():
    """a link as the only named body"""
    link(V(0, 0, 0), "control: a link in place")
    link(V(0, 500, 0), "a moved link")


def component():
    """an assembly component as the only named body"""
    for label, y in (("control: a component in place", 0), ("a moved component", 500)):
        case = Model("Component")
        part = case.feature("PartA", DUCT)
        part.Visibility = False
        case.must("CAD.ASSEMBLY.CREATE", name="Asm")
        asm = next(o for o in case.doc.Objects if o.TypeId == "Assembly::AssemblyObject")
        case.must("CAD.ASSEMBLY.INSERT", assembly=asm.Name, source="PartA", position=[mm(0), mm(y), mm(0)])
        comp = next(o for o in case.doc.Objects if o.TypeId == "App::Link" and o.LinkedObject == part)
        hand_over(label, case, comp, V(0, y, 0))
        case.close()  # the next one has a PartA too


def moved_assembly():
    """a component in an assembly that is moved as well"""
    case = Model("Moved")
    part = case.feature("PartA", DUCT)
    part.Visibility = False
    case.must("CAD.ASSEMBLY.CREATE", name="Asm")
    asm = next(o for o in case.doc.Objects if o.TypeId == "Assembly::AssemblyObject")
    case.must("CAD.ASSEMBLY.INSERT", assembly=asm.Name, source="PartA", position=[mm(0), mm(500), mm(0)])
    asm.Placement.Base = V(0, 0, 300)
    case.doc.recompute()
    comp = next(o for o in case.doc.Objects if o.TypeId == "App::Link" and o.LinkedObject == part)
    hand_over("a component of a moved assembly", case, comp, V(0, 500, 300))


if is_main("p38_link_handover_check"):
    watchdog(400)
    code = finish(links, component, moved_assembly)
    sys.stdout.flush()
    os._exit(code)
