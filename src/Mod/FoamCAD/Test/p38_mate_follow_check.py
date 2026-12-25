# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCADCmd check: PLAN-038 F-6-16.

F-6-16: a Pull, Move Face, fillet, chamfer or hole on a part that carries a mate leaves the mate on the same face and the
parts where they stood, right after the edit, after Solve, after undo, and in the saved file. A face that is
really gone leaves the parts where they are and says so.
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
from foamcad.direct import handlers as direct  # noqa: E402
from mate_bench import FAILED, RESULTS, Bench, check, mm  # noqa: E402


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


def pocketed(doc, name):
    """A block 50 x 40 x 10 with a pocket 20 x 20 x 4 in its top; the tool can be taken away."""
    base, tool = block(50, 40, 10)(doc, name + "Blk"), block(20, 20, 10)(doc, name + "Tool")
    tool.Placement.Base = FoamApp.Vector(14, 10, 6)
    made = doc.addObject("Part::Cut", name)
    made.Base, made.Tool = base, tool
    doc.recompute()
    return made


def face(source, way, at=None):
    for number, item in enumerate(source.Shape.Faces, 1):
        if type(item.Surface).__name__ != "Plane":
            continue
        normal, centre = item.normalAt(0, 0), item.CenterOfMass
        if normal.isEqual(FoamApp.Vector(*way), 1e-6) and (at is None or abs(centre.dot(normal) - at) < 1e-6):
            return number
    raise RuntimeError("no such face")


def edges(source, z):
    return [n for n, e in enumerate(source.Shape.Edges, 1) if abs(e.BoundBox.ZMin - z) < 1e-6 and abs(e.BoundBox.ZMax - z) < 1e-6]


def standing(kind="Coincident", make=None, at=(20, 16, 10), floor=None, **more):
    """A fixed plate and a cube on its top (or on the pocket floor), mated."""
    bench = Bench(make or block(50, 40, 10), block(8, 8, 8), at)
    direct.register_all(bench.facade)
    top, bottom = face(bench.doc.SrcA, (0, 0, 1), floor), face(bench.doc.SrcB, (0, 0, -1))
    result = bench.execute("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type=kind, reference1=f"A.Face{top}",
                           reference2=f"B.Face{bottom}", **more)
    if not result.succeeded:
        raise RuntimeError(result.message)
    return bench, top


def corner(doc, name="B"):
    bounds = Part.getShape(doc.getObject(name)).BoundBox
    return tuple(round(v, 3) + 0.0 for v in (bounds.XMin, bounds.YMin, bounds.ZMin))


def held(doc):
    """(suppressed, violated, the way the face under the mate looks)."""
    joint = next(o for o in doc.Objects if hasattr(o, "JointType"))
    ref = next(r for r in (joint.Reference1, joint.Reference2) if r and r[0].Name == "A")
    try:
        item = Part.getShape(doc.A, ref[1][0], needSubElement=True)
        way = tuple(round(v) for v in item.normalAt(0, 0))
    except Exception as exc:  # noqa: BLE001 - reported
        way = f"{ref[1][0]}: {exc}"
    return bool(joint.Suppressed), diagnostics.violated_relations(doc.Asm), way


def follows(label, bench, edit, want, volume):
    """``edit`` leaves the mate on the top face and B at ``want``, at every later step."""
    was, size = corner(bench.doc), Part.getShape(bench.doc.A).Volume
    result = edit()
    if not result.succeeded:
        check(f"{label}: the edit is made", False, result.message)
        return
    check(f"{label}: the part in the assembly shows the edit", abs(Part.getShape(bench.doc.A).Volume - size) > 1, "same volume")
    good = (False, [], (0, 0, 1))

    def step(name, doc):
        state = held(doc)
        check(f"{label}: {name}", corner(doc) == want and state == good, f"at {corner(doc)}, want {want}; suppressed, violated, face {state}")

    step("after the edit", bench.doc)
    bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Asm")
    step("after Solve", bench.doc)
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder, "mate.foamcad"))
        bench.doc.saveCopy(path)
        again = FoamApp.openDocument(path, True)
        again.recompute()
        step("in the saved file", again)
        FoamApp.closeDocument(again.Name)
    while bench.doc.UndoCount and abs(Part.getShape(bench.doc.A).Volume - size) > 1e-6:
        bench.doc.undo()
    bench.doc.recompute()
    check(f"{label}: after undo", corner(bench.doc) == was and held(bench.doc) == good, (corner(bench.doc), held(bench.doc)))


