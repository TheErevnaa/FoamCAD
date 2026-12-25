# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCADCmd check: PLAN-038 F-6-12, F-6-14, F-6-15, F-6-19, F-6-20 and F-6-25.

F-6-12: a Width or Symmetric mate stays centred when the tab or the slot changes size.
F-6-14: an Angle mate takes any angle for the same angle between the faces (-45 is 45, 225 is 135), when it is made and
when it is changed.
F-6-15: a flexible sub-assembly that is not joined to ground takes a new value of its own mate.
F-6-19: a joint moved to a neighbouring face and back, by Edit or by Repair, meets the face from the outside again.
F-6-20: dragging or placing one part of a gear, belt, screw or rack joint moves the other one by its ratio.
F-6-25: a motion run again after a later frame was left shown is the same motion as the first time.
"""
import math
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
from mate_bench import Quantity  # noqa: E402

V = FoamApp.Vector
UP, DOWN, RIGHT, LEFT = (0, 0, 1), (0, 0, -1), (1, 0, 0), (-1, 0, 0)


def deg(value):
    return Quantity(float(value), "deg")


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


def face(source, way, at=None):
    for number, item in enumerate(source.Shape.Faces, 1):
        if type(item.Surface).__name__ != "Plane":
            continue
        normal, centre = item.normalAt(0, 0), item.CenterOfMass
        if normal.isEqual(FoamApp.Vector(*way), 1e-6) and (at is None or abs(centre.dot(normal) - at) < 1e-6):
            return number
    raise RuntimeError("no such face")


def flexible(grounded_other):
    bench = Bench(block(50, 50, 10), block(8, 8, 8), (20, 16, 40))
    top, bottom = face(bench.doc.SrcA, (0, 0, 1)), face(bench.doc.SrcB, (0, 0, -1))
    own = bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance", reference1=f"A.Face{top}",
                    reference2=f"B.Face{bottom}", distance=mm(2))
    joint = next(o for o in bench.doc.Objects if hasattr(o, "JointType")).Name
    bench.run("CAD.ASSEMBLY.CREATE", name="Top")
    if grounded_other:
        bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Top", source="SrcB", name="Other")
        bench.run("CAD.ASSEMBLY.GROUND", assembly="Top", target="Other")
    occurrence = bench.doc.getObject(bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Top", source="Asm", name="Occ")
                                     .created[0].identifier)
    bench.run("CAD.ASSEMBLY.FLEXIBLE", assembly="Top", target=occurrence.Name, flexible=True)
    return bench, joint, occurrence.Name


def gap(doc, name):
    parts = [m for m in doc.getObject(name).Group if m.TypeId == "App::Link"]
    boxes = sorted((Part.getShape(m).BoundBox for m in parts), key=lambda b: b.XLength)
    return round(boxes[0].ZMin - boxes[1].ZMax, 3)


def flexible_parts():
    for grounded in (False, True):
        label = "F-6-15 flexible sub-assembly, " + ("another part fixed in the top" if grounded else "nothing fixed in the top")
        bench, joint, name = flexible(grounded)
        check(f"control: {label}: gap 2 before", gap(bench.doc, name) == 2, gap(bench.doc, name))
        bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=joint, distance=mm(15))
        bench.doc.recompute()
        result = bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Top")
        said = " | ".join([str(result.message)] + [str(w) for w in result.warnings])
        check(f"{label}: Solve brings the new distance", gap(bench.doc, name) == 15, f"gap {gap(bench.doc, name)}, {result.status.value}: {said}")
    bench, joint, name = flexible(False)
    bench.run("CAD.ASSEMBLY.FLEXIBLE", assembly="Top", target=name, flexible=False)
    bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=joint, distance=mm(15))
    bench.doc.recompute()
    check("control: a rigid sub-assembly follows", gap(bench.doc, name) == 15, gap(bench.doc, name))


def joints(doc):
    return [o for o in doc.Objects if hasattr(o, "JointType")]


def normals(doc, first, second):
    """Degrees between the outward normals of two faces of the assembly."""
    ways = []
    for ref in (first, second):
        name, element = ref.split(".")
        item = Part.getShape(doc.getObject(name), element, needSubElement=True)
        ways.append(item.normalAt(0, 0))
    return round(math.degrees(ways[0].getAngle(ways[1])), 2)


# -- F-6-19

def moved_to_a_neighbour():
    for kind in ("Distance", "Parallel"):
        for back in ("EDIT", "REPAIR"):
            bench = Bench(block(50, 40, 10), block(8, 8, 8), (20, 16, 40))
            top, side = (f"A.Face{face(bench.doc.SrcA, way)}" for way in (UP, RIGHT))
            under = f"B.Face{face(bench.doc.SrcB, DOWN)}"
            more = {"distance": mm(6)} if kind == "Distance" else {}
            bench.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type=kind, reference1=top, reference2=under, **more)
            joint = joints(bench.doc)[0].Name
            label = f"F-6-19 {kind}, back by {back}"
            check(f"control: {label}: the faces look at each other", normals(bench.doc, top, under) == 180, normals(bench.doc, top, under))
            bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=joint, reference1=side, reference2=under)
            check(f"{label}: on the side face they still do", normals(bench.doc, side, under) == 180, normals(bench.doc, side, under))
            result = bench.execute(f"CAD.ASSEMBLY.JOINT.{back}", assembly="Asm", joint=joint, reference1=top, reference2=under)
            check(f"{label}: on the top face again they do", result.succeeded and normals(bench.doc, top, under) == 180,
                  f"{normals(bench.doc, top, under)}, {result.message}")
            if kind == "Distance":
                low = round(Part.getShape(bench.doc.B).BoundBox.ZMin, 2)
                check(f"{label}: the cube stands 6 above the top", low == 16, low)


# -- F-6-14

def angles():
    for asked, want in ((45, 45), (120, 120), (-45, 45), (-90, 90), (225, 135), (270, 90), (405, 45)):
        kind = "control: " if 0 <= asked <= 180 else ""
        bench = Bench(block(50, 40, 10), block(8, 8, 8), (20, 60, 40))
        refs = [f"A.Face{face(bench.doc.SrcA, UP)}", f"B.Face{face(bench.doc.SrcB, DOWN)}"]
        result = bench.execute("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Angle", angle=deg(asked),
                               reference1=refs[0], reference2=refs[1])
        check(f"{kind}F-6-14 Angle mate {asked}: {want} between the faces", result.succeeded and abs(normals(bench.doc, *refs) - want) < 0.05,
              f"{normals(bench.doc, *refs)}, {result.message}")
        bench = Bench(block(50, 40, 10), block(8, 8, 8), (20, 60, 40))
        bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Angle", angle=deg(30), reference1=refs[0], reference2=refs[1])
        result = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=joints(bench.doc)[0].Name, angle=deg(asked))
        check(f"F-6-14 Angle mate 30 changed to {asked}: {want} between the faces",
              result.succeeded and abs(normals(bench.doc, *refs) - want) < 0.05, f"{normals(bench.doc, *refs)}, {result.message}")


# -- F-6-12

def centred(kind):
    bench = Bench(block(5, 40, 40), block(6, 20, 20), (12, 0, 0))
    doc = bench.doc
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="SrcA", name="S")
    doc.S.Placement.Base = V(25, 0, 0)
    doc.recompute()
    bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target="S")
    right, left = face(doc.SrcA, RIGHT), face(doc.SrcA, LEFT)
    tab = [f"B.Face{face(doc.SrcB, way)}" for way in (LEFT, RIGHT)]
    refs = [f"A.Face{right}", f"S.Face{left}", *tab] if kind == "Width" else [*tab, f"A.Face{right}"]
    bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type=kind,
              **{f"reference{n}": ref for n, ref in enumerate(refs, 1)})
    return bench


def size_of_the_tab():
    def middle(doc):
        bounds = Part.getShape(doc.B).BoundBox
        return round((bounds.XMin + bounds.XMax) / 2, 3)

    for kind, want, wider in (("Width", 15, 16), ("Symmetric", 5, 7)):
        for label, source, length, there in (("tab 12", "SrcB", 12, want), ("tab 3", "SrcB", 3, want), ("plates 7 thick", "SrcA", 7, wider)):
            bench = centred(kind)
            check(f"control: F-6-12 {kind}: centred when made", middle(bench.doc) == want, middle(bench.doc))
            bench.doc.getObject(source).Length = length
            bench.doc.recompute()
            check(f"F-6-12 {kind}, {label}: centred after the recompute", middle(bench.doc) == there, f"{middle(bench.doc)}, want {there}")
            result = bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Asm")
            held = diagnostics.violated_relations(bench.doc.Asm)
            check(f"F-6-12 {kind}, {label}: centred after Solve", result.succeeded and middle(bench.doc) == there and not held,
                  f"{middle(bench.doc)}, want {there}; {held} {result.message[:120]}")


# -- F-6-20

def rod(doc, name):
    made = doc.addObject("Part::Cylinder", name)
    made.Radius, made.Height = 4, 10
    doc.recompute()
    return made


def coupled(kind, over=False, side=-1):
    """B turns on the fixed A. D turns on (slides on, for a screw) the fixed C beside it, turned over with ``over``; for a
    rack R slides along x at y ``side``."""
    bench = Bench(rod, rod, (0, 0, 0))
    doc = bench.doc

    def put(source, *names, at):
        for name in names:
            bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source=source, name=name)
            doc.getObject(name).Placement = at
        doc.recompute()
        bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target=names[0])

    def join(joint, first, second, **more):
        bench.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type=joint, reference1=first, reference2=second, **more)

    join("Revolute", "A.Face1", "B.Face1")
    if kind == "RackPinion":
        block(30, 4, 10)(doc, "SrcR")
        put("SrcR", "F", "R", at=FoamApp.Placement(V(-15, side * 6 - 2, 0), FoamApp.Rotation()))
        join("Slider", "F.Face1", "R.Face1")
        join(kind, "R.Face1", "B.Face2", distance=mm(4))
        return bench
    put("SrcB", "C", "D", at=FoamApp.Placement(V(40, 0, 10 if over else 0), FoamApp.Rotation(V(1, 0, 0), 180 if over else 0)))
    join("Slider" if kind == "Screw" else "Revolute", "C.Face1", "D.Face1")
    join(kind, "B.Face1", "D.Face1", distance=mm(4 if kind == "Screw" else 20), **({} if kind == "Screw" else {"distance2": mm(5)}))
    return bench


def turned(doc, name):
    way = doc.getObject(name).Placement.Rotation.multVec(V(1, 0, 0))
    return math.degrees(math.atan2(way.y, way.x))


def read(doc, kind):
    if kind == "Screw":
        return doc.D.Placement.Base.z
    return doc.R.Placement.Base.x if kind == "RackPinion" else turned(doc, "D")


def off(got, want, kind):
    miss = got - want
    return abs(miss) if kind in ("Screw", "RackPinion") else abs((miss + 180) % 360 - 180)


#: what the other part does for one degree of B, about the world's z or along its axis. The driven angle gives the way for
#: a part turned over and for a rack on the other side; Drag and Place have to go the same way.
CASES = (("Gears", {}, -4.0), ("Belt", {}, 4.0), ("Gears", {"over": True}, 4.0), ("Belt", {"over": True}, 4.0),
         ("Screw", {}, -4.0 / 360), ("RackPinion", {"side": -1}, 2 * math.pi * 4 / 360), ("RackPinion", {"side": 1}, 2 * math.pi * 4 / 360))


def out_of_step(bench, other, kept):
    """(right, what was said) of Solve before and after ``other`` is moved behind the joint's back."""
    doc = bench.doc
    joint = next(j for j in joints(doc) if j.JointType in ("Gears", "Belt", "Screw", "RackPinion"))
    part = doc.getObject(other)
    was = FoamApp.Placement(part.Placement)
    if joint.JointType in ("Gears", "Belt"):
        part.Placement = was.multiply(FoamApp.Placement(V(), FoamApp.Rotation(V(0, 0, 1), 10)))
    else:
        part.Placement = FoamApp.Placement(was.Base + (V(0, 0, 0.5) if other == "D" else V(0.5, 0, 0)), was.Rotation)
    told = bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Asm")
    part.Placement = was
    doc.recompute()
    said = [" | ".join([str(r.message)] + [str(w) for w in r.warnings]) for r in (kept, told)]
    return joint.Label not in said[0] and joint.Label in said[1], said


