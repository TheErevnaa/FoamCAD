# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-2-1, F-2-4: a body made by a direct edit moves; a source moves under every kind of pull.

Headless facade (FoamCADCmd); every expected value is box, tube or plane arithmetic.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
import traceback
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V, Placement, Rotation = FoamApp.Vector, FoamApp.Placement, FoamApp.Rotation
X, Z = V(1, 0, 0), V(0, 0, 1)
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " -- %s" % (detail,) if detail != "" else ""), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def session():
    doc = FoamApp.newDocument("P38L28")
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)

    def run(operation, **params):
        before = {o.Name for o in doc.Objects}
        result = facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
        made = [o for o in doc.Objects if o.Name not in before and hasattr(o, "Shape")]
        return result, (made[-1] if made else None)

    return doc, run


def box(doc, name, length, width, height, at=(0, 0, 0)):
    o = doc.addObject("Part::Box", name)
    o.Length, o.Width, o.Height, o.Placement.Base = length, width, height, V(*at)
    doc.recompute()
    return o


def face(shape, normal):
    for i, f in enumerate(shape.Faces, 1):
        u0, u1, v0, v1 = f.ParameterRange
        if type(f.Surface).__name__ == "Plane" and f.normalAt((u0 + u1) / 2, (v0 + v1) / 2).dot(normal) > 0.999:
            return i
    raise LookupError(normal)


def told(result):
    return " ".join([str(result.message)] + [str(w) for w in result.warnings])


def near(a, b, tol=1e-3):
    return abs(a - b) <= tol * max(1.0, abs(b))


def at(obj):
    return round(obj.Shape.BoundBox.XMin, 4)


def made(kind):
    doc, run = session()
    b = box(doc, "B", 50, 30, 10)
    if kind == "offset":
        return doc, run, b, run("DIRECT.OFFSET.FACE", base="B", seed=face(b.Shape, X), distance=mm(-4))[1]
    if kind == "chain":
        _, p = run("DIRECT.PULL.PLANAR", base="B", seed=face(b.Shape, Z), distance=mm(6))
        return doc, run, b, run("DIRECT.OFFSET.FACE", base=p.Name, seed=face(p.Shape, X), distance=mm(-4))[1]
    extra = {"pull": {}, "both sides": {"symmetric": True}, "direction": {"direction": [0, 0, 1]},
             "wall": {"thickness": mm(2)}, "new body": {"result_policy": "new_body"}}[kind]
    return doc, run, b, run("DIRECT.PULL.PLANAR", base="B", seed=face(b.Shape, Z), distance=mm(6), **extra)[1]


TO = [mm(100), mm(0), mm(0)]


def results_move():
    doc, run = session()
    b = box(doc, "B", 50, 30, 10)
    run("DIRECT.MOVE.BODY", base="B", position=TO)
    check("control: a plain box moves to 100", at(b) == 100, at(b))
    for kind in ("pull", "offset", "chain", "both sides"):
        for op, key in (("DIRECT.MOVE.BODY", "base"), ("CAD.ASSEMBLY.PLACE", "target")):
            _, run, _, o = made(kind)
            volume = o.Shape.Volume
            result, _ = run(op, **{key: o.Name}, position=TO)
            check("%s: the result of '%s' moves to 100, same volume" % (op, kind), at(o) == 100 and near(o.Shape.Volume, volume),
                  "x=%s %s" % (at(o), told(result)[:90]))


def copies_stand_apart():
    doc, run, _, o = made("pull")
    run("DIRECT.MOVE.BODY", base=o.Name, position=TO, copy=True, count=2)
    seen = sorted(at(c) for c in doc.Objects if hasattr(c, "Shape") and c.Visibility)
    check("two copies of a pulled body stand at 100 and 200", seen == [0, 100, 200], seen)


def sources_move():
    for kind in ("pull", "both sides", "direction", "wall", "new body"):
        _, run, b, o = made(kind)
        result, _ = run("DIRECT.MOVE.BODY", base="B", position=TO)
        check("%s'%s': source and result move to 100" % ("control: " if kind == "pull" else "", kind), (at(b), at(o)) == (100, 100),
              "%s %s" % ((at(b), at(o)), told(result)[:90]))


def shared_source_is_refused():
    doc, run, b, o = made("pull")
    other = doc.addObject("Part::Mirroring", "Other")
    other.Source, other.Normal = b, X
    doc.recompute()
    result, _ = run("DIRECT.MOVE.BODY", base=o.Name, position=TO)
    check("control: neither body moved", (at(o), at(other)) == (0, -50), (at(o), at(other)))
    check("the refusal names the other body on the same source", "Other" in told(result), told(result)[:160])


