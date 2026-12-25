# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless check: a pattern without its hole, link arrays and undo/redo (F-3-1, F-7-9, F-16-2).

Run with FoamCADCmd. Prints [PASS]/[FAIL] per row; rows marked "control" are right without the PLAN-038 cure.
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from p38_world import World, at, check, close_all, is_main, mm, rounded, run, watchdog  # noqa: E402

import math  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

BLOCK, HOLE = 48000.0, math.pi * 9 * 20


def block():
    w = World()
    w.box("Block", 60, 40, 20)
    w.do("CAD.HOLE", base="Block", face="Face6", diameter=mm(6), position=at(10, 10, 20))
    w.body = next(o for o in w.doc.Objects if o.TypeId == "PartDesign::Body")
    w.hole = next(o.Name for o in w.body.Group if o.TypeId == "PartDesign::Hole")
    return w


def volume(w):
    return round(w.body.Shape.Volume, 1)


def holes(count, whole=BLOCK):
    return round(whole - count * HOLE, 1)


def suppress(w, name, on=True):
    return w.do("CAD.FEATURE.SUPPRESS", object=name, suppressed=on)


def native(w, kind, name, originals):
    pattern = w.doc.addObject("PartDesign::" + kind, name)
    w.body.addObject(pattern)
    if originals:
        pattern.Originals = [w.doc.getObject(o) for o in originals]
    if kind == "LinearPattern":
        pattern.Direction = (next(o for o in w.body.Origin.OriginFeatures if o.Role == "X_Axis"), [""])
        pattern.Length, pattern.Occurrences = 36, 4
    if kind == "Mirrored":
        middle = w.doc.addObject("PartDesign::Plane", "Middle")
        w.body.addObject(middle)
        middle.AttachmentSupport = [(next(o for o in w.body.Origin.OriginFeatures if o.Role == "XZ_Plane"), "")]
        middle.MapMode = "FlatFace"
        middle.AttachmentOffset = FoamApp.Placement(FoamApp.Vector(0, 0, -20), FoamApp.Rotation())
        pattern.MirrorPlane = (middle, [""])
    return pattern


def linear(w):
    w.do("CAD.PATTERN.LINEAR", base=w.hole, count=4, spacing=mm(12), axis="X")
    return 4


def circular(w):
    w.do("CAD.PATTERN.CIRCULAR", base=w.hole, count=2, axis="Z", centre=at(30, 20, 0))
    return 2


def mirror(w):
    w.body.Tip = native(w, "Mirrored", "Mirror", [w.hole])
    w.doc.recompute()
    return 2


def multi(w):
    parts = [native(w, "LinearPattern", "Row", ()), native(w, "Mirrored", "Other", ())]
    pattern = native(w, "MultiTransform", "Multi", [w.hole])
    pattern.Transformations = parts
    w.body.Tip = pattern
    w.doc.recompute()
    return 8


def suppressed_hole():
    """F-3-1: a pattern whose hole is suppressed has no holes"""
    for make in (linear, circular, mirror, multi):
        name = make.__name__
        w = block()
        count = make(w)
        check("control: %s" % name, volume(w), holes(count))
        result = suppress(w, w.hole)
        check("%s: hole suppressed" % name, volume(w), BLOCK)
        if make is linear:
            check("linear: the message says so", "nothing left to repeat" in " ".join(result.warnings), True)
            w.doc.undo()
            w.doc.recompute()
            check("control: linear: undo", volume(w), holes(count))
            w.doc.redo()
            w.doc.recompute()
            check("linear: redo", volume(w), BLOCK)
        w.edit("Block", Height=30)
        check("%s: block made higher meanwhile" % name, volume(w), 72000.0)
        w.edit("Block", Height=20)
        suppress(w, w.hole, False)
        check("control: %s: hole back" % name, volume(w), holes(count))
        close_all()

    w = block()
    linear(w)
    w.edit(w.hole, Suppressed=True)
    check("the property set in the property editor", volume(w), BLOCK)
    w = w.reopen()
    check("saved and reopened", round(next(o for o in w.doc.Objects if o.TypeId == "PartDesign::Body").Shape.Volume, 1),
          BLOCK)
    close_all()

    w = block()
    linear(w)
    w.do("PARAM.REGISTER", name="p", value=mm(5))
    w.do("PARAM.CONFIG.ADD", name="Full")
    w.do("PARAM.CONFIG.ADD", name="Plain", suppressed=[w.hole])
    w.do("PARAM.CONFIG.ACTIVATE", name="Plain")
    check("a configuration without the hole", volume(w), BLOCK)
    w.do("PARAM.CONFIG.ACTIVATE", name="Full")
    check("control: the configuration with it", volume(w), holes(4))


