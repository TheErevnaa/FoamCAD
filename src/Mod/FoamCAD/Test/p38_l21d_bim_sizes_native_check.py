# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 21d, F-9-15, F-9-17 and F-16-8: sizes of BIM elements, made and edited.

A size of nothing is refused with the smallest one in the text, and the element stays as it was; an opening fits its
wall; an edited structure stands where one made with that size would. The lines named "control" are right without the
cure. Headless; run through Distribution/run_checks.py.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from p38_l21d_scene import Scene, V, box_of, check, mm, point, run_scenes, said  # noqa: E402

import Part  # noqa: E402

NOTHING = (0, 1e-9, 1e-4)
WALL = dict(start=point(0, 0, 0), end=point(4000, 0, 0))
BEAM = dict(kind="beam", start=point(0, 0, 0), end=point(3000, 0, 0))


def block(kind):
    return dict(kind=kind, position=point(0, 0, 0))


def names_the_limit(result):
    """The text says a length above zero (a refusal that only repeats the typed value does not help)."""
    return any(float(n) > 0 and "e" not in n for n in re.findall(r"(\d[\d.e+-]*)\s*mm", said(result).replace("0.0001 mm", "")))


def outline(scene):
    base = scene.doc.addObject("Part::Feature", "Outline")
    base.Shape = Part.makePolygon([V(0, 0, 3000), V(6000, 0, 3000), V(6000, 4000, 3000), V(0, 4000, 3000), V(0, 0, 3000)])
    scene.doc.recompute()
    return base.Name


def made():
    scene = Scene()
    wall, roof = scene.made("CAD.BIM.WALL", **WALL).Name, outline(scene)
    for label, operation, params, sizes in (
            ("wall", "CAD.BIM.WALL", WALL, ("height", "thickness")),
            ("column", "CAD.BIM.STRUCTURE", block("column"), ("width", "depth", "height")),
            ("footing", "CAD.BIM.STRUCTURE", block("footing"), ("width", "depth", "height")),
            ("slab", "CAD.BIM.STRUCTURE", block("slab"), ("width", "depth", "thickness")),
            ("beam", "CAD.BIM.STRUCTURE", BEAM, ("width", "depth")),
            ("window", "CAD.BIM.OPENING", dict(kind="window", wall=wall, offset=mm(100)), ("width", "height")),
            ("stairs", "CAD.BIM.STAIRS", {}, ("length", "width", "height")),
            ("roof", "CAD.BIM.ROOF", dict(base=roof), ("run", "thickness"))):
        for size in sizes:
            wrong = []
            for value in NOTHING:
                result = scene.run(operation, **{**params, size: mm(value)})
                if result.succeeded or not names_the_limit(result):
                    wrong.append("%g: %s" % (value, said(result)[:110]))
            check("%s made with a %s of nothing: refused with the limit" % (label, size), not wrong, wrong)
    for head, end in (("control: ", 0), ("", 1e-4)):
        result = scene.run("CAD.BIM.WALL", start=point(0, 0, 0), end=point(end, 0, 0))
        check("%swall %g mm long: refused" % (head, end), not result.succeeded, said(result))
    for label, operation, params in (("wall 5 mm thick", "CAD.BIM.WALL", dict(WALL, thickness=mm(5))),
                                     ("slab 5 mm thick", "CAD.BIM.STRUCTURE", dict(block("slab"), thickness=mm(5))),
                                     ("roof", "CAD.BIM.ROOF", dict(base=roof))):
        result = scene.run(operation, **params)
        check("control: %s: made" % label, result.succeeded, said(result))


def edited():
    for label, operation, params in (
            ("wall", "CAD.BIM.WALL", WALL), ("column", "CAD.BIM.STRUCTURE", block("column")),
            ("slab", "CAD.BIM.STRUCTURE", block("slab")), ("beam", "CAD.BIM.STRUCTURE", BEAM),
            ("stairs", "CAD.BIM.STAIRS", {})):
        scene = Scene()
        for size in ("Length", "Width", "Height"):
            wrong = []
            for value in NOTHING:
                element = scene.made(operation, **params)
                was = getattr(element, size).Value
                result = scene.run("CAD.FEATURE.SET", object=element.Name, property=size, value=mm(value))
                if result.succeeded or not names_the_limit(result) or getattr(element, size).Value != was \
                        or element.Shape.isNull():
                    wrong.append("%g: %s" % (value, said(result)[:110]))
            check("%s edited to a %s of nothing: refused with the limit, stays" % (label, size), not wrong, wrong)
        element = scene.made(operation, **params)
        result = scene.run("CAD.FEATURE.SET", object=element.Name, property="Width", value=mm(2500))
        check("control: %s 2500 mm wide" % label, result.succeeded and element.Shape.isValid()
              and round(element.Shape.BoundBox.YLength) == 2500, "%s, %s" % (said(result), box_of(element.Shape)))


