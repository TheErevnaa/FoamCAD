# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCADCmd check: PLAN-038 F-6-22, F-6-24, F-6-26, what goes along when a mated part changes its body or its assembly.

F-6-22: a named mate reference follows an edit of the part, and comes back when the feature is deleted.
F-6-24: a mated part can go to another assembly. A mate whose two parts end up in the same assembly goes along; one that
would cross the border is suppressed and named; nothing moves; one undo brings it all back.
F-6-26: a mate stays on its face when Replace Component or Update from File bring the face at another height.
"""
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import assembly_diagnostics as diagnostics  # noqa: E402
from foamcad.cad import assembly_mate_refs as mate_refs  # noqa: E402
from foamcad.direct import handlers as direct  # noqa: E402
from foamcad.prep import handlers as prep  # noqa: E402
from foamcad.publish import handlers as publish  # noqa: E402
from mate_bench import FAILED, RESULTS, Bench, check, mm, rod  # noqa: E402


def _watchdog():
    time.sleep(240)
    print("[FAIL] ended by its own watchdog", flush=True)
    os._exit(9)


def block(length, width, height):
    def make(doc, name):
        made = doc.addObject("Part::Box", name)
        made.Length, made.Width, made.Height = length, width, height
        doc.recompute()
        return made
    return make


def stepped(low):
    """A block 50 x 40 x 10 with a step on it: two faces look up."""
    def make(doc, name):
        base, top = block(50, 40, low)(doc, name + "Blk"), block(20, 40, 10)(doc, name + "Top")
        top.Placement.Base = FoamApp.Vector(30, 0, low)
        made = doc.addObject("Part::Fuse", name)
        made.Base, made.Tool = base, top
        doc.recompute()
        return made
    return make


def face(source, way, at=None):
    for number, item in enumerate(source.Shape.Faces, 1):
        if type(item.Surface).__name__ == "Plane":
            normal = item.normalAt(0, 0)
            if normal.isEqual(FoamApp.Vector(*way), 1e-6) and (at is None or abs(item.CenterOfMass.dot(normal) - at) < 1e-6):
                return number
    raise RuntimeError("no such face")


UP, DOWN = (0, 0, 1), (0, 0, -1)


def corner(doc, name):
    bounds = Part.getShape(doc.getObject(name)).BoundBox
    return tuple(round(v, 3) + 0.0 for v in (bounds.XMin, bounds.YMin, bounds.ZMin))


def world(doc, *names):
    """Where the parts stand in space, through the assemblies that hold them."""
    found = []
    for name in names:
        obj = doc.getObject(name)
        place = obj.Placement
        while obj is not None:
            obj = next((up for up in obj.InList if up.TypeId == "Assembly::AssemblyObject" and obj in up.Group), None)
            place = obj.Placement.multiply(place) if obj is not None else place
        found.append(tuple(round(v, 4) + 0.0 for v in place.toMatrix().A))
    return found


def standing(make=None, at=(20, 16, 10), **more):
    bench = Bench(make or block(50, 40, 10), block(8, 8, 8), at)
    direct.register_all(bench.facade)
    publish.register_all(bench.facade)
    made = bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Coincident",
                     reference1=f"A.Face{face(bench.doc.SrcA, UP, more.get('floor'))}",
                     reference2=f"B.Face{face(bench.doc.SrcB, DOWN)}")
    return bench, bench.doc.getObject(made.created[0].identifier)


# ------------------------------------------------------------------------------------------- F-6-22


def references_follow():
    for label, operation, params in (
            ("Pull", "DIRECT.PULL.PLANAR", {"distance": 7}), ("Move Face", "DIRECT.MOVE.FACE", {"distance": 5}),
            ("Fillet", "CAD.FILLET", {"radius": 2})):
        bench = Bench(block(50, 40, 10), block(8, 8, 8), (70, 0, 0))
        direct.register_all(bench.facade)
        doc = bench.doc
        top, seat, under = face(doc.SrcA, UP), "seat", face(doc.SrcB, DOWN)
        bench.run("CAD.ASSEMBLY.MATEREF.SET", part="SrcA", name=seat, element=f"Face{top}", mate_type="Coincident")
        bench.run("CAD.ASSEMBLY.MATEREF.SET", part="SrcA", name="side", element=f"Face{face(doc.SrcA, (-1, 0, 0))}")
        bench.run("CAD.ASSEMBLY.MATEREF.SET", part="SrcB", name=seat, element=f"Face{under}")
        given = {key: mm(value) for key, value in params.items()}
        given.update({"faces": [top]} if operation.startswith("DIRECT") else
                     {"edges": [n for n, e in enumerate(doc.SrcA.Shape.Edges, 1) if e.BoundBox.ZMin > 9.99]})
        result = bench.execute(operation, base="SrcA", **given)
        part = doc.A.LinkedObject
        rows = mate_refs.resolve_all(part)
        check(f"F-6-22 {label}: both references are on the part the assembly shows", result.succeeded and part is not doc.SrcA
              and sorted(rows) == ["seat", "side"] and all(row["status"] == "ok" for row in rows.values()), (result.message, rows))
        way = part.Shape.getElement(rows["seat"]["element"]).normalAt(0, 0) if "seat" in rows else None
        check(f"F-6-22 {label}: the reference is on the top", way is not None and way.isEqual(FoamApp.Vector(*UP), 1e-6), way)
        mated = bench.execute("CAD.ASSEMBLY.MATEREF.APPLY", assembly="Asm", target="B")
        height = Part.getShape(doc.A).BoundBox.ZMax
        check(f"F-6-22 {label}: the parts mate on it", mated.succeeded and abs(corner(doc, "B")[2] - height) < 1e-3,
              (mated.message, corner(doc, "B"), height))
    # a face that is gone is named and not taken over by another one
    bench = Bench(block(50, 40, 10), block(8, 8, 8), (70, 0, 0))
    doc = bench.doc
    bench.run("CAD.ASSEMBLY.MATEREF.SET", part="SrcA", name="rim", element="Edge1")
    result = bench.execute("CAD.FILLET", base="SrcA", radius=mm(2), edges=[1])
    check("F-6-22: a reference whose edge is gone is named", result.succeeded and any("rim" in str(w) for w in result.warnings)
          and "rim" not in mate_refs.stored(doc.A.LinkedObject), (result.warnings, mate_refs.stored(doc.A.LinkedObject)))
    made = doc.A.LinkedObject
    bench.run("CAD.ASSEMBLY.MATEREF.SET", part=made.Name, name="late", element=f"Face{face(made, DOWN)}")
    result = bench.execute("CAD.DELETE", objects=[made.Name])
    rows = mate_refs.resolve_all(doc.SrcA)
    check("F-6-22: the references come back with the body when the feature is deleted", result.succeeded
          and sorted(rows) == ["late", "rim"] and rows["late"]["element"] == f"Face{face(doc.SrcA, DOWN)}"
          and rows["rim"]["status"] == "ok", (result.message, rows))


# ------------------------------------------------------------------------------------------- F-6-24


def owner_of(doc, joint):
    return next((parent.Name for parent in doc.Objects if parent.TypeId == "Assembly::AssemblyObject"
                 and any(joint in getattr(group, "Group", ()) for group in parent.Group if group.TypeId == "Assembly::JointGroup")), None)


def ways(joint):
    return [f"{ref[0].Name}.{ref[1][0]}" if ref else None for ref in (joint.Reference1, joint.Reference2)]


def state(doc, *parts):
    return (world(doc, *parts), sorted((j.Name, bool(j.Suppressed), owner_of(doc, j), ways(j)) for j in doc.Objects if hasattr(j, "JointType")),
            sorted((a.Name, sorted(o.Name for o in a.Group)) for a in doc.Objects if a.TypeId == "Assembly::AssemblyObject"))


def move(bench, part, start, end, label, *parts, **params):
    """Move, and check that nothing moves in space, and that one undo and one redo take it all back and forth."""
    doc = bench.doc
    was, count = state(doc, *parts), doc.UndoCount
    result = bench.execute("CAD.ASSEMBLY.REPARENT", assembly=start, target=part, destination=end, **params)
    now = state(doc, *parts)
    check(f"F-6-24 {label}: moved", result.succeeded and doc.getObject(part) in doc.getObject(end).Group, result.message)
    check(f"F-6-24 {label}: every part stays where it is", now[0] == was[0], (was[0], now[0]))
    for name in (start, end):
        bench.execute("CAD.ASSEMBLY.SOLVE", assembly=name)
    solved = state(doc, *parts)[0]
    check(f"F-6-24 {label}: also after Solve", all(abs(a - b) < 1e-3 for x, y in zip(solved, was[0]) for a, b in zip(x, y)), (was[0], solved))
    while doc.UndoCount > count + 1:
        doc.undo()
    doc.undo()
    check(f"F-6-24 {label}: one undo takes it all back", state(doc, *parts) == was, (was[1:], state(doc, *parts)[1:]))
    doc.redo()
    check(f"F-6-24 {label}: redo", state(doc, *parts) == now, (now[1:], state(doc, *parts)[1:]))
    return result


def sub_assembly(bench, *more, at=(5, 3, 2), turn=30):
    sub = bench.run("CAD.ASSEMBLY.CREATE", parent="Asm", name="Sub").created[0].identifier
    bench.doc.getObject(sub).Placement = FoamApp.Placement(FoamApp.Vector(*at), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), turn))
    return sub


def crossing_and_back():
    """A and B are mated; B goes down, then A: the mate is suppressed, goes along on the second move and is not woken."""
    bench, joint = standing()
    doc, sub = bench.doc, sub_assembly(bench)
    name = joint.Name
    result = move(bench, "B", "Asm", sub, "down, the mate crosses", "A", "B")
    said = " | ".join(str(w) for w in result.warnings)
    joint = doc.getObject(name)
    check("F-6-24 a crossing mate is suppressed and named with both parts", joint.Suppressed and joint.Label in said
          and "between A and B" in said and owner_of(doc, joint) == "Asm", (joint.Suppressed, said, owner_of(doc, joint)))
    result = move(bench, "A", "Asm", sub, "down, the other part follows", "A", "B")
    joint = doc.getObject(name)
    check("F-6-24 the mate is with its two parts, still suppressed", joint.Suppressed and owner_of(doc, joint) == sub
          and [w.split(".")[0] for w in ways(joint)] == ["A", "B"] and all(w.count(".") == 1 for w in ways(joint)),
          (joint.Suppressed, owner_of(doc, joint), ways(joint)))
    check("F-6-24 the fixed part is still fixed", any(getattr(o, "ObjectToGround", None) is doc.A for g in doc.getObject(sub).Group
          if g.TypeId == "Assembly::JointGroup" for o in g.Group))
    joint.Suppressed = False
    doc.recompute()
    was = world(doc, "A", "B")
    solved = bench.execute("CAD.ASSEMBLY.SOLVE", assembly=sub)
    check("F-6-24 switched on again it holds in the new assembly and nothing moves", solved.succeeded and world(doc, "A", "B") == was
          and not diagnostics.violated_relations(doc.getObject(sub)), (solved.message, was, world(doc, "A", "B")))
    move(bench, "B", sub, "Asm", "up, the mate crosses", "A", "B")
    check("F-6-24 up: suppressed again", doc.getObject(name).Suppressed)
    move(bench, "B", "Asm", sub, "down once more", "A", "B")
    check("F-6-24 back in the same assembly the mate is not woken", doc.getObject(name).Suppressed)


def goes_along():
    """The mate of the upper assembly between B and a part inside Sub: B goes into Sub, and the mate with it."""
    bench, joint = standing()
    doc, sub = bench.doc, sub_assembly(bench, at=(0, 0, 30), turn=0)
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=sub, source="SrcA", name="C")
    bench.run("CAD.ASSEMBLY.GROUND", assembly=sub, target="C")
    bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target=sub)
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="SrcB", name="D")
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="SrcB", name="E")
    under, top = face(doc.SrcB, DOWN), face(doc.SrcA, UP)
    along = bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Coincident", reference1=f"{sub}.C.Face{top}",
                      reference2=f"D.Face{under}").created[0].identifier
    other = bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Parallel", reference1=f"D.Face{under}",
                      reference2=f"E.Face{under}").created[0].identifier
    result = move(bench, "D", "Asm", sub, "one mate goes along, one crosses", "A", "B", "C", "D", "E")
    along, other = doc.getObject(along), doc.getObject(other)
    check("F-6-24 the mate with the part inside goes along and stays on", not along.Suppressed and owner_of(doc, along) == sub
          and sorted(w.split(".")[0] for w in ways(along)) == ["C", "D"] and all(w.count(".") == 1 for w in ways(along)),
          (along.Suppressed, owner_of(doc, along), ways(along)))
    check("F-6-24 the other one is suppressed and named", other.Suppressed and other.Label in str(result.warnings)
          and along.Label not in str(result.warnings), result.warnings)
    check("F-6-24 the mate of A and B is not touched", not joint.Suppressed and owner_of(doc, joint) == "Asm")
    height = doc.D.Placement.Base.z
    bench.run("DIRECT.PULL.PLANAR", base="SrcA", faces=[top], distance=mm(7))
    check("F-6-24 the mate that went along works in the new assembly", abs(doc.D.Placement.Base.z - height - 7) < 1e-3, (height, doc.D.Placement.Base.z))
    # out again: the upper assembly's own mate reached C through Sub
    reach = bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Parallel",
                      reference1=f"{sub}.C.Face{face(doc.C.LinkedObject, UP)}", reference2=f"E.Face{under}").created[0].identifier
    result = move(bench, "C", sub, "Asm", "up, a mate of the upper assembly reached it", "A", "B", "C", "D", "E")
    reach = doc.getObject(reach)
    check("F-6-24 the upper assembly's mate stays on and finds it directly", not reach.Suppressed and owner_of(doc, reach) == "Asm"
          and sorted(w.split(".")[0] for w in ways(reach)) == ["C", "E"], (reach.Suppressed, ways(reach)))
    check("F-6-24 the mate with the part left inside is suppressed", along.Suppressed and along.Label in str(result.warnings), result.warnings)


def gears():
    """Two wheels on fixed axes with a gear joint."""
    bench = Bench(rod(10), rod(20), (30, 0, 0))
    doc = bench.doc
    ground = next(o for o in doc.Objects if getattr(o, "ObjectToGround", None) is doc.A)
    doc.removeObject(ground.Name)
    pins = [doc.addObject("Part::Cylinder", f"Pin{x}") for x in (0, 30)]
    for pin in pins:
        pin.Radius, pin.Height = 2, 3
    doc.recompute()
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="Pin0", name="Q")
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="Pin30", name="R")
    doc.Q.Placement.Base, doc.R.Placement.Base = FoamApp.Vector(0, 0, -3), FoamApp.Vector(30, 0, -3)
    for pin, wheel in (("Q", "A"), ("R", "B")):
        bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target=pin)
        source = doc.getObject(pin).LinkedObject
        bench.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Revolute", reference1=f"{pin}.Face{face(source, UP)}",
                  reference2=f"{wheel}.Face{face(doc.getObject(wheel).LinkedObject, DOWN)}")
    gear = bench.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Gears", reference1="A.Face1", reference2="B.Face1",
                     distance=mm(10), distance2=mm(20)).created[0].identifier
    sub = sub_assembly(bench, at=(0, 0, 0), turn=0)
    result = move(bench, "A", "Asm", sub, "a wheel of a gear joint", "A", "B", "Q", "R")
    off = [j for j in doc.Objects if hasattr(j, "JointType") and j.Suppressed]
    check("F-6-24 the gear joint and the wheel's axis are suppressed, the other wheel's stays on",
          sorted(j.JointType for j in off) == ["Gears", "Revolute"] and doc.getObject(gear) in off
          and all(j.Label in str(result.warnings) for j in off), ([j.Label for j in off], result.warnings))


def whole_sub_assembly():
    """A sub-assembly with a mate of its own that is moved into another one: its inner mate is not concerned."""
    bench, joint = standing()
    doc, sub = bench.doc, sub_assembly(bench, at=(0, 0, 40), turn=0)
    other = bench.run("CAD.ASSEMBLY.CREATE", parent="Asm", name="Other").created[0].identifier
    for name, source in (("C", "SrcA"), ("D", "SrcB")):
        bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=sub, source=source, name=name)
    bench.run("CAD.ASSEMBLY.GROUND", assembly=sub, target="C")
    inner = bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly=sub, mate_type="Coincident", reference1=f"C.Face{face(doc.SrcA, UP)}",
                      reference2=f"D.Face{face(doc.SrcB, DOWN)}").created[0].identifier
    outer = bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Parallel", reference1=f"A.Face{face(doc.SrcA, UP)}",
                      reference2=f"{sub}.C.Face{face(doc.SrcA, UP)}").created[0].identifier
    move(bench, sub, "Asm", other, "a whole sub-assembly", "A", "B", "C", "D")
    inner, outer = doc.getObject(inner), doc.getObject(outer)
    check("F-6-24 its inner mate stays in it and on", not inner.Suppressed and owner_of(doc, inner) == sub, owner_of(doc, inner))
    check("F-6-24 the mate from outside to a part in it is suppressed", outer.Suppressed and not joint.Suppressed)


# ------------------------------------------------------------------------------------------- F-6-26


def replaced():
    bench, joint = standing()
    doc = bench.doc
    block(50, 40, 14)(doc, "Tall")
    result = bench.execute("CAD.ASSEMBLY.REPLACE", assembly="Asm", target="A", source="Tall")
    check("F-6-26 Replace by a higher part: the mate stays and B rides up", result.succeeded and not joint.Suppressed
          and corner(doc, "B") == (20, 16, 14), (result.message, result.warnings, joint.Suppressed, corner(doc, "B")))
    solved = bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Asm")
    check("F-6-26 also after Solve", solved.succeeded and corner(doc, "B") == (20, 16, 14), (solved.message, corner(doc, "B")))
    bench, joint = standing()
    doc = bench.doc
    stepped(14)(doc, "Two")
    result = bench.execute("CAD.ASSEMBLY.REPLACE", assembly="Asm", target="A", source="Two")
    check("F-6-26 two faces that could be it: suppressed and named, never guessed", result.succeeded and joint.Suppressed
          and corner(doc, "B") == (20, 16, 10) and joint.Name in str(result.warnings), (joint.Suppressed, corner(doc, "B"), result.warnings))
    bench, joint = standing(make=stepped(10), at=(4, 16, 10), floor=10)
    doc = bench.doc
    block(50, 40, 14)(doc, "One")
    result = bench.execute("CAD.ASSEMBLY.REPLACE", assembly="Asm", target="A", source="One")
    check("F-6-26 one of two old faces is left: suppressed, never guessed", result.succeeded and joint.Suppressed
          and corner(doc, "B")[2] == 10, (joint.Suppressed, corner(doc, "B")))


def updated_from_file():
    with tempfile.TemporaryDirectory() as folder:
        files = []
        for height in (10, 14):
            path = str(Path(folder, f"part{height}.step"))
            Part.makeBox(50, 40, height).exportStep(path)
            files.append(path)
        bench = Bench(block(8, 8, 8), block(8, 8, 8), (20, 16, 10))
        prep.register_all(bench.facade)
        publish.register_all(bench.facade)
        doc = bench.doc
        known = {o.Name for o in doc.Objects}
        bench.run("DOC.IMPORT.STEP", path=files[0])
        part = next(o for o in doc.Objects if o.Name not in known and hasattr(o, "Shape"))
        bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source=part.Name, name="M")
        doc.A.Placement.Base = FoamApp.Vector(200, 0, 0)
        bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target="M")
        joint = doc.getObject(bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Coincident",
                                        reference1=f"M.Face{face(part, UP)}", reference2=f"B.Face{face(doc.SrcB, DOWN)}").created[0].identifier)
        at = corner(doc, "B")
        result = bench.execute("DOC.REIMPORT.STEP", target=part.Name, path=files[1])
        check("F-6-26 Update from File, higher: the mate stays and B rides up", result.succeeded and not joint.Suppressed
              and corner(doc, "B") == (*at[:2], 14), (result.message, result.warnings, joint.Suppressed, corner(doc, "B")))


def part_suppressed_meanwhile():
    """A mate that must stay off stays off when a part that was suppressed at the time is restored."""
    def restored(bench, doc, assembly, label):
        at, count = corner(doc, "B"), doc.UndoCount
        result = bench.execute("CAD.ASSEMBLY.SUPPRESS.COMPONENT", assembly=assembly, targets=["B"], suppressed=False)
        doc.recompute()
        off = [bool(j.Suppressed) for j in doc.Objects if hasattr(j, "JointType")]
        check(f"{label}: B is back, the mate stays off and B stays", result.succeeded and doc.B.Visibility and off == [True]
              and corner(doc, "B") == at and doc.UndoCount == count + 1, (result.message, off, at, corner(doc, "B")))

    def suppressed():
        bench = Bench(block(50, 50, 10), block(8, 8, 8), (20, 16, 40))
        bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Coincident",
                  reference1=f"A.Face{face(bench.doc.SrcA, UP)}", reference2=f"B.Face{face(bench.doc.SrcB, (0, 0, -1))}")
        bench.run("CAD.ASSEMBLY.CREATE", name="Sub", parent="Asm")
        bench.run("CAD.ASSEMBLY.SUPPRESS.COMPONENT", assembly="Asm", targets=["B"], suppressed=True)
        return bench, bench.doc

    bench, doc = suppressed()
    result = bench.execute("CAD.ASSEMBLY.REPARENT", assembly="Asm", target="B", destination="Sub")
    check("F-6-24 a suppressed part: its mate is named", result.succeeded and any("Coincident" in w for w in result.warnings),
          (result.message, result.warnings))
    restored(bench, doc, "Sub", "F-6-24 a suppressed part in another assembly")

    bench, doc = suppressed()
    tool = block(80, 80, 20)(doc, "Tool")
    tool.Placement.Base = FoamApp.Vector(-10, -10, 7)
    doc.recompute()
    result = bench.execute("CAD.BOOLEAN.CUT", base="SrcA", tool="Tool")
    check("control: F-6-16 the face goes while B is suppressed", result.succeeded and any("is gone" in w for w in result.warnings),
          (result.message, result.warnings))
    restored(bench, doc, "Asm", "F-6-16 a face that went while B was suppressed")

    bench, doc = suppressed()
    bench.run("CAD.ASSEMBLY.SUPPRESS.COMPONENT", assembly="Asm", targets=["B"], suppressed=False)
    check("control: without an edit the mate is on again", [bool(j.Suppressed) for j in doc.Objects if hasattr(j, "JointType")] == [False])


def part_in_another_file():
    """F-6-16 across two files: the part is edited in its own file, Solve shows its new body and the mate stays."""
    with tempfile.TemporaryDirectory() as folder:
        bench = Bench(block(8, 8, 8), block(8, 8, 8), (20, 16, 10))
        doc = bench.doc
        home = FoamApp.newDocument("Part")
        home.UndoMode = 1
        source = block(50, 40, 10)(home, "Plate")
        home.saveAs(str(Path(folder, "part.FCStd")))
        doc.saveAs(str(Path(folder, "asm.FCStd")))
        FoamApp.setActiveDocument(doc.Name)
        bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source=source.Name, source_document=home.Name, name="M")
        doc.A.Placement.Base = FoamApp.Vector(200, 0, 0)
        bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target="M")
        joint = doc.getObject(bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Coincident",
                                        reference1=f"M.Face{face(source, UP)}", reference2=f"B.Face{face(doc.SrcB, DOWN)}").created[0].identifier)
        at = corner(doc, "B")
        FoamApp.setActiveDocument(home.Name)
        Bench(None, None, doc=home).run("CAD.FILLET", base=source.Name, radius=mm(3), edges=[
            n for n, e in enumerate(source.Shape.Edges, 1) if e.BoundBox.ZMin > 9.99])
        FoamApp.setActiveDocument(doc.Name)
        solved = bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Asm")
        shown = doc.M.LinkedObject
        ref = next(r for r in (joint.Reference1, joint.Reference2) if r[0] is doc.M)
        held = shown.Shape.getElement(ref[1][0].rpartition(".")[2])
        check("F-6-16 the part edited in its own file: the mate is on the top of the new body, B stays", solved.succeeded
              and shown is not source and not joint.Suppressed and type(held.Surface).__name__ == "Plane"
              and held.normalAt(0, 0).isEqual(FoamApp.Vector(*UP), 1e-6) and corner(doc, "B") == at,
              (solved.message, solved.warnings, shown.Name, ref[1], joint.Suppressed, at, corner(doc, "B")))


threading.Thread(target=_watchdog, daemon=True).start()
for case in (references_follow, crossing_and_back, goes_along, gears, whole_sub_assembly, replaced, updated_from_file,
             part_suppressed_meanwhile, part_in_another_file):
    try:
        case()
    except Exception:  # noqa: BLE001 - the harness must see a verdict
        check(f"{case.__name__} ran to the end", False, traceback.format_exc()[-500:])
print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail", flush=True)
for row in FAILED:
    print("  failed:", " ".join(row.split())[:900], flush=True)
os._exit(1 if FAILED else 0)