def old_shape_saved(make=None):
    """A block with a pattern whose hole is suppressed, saved with the shape 1.1.6 left in it, and opened."""
    w = block()
    count = (make or linear)(w)
    pattern = next(o for o in reversed(w.body.Group) if getattr(o, "Originals", None))
    old, old_body = pattern.Shape.copy(), w.body.Shape.copy()
    suppress(w, w.hole)
    pattern.Shape, w.body.Shape = old, old_body
    for obj in w.doc.Objects:
        obj.purgeTouched()
    name = pattern.Name
    w = w.reopen()
    w.body = next(o for o in w.doc.Objects if o.TypeId == "PartDesign::Body")
    w.pattern, w.count = name, count
    return w


def old_shape_named():
    """F-3-1: a file of 1.1.6 with a pattern whose hole is suppressed: named, nothing changes by itself"""
    from foamcad.cad import history  # noqa: PLC0415

    outdated = getattr(history, "outdated_patterns", lambda _doc: "no such function")
    for make in (linear, circular, mirror, multi):
        w = old_shape_saved(make)
        check("%s: named at opening" % make.__name__, outdated(w.doc), [w.pattern])
        check("control: %s: nothing changed" % make.__name__,
              (volume(w), [o.Name for o in w.doc.Objects if "Touched" in o.State]), (holes(w.count), []))
        w.doc.getObject(w.pattern).enforceRecompute()
        w.doc.recompute()
        check("%s: marked and recomputed" % make.__name__, (volume(w), outdated(w.doc)), (BLOCK, []))
        close_all()
    for label, off in (("the hole on", False), ("the hole suppressed by this version", True)):
        w = block()
        linear(w)
        if off:
            suppress(w, w.hole)
        w = w.reopen()
        check("%s: not named" % label, outdated(w.doc), [])
        close_all()


def path_edge():
    """F-7-9: a link array along one edge of a path"""
    w = World()
    w.box("S", 5, 5, 5)
    rail = w.doc.addObject("Part::Feature", "Rail")
    rail.Shape = Part.makePolygon([FoamApp.Vector(0, 0, 0), FoamApp.Vector(100, 0, 0), FoamApp.Vector(100, 60, 0)])
    w.doc.recompute()
    for reference, ends in (("Rail", ((0, 0, 0), (100, 60, 0))), ("Rail.Edge1", ((0, 0, 0), (100, 0, 0))),
                            ("Rail.Edge2", ((100, 0, 0), (100, 60, 0)))):
        result = w.do("CAD.PATTERN.LINK_PATH", base="S", count=3, reference=reference)
        array = w.doc.getObject(result.created[0].identifier) if result.succeeded else None
        places = [rounded(p.Base) for p in array.PlacementList] if array else []
        check(("control: " if reference == "Rail" else "") + "along %s: first and last" % reference,
              tuple(places[::2]), tuple(tuple(float(v) for v in end) for end in ends))


def elements(array):
    return [(rounded(e.Placement.Base), round(math.degrees(e.Placement.Rotation.Angle), 1), bool(e.Visibility))
            for e in array.ElementList]


def array_world(operation, **params):
    w = World()
    w.box("Box", 20, 20, 20)
    line = w.doc.addObject("Part::Line", "Rail")
    line.X2, line.Y2, line.Z2 = 90, 0, 0
    points = []
    for i, x in enumerate((0, 40, 80)):
        points.append(w.doc.addObject("Part::Vertex", "V%d" % i))
        points[-1].X = x
    w.doc.addObject("Part::Compound", "Points").Links = points
    w.doc.recompute()
    w.do("CAD.PATTERN." + operation, base="Box", **params)
    w.array = next(o.Name for o in w.doc.Objects if o.isDerivedFrom("Part::FeaturePython"))
    return w


def array_redo():
    """F-16-2: an expanded link array after Undo and Redo"""
    for operation, params in (("LINK_LINEAR", dict(spacing=mm(30), count=3)), ("LINK_CIRCULAR", dict(count=3))):
        w = array_world(operation, expand=True, **params)
        made = elements(w.doc.getObject(w.array))
        check("control: %s: three elements, shown" % operation, [e[2] for e in made], [True] * 3)
        for turn in (1, 2):
            w.doc.undo()
            w.doc.redo()
            check("%s: Undo and Redo, round %d" % (operation, turn), elements(w.doc.getObject(w.array)), made)
        name = w.array
        w = w.reopen()
        check("%s: then saved and reopened" % operation, elements(w.doc.getObject(name)), made)
        close_all()

    w = array_world("LINK_LINEAR", spacing=mm(30), count=3)
    w.do("CAD.PATTERN.LINK_EDIT", array=w.array, expand=True)
    w.doc.undo()
    check("expanded later, Undo: the places stay", [p.Base.x for p in w.doc.getObject(w.array).PlacementList],
          [0.0, 30.0, 60.0])
    close_all()

    w = array_world("LINK_LINEAR", spacing=mm(30), count=3, expand=True)
    made = elements(w.doc.getObject(w.array))
    w.do("CAD.PATTERN.LINK_EDIT", array=w.array, expand=False)
    w.doc.undo()
    check("collapsed, Undo: the elements are back and shown", elements(w.doc.getObject(w.array)), made)