def stairs():
    """A flight is refused, or its solid is sound."""
    scene = Scene()
    for size, values in (("height", (0.5, 5, 50)), ("length", (0.5, 5, 50)), ("width", (0.5,))):
        for value in values:
            result = scene.run("CAD.BIM.STAIRS", **{size: mm(value)})
            shape = scene.doc.getObject(result.created[0].identifier).Shape if result.succeeded else None
            check("stairs with a %s of %g mm: refused, or sound" % (size, value), not result.succeeded
                  or not shape.isNull() and shape.isValid(), "made with an unsound solid")
    for steps, riser, tread in ((2, 176, 280), (3, 80, 187), (3, 10, 25), (17, 10, 25)):
        params = dict(steps=steps, height=mm(steps * riser), length=mm((steps - 1) * tread))
        made = scene.run("CAD.BIM.STAIRS", **params)
        shape = made.succeeded and scene.doc.getObject(made.created[0].identifier).Shape
        check("%d steps of %d on %d mm: made, sound, the thinner slab said" % (steps, riser, tread),
              shape and shape.isValid() and "slab" in said(made), said(made)[:160])
    flight = scene.made("CAD.BIM.STAIRS")
    for prop, value in (("Height", mm(200)), ("NumberOfSteps", 2)):
        result = scene.run("CAD.FEATURE.SET", object=flight.Name, property=prop, value=value)
        check("stairs edited to %s %s: refused, or sound" % (prop, getattr(value, "value", value)),
              not result.succeeded or flight.Shape.isValid(), said(result)[:160])
    flight = scene.made("CAD.BIM.STAIRS").Shape
    check("control: the usual stairs are sound", flight.isValid() and flight.Volume > 0)


def openings():
    for label, params, fits in (
            ("control: a window that fits", dict(kind="window"), True),
            ("control: a door to the very top", dict(kind="door", height=mm(3000)), True),
            ("window 5000 high", dict(kind="window", height=mm(5000)), False),
            ("window 1200 high on a sill of 2900", dict(kind="window", height=mm(1200), sill=mm(2900)), False),
            ("door 3500 high", dict(kind="door", height=mm(3500)), False)):
        scene = Scene()
        wall = scene.made("CAD.BIM.WALL", height=mm(3000), **WALL)
        result = scene.run("CAD.BIM.OPENING", wall=wall.Name, offset=mm(500), **params)
        check("%s in a wall 3000 high: %s" % (label, "made" if fits else "refused with the height of the wall"),
              result.succeeded == fits and (fits or "3000" in said(result)), said(result)[:160])
    scene = Scene()
    wall = scene.made("CAD.BIM.WALL", height=mm(3000), **WALL)
    for kind, size in (("window", 100), ("door", 50), ("door", 100)):  # as wide as the two sides of the frame
        result = scene.run("CAD.BIM.OPENING", kind=kind, wall=wall.Name, offset=mm(100), width=mm(size))
        check("a %s %d mm wide: refused with its size, or sound" % (kind, size), "%d x" % size in said(result)
              if not result.succeeded else scene.doc.getObject(result.created[0].identifier).Shape.isValid(),
              said(result)[:160])
    for label, offset, silent in (("control: beside the first", 2000, True), ("on the first", 500, False),
                                  ("half over it", 900, False)):
        scene = Scene()
        wall = scene.made("CAD.BIM.WALL", height=mm(3000), **WALL)
        scene.made("CAD.BIM.OPENING", kind="door", wall=wall.Name, offset=mm(500))
        result = scene.run("CAD.BIM.OPENING", kind="door", wall=wall.Name, offset=mm(offset))
        told = not result.succeeded or bool(result.warnings)
        check("a second door %s: %s" % (label, "made without a word" if silent else "refused or warned of"),
              told != silent, said(result)[:160])
    for label, on_wall, size, value in (
            ("control: the window made 1000 high", False, "Height", 1000), ("the window made 5000 high", False, "Height", 5000),
            ("the window made 9000 wide", False, "Width", 9000), ("the wall made 1500 high", True, "Height", 1500)):
        scene = Scene()
        wall = scene.made("CAD.BIM.WALL", height=mm(3000), **WALL)
        window = scene.made("CAD.BIM.OPENING", kind="window", wall=wall.Name, offset=mm(500))
        result = scene.run("CAD.FEATURE.SET", object=(wall if on_wall else window).Name, property=size, value=mm(value))
        told = not result.succeeded or bool(result.warnings)
        check("%s: %s" % (label, "without a word" if value == 1000 else "refused or warned of"), told == (value != 1000),
              said(result)[:160])


def same_as_made_anew():
    """The edit form's sizes and those of the tool that made the element give the same block in the same place."""
    for label, params, prop, key, value in (
            ("control: footing 1200 high", block("footing"), "Height", "height", 1200),
            ("control: column 4000 high", block("column"), "Height", "height", 4000),
            ("column 250 high", block("column"), "Height", "height", 250),
            ("column 4000 wide", dict(block("column"), depth=mm(300)), "Length", "width", 4000),
            ("slab 300 thick", block("slab"), "Height", "thickness", 300),
            ("beam 500 deep", BEAM, "Height", "depth", 500)):
        scene = Scene()
        element = scene.made("CAD.BIM.STRUCTURE", **params)
        result = scene.run("CAD.FEATURE.SET", object=element.Name, property=prop, value=mm(value))
        anew = scene.made("CAD.BIM.STRUCTURE", **{**params, key: mm(value)})
        check("%s: as made with that size" % label, result.succeeded and box_of(element.Shape) == box_of(anew.Shape),
              "%s, edited %s, made %s" % (said(result)[:80], box_of(element.Shape), box_of(anew.Shape)))


raise SystemExit(run_scenes("P38 L21D BIM SIZES", (made, edited, stairs, openings, same_as_made_anew)))
