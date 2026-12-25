# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-3-8, F-3-9: the rollback bar puts the display back, and features of a Body with a base solid can be reordered.

Block 60 x 40 x 20 with a 5 mm fillet and a 4 mm chamfer: 48000 - (25 - 25 pi / 4) * 20 - 160 = 47732.7 mm3.
"""
import math
import os
import sys
import tempfile
from pathlib import Path

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm, vec  # noqa: E402

from foamcad.cad import history  # noqa: E402

WANT = 48000 - (25 - math.pi * 25 / 4) * 20 - 160


def edge(obj, mid):
    return next(i for i, e in enumerate(obj.Shape.Edges, 1) if (e.CenterOfMass - V(*mid)).Length < 1e-5)


def chain(name):
    env = Env(name)
    env.box("Block", 60, 40, 20)
    env.run("CAD.FILLET", base="Block", edges=[edge(env.doc.Block, (60, 40, 10))], radius=mm(5))
    env.run("CAD.CHAMFER", base="Fillet", edges=[edge(env.doc.Fillet, (0, 0, 10))], distance=mm(4))
    return env


def bar(env, to=None, **params):
    params = {"to": to, **params} if to else {"roll_forward": True}
    check(env.run("CAD.HISTORY.ROLLBACK", **params).succeeded, f"the bar moves: {params}")


def seen(doc):
    return sorted(o.Name for o in doc.Objects if o.isDerivedFrom("Part::Feature") and o.Visibility and o.Shape.Volume > 0)


def reopened(env):
    """The document saved, closed and opened as a new session would find it."""
    path = os.path.join(tempfile.mkdtemp(), "saved.FCStd")
    env.doc.saveAs(path)
    FoamApp.closeDocument(env.doc.Name)
    env.doc = FoamApp.openDocument(path)
    env.facade._document = env.doc
    return env


def only_last(env, label):
    check(seen(env.doc) == ["Chamfer"], f"{label}: only the finished body is shown, got {seen(env.doc)}")


print("[1] the bar after a feature, then to the end")
env = chain("HistAfter")
only_last(env, "control, before the bar")
bar(env, "Block")
check(seen(env.doc) == ["Block"], f"control: at the bar the Block is shown, got {seen(env.doc)}")
bar(env)
only_last(env, "after roll forward")

print("[2] the bar moved on in two steps")
env = chain("HistTwoSteps")
bar(env, "Block")
bar(env, "Fillet")
check(seen(env.doc) == ["Fillet"], f"at the second bar only the Fillet is shown, got {seen(env.doc)}")
bar(env)
only_last(env, "after roll forward")

print("[3] in a component: volume, assembly mass, and after save and reopen")
for roll in (False, True):
    env = chain(f"HistComponent{int(roll)}")
    word = "after the bar" if roll else "control"
    env.run("CAD.COMPONENT.CREATE", objects=["Chamfer"], label="Comp")
    env.run("CAD.ASSEMBLY.CREATE", name="Asm")
    env.run("CAD.ASSEMBLY.INSERT", assembly="Asm", source="Component")
    if roll:
        bar(env, "Block")
        bar(env)
    volume = Part.getShape(env.doc.Component).Volume
    check(close(volume, WANT, 1e-5), f"{word}: the component holds {WANT:.1f} mm3, got {volume:.1f}")
    r = env.run("CAD.ASSEMBLY.MASS", assembly="Asm", density="1000 kg/m^3")
    mass = [a.payload["total_volume_mm3"] for a in r.artifacts if a.kind == "assembly_mass"]
    check(mass and close(mass[0], WANT, 1e-5), f"{word}: the assembly weighs {WANT:.1f} mm3, got {mass}")
    env = reopened(env)
    volume = Part.getShape(env.doc.Component).Volume
    check(close(volume, WANT, 1e-5), f"{word}, saved and reopened: the component holds {WANT:.1f} mm3, got {volume:.1f}")
    FoamApp.closeDocument(env.doc.Name)

print("[4] the bar before a feature: same session, after reopening, and with two documents")
env = chain("HistBefore")
bar(env, "Fillet", position="before")
bar(env)
only_last(env, "control, same session")
env = chain("HistBeforeSaved")
bar(env, "Fillet", position="before")
env = reopened(env)
bar(env)
only_last(env, "saved and reopened at the bar")
env = chain("HistSuppressSaved")
env.run("CAD.FEATURE.SUPPRESS", object="Fillet")
env = reopened(env)
env.run("CAD.FEATURE.SUPPRESS", object="Fillet", suppressed=False)
only_last(env, "suppressed, saved, reopened, unsuppressed")
one, two = chain("HistDocOne"), chain("HistDocTwo")
for env in (one, two):
    bar(env, "Fillet", position="before")
for env, label in ((one, "first document"), (two, "second document with the same names")):
    bar(env)
    only_last(env, label)

print("[4b] what the user shows stays, undo, and files of older versions")
env = chain("HistShown")
env.doc.Block.Visibility = True
bar(env, "Block")
bar(env)
check(seen(env.doc) == ["Block", "Chamfer"], f"a base the user had shown stays shown, got {seen(env.doc)}")
env = chain("HistUndo")
bar(env, "Block")
env.doc.undo()
only_last(env, "undo of the bar")
env.doc.redo()
check(seen(env.doc) == ["Block"], f"redo of the bar shows the Block, got {seen(env.doc)}")
bar(env)
only_last(env, "roll forward after redo")
env = chain("HistNested")
env.run("CAD.FEATURE.SUPPRESS", object="Chamfer")
env.run("CAD.FEATURE.SUPPRESS", object="Fillet")
check(seen(env.doc) == ["Block"], f"both suppressed: the Block is shown, got {seen(env.doc)}")
env.run("CAD.FEATURE.SUPPRESS", object="Fillet", suppressed=False)
check(seen(env.doc) == ["Fillet"], f"the fillet restored: only it is shown, got {seen(env.doc)}")
env.run("CAD.FEATURE.SUPPRESS", object="Chamfer", suppressed=False)
only_last(env, "both restored")
check(not history.left_shown(env.doc), "nothing to ask about in a sound document")
env = chain("HistOld")
bar(env, "Block")
env.doc.Block.FoamRevealed = False  # an older version kept no record
env = reopened(env)
check(not history.left_shown(env.doc), "saved at the bar by an older version: only the Block is shown, nothing to ask")
r = env.run("CAD.HISTORY.ROLLBACK", roll_forward=True)
check(seen(env.doc) == ["Block", "Chamfer"] and any("is shown together with" in str(w) for w in r.warnings),
      f"then rolled forward: the Block is named and not hidden, got {seen(env.doc)} {list(r.warnings)}")
env = reopened(env)
found = [(base.Name, [o.Name for o in over]) for base, over in history.left_shown(env.doc)]
check(found == [("Block", ["Chamfer"])], f"an older file with the Block left visible is asked about, got {found}")
env = chain("HistPlain")
env.doc.Block.Visibility = True
check(not history.left_shown(env.doc), "a base shown in a model that never had a bar is not asked about")

env = chain("HistCutter")
r = env.run("CAD.HOLE", base="Chamfer", diameter=mm(4), position=(mm(20), mm(20), mm(0)), name="Drill")
cutters = [o.Name for o in env.doc.Objects if o.Name.startswith("HoleTool")]
check(r.succeeded and cutters, f"fixture: a hole with a cutter of its own, got {[o.Name for o in env.doc.Objects]}")
env.run("CAD.FEATURE.SUPPRESS", object="Drill")
check(seen(env.doc) == ["Chamfer"], f"the hole suppressed: the body before it is shown, not its cutter, got {seen(env.doc)}")
env.run("CAD.FEATURE.SUPPRESS", object="Drill", suppressed=False)
check(seen(env.doc) == ["Drill"], f"the hole back: only it is shown, got {seen(env.doc)}")

print("[5] reorder in a Body")


def body_of(start, name):
    """A 60 x 40 x 20 body from a loose box or a Pad, with a 6 mm through hole."""
    env = Env(name)
    if start == "box":
        env.box("Block", 60, 40, 20)
        base = "Block"
    else:
        sketch = env.doc.addObject("Sketcher::SketchObject", "Profile")
        pts = [V(0, 0, 0), V(60, 0, 0), V(60, 40, 0), V(0, 40, 0)]
        sketch.addGeometry([Part.LineSegment(pts[i], pts[(i + 1) % 4]) for i in range(4)], False)
        env.doc.recompute()
        env.run("CAD.PAD", profile="Profile", length=mm(20))
        base = "Body"
    env.run("CAD.HOLE", base=base, face=env.top(base), diameter=mm(6), position=vec(10, 10, 20))
    return env, env.doc.Body


def order(body):
    return [o.Name for o in body.Group if not o.TypeId.startswith("Sketcher")]


for start in ("pad", "box"):
    env, body = body_of(start, f"Reorder{start}Hole")
    env.run("CAD.HOLE", base="Body", face=env.top("Body"), diameter=mm(8), position=vec(40, 20, 20))
    volume = body.Shape.Volume
    r = env.run("CAD.FEATURE.REORDER", feature="Hole001", direction="earlier")
    check(r.succeeded and order(body)[-2:] == ["Hole001", "Hole"] and close(body.Shape.Volume, volume, 1e-9),
          f"{'control: ' if start == 'pad' else ''}{start} body: the second hole moves before the first, got {order(body)}")
    for feature, direction in ((order(body)[0], "later"), (order(body)[1], "earlier")):
        r = env.run("CAD.FEATURE.REORDER", quiet=True, feature=feature, direction=direction)
        check(not r.succeeded and close(body.Shape.Volume, volume, 1e-9),
              f"control: {start} body: {feature} does not move {direction}, the body starts with its first solid")

    env, body = body_of(start, f"Reorder{start}Fillet")
    env.run("CAD.FILLET", base="Body", edges=[edge(body, (60, 40, 10))], radius=mm(5))
    volume = body.Shape.Volume
    for direction, last in (("earlier", "Hole"), ("later", "Fillet")):
        r = env.run("CAD.FEATURE.REORDER", feature="Fillet", direction=direction)
        check(r.succeeded and order(body)[-1] == last and close(body.Shape.Volume, volume, 1e-9),
              f"{start} body: the corner fillet moves {direction} and keeps its edge ({volume:.2f} mm3), "
              f"got {order(body)} {body.Shape.Volume:.2f}")

    env, body = body_of(start, f"Reorder{start}Rim")
    rim = next(i for i, e in enumerate(body.Shape.Edges, 1)
               if type(e.Curve).__name__ == "Circle" and e.CenterOfMass.z > 19)
    env.run("CAD.FILLET", base="Body", edges=[rim], radius=mm(1))
    volume = body.Shape.Volume
    r = env.run("CAD.FEATURE.REORDER", quiet=True, feature="Fillet", direction="earlier")
    check(not r.succeeded and order(body)[-1] == "Fillet" and close(body.Shape.Volume, volume, 1e-9),
          f"control: {start} body: a fillet on the hole's rim does not move before the hole")

finish("P38 HISTORY RESTORE CHECK")