def stock_redo():
    """F-16-2 without FoamCAD: a Draft array with n more properties, and an App::Link with three elements"""
    from draftobjects.array import Array  # noqa: PLC0415

    for extra in (0, 2):
        doc = FoamApp.newDocument("Stock")
        doc.UndoMode = 1
        box = doc.addObject("Part::Box", "Box")
        doc.recompute()
        doc.openTransaction("array")
        array = doc.addObject("Part::FeaturePython", "Arr", Array(None), None, True)
        for i in range(extra):
            array.addProperty("App::PropertyLinkSub", "Extra%d" % i)
        array.Base, array.ArrayType, array.IntervalX = box, "ortho", FoamApp.Vector(30, 0, 0)
        array.NumberX, array.NumberY, array.NumberZ = 3, 1, 1
        array.ExpandArray = True
        doc.recompute()
        doc.commitTransaction()
        made = elements(array)
        doc.undo()
        doc.redo()
        check("%sDraft array with %d more properties" % ("" if extra else "control: ", extra), elements(doc.Arr), made)
        close_all()
    doc = FoamApp.newDocument("Stock")
    doc.UndoMode = 1
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    doc.openTransaction("link")
    link = doc.addObject("App::Link", "Plain")
    link.LinkedObject, link.ShowElement, link.ElementCount = box, True, 3
    doc.recompute()
    doc.commitTransaction()
    made = list(link.VisibilityList)
    doc.undo()
    doc.redo()
    check("App::Link: the list of shown elements", list(doc.Plain.VisibilityList), made)


def driven_elements():
    """Found on the way: a path or point array made with its elements shown"""
    for operation, params, wanted in (("LINK_PATH", dict(reference="Rail", count=3), [0.0, 45.0, 90.0]),
                                      ("LINK_POINT", dict(reference="Points"), [0.0, 40.0, 80.0])):
        w = array_world(operation, **params)
        check("control: %s" % operation, [round(p.Base.x, 3) for p in w.doc.getObject(w.array).PlacementList], wanted)
        close_all()
        w = array_world(operation, expand=True, **params)
        check("%s made expanded" % operation, [e[0][0] for e in elements(w.doc.getObject(w.array))], wanted)
        close_all()


def element_count():
    """F-16-2: Undo and Redo of a changed count"""
    for expand in (False, True):
        w = array_world("LINK_LINEAR", spacing=mm(30), count=3, expand=expand)

        def seen():
            array = w.doc.getObject(w.array)
            return [e[0][0] for e in elements(array)] if expand else [p.Base.x for p in array.PlacementList]

        for count in (5, 2):
            before = seen()
            w.do("CAD.PATTERN.LINK_EDIT", array=w.array, count=count)
            after = seen()
            check("control: expanded %s, %d instances" % (expand, count), after, [30.0 * i for i in range(count)])
            w.doc.undo()
            check("expanded %s, %d instances: Undo" % (expand, count), seen(), before)
            w.doc.redo()
            check("expanded %s, %d instances: Redo" % (expand, count), seen(), after)
        close_all()


def expanded_as_a_feature():
    """F-3-13: an expanded link array is suppressed and deleted like another feature"""
    for expand in (False, True):
        for operation, params in (("LINK_LINEAR", dict(spacing=mm(30), count=3)),
                                  ("LINK_PATH", dict(reference="Rail", count=3))):
            name = "%s, expanded %s" % (operation, expand)
            w = array_world(operation, **params)
            if expand:
                w.do("CAD.PATTERN.LINK_EDIT", array=w.array, expand=True)

            def state():
                array = w.doc.getObject(w.array)
                return elements(array), round(array.Shape.Volume, 1), bool(array.Visibility)

            made = state()
            check(name + ": suppressed", suppress(w, w.array).succeeded, True)
            check(name + ": nothing of it is left to see",
                  [e.Name for e in w.doc.Objects if e.TypeId == "App::LinkElement" and e.Visibility
                   and w.doc.getObject(w.array).Visibility], [])
            check(name + ": and back", (suppress(w, w.array, False).succeeded, state()), (True, made))
            count = len(w.doc.Objects)
            check(name + ": deleted", w.do("CAD.DELETE", objects=[w.array]).succeeded, True)
            box = w.doc.getObject("Box")
            check(name + ": no element is left, the body is shown under its name",
                  ([o.Name for o in w.doc.Objects if o.TypeId == "App::LinkElement"], box.Label, bool(box.Visibility)),
                  ([], "Box", True))
            w.doc.undo()
            check(name + ": deleted, Undo", (len(w.doc.Objects), state()[0]), (count, made[0]))
            close_all()


