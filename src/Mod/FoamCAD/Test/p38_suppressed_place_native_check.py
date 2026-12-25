# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless check: a suppressed PartDesign feature keeps its placement (F-12-27); copies of suppressed features (F-12-30).

Run with FoamCADCmd. Prints [PASS]/[FAIL] per row; rows marked "control" are right without the PLAN-038 cure.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from p38_world import World, at, check, close_all, is_main, mm, rounded, run, watchdog  # noqa: E402

import FoamApp  # noqa: E402

BOX = 4000.0
WHOLE = round(BOX + math.pi * 9 * 8, 1)  # a cylinder of radius 3 and height 8 on top of the box
TURNED = FoamApp.Placement(FoamApp.Vector(10, 10, 10), FoamApp.Rotation(FoamApp.Vector(0, 0, 1), 30))


def boss(kind="AdditiveCylinder", place=TURNED, moved=False):
    """A box 20 x 20 x 10 with a cylinder on it."""
    w = World()
    body = w.doc.addObject("PartDesign::Body", "Body")
    box = body.newObject("PartDesign::AdditiveBox", "Box")
    box.Length, box.Width, box.Height = 20, 20, 10
    cylinder = body.newObject("PartDesign::" + kind, "Boss")
    cylinder.Radius, cylinder.Height = 3, 8
    cylinder.Placement = place
    if moved:
        part = w.doc.addObject("App::Part", "Part")
        part.addObject(body)
        part.Placement = FoamApp.Placement(FoamApp.Vector(100, 0, 0), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), 90))
        body.Placement = FoamApp.Placement(FoamApp.Vector(0, 50, 0), FoamApp.Rotation())
    w.doc.recompute()
    return w


def state(w, name="Boss"):
    """Volume of the body, place and angle of the boss."""
    boss = w.doc.getObject(name)
    return (round(w.doc.getObject("Body").Shape.Volume, 1), rounded(boss.Placement.Base),
            round(math.degrees(boss.Placement.Rotation.Angle), 3))


RIGHT = (WHOLE, (10.0, 10.0, 10.0), 30.0)


def suppress(w, on=True, name="Boss"):
    return w.do("CAD.FEATURE.SUPPRESS", object=name, suppressed=on)


def saved_and_reopened():
    """suppressed, saved, reopened, unsuppressed"""
    w = boss()
    check("control: the boss", state(w), RIGHT)
    suppress(w)
    check("control: suppressed", state(w)[0], BOX)
    suppress(w, False)
    check("control: unsuppressed at once", state(w), RIGHT)
    suppress(w)
    w = w.reopen()
    check("control: reopened, still suppressed", state(w)[0], BOX)
    w.doc.getObject("Boss").touch()
    w.doc.recompute()
    result = suppress(w, False)
    check("reopened, unsuppressed", state(w), RIGHT)
    check("reopened, unsuppressed: no warning", [m for m in result.warnings if "place" in m], [])
    w.doc.undo()
    check("control: Undo", state(w)[0], BOX)
    w.doc.redo()
    check("Redo", state(w), RIGHT)
    w = w.reopen()
    check("saved and reopened again", state(w), RIGHT)


def undo_across():
    """the undo and redo of the suppression itself, and setting it twice"""
    w = boss()
    suppress(w)
    w.doc.undo()
    check("control: Undo of the suppression", state(w), RIGHT)
    w.doc.redo()
    check("control: Redo of the suppression", state(w)[0], BOX)
    suppress(w, False)
    check("unsuppressed after Undo and Redo", state(w), RIGHT)
    feature = w.doc.getObject("Boss")
    feature.Suppressed = False
    w.doc.recompute()
    check("switched on twice", state(w), RIGHT)
    feature.Suppressed = True
    w.doc.recompute()
    feature.Suppressed = True
    w.doc.recompute()
    feature.Suppressed = False
    w.doc.recompute()
    check("switched off twice, then on", state(w), RIGHT)


def undo_undo():
    """Undo and Redo over both steps, then unsuppress; no file is saved"""
    for kind, whole in (("AdditiveCylinder", WHOLE), ("SubtractiveCylinder", round(BOX - math.pi * 9 * 8, 1))):
        place = TURNED if kind == "AdditiveCylinder" else FoamApp.Placement(FoamApp.Vector(10, 10, 2), TURNED.Rotation)
        w = boss(kind, place)
        right = state(w)
        check("control: %s" % kind, right[0], whole)
        suppress(w)
        suppress(w, False)
        for step in ("undo", "undo", "redo", "redo", "undo"):
            getattr(w.doc, step)()
        check("control: %s, suppressed again by Undo" % kind, state(w)[0], BOX)
        suppress(w, False)
        check("%s: unsuppressed after Undo, Undo, Redo, Redo, Undo" % kind, state(w), right)
        close_all()


