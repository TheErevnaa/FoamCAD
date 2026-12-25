# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check: every assembly command looks at what the solver did not hold (PLAN-037 d2).

BUG-4991: CAD.ASSEMBLY.JOINT.CREATE (and DUPLICATE with its joints, MATE.CREATE with a range) refuses a joint that is
not held or breaks another, and leaves everything as it was; joints made before anything is fixed only warn.
BUG-4993: a component, a configuration or a rigid sub-assembly switches joints on that do not hold: done, with a warning.
BUG-5003: CAD.ASSEMBLY.FLEXIBLE takes the joints to its parts along.
BUG-5005: CAD.ASSEMBLY.MOTION.RUN refuses a motion that breaks another relation.

    python Distribution/run_checks.py --filter bug4991_joint_create_check --no-units
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402

from foamcad.cad import assembly_operations as AO  # noqa: E402
from mate_bench import (  # noqa: E402
    BOTTOM, FAILED, RESULTS, TOP, Bench, box, check, deg, joints, mm, refused, rod)

AWAY = (3, 5, 37)
WARNED = "the change is made, but"


def make(bench, kind, first=TOP, second=BOTTOM, **params):
    return bench.execute("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type=kind, reference1=first, reference2=second, **params)


def off(bench):
    return {bench.doc.getObject(name).Label: round(error, 3) for name, error in AO.relation_errors(bench.doc.Asm).items()}


def at(bench, name="B"):
    return [round(v, 4) + 0.0 for v in bench.doc.getObject(name).Placement.Base]


def insert(bench, name, base):
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="SrcB", name=name)
    bench.doc.getObject(name).Placement.Base = FoamApp.Vector(*base)


def unfix(bench):
    bench.doc.removeObject(next(o.Name for o in bench.doc.Objects if hasattr(o, "ObjectToGround")))


def done(label, bench, result, want=None, warned=None, undo=None):
    said = [str(w) for w in result.warnings]
    check(label, result.succeeded and (want is None or at(bench) == want) and (undo is None or bench.doc.UndoCount == undo + 1)
          and (warned is None and not said or warned is not None and any(warned in w for w in said)),
          f"{result.message} {said} off {off(bench)} B at {at(bench)}")


def create():
    for label, kind, second, asked, words in (
            ("Distance 5", "Distance", BOTTOM, {"distance": mm(5)}, ("cannot hold together with Joint ",)),
            ("Fixed on another face", "Fixed", "B.Face1", {}, ("cannot hold together",)),
            ("Fixed, offset 5", "Fixed", BOTTOM, {"offset": mm(5)}, ("cannot hold together",)),
            ("Angle 40", "Angle", BOTTOM, {"angle": deg(40)}, ("cannot hold together",)),
            ("Perpendicular", "Perpendicular", BOTTOM, {}, ("cannot hold together",)),
            ("Parallel on another face", "Parallel", "B.Face1", {}, ("cannot hold together",)),
            ("Slider, at least 5", "Slider", BOTTOM, {"length_min": mm(5)}, ("stands at 0 mm", "limit of 5 mm")),
            ("Revolute, at least 20", "Revolute", BOTTOM, {"angle_min": deg(20)}, ("stands at 0 deg", "limit of 20 deg")),
            ("Ball that breaks the Fixed", "Ball", "B.Face6", {}, ("cannot hold together",))):
        bench = Bench(box, box, AWAY)
        make(bench, "Fixed")
        refused(f"BUG-4991 beside a Fixed joint: {label}", bench, words, lambda: make(bench, kind, TOP, second, **asked))
    bench = Bench(box, box, AWAY)
    bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target="B")
    for kind in ("Fixed", "Distance", "Revolute"):
        refused(f"BUG-4991 both parts fixed: {kind}", bench, ("cannot be held this way",), lambda: make(bench, kind))
    for kind, asked, want in (("Fixed", {}, [0, 0, 10]), ("Distance", {"distance": mm(5)}, [3, 5, 15]), ("Ball", {}, [0, 0, 10]),
                              ("Angle", {"angle": deg(40)}, None), ("Perpendicular", {}, None), ("Parallel", {}, None),
                              ("Slider", {"length_min": mm(5)}, [0, 0, 15]), ("Revolute", {"angle_min": deg(20)}, None),
                              ("Cylindrical", {}, [0, 0, 10])):
        bench = Bench(box, box, AWAY)
        undo = bench.doc.UndoCount
        done(f"{kind} {list(asked)} to a free part: held, one step", bench, make(bench, kind, **asked), want, undo=undo)
        check(f"  {kind}: nothing off", not off(bench), str(off(bench)))
    bench = Bench(box, box, AWAY)
    make(bench, "Fixed")
    done("keep_position beside a Fixed joint", bench, make(bench, "Fixed", TOP, "B.Face1", keep_position=True), [0, 0, 10])
    done("a Distance that agrees with it", bench, make(bench, "Distance", distance=mm(0)), [0, 0, 10])