def edited_parts():
    for label, operation, params, want in (
            ("Pull up", "DIRECT.PULL.PLANAR", {"distance": 7}, 17),
            ("Pull down", "DIRECT.PULL.PLANAR", {"distance": -4}, 6),
            ("Move Face", "DIRECT.MOVE.FACE", {"distance": 5}, 15),
            ("Fillet", "CAD.FILLET", {"radius": 3}, 10),
            ("Chamfer", "CAD.CHAMFER", {"distance": 3}, 10),
            ("Hole", "CAD.HOLE", {"diameter": 6}, 10)):
        bench, top = standing()
        given = {name: mm(value) for name, value in params.items()}
        if operation.startswith("DIRECT"):
            given["faces"] = [top]
        elif operation == "CAD.HOLE":
            given.update(face=f"Face{top}", position=[mm(5), mm(5), mm(10)], end_condition="through_all")
        else:
            given["edges"] = edges(bench.doc.SrcA, 10)
        follows(label, bench, lambda: bench.execute(operation, base="SrcA", **given), (20, 16, want), None)
    # one edge only: the centre of the face moves, the cube does not
    bench, _top = standing()
    side = [n for n in edges(bench.doc.SrcA, 10) if bench.doc.SrcA.Shape.Edges[n - 1].BoundBox.XMax < 1e-6]
    follows("Fillet of one edge", bench, lambda: bench.execute("CAD.FILLET", base="SrcA", radius=mm(3), edges=side), (20, 16, 10), None)
    bench, top = standing("Distance", distance=mm(2))
    follows("Distance 2, Pull up", bench, lambda: bench.execute("DIRECT.PULL.PLANAR", base="SrcA", faces=[top], distance=mm(7)),
            (20, 16, 19), None)


def second_edit():
    bench, top = standing()
    bench.execute("CAD.FILLET", base="SrcA", radius=mm(3), edges=edges(bench.doc.SrcA, 10))
    source = bench.doc.A.LinkedObject
    follows("Pull after a fillet", bench, lambda: bench.execute("DIRECT.PULL.PLANAR", base=source.Name, faces=[face(source, (0, 0, -1))],
                                                              distance=mm(3)), (20, 16, 10), None)


def moving_part():
    """The part that moves is the edited one."""
    bench, _top = standing()
    result = bench.execute("CAD.FILLET", base="SrcB", radius=mm(1), edges=edges(bench.doc.SrcB, 0))
    joint = next(o for o in bench.doc.Objects if hasattr(o, "JointType"))
    check("a fillet round the mated face of the free part leaves it there", result.succeeded and corner(bench.doc) == (20, 16, 10)
          and not joint.Suppressed and not diagnostics.violated_relations(bench.doc.Asm), (corner(bench.doc), result.message))


def subtracted():
    """A cylinder cut out of the plate beside the cube, and one that takes the place under it away."""
    bench, _top = standing()
    tool = bench.doc.addObject("Part::Cylinder", "Tool")
    tool.Radius, tool.Height, tool.Placement.Base = 4, 30, FoamApp.Vector(42, 32, -5)
    bench.doc.recompute()
    follows("Subtract", bench, lambda: bench.execute("DIRECT.COMBINE.SUBTRACT", base="SrcA", tool="Tool"), (20, 16, 10), None)


def picked_with_a_corner():
    """A Fixed joint picked at a corner of the face: the corner is followed too, and named when it is gone."""
    for gone in (False, True):
        bench = Bench(block(50, 40, 10), block(8, 8, 8), (0, 0, 10))
        direct.register_all(bench.facade)
        doc = bench.doc
        top, bottom = face(doc.SrcA, (0, 0, 1)), face(doc.SrcB, (0, 0, -1))
        near = [[n for n, v in enumerate(doc.getObject(s).Shape.Vertexes, 1) if v.Point.isEqual(FoamApp.Vector(0, 0, z), 1e-6)][0]
                for s, z in (("SrcA", 10), ("SrcB", 0))]
        bench.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Fixed",
                  reference1={"object": "A", "subelement": f"Face{top}", "vertex": f"Vertex{near[0]}"},
                  reference2={"object": "B", "subelement": f"Face{bottom}", "vertex": f"Vertex{near[1]}"})
        was = corner(doc)
        far = [n for n, e in enumerate(doc.SrcA.Shape.Edges, 1) if abs(e.BoundBox.XMin - 50) < 1e-6 and e.BoundBox.ZLength > 1]
        at = [n for n, e in enumerate(doc.SrcA.Shape.Edges, 1) if e.BoundBox.XMax < 1e-6 and e.BoundBox.YMax < 1e-6]
        result = bench.execute("CAD.FILLET", base="SrcA", radius=mm(3), edges=at if gone else far)
        bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Asm")
        joint, said = bench.joint(), " | ".join(str(w) for w in result.warnings)
        check(f"a corner that {'is gone' if gone else 'stays'}: the parts stay", result.succeeded and corner(doc) == was, (corner(doc), was, result.message))
        check(f"a corner that {'is gone' if gone else 'stays'}: the joint {'is suppressed and says so' if gone else 'holds'}",
              bool(joint.Suppressed) == gone and ("its vertex on A is gone" in said) == gone, (joint.Suppressed, said))