def couplings():
    for kind, setup, ratio in CASES:
        label = f"F-6-20 {kind}" + (", second part turned over" if setup.get("over") else "") \
            + (f", rack at y {setup['side']:+d}" if "side" in setup else "")
        bench = coupled(kind, **setup)
        doc = bench.doc
        first = joints(doc)[0].Name
        bench.run("CAD.ASSEMBLY.MOTION.CREATE", assembly="Asm", joint=first, motion_type="Angular", end=1.0, step=0.02, run=True)
        seen = []
        for frame in (1, 2):
            doc.Asm.updateForFrame(frame)
            seen.append((turned(doc, "B"), read(doc, kind)))
        step = seen[1][0] - seen[0][0]
        if setup.get("over") or setup.get("side") == 1:
            ratio = math.copysign(ratio, (seen[1][1] - seen[0][1]) * step)
        check(f"control: {label}: a driven angle", abs(step) > 0.5 and off(seen[1][1] - seen[0][1], ratio * step, kind) < 0.02,
              f"{step:.3f} gives {seen[1][1] - seen[0][1]:.3f}, want {ratio * step:.3f}")

        bench = coupled(kind, **setup)
        doc = bench.doc
        start, total = read(doc, kind), 0.0
        bench.execute("CAD.ASSEMBLY.DRAG", assembly="Asm", target="B", rotation=deg(8), axis="Z", commit=False)
        other = "R" if kind == "RackPinion" else "D"
        check(f"control: {label}: the preview moves nothing", turned(doc, "B") == 0 and read(doc, kind) == start)
        for turn in (8, 25, -13, 350):
            total += turn
            bench.execute("CAD.ASSEMBLY.DRAG", assembly="Asm", target="B", rotation=deg(turn), axis="Z", commit=True)
            want = ratio * total
            check(f"{label}: Drag, B at {total:g}", off(turned(doc, "B"), total, "Gears") < 0.02 and off(read(doc, kind) - start, want, kind) < 0.02,
                  f"B {turned(doc, 'B'):.3f}, other {read(doc, kind) - start:.3f}, want {want:.3f}")
        before = (turned(doc, "B"), read(doc, kind))
        kept = bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Asm")
        now = (turned(doc, "B"), read(doc, kind))
        check(f"control: {label}: Solve moves nothing more", max(abs(a - b) for a, b in zip(before, now)) < 0.001, f"{before} -> {now}")
        while doc.UndoCount and off(turned(doc, "B"), total, "Gears") < 0.02:
            doc.undo()
            doc.recompute()
        want = ratio * (total - 350)
        check(f"{label}: undo takes both back", off(turned(doc, "B"), total - 350, "Gears") < 0.02 and off(read(doc, kind) - start, want, kind) < 0.02,
              f"{before} -> {turned(doc, 'B'):.3f}, {read(doc, kind) - start:.3f}")
        bench.execute("CAD.ASSEMBLY.PLACE", target="B", rotation=deg(50), axis=[0, 0, 1])
        total = turned(doc, "B")
        want = ratio * total
        check(f"{label}: Place", abs(total - 50) < 0.02 and off(read(doc, kind) - start, want, kind) < 0.02,
              f"B {total:.3f}, other {read(doc, kind) - start:.3f}, want {want:.3f}")
        if kind in ("Screw", "RackPinion"):
            axis = 2 if kind == "Screw" else 0
            move = [mm(0)] * 3
            move[axis] = mm(1)
            was = turned(doc, "B")
            bench.execute("CAD.ASSEMBLY.DRAG", assembly="Asm", target=other, translation=move, commit=True)
            check(f"{label}: Drag of the sliding part turns B", off(turned(doc, "B") - was, 1 / ratio, "Gears") < 0.05,
                  f"turned {turned(doc, 'B') - was:.3f}, want {(1 / ratio + 180) % 360 - 180:.3f}")
            was, base = turned(doc, "B"), doc.getObject(other).Placement.Base
            to = [mm(value + (1 if number == axis else 0)) for number, value in enumerate(base)]
            result = bench.execute("CAD.ASSEMBLY.PLACE", target=other, position=to)
            check(f"{label}: Place of the sliding part turns B", result.succeeded and off(turned(doc, "B") - was, 1 / ratio, "Gears") < 0.05,
                  f"turned {turned(doc, 'B') - was:.3f}, want {(1 / ratio + 180) % 360 - 180:.3f}; {result.message}")
        where = (turned(doc, "B"), read(doc, kind))
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder, "coupled.foamcad"))
            doc.saveCopy(path)
            again = FoamApp.openDocument(path, True)
            again.recompute()
            now = (turned(again, "B"), read(again, kind))
            check(f"control: {label}: a saved file opens as it was", max(abs(a - b) for a, b in zip(where, now)) < 0.001, f"{where} -> {now}")
            FoamApp.closeDocument(again.Name)
        check(f"{label}: Solve has nothing to say while the parts are in step, and names the joint when they are not",
              *out_of_step(bench, other, kept))