def moves_again():
    doc, run, b, o = made("chain")
    name, volume = o.Name, o.Shape.Volume
    run("DIRECT.MOVE.BODY", base=name, position=TO)
    run("DIRECT.MOVE.BODY", base=name, position=TO)
    check("the same position given twice leaves it at 100", at(o) == 100, at(o))
    place = [mm(c) for c in o.Placement.multVec(V(0, 0, 0)) + V(25, 0, 0)]  # as the panel asks: with an anchor
    run("DIRECT.MOVE.BODY", base=name, position=place, anchor=[mm(0), mm(0), mm(0)], frame="World")
    check("the panel's way, 25 further", at(o) == 125, at(o))
    run("DIRECT.MOVE.BODY", base=name, rotation=Quantity(90.0, "deg"), axis="Z", relative_rotation=True)
    box = o.Shape.BoundBox
    check("a turn of 90 about Z", near(box.XLength, 30) and near(box.YLength, 46) and near(o.Shape.Volume, volume),
          (box.XLength, box.YLength, o.Shape.Volume))
    run("DOC.HISTORY.UNDO")
    run("DOC.HISTORY.UNDO")
    o = doc.getObject(name)
    check("two undos: back at 100", at(o) == 100, at(o))
    path = os.path.join(tempfile.mkdtemp(), "moved.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    o = doc.getObject(name)
    for each in doc.Objects:
        each.touch()
    doc.recompute()
    check("saved, reopened and rebuilt: still at 100, same volume", at(o) == 100 and near(o.Shape.Volume, volume), (at(o), o.Shape.Volume))


def same_values_name_the_picked_body():
    doc, run, b, o = made("pull")
    o.Label = "Picked"
    result, _ = run("DIRECT.MOVE.BODY", base=o.Name, position=[mm(0), mm(0), mm(0)])
    check("no change: the text names the body that was picked", "No change" in told(result) and "Picked" in told(result), told(result)[:200])


def an_expression_is_named():
    for what in ("plain", "pull"):
        doc, run = session()
        b = box(doc, "B", 50, 30, 10)
        b.setExpression("Placement.Base.x", "7 mm")
        doc.recompute()
        o = b if what == "plain" else run("DIRECT.PULL.PLANAR", base="B", seed=face(b.Shape, Z), distance=mm(6))[1]
        result, _ = run("DIRECT.MOVE.BODY", base=o.Name, position=TO)
        check("%s: a move the expression takes back is refused by that reason" % what,
              "driven by the formula 7 mm" in told(result) and at(o) == 7, (at(o), told(result)[:200]))


def every_kind_moves():
    """F-11-29: results of the other direct edits, in the document and in a component that was moved and turned."""
    from resized_box_check import EDITS

    def combined(doc, run, b):
        box(doc, "T", 10, 10, 200, (20, 10, -5))
        return run("DIRECT.COMBINE.SUBTRACT", base="B", tools=["T"])[1] or doc.Objects[-1]

    for kind, make in {**EDITS, "Combine": combined}.items():
        for inside in (False, True):
            label = "%s%s" % (kind, ", in a moved component" if inside else "")
            doc, run = session()
            b = box(doc, "B", 50, 30, 60)
            if kind in ("Fill Hole", "Pull on a cut box", "Fill Round"):
                b.Width = 60
                doc.recompute()
            if inside:
                part = doc.addObject("App::Part", "Part")
                part.addObject(b)
                part.Placement = Placement(V(10, 20, 30), Rotation(V(0, 0, 1), 90))
                doc.recompute()
            o = make(doc, run, b)
            if o is None or o.Shape.isNull():
                check(label + ": the edit was made", False)
                continue
            name, corner, volume = o.Name, o.Placement.Base + V(0, 0, 0), o.Shape.Volume
            low = o.Shape.BoundBox
            result, _ = run("DIRECT.MOVE.BODY", base=name, position=[mm(c) for c in corner + V(100, 0, 0)],
                            anchor=[mm(0)] * 3)
            o = doc.getObject(name)
            now = o.Shape.BoundBox
            check(label + ": moves by 100", near(now.XMin - low.XMin, 100) and near(now.YMin + 1, low.YMin + 1)
                  and near(o.Shape.Volume, volume) and "Invalid" not in o.State,
                  "%.3f %.3f %s" % (now.XMin - low.XMin, now.YMin - low.YMin, told(result)[:160]))
            result, _ = run("DIRECT.MOVE.BODY", base=name, rotation=Quantity(90.0, "deg"), axis="X", relative_rotation=True)
            turned = o.Shape.BoundBox
            check(label + ": turns by 90 about X", near(turned.YLength, now.ZLength) and near(turned.ZLength, now.YLength)
                  and near(o.Shape.Volume, volume), "%.2f %.2f %s" % (turned.YLength, turned.ZLength, told(result)[:160]))
            run("DOC.HISTORY.UNDO")
            run("DOC.HISTORY.UNDO")
            back = doc.getObject(name).Shape.BoundBox
            check(label + ": two undos bring it back", near(back.XMin + 1, low.XMin + 1) and near(back.YLength, low.YLength),
                  (back.XMin, back.YLength))
        for each in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(each)


def put(obj, x=100, angle=0):
    """What the property editor, a joint and a script do: the Placement is written, no command runs."""
    obj.Placement = Placement(V(x, 0, 0), Rotation(Z, angle)).multiply(obj.Placement)


def a_written_placement_stays():
    """F-24-7: a Placement written to the result without a command jumped back at the next rebuild."""
    from resized_box_check import EDITS

    for kind, make in EDITS.items():
        doc, run = session()
        b = box(doc, "B", 50, 30, 60)
        if kind in ("Fill Hole", "Pull on a cut box", "Fill Round"):
            b.Width = 60
            doc.recompute()
        o = make(doc, run, b)
        child = doc.addObject("Part::Mirroring", "Child")
        child.Source, child.Normal = o, X
        doc.recompute()
        name, start, volume = o.Name, at(o), o.Shape.Volume
        doc.openTransaction("Edit Placement")
        put(o)
        doc.recompute()
        doc.commitTransaction()
        for each in doc.Objects:
            each.touch()
        doc.recompute()
        check(kind + ", placement written: it stays after a rebuild", near(at(o), start + 100) and near(o.Shape.Volume, volume),
              (start, at(o)))
        check(kind + ": the body built on it follows", near(child.Shape.BoundBox.XMax - 1, -start - 101), child.Shape.BoundBox.XMax)
        doc.undo()
        doc.recompute()
        check(kind + ": one undo takes it back", near(at(doc.getObject(name)) + 1, start + 1), at(doc.getObject(name)))
        doc.redo()
        doc.recompute()
        check(kind + ": redo", near(at(doc.getObject(name)), start + 100), at(doc.getObject(name)))
        FoamApp.closeDocument(doc.Name)


def written_then_resized_and_reopened():
    doc, run, b, o = made("chain")
    name = o.Name
    put(o, 100, 90)
    doc.recompute()
    b.Length = 60
    doc.recompute()
    box_ = o.Shape.BoundBox
    check("written with a turn, then the box resized: turned, at its place, resized",
          near(box_.XLength, 30) and near(box_.YLength, 56) and near(box_.XMax, 100), (box_.XLength, box_.YLength, box_.XMax))
    path = os.path.join(tempfile.mkdtemp(), "written.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    for each in doc.Objects:
        each.touch()
    doc.recompute()
    now = doc.getObject(name).Shape.BoundBox
    check("saved, reopened and rebuilt: still there", near(now.XMax, box_.XMax) and near(now.YLength, 56), (now.XMax, now.YLength))


def what_cannot_stay_is_put_back():
    from foamcad.direct import stack

    said = []
    stack.tell_user = said.append
    try:
        doc, run, b, o = made("pull")
        other = doc.addObject("Part::Mirroring", "Other")
        other.Source, other.Normal = b, X
        doc.recompute()
        put(o)
        check("a shared original: put back at once, and said", at(o) == 0 and at(b) == 0 and "Other" in " ".join(said), (at(o), said))
        said.clear()
        doc, run, b, o = made("pull")
        b.setExpression("Placement.Base.x", "7 mm")
        doc.recompute()
        put(o)
        check("the original placed by an expression: put back, and said", at(o) == 7 and "expression" in " ".join(said), (at(o), said))
        said.clear()
        doc, run, b, o = made("pull")
        o.setExpression("Placement.Base.x", "30 mm")
        doc.recompute()
        check("an expression on the result itself is taken off, and the body named", not o.ExpressionEngine and at(o) == 0
              and b.Label in " ".join(said), (at(o), o.ExpressionEngine, said))
        said.clear()
        b.setExpression("Placement.Base.x", "30 mm")
        doc.recompute()
        check("control: on the original body it works, nothing is said", at(o) == 30 and not said, (at(o), said))
    finally:
        stack.tell_user = None


def a_mate_holds():
    """A joint on a pulled body: the solver writes its Placement."""
    from foamcad.cad import assembly_operations

    native, _utils = assembly_operations._native_joint_modules()
    doc, run = session()
    asm = doc.addObject("Assembly::AssemblyObject", "Asm")
    asm.Type = "Assembly"
    joints = asm.newObject("Assembly::JointGroup", "Joints")
    fixed, free = box(doc, "Fixed", 50, 30, 10), box(doc, "Free", 50, 30, 10, (5, 8, 40))
    asm.addObject(fixed)
    asm.addObject(free)
    pulled = run("DIRECT.PULL.PLANAR", base="Free", seed=face(free.Shape, X), distance=mm(6))[1]
    if pulled.getParentGeoFeatureGroup() is None:
        asm.addObject(pulled)
    native.GroundedJoint(joints.newObject("App::FeaturePython", "Ground"), fixed)
    joint = joints.newObject("App::FeaturePython", "Distance")
    native.Joint(joint, native.JointTypes.index("Distance"))
    joint.Distance = 5.0
    top, bottom = "Face%d" % face(fixed.Shape, Z), "Face%d" % face(pulled.Shape, -Z)
    joint.Proxy.setJointConnectors(joint, [(fixed, [top] * 2), (pulled, [bottom] * 2)])
    code = asm.solve()
    for _ in range(2):
        for each in doc.Objects:
            each.touch()
        doc.recompute()
    check("a joint of 5 on a pulled body holds after two rebuilds", code == 0 and near(pulled.Shape.BoundBox.ZMin, 15)
          and near(free.Shape.BoundBox.ZMin, 15), (code, pulled.Shape.BoundBox.ZMin, free.Shape.BoundBox.ZMin))
    free.Length = 70
    doc.recompute()
    check("the body resized: the joint still holds", near(pulled.Shape.BoundBox.ZMin, 15)
          and near(pulled.Shape.BoundBox.XLength, 76), (pulled.Shape.BoundBox.ZMin, pulled.Shape.BoundBox.XLength))


def a_parameter_drives_it():
    doc, run, b, o = made("pull")
    run("PARAM.REGISTER", name="place", value=mm(30))
    result, _ = run("PARAM.BIND.PROPERTY", parameter="place", object=o.Name, property="Placement.Base.x")
    doc.recompute()
    check("a parameter bound to its place moves it, also after a rebuild", at(o) == 30, (at(o), told(result)[:200]))
    other = doc.addObject("Part::Mirroring", "Other")
    other.Source, other.Normal = b, X
    doc.recompute()
    result = run("PARAM.SET", parameter="place", value=mm(60), rebuild=True)[0]
    check("the original shared: the parameter is refused with the reason", not result.succeeded and "Other" in told(result)
          and at(o) == 30, (at(o), told(result)[:200]))


def replaced_face():
    doc, _run = session()
    top = Part.makeBox(10, 20, 30).toNurbs()
    b, copy = doc.addObject("Part::Feature", "B"), doc.addObject("Part::Feature", "NewTop")
    b.Shape = top
    copy.Shape = top.Faces[next(i for i, f in enumerate(top.Faces) if abs(f.CenterOfMass.z - 30) < 1e-9)].copy()
    doc.recompute()
    return doc, _run, b, copy, _run("DIRECT.REPLACE_FACE.NURBS", base="B", replacement="NewTop", replacement_face=1,
                                    face=next(i for i, f in enumerate(top.Faces, 1) if abs(f.CenterOfMass.z - 30) < 1e-9),
                                    boundary_tolerance=mm(0.001))[1]


def a_replaced_face_goes_along():
    for route in ("written", "Move", "a copy"):
        doc, run, b, new, o = replaced_face()
        o = next(x for x in doc.Objects if "Replacement" in x.PropertiesList)
        said = ""
        if route == "written":
            put(o)
        else:
            said = told(run("DIRECT.MOVE.BODY", base=o.Name, position=TO, copy=route == "a copy")[0])
        doc.recompute()
        for each in doc.Objects:
            each.touch()
        doc.recompute()
        moved = [x for x in doc.Objects if "Replacement" in x.PropertiesList][-1]
        check(f"a body with a replaced face, {route}: at 100 after a rebuild, whole",
              at(moved) == 100 and near(moved.Shape.Volume, 6000) and "Invalid" not in moved.State, (at(moved), moved.State, said[:300]))
        if route == "a copy":
            check("the copy leaves the original parts alone", at(o) == 0 and at(b) == 0 and at(new) == 0 and moved is not o,
                  (at(o), at(b), at(new)))


CASES = (a_written_placement_stays, written_then_resized_and_reopened, what_cannot_stay_is_put_back, a_replaced_face_goes_along, a_mate_holds, a_parameter_drives_it, every_kind_moves, results_move, copies_stand_apart, sources_move, shared_source_is_refused, moves_again,
         same_values_name_the_picked_body, an_expression_is_named)


def main():
    for case in CASES:
        try:
            case()
        except Exception:  # noqa: BLE001
            check("%s ran without an exception" % case.__name__, False, traceback.format_exc()[-500:])
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
    print("%s: %d pass, %d fail" % (__name__, passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