def scripts():
    """Joints one after another, before the assembly is complete."""
    bench = Bench(box, box, AWAY)
    insert(bench, "C", (60, 0, 0))
    done("a chain: first", bench, make(bench, "Fixed"))
    done("a chain: second", bench, make(bench, "Fixed", "B.Face6", "C.Face5"))
    done("a chain: closed with the right value", bench, make(bench, "Distance", TOP, "C.Face5", distance=mm(10)))
    refused("BUG-4991 a chain closed with a wrong value", bench, ("cannot hold together",),
            lambda: make(bench, "Distance", TOP, "C.Face5", distance=mm(12)))

    square, along = "B.Face3", "B.Face1"
    for label, part, kind, second, asked in (
            ("Distance 0 of two faces standing square", box, "Distance", square, {}),
            ("Distance 5 of two faces standing square", box, "Distance", square, {"distance": mm(5)}),
            ("Distance of a rod standing on the face", rod(5), "Distance", along, {"distance": mm(5)}),
            ("Parallel of two faces standing square", box, "Parallel", square, {}),
            ("Angle 0 of two faces standing square", box, "Angle", square, {"angle": deg(0)}),
            ("Angle 180 of two faces standing square", box, "Angle", square, {"angle": deg(180)}),
            ("Angle 180 of two flat faces", box, "Angle", BOTTOM, {"angle": deg(180)})):
        bench = Bench(box, part, AWAY)
        undo = bench.doc.UndoCount
        result = make(bench, kind, TOP, second, **asked)
        done(f"BUG-4991 {label}: the free part turns", bench, result, undo=undo)
        check("  and it holds", not off(bench) and int(bench.doc.Asm.solve(False)) == 0 and not off(bench), off(bench))
    bench = Bench(box, box, AWAY)
    make(bench, "Parallel", "A.Face3", square)
    refused("BUG-4991 two faces kept square by another joint", bench, ("cannot hold together with",),
            lambda: make(bench, "Distance", TOP, square, distance=mm(5)))

    bench = Bench(box, box, AWAY)
    insert(bench, "C", (60, 0, 0))
    insert(bench, "D", (90, 3, 8))
    free = "nothing fixes, so the solver leaves them"
    done("two parts nothing fixes yet: made, with a warning", bench, make(bench, "Distance", "C.Face6", "D.Face5", distance=mm(6)), warned=free)
    done("  and a second one", bench, make(bench, "Distance", "C.Face1", "D.Face1", distance=mm(2)), warned=free)
    make(bench, "Fixed", "B.Face6", "C.Face5")
    result = make(bench, "Fixed")
    check("  the joint that connects them brings all to their place", result.succeeded and not off(bench) and at(bench, "D") == [2, 3, 36],
          f"{result.message} {off(bench)} {at(bench, 'D')}")

    bench = Bench(box, box, AWAY)
    unfix(bench)
    done("nothing fixed at all: Distance", bench, make(bench, "Distance", distance=mm(6)), warned=free)
    done("nothing fixed at all: a Fixed joint that moves it off", bench, make(bench, "Fixed"), warned=free)

    for held in (0, 1):
        bench = Bench(rod(5), rod(3), (20, 0, 0))
        insert(bench, "C", (0, 30, 0))
        order = [lambda: make(bench, "Revolute", "A.Face3", "B.Face3", keep_position=True),
                 lambda: make(bench, "Gears", "B.Face3", "C.Face3", distance=mm(5), distance2=mm(5)),
                 lambda: make(bench, "Revolute", "A.Face3", "C.Face3", keep_position=True)]
        if not held:
            order[0], order[1] = order[1], order[0]
        results = [step() for step in order]
        if held:
            geared = joints(bench)[1].Name
            refused("a radius taken away from the gears", bench, ("needs two radii", "Give both"),
                    lambda: bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=geared, distance2=mm(0)))
        check(f"gears made before {2 - held} of their hinges", all(r.succeeded for r in results), "; ".join(r.message for r in results))

    bench = Bench(rod(5), rod(3), (20, 0, 0))
    insert(bench, "C", (0, 30, 0))
    for name in "BC":
        make(bench, "Revolute", "A.Face3", name + ".Face3", keep_position=True)
    result = make(bench, "Gears", "B.Face3", "C.Face3", distance=mm(5))
    done("gears with one radius: made, with a warning", bench, result, warned="needs two radii")
    result = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=joints(bench)[-1].Name, distance2=mm(4))
    check("  and the other radius given later", result.succeeded and int(bench.doc.Asm.solve(False)) == 0, result.message)

    bench = Bench(box, box, AWAY)
    insert(bench, "C", (60, 0, 0))
    make(bench, "Fixed")
    ground = bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target="B")
    bench.doc.B.Placement.Base = FoamApp.Vector(0, 0, 40)
    bench.doc.recompute()
    check("fixture: two fixed parts that do not agree stop the solve", ground.succeeded and bool(off(bench)) and bench.doc.Asm.solve(False) != 0)
    refused("BUG-4991 a joint in an assembly that does not solve names what is in the way", bench,
            (f"{joints(bench)[0].Label} did not hold before",), lambda: make(bench, "Distance", TOP, "C.Face5", distance=mm(5)))

    bench = Bench(box, box, AWAY)
    make(bench, "Fixed")
    make(bench, "Distance", distance=mm(0))
    joints(bench)[1].Distance = 5  # past the facade, as an older file has it
    bench.doc.recompute()
    insert(bench, "C", (60, 0, 0))
    broken = off(bench)
    result = make(bench, "Distance", TOP, "C.Face5", distance=mm(5))
    check("a mate that was broken before blocks no joint of another part", bool(broken) and result.succeeded and off(bench) == broken
          and at(bench, "C")[2] == 15, f"{result.message}, before {broken}, now {off(bench)}, C {at(bench, 'C')}")