def copied():
    """a copy of the body, in the same document and in another"""
    w = boss()
    suppress(w)
    for label, doc in (("same document", w.doc), ("another document", FoamApp.newDocument("Other"))):
        before = {o.Name for o in doc.Objects}
        doc.copyObject([w.doc.getObject("Body")], True)
        doc.recompute()
        new = [o for o in doc.Objects if o.Name not in before]
        copy = next(o for o in new if o.TypeId == "PartDesign::AdditiveCylinder")
        body = next(o for o in new if o.TypeId == "PartDesign::Body")
        copy.Suppressed = False
        doc.recompute()
        check("copy, %s" % label, (round(body.Shape.Volume, 1), rounded(copy.Placement.Base)), RIGHT[:2])
    check("control: the original stays suppressed", state(w)[0], BOX)


def dependents():
    """a feature that builds on the suppressed one, and a body in a moved part"""
    w = boss()
    body = w.doc.getObject("Body")
    hole = body.newObject("PartDesign::SubtractiveCylinder", "Hole")
    hole.Radius, hole.Height = 2, 10
    hole.Placement = FoamApp.Placement(FoamApp.Vector(4, 4, 0), FoamApp.Rotation())
    w.doc.recompute()
    whole = round(WHOLE - math.pi * 4 * 10, 1)
    check("control: with a hole after it", (state(w)[0], state(w, "Hole")[1]), (whole, (4.0, 4.0, 0.0)))
    suppress(w)
    w = w.reopen()
    check("control: the hole stays", state(w, "Hole")[:2], (round(BOX - math.pi * 40, 1), (4.0, 4.0, 0.0)))
    suppress(w, name="Hole")
    w = w.reopen()
    suppress(w, False)
    suppress(w, False, "Hole")
    check("both back after two files", (state(w), state(w, "Hole")[1]), ((whole,) + RIGHT[1:], (4.0, 4.0, 0.0)))
    close_all()
    w = boss(moved=True)
    centre = rounded(w.doc.getObject("Part").getSubObject("Body.").BoundBox.Center)
    suppress(w)
    w = w.reopen()
    suppress(w, False)
    check("in a moved part", (state(w), rounded(w.doc.getObject("Part").getSubObject("Body.").BoundBox.Center)),
          (RIGHT, centre))


def attached_and_sketched():
    """the features that find their place by themselves"""
    w = boss()
    cylinder = w.doc.getObject("Boss")
    cylinder.AttachmentSupport = [(w.doc.getObject("Box"), "Face6")]
    cylinder.MapMode = "FlatFace"
    cylinder.AttachmentOffset = FoamApp.Placement(FoamApp.Vector(12, 8, 0), FoamApp.Rotation())
    w.doc.recompute()
    right = state(w)
    suppress(w)
    w = w.reopen()
    suppress(w, False)
    check("control: an attached cylinder", state(w), right)
    close_all()

    w = boss()
    fillet = w.doc.getObject("Body").newObject("PartDesign::Fillet", "Round")
    fillet.Base = (w.doc.getObject("Boss"), ["Edge1"])
    fillet.Radius = 0.5
    w.doc.recompute()
    right = state(w), state(w, "Round")[1:]
    suppress(w, name="Round")
    w = w.reopen()
    suppress(w, False, "Round")
    check("control: a fillet", (state(w), state(w, "Round")[1:]), right)