def coupled_and_limited():
    """Two joints and a coupling between them: a limit of the driven joint stops the driving part."""
    bench = coupled("Screw")
    doc = bench.doc
    slider = joints(doc)[1].Name
    bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=slider, length_min=mm(-2), length_max=mm(2))
    result = bench.execute("CAD.ASSEMBLY.DRAG", assembly="Asm", target="B", rotation=deg(350), axis="Z", commit=True)
    z = doc.D.Placement.Base.z
    check("F-6-20 + F-6-9 a screw stops where the nut reaches its limit", result.succeeded and abs(abs(z) - 2) < 0.001
          and off(turned(doc, "B"), -z * 90, "Gears") < 0.05, f"z {z:.4f}, B {turned(doc, 'B'):.3f}, {result.message}")
    was = (turned(doc, "B"), z)
    result = bench.execute("CAD.ASSEMBLY.PLACE", target="D", position=[mm(40), mm(0), mm(5)])
    now = (turned(doc, "B"), doc.D.Placement.Base.z)
    check("F-6-20 + F-6-9 Place past the limit is refused, both stay", not result.succeeded and "limit" in result.message
          and max(abs(a - b) for a, b in zip(was, now)) < 1e-6, f"{was} -> {now}, {result.message}")


def coupled_in_a_sub_assembly():
    """The gears of an assembly that is itself a part of another one."""
    bench = coupled("Gears")
    doc = bench.doc
    bench.run("CAD.ASSEMBLY.CREATE", name="Top")
    bench.run("CAD.ASSEMBLY.INSERT", assembly="Top", source="Asm", name="Sub")
    doc.Sub.Placement = FoamApp.Placement(V(100, 0, 0), FoamApp.Rotation(V(1, 0, 0), 90))
    doc.recompute()
    bench.run("CAD.ASSEMBLY.DRAG", assembly="Asm", target="B", rotation=deg(20), axis="Z", commit=True)
    check("F-6-20 gears of an assembly that stands in another one", off(turned(doc, "B"), 20, "Gears") < 0.02
          and off(turned(doc, "D"), -80, "Gears") < 0.02, (turned(doc, "B"), turned(doc, "D")))