def switched_on():
    """BUG-4993: the state the user asked for is made; what does not hold in it is named."""
    bench = Bench(box, box, AWAY)
    make(bench, "Fixed")
    bench.run("CAD.ASSEMBLY.SUPPRESS.COMPONENT", assembly="Asm", targets=["B"])
    bench.doc.B.Placement.Base = FoamApp.Vector(50, 0, 0)
    undo = bench.doc.UndoCount
    done("BUG-4993 a component unsuppressed away from its place goes back to it", bench,
         bench.execute("CAD.ASSEMBLY.SUPPRESS.COMPONENT", assembly="Asm", targets=["B"], suppressed=False), [0, 0, 10], undo=undo)
    bench.doc.undo()
    check("  one Undo", at(bench) == [50, 0, 0] and joints(bench)[0].Suppressed, str(at(bench)))

    bench = Bench(box, box, AWAY)
    make(bench, "Fixed")
    bench.run("CAD.ASSEMBLY.SUPPRESS.COMPONENT", assembly="Asm", targets=["B"])
    make(bench, "Distance", distance=mm(5))
    first, second = joints(bench)
    done("BUG-4993 a component unsuppressed into a contradiction: done, both joints named", bench,
         bench.execute("CAD.ASSEMBLY.SUPPRESS.COMPONENT", assembly="Asm", targets=["B"], suppressed=False),
         warned=f"{WARNED} {first.Label} cannot hold together with {second.Label}; suppress or remove one of them")
    check("  it is switched on", not first.Suppressed and bench.doc.B.Visibility, "")

    for label, beside in (("part away", False), ("contradiction", True)):
        bench = Bench(box, box, AWAY)
        make(bench, "Fixed")
        first = joints(bench)[0]
        bench.run("CAD.ASSEMBLY.CONFIG.SAVE", assembly="Asm", name="On", states=["joints"])
        bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=first.Name, suppressed=True)
        if beside:
            make(bench, "Distance", distance=mm(5))
        else:
            bench.doc.B.Placement.Base = FoamApp.Vector(50, 0, 0)
        undo = bench.doc.UndoCount
        result = bench.execute("CAD.ASSEMBLY.CONFIG.APPLY", assembly="Asm", name="On")
        done(f"BUG-4993 a configuration that switches a joint on, {label}", bench, result, None if beside else [0, 0, 10],
             warned=f"{WARNED} {first.Label} cannot hold together with" if beside else None, undo=undo)
        check("  the joint is on", not first.Suppressed, "")


