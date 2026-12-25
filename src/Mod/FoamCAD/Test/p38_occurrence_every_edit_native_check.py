# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-6-17: after any command that replaces a body, every component of an assembly shows the result.

The part of `bug4747_linked_edit_routes_native_check` (a block with a hole and a round, two components of it) is edited
once by every command that puts something on a body, picked on the part and on a component. Both components must show
what the part is now, never the state before. A command that cannot be used on a component says so and changes nothing.
Then a file in which the components were left behind: it is named at opening and nothing in it changes; Replace
Component brings them up to date.

Run:  foamcadcmd Test/p38_occurrence_every_edit_native_check.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import V, check, finish, mm  # noqa: E402
from bug4747_linked_edit_routes_native_check import CASES, Model  # noqa: E402
from p38_env import Opened, section  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402
from foamcad.cad import instances  # noqa: E402


def hole(body):
    return lambda model, name, p: ("CAD.HOLE", dict(
        base=name, face="Face%d" % p["top"], body=body, diameter=mm(4), end_condition="through_all",
        position=[mm(c) for c in model.doc.getObject(name).Placement.multVec(V(25, 16, 20))]))


def rib(model, name, p):
    """A web in the corner of a block with a wall on it."""
    model.doc.S.Shape = Part.makeBox(50, 32, 20).fuse(Part.makeBox(10, 32, 40)).removeSplitter()
    line = model.doc.addObject("Part::Feature", "Line")
    line.Shape = Part.makeLine(V(10, 16, 35), V(30, 16, 20))
    line.Placement = model.doc.getObject(name).Placement
    model.doc.recompute()
    return "CAD.RIB", dict(base=name, profile="Line", thickness=mm(3))


#: title: the command and its parameters for the body called `name`, whose elements have the numbers `p`
MORE = {
    "Hole": hole(True),
    "Hole without a Body": hole(False),
    "Rib": rib,
    "Thread": lambda m, name, p: ("CAD.THREAD", dict(face="%s.Face%d" % (name, p["hole"]), size="M7x1", length=mm(8))),
    "Scale": lambda m, name, p: ("CAD.SCALE", dict(target=name, factor=2.0)),
    "Pattern of the hole": lambda m, name, p: ("CAD.PATTERN.LINEAR", dict(base=name, faces=[p["hole"]], axis="X", count=2,
                                                                          spacing=mm(6.5))),
    "Mirror with fuse": lambda m, name, p: ("CAD.MIRROR", dict(base=name, plane="YZ", scope="bodies", fuse=True)),
    "Boolean cut": lambda m, name, p: ("CAD.BOOLEAN.CUT", dict(base=name, tool="Knife")),
    "Boolean fuse": lambda m, name, p: ("CAD.BOOLEAN.FUSE", dict(base=name, tool="Knife")),
    "Boolean common": lambda m, name, p: ("CAD.BOOLEAN.COMMON", dict(base=name, tool="Knife")),
    "Combine": lambda m, name, p: ("DIRECT.COMBINE.SUBTRACT", dict(base=name, tool="Knife")),
    "Merge bodies": lambda m, name, p: ("CAD.BODY.MERGE", dict(base=name, tools=["Knife"], type="cut")),
    "Split, first piece kept": lambda m, name, p: ("DIRECT.SPLIT.BODY", dict(base=name, tool="Plane", keep="first")),
    "Split line": lambda m, name, p: ("CAD.SPLIT_LINE", dict(target=name, mode="intersect", plane="XY", offset=mm(5))),
    "Remove a hole": lambda m, name, p: ("PREP.DEFEATURE.HOLE", dict(target=name, faces=[p["hole"]])),
    "Remove a round": lambda m, name, p: ("PREP.DEFEATURE.FILLET", dict(target=name, faces=[p["round"]])),
}
#: these take no component; the words say what to do instead
PART_ONLY = {"Scale", "Boolean cut", "Boolean fuse", "Boolean common", "Merge bodies", "Combine", "Split line",
             "Remove a hole", "Remove a round", "Pattern of the hole", "Rib", "Thread"}


def look(obj):
    shape = obj.Shape.copy()
    shape.Placement = FoamApp.Placement()
    centre = shape.CenterOfGravity
    return tuple(round(value, 3) for value in (shape.Volume, shape.Area, centre.x, centre.y, centre.z,
                                                  len(shape.Faces)))