def two_instances():
    """The part is there twice, and once more inside a sub-assembly whose part carries a mate of the upper assembly."""
    bench, top = standing()
    doc = bench.doc
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="SrcA", name="A2")
    bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target="A2")
    doc.A2.Placement.Base = FoamApp.Vector(100, 0, 0)
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="SrcB", name="B2")
    bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Coincident", reference1=f"A2.Face{top}",
              reference2=f"B2.Face{face(doc.SrcB, (0, 0, -1))}")
    bench.run("CAD.ASSEMBLY.CREATE", name="Top")
    sub = bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Top", source="Asm", name="Occ").created[0].identifier
    bench.run("CAD.ASSEMBLY.GROUND", assembly="Top", target=sub)
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Top", source="SrcB", name="C")
    inner = next(o.Name for o in doc.getObject(sub).Group if o.LinkedObject is doc.A or o.LinkedObject is doc.SrcA)
    bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Top", mate_type="Coincident", reference1=f"{sub}.{inner}.Face{top}",
              reference2=f"C.Face{face(doc.SrcB, (0, 0, -1))}")
    b2, c = corner(doc, "B2"), corner(doc, "C")
    result = bench.execute("DIRECT.PULL.PLANAR", base="SrcA", faces=[top], distance=mm(7))
    doc.recompute()
    check("two instances: each cube rides up", result.succeeded and corner(doc) == (20, 16, 17) and corner(doc, "B2") == (*b2[:2], 17),
          (corner(doc), b2, corner(doc, "B2"), result.message))
    check("a mate through a sub-assembly: its cube rides up", corner(doc, "C") == (*c[:2], c[2] + 7), (c, corner(doc, "C")))
    for name in ("Asm", "Top"):
        solved = bench.execute("CAD.ASSEMBLY.SOLVE", assembly=name)
        check(f"two instances: {name} solves with every joint", solved.succeeded and not any(getattr(j, "Suppressed", False) for j in doc.Objects)
              and corner(doc, "C") == (*c[:2], c[2] + 7), (solved.message, corner(doc, "C")))


def size_changed():
    """Control: a size of the part changed, its names stay."""
    bench, _top = standing()
    bench.doc.SrcA.Height = 14
    bench.doc.recompute()
    check("control: the height of the plate changed", corner(bench.doc) == (20, 16, 14) and held(bench.doc) == (False, [], (0, 0, 1)),
          (corner(bench.doc), held(bench.doc)))


def face_gone():
    bench, _top = standing(make=pocketed, at=(20, 16, 6), floor=6)
    check("control: the cube stands on the floor of the pocket", corner(bench.doc) == (20, 16, 6), corner(bench.doc))
    bench.doc.SrcATool.Placement.Base = FoamApp.Vector(14, 10, 60)
    bench.doc.recompute()
    check("the face is gone: the parts stay", corner(bench.doc) == (20, 16, 6), corner(bench.doc))
    result = bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Asm")
    said = " | ".join([str(result.message)] + [str(w) for w in result.warnings])
    check("the face is gone: Solve names the joint and leaves the parts", corner(bench.doc) == (20, 16, 6) and "gone" in said,
          (corner(bench.doc), said))


threading.Thread(target=_watchdog, daemon=True).start()
code = 1
try:
    for part in (size_changed, edited_parts, second_edit, moving_part, subtracted, picked_with_a_corner,
                 two_instances, face_gone):
        try:
            part()
        except Exception as exc:  # noqa: BLE001 - the other parts still run
            traceback.print_exc()
            check(f"exception in {part.__name__}: {exc}", False)
    code = 0 if all(RESULTS) else 1
finally:
    print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
    for line in FAILED:  # again, below the solver's own output
        print("  failed:", line)
    print("MATE_FOLLOW_DONE", code, flush=True)
    os._exit(code)