def part_level_copy():
    """a copy of a suppressed Part feature, in the same document and in another"""
    def cut():
        w = World()
        w.box("A", 30, 20, 20)
        w.box("T", 10, 5, 5)
        result = w.doc.addObject("Part::Cut", "R")
        result.Base, result.Tool = w.doc.getObject("A"), w.doc.getObject("T")
        w.doc.recompute()
        suppress(w, name="R")
        return w

    w = cut()
    copy = w.doc.copyObject(w.doc.getObject("R"), False)
    w.do("CAD.FEATURE.SUPPRESS", object=copy.Name, suppressed=False)
    check("the copy alone, the original stays suppressed",
          (round(copy.Shape.Volume, 1), w.doc.getObject("R").Shape.isNull()), (11750.0, True))
    w.do("CAD.FEATURE.SUPPRESS", object="R", suppressed=False)
    check("control: then the original", round(w.doc.getObject("R").Shape.Volume, 1), 11750.0)
    close_all()

    w = cut()
    copy = w.doc.copyObject(w.doc.getObject("R"), False)
    w.doc.removeObject("R")
    w.do("CAD.FEATURE.SUPPRESS", object=copy.Name, suppressed=False)
    check("the copy, its original deleted", round(copy.Shape.Volume, 1), 11750.0)
    close_all()

    for label, others in (("without its inputs", ()), ("beside other parts of the same names", ("A", "T"))):
        w = cut()
        other = World("Other")
        for name in others:
            other.box(name + "0")
            other.box(name)
        other.doc.copyObject(w.doc.getObject("R"), True)
        result = other.do("CAD.FEATURE.SUPPRESS", refused_ok=True, object="R", suppressed=False)
        check("in another document %s: refused, and says why" % label,
              (result.succeeded, "does not have the features it is made from (A, T)" in str(result.message)), (False, True))
        w.do("CAD.FEATURE.SUPPRESS", object="R", suppressed=False)
        check("control: the original", round(w.doc.getObject("R").Shape.Volume, 1), 11750.0)
        close_all()


def older_file():
    """a file that was saved without the placement"""
    w = boss()
    suppress(w)
    feature = w.doc.getObject("Boss")
    if hasattr(feature, "SuppressedPlacement"):
        feature.SuppressedPlacement = []
    w = w.reopen()
    check("control: opening changes nothing", state(w)[0], BOX)
    w = w.reopen()  # saved again by this version: still unknown
    result = suppress(w, False)
    check("unsuppressed: at the origin", state(w)[1:], ((0.0, 0.0, 0.0), 0.0))
    check("unsuppressed: says that the place is lost", [m for m in result.warnings if "place" in m],
          ["This file was saved without the place of Boss while it was suppressed. It now stands at the origin of Body; "
           "set its placement again."])
    w.doc.undo()
    check("control: Undo", state(w)[0], BOX)


def evaluated_copy():
    """a part whose configuration suppresses its head, evaluated for an assembly"""
    from foamcad.agent import persistence  # noqa: PLC0415
    from foamcad.revision.persistence import save_to_document  # noqa: PLC0415

    folder = tempfile.mkdtemp(prefix="p38_")
    part = World("Bolt")
    body = part.doc.addObject("PartDesign::Body", "Body")
    shank = body.newObject("PartDesign::AdditiveCylinder", "Shank")
    shank.Radius, shank.Height = 3, 20
    head = body.newObject("PartDesign::AdditiveCylinder", "Head")
    head.Radius, head.Height = 5, 4
    head.Placement = FoamApp.Placement(FoamApp.Vector(0, 0, 0), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), 180))
    part.doc.recompute()
    both, bare = round(body.Shape.Volume, 1), round(math.pi * 9 * 20, 1)
    part.do("PARAM.REGISTER", name="Length", value=mm(20), minimum=mm(1))
    part.do("PARAM.BIND.PROPERTY", parameter="length", object="Shank", property="Height")
    part.do("PARAM.CONFIG.ADD", name="M6", values={"length": mm(20)})
    part.do("PARAM.CONFIG.ADD", name="NH", values={"length": mm(20)}, suppressed=["Head"])
    part.do("PARAM.CONFIG.ACTIVATE", name="NH")
    save_to_document(part.doc, part.facade._regions)
    persistence.save_to_document(part.facade)
    part.doc.saveAs(os.path.join(folder, "bolt.FCStd"))
    check("control: without its head", round(body.Shape.Volume, 1), bare)

    w = World("Asm")
    w.doc.saveAs(os.path.join(folder, "asm.FCStd"))
    w.asm = w.new_assembly("Asm")
    w.do("CAD.ASSEMBLY.INSERT", assembly=w.asm, source="Body", source_document=part.doc.Name, name="B1", position=at(0, 0, 0))
    w.do("CAD.ASSEMBLY.OCCURRENCE.CONFIGURE", assembly=w.asm, target="B1", configuration="M6")
    check("an occurrence with the head", round(w.doc.getObject("B1").Shape.Volume, 1), both)
    part.do("PARAM.CONFIG.ACTIVATE", name="M6")
    check("control: the part with its head", round(body.Shape.Volume, 1), both)


if is_main(__name__, globals().get("__spec__")):
    watchdog()
    raise SystemExit(run(saved_and_reopened, undo_across, undo_undo, copied, dependents, attached_and_sketched, part_level_copy,
                         older_file, evaluated_copy))