def standing(doc):
    """The body that stands for the part "S" now: what a component that still showed "S" would be behind of."""
    probe = doc.addObject("App::Link", "Probe")
    probe.LinkedObject = doc.S
    found = dict((link.Name, result) for link, result in instances.behind(doc)).get("Probe")
    doc.removeObject("Probe")
    return found


def edited(title, build, on, freeform=False):
    model = Model("component", freeform=freeform)
    doc = model.doc
    label = "%s on the %s" % (title, "part" if on == "S" else "component")
    operation, params = build(model, on, model.picks(on))
    old = look(doc.S)
    before = [(o.Name, bool(o.Visibility)) for o in doc.Objects]
    result = model.run(operation, **params)
    doc.recompute()
    if on != "S" and title in PART_ONLY:
        check(not result.succeeded and "component" in result.message
              and [(o.Name, bool(o.Visibility)) for o in doc.Objects] == before, "%s is refused: %s" % (label, result.message[:200]))
        model.close()
        return
    if not check(result.succeeded or result.status.name == "REQUIRES_REVIEW", "%s: it runs (%s)" % (label, result.message[:200])):
        model.close()
        return
    now, shown = standing(doc), [look(o) for o in (doc.Comp, doc.Comp2)]
    check(now is not None and not doc.S.Visibility, "%s: a result stands for the part (%s)" % (label, now and now.Name))
    check(shown[0] == shown[1] and not instances.behind(doc) and now is not None and shown[0] == look(now) != old,
          "%s: both components show it: %s, the part %s, before %s" % (label, shown, now and look(now), old))
    doc.undo()
    doc.recompute()
    check([look(o) for o in (doc.Comp, doc.Comp2)] == [old, old] and [(o.Name, bool(o.Visibility)) for o in doc.Objects] == before,
          "%s: Undo" % label)
    model.close()


def pieces():
    """A part cut in two: nobody can tell which half the component is; it stays, and the answer says so."""
    model = Model("component")
    result = model.run("DIRECT.SPLIT.BODY", base="S", tool="Plane")
    model.doc.recompute()
    said = [str(w) for w in result.warnings if "pieces now" in str(w)]
    check(result.succeeded and len(said) == 2 and model.doc.Comp.LinkedObject is model.doc.S,
          "a part split in two: both components are named, unchanged (%s)" % (said or result.message))
    model.close()


def behind():
    model = Model("component")
    doc = model.doc
    operation, params = MORE["Hole"](model, "S", model.picks("S"))
    model.run(operation, **params)
    for link in (doc.Comp, doc.Comp2):
        link.LinkedObject = doc.S  # as a file from before PLAN-038 has it
    doc.recompute()
    path = str(Path(tempfile.mkdtemp()) / "behind.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    env = Opened(FoamApp.openDocument(path))
    doc = env.doc
    doc.recompute()
    rows = [(link.Name, now.Name) for link, now in instances.behind(doc)]
    new = standing(doc).Name
    check(rows == [("Comp", new), ("Comp2", new)] and doc.Comp.LinkedObject is doc.S,
          "a file whose components were left behind names them and changes nothing (%s)" % rows)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    try:
        from Gui.occurrences_behind import notice
    except ImportError as error:
        print("  notice not checked here: %s" % error)
    else:
        check("Comp (" in notice(doc) and "Replace Component" in notice(doc), "the notice: %s" % notice(doc))
    for name in ("Comp", "Comp2"):
        done = env.run("CAD.ASSEMBLY.REPLACE", quiet=True, assembly="Asm", target=name, source=new)
        check(done.succeeded, "Replace Component on %s (%s)" % (name, done.message[:160]))
    doc.recompute()
    check(not instances.behind(doc) and look(doc.Comp) == look(doc.getObject(new)), "then nothing is behind")
    FoamApp.closeDocument(doc.Name)


ROWS = {title: ((lambda m, name, p, title=title, given=given: (title, dict(given(p), base=name))), title == "DIRECT.REPLACE_FACE.NURBS")
        for title, given in CASES.items()}
ROWS.update({title: (build, False) for title, build in MORE.items()})
for each, (make, nurbs) in ROWS.items():
    for picked in ("S",) if each in ("Split, first piece kept", "Mirror with fuse") else ("S", "Comp"):
        # the plane does not reach the component; a component is mirrored as a whole part
        section(each + " on " + picked, edited, each, make, picked, nurbs)
section("pieces", pieces)
section("a file left behind", behind)
finish("p38_occurrence_every_edit_native_check")