# -- F-6-25

def motion_again():
    """A run started from a frame that was left shown gives the same motion as the first one."""
    for kind in ("hinge alone", "RackPinion", "Screw", "Gears"):
        bench = coupled("Gears" if kind == "hinge alone" else kind)
        doc = bench.doc
        if kind == "hinge alone":
            doc.removeObject(joints(doc)[-1].Name)
            doc.recompute()
        bench.run("CAD.ASSEMBLY.MOTION.CREATE", assembly="Asm", joint=joints(doc)[0].Name, motion_type="Angular", formula="2*pi*time",
                  end=1.0, step=0.125, run=True)

        def shown(frame):
            result = bench.execute("CAD.ASSEMBLY.MOTION.RUN", assembly="Asm", frame=frame)
            rows = next((a.payload["samples"] for a in result.artifacts if "samples" in a.payload), [])
            return result.succeeded, [row["angle_deg"] for row in rows], turned(doc, "B"), read(doc, "Gears" if kind == "hinge alone" else kind), result.message

        want = shown(6)
        check(f"control: F-6-25 {kind}: the frames are kept for the playback", doc.Asm.numberOfFrames() > 6, doc.Asm.numberOfFrames())
        check(f"control: F-6-25 {kind}: a run from the start turns to 225", want[0] and off(want[2], 225, "Gears") < 0.01, want)
        while doc.UndoCount and abs(turned(doc, "B")) > 0.01:
            doc.undo()
            doc.recompute()
        for left in (2, 3, 4, 5):
            shown(left)
            got = shown(6)
            right = got[0] and len(got[1]) == len(want[1]) and max(abs(a - b) for a, b in zip(got[1], want[1])) < 0.01 \
                and off(got[2], want[2], "Gears") < 0.01 and off(got[3], want[3], "Gears" if kind == "hinge alone" else kind) < 0.01
            check(f"{'control: ' if left == 2 else ''}F-6-25 {kind}: the run after frame {left} was left shown is the same", right, f"{got}, want {want}")
            while doc.UndoCount and abs(turned(doc, "B")) > 0.01:
                doc.undo()
                doc.recompute()


threading.Thread(target=_watchdog, daemon=True).start()
code = 1
try:
    for part in (moved_to_a_neighbour, angles, size_of_the_tab, couplings, coupled_and_limited, coupled_in_a_sub_assembly, motion_again, flexible_parts):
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
    print("JOINT_FOLLOW_DONE", code, flush=True)
    os._exit(code)
