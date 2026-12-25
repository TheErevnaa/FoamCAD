# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-3-3 to F-3-7, F-3-10, F-3-11: an edit of a feature keeps its other sizes, or says what is wrong.

Every expected value is box, cylinder or cone arithmetic on a 60 x 40 x 20 block.
"""
import math
import sys
from pathlib import Path

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parent))
from b1_env import Env, V, check, circle2, close, deg, finish, line2, make_sketch, mm, vec, xy_plane, xz_plane  # noqa: E402
from foamcad.param.handlers import register_all as register_param  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402

EDITS = ("CAD.FEATURE.SET", "CAD.FEATURE.EDIT")


def block(name):
    env = Env(name)
    env.box("Block", 60, 40, 20)
    return env


def edge(obj, mid=(60, 40, 10)):
    return next(i for i, e in enumerate(obj.Shape.Edges, 1) if (e.CenterOfMass - V(*mid)).Length < 1e-5)


def sizes(obj):
    return [(round(a, 6), round(b, 6)) for _, a, b in obj.Edges]


def chamfer(name, **params):
    env = block(name)
    r = env.run("CAD.CHAMFER", quiet=True, base="Block", edges=[edge(env.doc.Block)], distance=mm(3), **params)
    return env, r, env.last(r) if r.succeeded else None


print("[1] F-3-3: the second size of a chamfer and the sizes of single edges stay")
for op in EDITS:
    for size in (4, 3):
        env, _, obj = chamfer("EditTwo", mode="two_distances", distance2=mm(8))
        env.run(op, object=obj.Name, property="Size", value=mm(size))
        check(sizes(obj) == [(size, 8)], f"{op} Size={size} on a 3 x 8 chamfer gives {size} x 8, got {sizes(obj)}")
    env, _, obj = chamfer("EditEqual")
    env.run(op, object=obj.Name, property="Size", value=mm(5))
    check(sizes(obj) == [(5, 5)], f"control: {op} Size=5 on an equal chamfer gives 5 x 5, got {sizes(obj)}")
env, _, obj = chamfer("EditOffset", mode="offset_face")
r = env.run("CAD.FEATURE.SET", object=obj.Name, property="Size", value=mm(5))
check(not r.succeeded or close(obj.OffsetFaceDistance.Value * 2, sizes(obj)[0][0], 1e-6),
      f"offset-face chamfer: record and legs agree on a square edge, got {obj.OffsetFaceDistance} and {sizes(obj)}")

print("[2] F-3-4: a corner chamfer follows its block")
for prop, value, volume in (("Height", 30, 72000), ("Length", 80, 64000), ("Width", 50, 60000), ("Height", 20, 48000)):
    env = block("EditCorner")
    corner = next(i for i, v in enumerate(env.doc.Block.Shape.Vertexes, 1) if (v.Point - V(60, 40, 20)).Length < 1e-6)
    obj = env.last(env.run("CAD.CHAMFER", base="Block", vertices=[corner], mode="vertex", distance=mm(6)))
    r = env.run("CAD.FEATURE.SET", object="Block", property=prop, value=mm(value))
    check(r.succeeded and close(obj.Shape.Volume, volume - 36, 1e-6),
          f"{'control: ' if volume == 48000 else ''}{prop} {value}: {volume - 36} mm3, got {obj.Shape.Volume:.1f}")

for prop, value, volume in (("Length", 80, 44000), ("Width", 50, 45000)):
    env = Env("EditDraft")
    env.box("Block", 60, 40, 20)
    env.box("Step", 70, 60, 10, at=(30, -10, 10))  # two faces look to +X: the lower one at 60, the step's at 30
    base = env.last(env.run("CAD.BOOLEAN.CUT", base="Block", tool="Step")).Name
    shape = env.obj(base).Shape
    side = next(i for i, f in enumerate(shape.Faces, 1) if abs(f.CenterOfMass.x - 60) < 1e-6)
    floor = next(i for i, f in enumerate(shape.Faces, 1) if abs(f.CenterOfMass.z) < 1e-6)
    r = env.run("CAD.DRAFT", base=base, faces=[side], angle=deg(5), neutral_face=floor)
    obj = env.last(r)
    first = abs(36000 - obj.Shape.Volume)
    r = env.run("CAD.FEATURE.SET", object="Block", property=prop, value=mm(value))
    got = abs(volume - obj.Shape.Volume)
    check(r.succeeded and 0.9 * first < got < 1.4 * first,
          f"drafted face, {prop} {value}: the draft still takes about {first:.0f} mm3, got {got:.0f} {r.message[:100] if not r.succeeded else ''}")

print("[3] F-3-5: a scale factor given as a whole number can become a fraction")
for factor in (2.0, 2):
    env = block("EditScale")
    obj = env.last(env.run("CAD.SCALE", target="Block", factor=factor))
    r = env.run("CAD.FEATURE.SET", object=obj.Name, property="Factor", value=0.5)
    check(r.succeeded and close(obj.Shape.Volume, 6000, 1e-6),
          f"{'control: ' if isinstance(factor, float) else ''}made with {factor!r}, set to 0.5: 6000 mm3, got {obj.Shape.Volume:.1f}")

env = block("OldScale")  # an earlier version stored 2 as an integer property
env.doc.UndoMode = 1
obj = env.last(env.run("CAD.SCALE", target="Block", factor=2))
obj.removeProperty("Factor")
obj.addProperty("App::PropertyInteger", "Factor", "Feature")
obj.Factor = 2
env.doc.recompute()
for op in EDITS:
    r = env.run(op, object=obj.Name, property="Factor", value=0.5)
    check(r.succeeded and close(obj.Shape.Volume, 6000, 1e-6), f"older file, {op}: 6000 mm3, got {obj.Shape.Volume:.1f}")
    r = env.run(op, object=obj.Name, property="Factor", value=0.25)
    check(r.succeeded and close(obj.Shape.Volume, 750, 1e-6), f"and again by its old name: 750 mm3, got {obj.Shape.Volume:.1f}")
    env.doc.undo()
    env.doc.undo()
    env.doc.recompute()
    check(obj.Factor == 2 and close(obj.Shape.Volume, 384000, 1e-6), f"undo: factor 2 again, got {obj.Factor} {obj.Shape.Volume:.1f}")

print("[3a] what reads the factor of an older file goes on reading it when it becomes a fraction")
env = block("OldFactorUsers")
env.doc.UndoMode = 1
obj = env.last(env.run("CAD.SCALE", target="Block", factor=2))
obj.removeProperty("Factor")
obj.addProperty("App::PropertyInteger", "Factor", "Parameters")
obj.Factor = 2
obj.Label = "Big one"
obj.addProperty("App::PropertyFloat", "Twice", "Test")
obj.setExpression("Twice", "Factor * 2")
env.box("Reader", 10, 10, 10, at=(200, 0, 0))
env.doc.Reader.setExpression("Length", f"{obj.Name}.Factor * 10 mm")
env.doc.Reader.setExpression("Width", "<<Big one>>.Factor * 10 mm")
sheet = env.doc.addObject("Spreadsheet::Sheet", "Sheet")
sheet.set("A1", f"={obj.Name}.Factor + 1")
sheet.set("A2", "Big one.Factor")
relation = env.doc.addObject("App::FeaturePython", "Relation")
relation.addProperty("App::PropertyString", "RelationKind")
relation.addProperty("App::PropertyString", "Master")
relation.addProperty("App::PropertyStringList", "Driven")
relation.Master, relation.Driven = f"{obj.Name}.Factor", [f"Reader.Length={obj.Name}.Factor * 10 mm"]
env.doc.recompute()


def readers():
    return (env.doc.Reader.Length.Value, env.doc.Reader.Width.Value, obj.Twice, sheet.get("A1"), sheet.get("A2"),
            relation.Master, list(relation.Driven))


was = readers()
check(was[:4] == (20, 20, 4, 3), f"control: the readers follow the factor 2, got {was}")
r = env.run("CAD.FEATURE.SET", object=obj.Name, property="Factor", value=0.5)
now = readers()
check(r.succeeded and now[:5] == (5, 5, 1, 1.5, "Big one.Factor"), f"factor 0.5: they follow, got {now} {r.message[:200]}")
check(now[5:] == (f"{obj.Name}.FactorDecimal", [f"Reader.Length={obj.Name}.FactorDecimal * 10 mm"]),
      f"a feature relation names the new property, got {now[5:]}")
env.doc.undo()
env.doc.recompute()
check(readers() == was, f"undo: all as before, got {readers()}")
env.doc.redo()
env.doc.recompute()
check(readers() == now, f"redo: 0.5 again, got {readers()}")
env = block("OldFactorBound")
register_param(env.facade)
obj = env.last(env.run("CAD.SCALE", target="Block", factor=2))
obj.removeProperty("Factor")
obj.addProperty("App::PropertyInteger", "Factor", "Parameters")
obj.Factor = 2
env.doc.recompute()
env.run("PARAM.REGISTER", name="grow", dimension="scalar", value=Quantity(2, "ratio"))
env.run("PARAM.BIND.PROPERTY", parameter="grow", object=obj.Name, property="Factor")
for value, volume in ((0.5, 6000), (0.25, 750), (2, 384000)):
    r = env.run("PARAM.SET", parameter="grow", value=Quantity(value, "ratio"))
    env.run("PARAM.REGENERATE")
    check(r.succeeded and close(obj.Shape.Volume, volume, 1e-6),
          f"a parameter drives the older factor to {value}: {volume} mm3, got {obj.Shape.Volume:.1f} {r.message[:200]}")

print("[3b] corner chamfer and draft of an older file: no records yet, they come with the first rebuild")
env = block("OldCorner")
corner = next(i for i, v in enumerate(env.doc.Block.Shape.Vertexes, 1) if (v.Point - V(60, 40, 20)).Length < 1e-6)
obj = env.last(env.run("CAD.CHAMFER", base="Block", vertices=[corner], mode="vertex", distance=mm(6)))
obj.removeProperty("CornerNames")
obj.touch()
env.doc.recompute()
check(close(obj.Shape.Volume, 47964, 1e-6), "corner chamfer: a rebuild gives the same body")
r = env.run("CAD.FEATURE.SET", object="Block", property="Height", value=mm(30))
check(r.succeeded and close(obj.Shape.Volume, 71964, 1e-6), f"and it follows the next edit, got {obj.Shape.Volume:.1f}")
env = block("OldDraft")
side = next(i for i, f in enumerate(env.doc.Block.Shape.Faces, 1) if abs(f.CenterOfMass.x - 60) < 1e-6)
floor = next(i for i, f in enumerate(env.doc.Block.Shape.Faces, 1) if abs(f.CenterOfMass.z) < 1e-6)
obj = env.last(env.run("CAD.DRAFT", base="Block", faces=[side], angle=deg(5), neutral_face=floor))
volume = obj.Shape.Volume
for prop in ("FaceNames", "FacesAlone", "DraftedFaces"):
    obj.removeProperty(prop)
obj.touch()
env.doc.recompute()
check(close(obj.Shape.Volume, volume, 1e-9) and len(obj.FaceNames) == 1, "draft: the same body, and the record is made")
r = env.run("CAD.FEATURE.SET", object="Block", property="Length", value=mm(80))
check(r.succeeded and close(obj.Shape.Volume, volume + 16000, 1e-6), f"and it follows the next edit, got {obj.Shape.Volume:.1f}")

print("[4] F-3-6: a size the chosen mode does not use is refused, not dropped")
for params in ({"distance2": mm(8)}, {"angle": deg(60)}, {"mode": "two_distances", "distance2": mm(8), "angle": deg(60)},
               {"mode": "distance_angle", "distance2": mm(8), "angle": deg(30)}, {"mode": "offset_face", "distance2": mm(8)}):
    _, r, obj = chamfer("EditIgnored", **params)
    used = r.succeeded and obj.TypeId == "Part::Chamfer" and sizes(obj) == [(3, 8)] and "angle" not in params
    names = sorted(k for k in params if k != "mode")
    check(not r.succeeded or used, f"mode {params.get('mode', 'equal')} with {names}: refused or used")
for params in ({}, {"mode": "two_distances", "distance2": mm(8)}, {"mode": "distance_angle", "angle": deg(30)}):
    check(chamfer("EditUsed", **params)[1].succeeded, f"control: mode {params.get('mode', 'equal')} with its own sizes is made")

print("[5] F-3-7: a hole that an edit moves off the body is reported")
env = block("EditHole")
env.run("CAD.HOLE", base="Block", face=env.top("Block"), diameter=mm(6), position=vec(15, 20, 20))
r = env.run("CAD.FEATURE.SET", object="Block", property="Length", value=mm(30))
check(r.succeeded and close(env.doc.Body.Shape.Volume, 24000 - math.pi * 180, 1e-6) and not r.warnings,
      "control: at length 30 the hole still cuts, without a notice")
r = env.run("CAD.FEATURE.SET", object="Block", property="Length", value=mm(10))
check(not r.succeeded or any("Hole" in str(w) for w in r.warnings),
      f"at length 10 the hole cuts nothing: refused or reported, got volume {env.doc.Body.Shape.Volume:.1f}, notices {list(r.warnings)}")

env = block("EditHole2")
env.run("CAD.HOLE", base="Block", face=env.top("Block"), diameter=mm(6), position=vec(15, 20, 20))
r = env.run("CAD.FEATURE.EDIT", object="Block", property="Length", value=mm(10))
check(not r.succeeded or any("no longer removes" in str(w) for w in r.warnings), f"the same through CAD.FEATURE.EDIT, got {list(r.warnings)}")

print("[6] F-3-10: a length typed on a pad that ends at a body")
env = Env("EditUpTo")
env.box("Lid", 60, 40, 10, at=(0, 0, 30))
make_sketch(env, "Profile", xy_plane(), [circle2(20, 20, 5)])
env.run("CAD.PAD", profile="Profile", end_condition="up_to_body", up_to_body="Lid", up_to_offset=mm(-2))
pad = env.doc.Pad
check(close(pad.Length.Value, 28, 1e-6), f"control: the pad ends 2 mm below the lid, length {pad.Length.Value:g}")
r = env.run("CAD.FEATURE.SET", object="Pad", property="Length", value=mm(10))
typed = pad.Length.Value
env.run("CAD.FEATURE.SET", object="Lid", property="Height", value=mm(12))
check(not r.succeeded or close(pad.Length.Value, typed, 1e-9),
      f"the typed length is refused or stays after the next edit of the lid: {typed:g}, then {pad.Length.Value:g}")

r = env.run("CAD.FEATURE.SET", object="Pad", property="UpToOffset", value=mm(3))
check(r.succeeded and close(pad.Length.Value, 33, 1e-6), f"UpToOffset 3: it ends 3 mm inside the lid, length {pad.Length.Value:g}")
r = env.run("CAD.FEATURE.SET", object="Pad", property="FollowBody", value=False)
r2 = env.run("CAD.FEATURE.SET", object="Pad", property="Length", value=mm(10))
env.run("CAD.FEATURE.SET", object="Lid", property="Height", value=mm(14))
check(r.succeeded and r2.succeeded and close(pad.Length.Value, 10, 1e-6), f"FollowBody false: a typed 10 mm stays, got {pad.Length.Value:g}")

check("ReadOnly" not in pad.getEditorMode("Length"), "FollowBody false: the property editor lets a length be typed")

print("[7] F-3-11: no solid without volume, no self-cutting sweep after an edit")
CONE = math.pi * 30 / 3 * (100 + 50 + 25)


def loft(name):
    env = Env(name)
    make_sketch(env, "Low", xy_plane(0), [circle2(0, 0, 10)])
    make_sketch(env, "High", xy_plane(30), [circle2(0, 0, 5)])
    return env


env = loft("LoftMade")
check(not env.run("CAD.LOFT", quiet=True, sections=["Low", "High"], closed=True).succeeded,
      "two sections, closed: refused when made")
for op in EDITS:
    env = loft("LoftEdited")
    obj = env.last(env.run("CAD.LOFT", sections=["Low", "High"]))
    check(close(obj.Shape.Volume, CONE, 1e-4), f"control: the open loft holds {CONE:.1f} mm3, got {obj.Shape.Volume:.1f}")
    refuse = {"on_failure": "refuse"} if op == "CAD.FEATURE.EDIT" else {}
    r = env.run(op, quiet=True, object=obj.Name, property="Closed", value=True, **refuse)
    check(not r.succeeded and not obj.Closed and close(obj.Shape.Volume, CONE, 1e-4),
          f"{op} Closed on two sections: refused, nothing changed, got {obj.Shape.Volume:.1f} mm3")
r = env.run("CAD.FEATURE.EDIT", object=obj.Name, property="Closed", value=True)
check(r.succeeded and obj.Shape.isNull() and any("error state" in str(w) for w in r.warnings),
      f"CAD.FEATURE.EDIT without on_failure keeps it as an error state and says so: {list(r.warnings)}")
env = Env("LoftRing")
for i in range(4):
    ring = Part.makeCircle(5, V(40, 0, 0), V(0, 1, 0))
    ring.rotate(V(), V(0, 0, 1), i * 90)
    env.doc.addObject("Part::Feature", f"Ring{i}").Shape = Part.Wire([ring])
env.doc.recompute()
r = env.run("CAD.LOFT", sections=[f"Ring{i}" for i in range(4)], closed=True)
check(r.succeeded and env.last(r).Shape.Volume > 15000, "control: a closed ring of four sections is made")


def sweep(name, radius):
    """A circle swept up 20 mm and round a quarter bend of radius 10."""
    env = Env(name)
    make_sketch(env, "Profile", xy_plane(), [circle2(0, 0, radius)])
    bend = Part.ArcOfCircle(Part.Circle(V(10, 20, 0), V(0, 0, 1), 10), math.pi / 2, math.pi)
    make_sketch(env, "Path", xz_plane(), [line2((0, 0), (0, 20)), bend])
    return env, env.run("CAD.SWEEP", quiet=True, profile="Profile", path="Path")


check(not sweep("SweepWide", 12)[1].succeeded, "control: a 12 mm circle on a bend of radius 10 is refused when made")
for factor, fits in ((2, True), (4, False)):
    env, r = sweep("SweepEdited", 3)
    obj = env.last(r)
    before = obj.Shape.Volume
    r = env.run("CAD.SKETCH.SCALE", quiet=not fits, sketch="Profile", geometry=[0], factor=factor, centre=[mm(0), mm(0)])
    volume = math.pi * 9 * factor**2 * (20 + 5 * math.pi)
    if fits:
        check(r.succeeded and close(obj.Shape.Volume, volume, 1e-3), f"control: circle edited to 6 mm: {volume:.0f} mm3")
    else:
        check(not r.succeeded and close(obj.Shape.Volume, before, 1e-6),
              f"circle edited to 12 mm: refused, nothing changed, got {obj.Shape.Volume:.1f} mm3")

print("[8] F-3-11: a PartDesign sweep that folds after an edit")
for kind, factor, fits in (("Additive", 2, True), ("Additive", 4, False), ("Subtractive", 2, True), ("Subtractive", 4, False)):
    env = Env("Pipe" + kind)
    body = env.doc.addObject("PartDesign::Body", "Body")
    if kind == "Subtractive":
        block_ = env.doc.addObject("PartDesign::AdditiveBox", "Base")
        block_.Length, block_.Width, block_.Height = 100, 100, 100
        block_.Placement.Base = V(-50, -50, -10)
        body.addObject(block_)
    make_sketch(env, "Profile", xy_plane(), [circle2(0, 0, 3)])
    bend = Part.ArcOfCircle(Part.Circle(V(10, 20, 0), V(0, 0, 1), 10), math.pi / 2, math.pi)
    make_sketch(env, "Path", xz_plane(), [line2((0, 0), (0, 20)), bend])
    body.addObjects([env.doc.Profile, env.doc.Path])
    pipe = env.doc.addObject(f"PartDesign::{kind}Pipe", "Pipe")
    body.addObject(pipe)
    pipe.Profile, pipe.Spine = env.doc.Profile, env.doc.Path
    env.doc.recompute()
    before, swept = pipe.Shape.Volume, math.pi * 9 * (20 + 5 * math.pi)
    want = lambda grown: 1e6 - swept * grown if kind == "Subtractive" else swept * grown  # noqa: E731
    check(close(before, want(1), 1e-3), f"control: {kind} pipe: {want(1):.0f} mm3, got {before:.1f}")
    r = env.run("CAD.SKETCH.SCALE", quiet=not fits, sketch="Profile", geometry=[0], factor=factor, centre=[mm(0), mm(0)])
    if fits:
        check(r.succeeded and close(pipe.Shape.Volume, want(4), 1e-3), f"control: circle edited to 6 mm: {want(4):.0f} mm3, "
              f"got {pipe.Shape.Volume:.1f}")
    else:
        check(not r.succeeded and "fold" in r.message and close(pipe.Shape.Volume, before, 1e-6),
              f"circle edited to 12 mm: refused, nothing changed, got {pipe.Shape.Volume:.1f} mm3 {r.message[:200]}")

env = block("OldFactorCount")  # an integer parameter drives it, then a fraction is typed on the feature
register_param(env.facade)
obj = env.last(env.run("CAD.SCALE", target="Block", factor=2))
obj.removeProperty("Factor")
obj.addProperty("App::PropertyInteger", "Factor", "Parameters")
obj.Factor = 2
env.run("PARAM.REGISTER", name="times", type="integer", dimension="scalar", value=3)
check(env.run("PARAM.BIND.PROPERTY", parameter="times", object=obj.Name, property="Factor").succeeded, "control: bound")
env.run("CAD.FEATURE.SET", object=obj.Name, property="Factor", value=0.5)
env.run("PARAM.SET", parameter="times", value=1)
r = env.run("PARAM.REGENERATE")
check(r.succeeded and close(obj.Shape.Volume, 48000, 1e-6), f"the integer parameter still drives it: 48000 mm3, got "
      f"{obj.Shape.Volume:.1f} {r.message[:200]}")

for name in list(FoamApp.listDocuments()):
    FoamApp.closeDocument(name)
finish("P38 FEATURE EDIT CHECK")