def points_first():
    """F-7-15: the points picked first and the solid second"""
    w = array_world("LINK_POINT", reference="Points")
    count = len(w.doc.Objects)
    result = w.do("CAD.PATTERN.LINK_POINT", refused_ok=True, base="Points", reference="Box")
    check("refused, nothing made", (result.succeeded, "only points" in str(result.message), len(w.doc.Objects)),
          (False, True, count))


def _misplaced(w):
    """The arrays that the offer at opening names; None while the application has no such offer."""
    from foamcad.cad import link_array  # noqa: PLC0415

    find = getattr(link_array, "misplaced", None)
    return None if find is None else sorted(find(w.doc))


def _saved(places, operation="LINK_LINEAR", **params):
    """An array whose elements were put at `places`, saved and opened again."""
    w = array_world(operation, **params)
    for element, place in zip(w.doc.getObject(w.array).ElementList, places):
        element.Placement = FoamApp.Placement(FoamApp.Vector(*place), FoamApp.Rotation())
    w.doc.recompute()
    name = w.array
    w = w.reopen()
    w.array = name
    return w


def wrong_places_saved():
    """F-16-2: a file saved with the elements at 0, 1, 2 mm: an offer, and Restore writes the places only"""
    start = [(0, 0, 0), (1, 0, 0), (2, 0, 0)]
    row = dict(spacing=mm(30), count=3, expand=True)
    for label, operation, params in (
            ("linear", "LINK_LINEAR", row), ("circular", "LINK_CIRCULAR", dict(count=3, expand=True)),
            ("path", "LINK_PATH", dict(reference="Rail", count=3, expand=True)),
            ("two elements", "LINK_LINEAR", dict(row, count=2))):
        w = _saved(start, operation, **params)
        check("%s: offered at opening" % label, _misplaced(w), [w.array])
        close_all()
    for label, places, params in (
            ("right places", [(0, 0, 0), (30, 0, 0), (60, 0, 0)], row),
            ("one element moved by hand", [(0, 0, 0), (1, 0, 0), (60, 50, 0)], row),
            ("an array with a spacing of 1 mm", start, dict(row, spacing=mm(1))),
            ("not expanded", [], dict(row, expand=False))):
        w = _saved(places, **params)
        check("control: %s: no offer" % label, _misplaced(w) or [], [])
        close_all()

    w = _saved(start, **row)
    w.doc.getObject(w.array).ElementList[1].Visibility = False
    w.doc.recompute()

    def places():
        return [e[0][0] for e in elements(w.doc.getObject(w.array))]

    def visible():
        return [bool(e.Visibility) for e in w.doc.getObject(w.array).ElementList]

    seen = visible()
    check("control: opening moves nothing", places(), [0.0, 1.0, 2.0])
    steps = w.doc.UndoCount
    result = w.do("CAD.PATTERN.LINK_EDIT", array=w.array, restore=True)
    check("Restore: done, in one undo step", (result.succeeded, w.doc.UndoCount - steps), (True, 1))
    check("Restore: the places of the array", places(), [0.0, 30.0, 60.0])
    check("control: Restore leaves each element shown or hidden as it was", visible(), seen)
    if result.succeeded:  # without it there is no step to take back
        w.doc.undo()
        check("Restore, Undo", (places(), visible()), ([0.0, 1.0, 2.0], seen))
        w.doc.redo()
        check("Restore, Redo", (places(), visible()), ([0.0, 30.0, 60.0], seen))
    name = w.array
    w = w.reopen()
    w.array = name
    check("Restore, saved and reopened", (places(), _misplaced(w)), ([0.0, 30.0, 60.0], []))


if is_main(__name__, globals().get("__spec__")):
    watchdog()
    raise SystemExit(run(suppressed_hole, old_shape_named, path_edge, array_redo, stock_redo, driven_elements, element_count,
                         expanded_as_a_feature, points_first, wrong_places_saved))