def flexible():
    """BUG-5003: a joint on a part of a sub-assembly goes with it, rigid or flexible; BUG-4993: what a rigid one cannot
    follow is named."""
    bench = Bench(box, box, AWAY)
    bench.run("CAD.ASSEMBLY.CREATE", name="Sub")
    for name in ("P", "Q"):
        bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Sub", source="SrcB", name=name)
    bench.doc.Q.Placement.Base = FoamApp.Vector(40, 0, 0)
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="Sub", name="S")
    p, q = (next(m for m in bench.doc.S.Group if m.Name.startswith(name)) for name in "PQ")

    def switch(on):
        result = bench.execute("CAD.ASSEMBLY.FLEXIBLE", assembly="Asm", target="S", flexible=on)
        return result.succeeded, [str(w) for w in result.warnings], at(bench, "S"), at(bench, p.Name), at(bench, q.Name)

    switch(True)
    result = make(bench, "Fixed", TOP, f"S.{p.Name}.Face5")
    check("a joint to a part of a flexible sub-assembly", result.succeeded and at(bench, p.Name) == [0, 0, 10], result.message)
    undo = bench.doc.UndoCount
    now = switch(False)
    check("BUG-5003 made rigid: the whole stands where that part was, the part in its own place", now == (True, [], [0, 0, 10], [0, 0, 0], [40, 0, 0])
          and not off(bench) and bench.doc.UndoCount == undo + 1, f"{now} {off(bench)}")
    bench.doc.Asm.solve(False)
    check("  and stays there after a solve", at(bench, "S") == [0, 0, 10] and at(bench, p.Name) == [0, 0, 0], f"{at(bench, 'S')} {at(bench, p.Name)}")
    now = switch(True)
    check("BUG-5003 flexible again: nothing moved, the joint holds", now == (True, [], [0, 0, 0], [0, 0, 10], [40, 0, 10]) and not off(bench),
          f"{now} {off(bench)}")
    bench.doc.undo()
    check("  one Undo", bench.doc.S.Rigid and at(bench, "S") == [0, 0, 10] and not off(bench), f"{at(bench, 'S')} {off(bench)}")
    switch(True)
    result = make(bench, "Fixed", "A.Face2", f"S.{q.Name}.Face1")
    check("a second joint to its other part", result.succeeded and not off(bench), f"{result.message} {off(bench)}")
    now = switch(False)
    check("BUG-4993 made rigid it cannot follow both: done, the joint named", now[0] and bench.doc.S.Rigid
          and len(now[1]) == 1 and f"{WARNED} {joints(bench)[1].Label} cannot hold" in now[1][0], f"{now} {off(bench)}")


def ranges_and_copies():
    for kind, asked, words in (("Distance", {"length_min": mm(2), "length_max": mm(6)}, ("outside the range",)),
                               ("Angle", {"reference3": "A.Edge5", "reference4": "B.Edge5", "angle_min": deg(20), "angle_max": deg(200)}, ())):
        bench = Bench(box, box, AWAY)
        make(bench, "Fixed", TOP, "B.Face1")
        refused(f"BUG-4991 a {kind} range beside a Fixed joint", bench, words, lambda: bench.execute(
            "CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type=kind, reference1=TOP, reference2=BOTTOM, **asked))
    bench = Bench(box, box, AWAY)
    done("a Distance range to a free part", bench, bench.execute(
        "CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance", reference1=TOP, reference2=BOTTOM, length_min=mm(2), length_max=mm(6)), [3, 5, 12])
    bench = Bench(box, box, AWAY)
    make(bench, "Fixed")
    make(bench, "Distance", "A.Face1", "B.Face1", distance=mm(0))
    name = joints(bench)[1].Name
    refused("BUG-4991 a copy whose joint is put where it cannot hold", bench, ("cannot be held this way",), lambda: bench.execute(
        "CAD.ASSEMBLY.DUPLICATE", assembly="Asm", target="B", with_joints=True, joint_references={name: "A.Face2"}))
    done("a copy with its joints", bench, bench.execute("CAD.ASSEMBLY.DUPLICATE", assembly="Asm", target="B", with_joints=True))


def motion():
    for beside, fixed in ((False, True), (True, True), (False, False)):
        bench = Bench(rod(5), rod(3), AWAY)
        make(bench, "Revolute", "A.Face2", "B.Face3")
        if beside:
            make(bench, "Fixed", "A.Face2", "B.Face3")
        if not fixed:
            unfix(bench)

        def run():
            return bench.execute("CAD.ASSEMBLY.MOTION.CREATE", assembly="Asm", joint=joints(bench)[0].Name, motion_type="Angular",
                                 formula="time", end=2.0, step=0.5, run=True)
        if beside or not fixed:
            words = (joints(bench)[1].Label, "it breaks") if beside else ("nothing fixes the parts",)
            refused("BUG-5005 a motion %s" % ("beside a Fixed joint" if beside else "of parts nothing fixes"), bench, words, run)
        else:
            result = run()
            rows = [a.payload["samples"] for a in result.artifacts if "samples" in a.payload]
            check("a motion that is free runs", result.succeeded and bool(rows) and abs(rows[0][-1]["angle_deg"] - 114.5916) < 0.01, result.message)


code = 1
try:
    for part in (create, scripts, switched_on, flexible, ranges_and_copies, motion):
        part()
    code = 0 if all(RESULTS) else 1
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    check(f"exception: {exc}", False)
print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
for line in FAILED:  # again, below the solver's own output
    print("  failed:", line)
print("JOINT_CREATE_DONE", code)
