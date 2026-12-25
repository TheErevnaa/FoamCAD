# SPDX-License-Identifier: LGPL-2.1-or-later
"""A second body with a face in the same place does not put the names of the first one in doubt (F-11-25).

Run: Distribution/run_checks.py --filter p38_same_place_check
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, finish, is_main, mm, watchdog  # noqa: E402

import Part  # noqa: E402


def block(length, hole):
    return Part.makeBox(length, 100, 100).cut(Part.makeCylinder(15, 200, V(hole, -50, 50), V(0, 1, 0)))


class Two(Model):
    def __init__(self, first, second, named="A"):
        super().__init__("Two")
        self.feature("A", first)
        self.feature("B", second)
        self.named, end = named, self.doc.getObject(named).Shape.BoundBox.XMax
        self.must("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=[named])
        for name, x in (("inlet", 0), ("outlet", end)):
            self.must("SEM.SURFACE.CREATE", name=name, role=name, members=self.faces(named, lambda c, f: abs(c.x - x) < 1e-6))
        self.start = self.members()

    def must(self, command, **params):
        result = self.run(command, **params)
        if not (result.succeeded or result.needs_review):   # done, with names to look at
            raise RuntimeError("%s: %s" % (command, result.message))
        return result

    def members(self):
        return {r.export_name: sorted("%s.%s" % (m.object_name, m.subelement) for m in
                                      self.table.membership(r.sem_id, self.graph.head).members)
                for r in self.table.regions.values()}

    def reviews(self):
        return {r.export_name: r.review_state.value for r in self.table.regions.values()}

    def more(self, name="extra", z=100):
        self.must("SEM.SURFACE.CREATE", name=name, role="wall", members=self.faces(self.named, lambda c, f: abs(c.z - z) < 1e-6))

    def kept(self):
        now = self.members()
        return {n: now[n] for n in self.start} == self.start


def quiet():
    """naming one body with another in the same place"""
    for label, first, second, named in (
            ("a longer variant", block(200, 50), block(300, 150), "A"),
            ("a longer variant, named second", block(200, 50), block(300, 150), "B"),
            ("a copy kept in place", block(200, 50), block(200, 50), "A"),
            ("a copy, named second", block(200, 50), block(200, 50), "B")):
        case = Two(first, second, named)
        case.more()
        case.more("floor", 0)
        case.must("SEM.RENAME.DISPLAY", region=case.region("extra"), name="Top")
        check("%s: nothing goes to review" % label, set(case.reviews().values()) == {"unreviewed"}, case.reviews())
        check("%s: the faces are the same" % label, case.kept(), (case.start, case.members()))


def both():
    """both bodies named, face on face"""
    case = Two(block(200, 50), block(200, 50))
    case.must("SEM.SURFACE.CREATE", name="skin", role="wall", members=case.faces("B"))
    case.start = case.members()
    case.more()
    check("nothing goes to review", set(case.reviews().values()) == {"unreviewed"}, case.reviews())
    check("each name stays on its own body", case.kept(), case.members())


def accepted():
    """an accepted name stays accepted until its faces change"""
    from foamcad.semantic.region import ReviewState  # noqa: PLC0415

    case = Two(block(200, 50), block(300, 150))
    case.table.find_by_export_name("inlet").review_state = ReviewState.PENDING_REVIEW  # as a file of 1.1.6 has it
    case.must("SEM.REVIEW.RESOLVE", region=case.region("inlet"), decision="accept")
    case.more()
    case.must("CAD.PRIMITIVE.CREATE", kind="box")
    check("accepted after naming and a new body", case.reviews()["inlet"] == "reviewed_ok", case.reviews())
    case.must("DIRECT.PULL.PLANAR", base="A", faces=[int(case.start["outlet"][0].split("Face")[1])], distance=mm(20))
    check("control: the pulled outlet is asked about or followed", case.members()["outlet"] != [], case.members())
    check("inlet: still accepted, still on the body", case.reviews()["inlet"] == "reviewed_ok"
          and len(case.members()["inlet"]) == 1 and not case.members()["inlet"][0].startswith("B."),
          (case.reviews(), case.members()))


def cut():
    """the named face itself changes: that is still asked about, and never moves to the other body"""
    case = Two(block(200, 50), block(200, 50))
    case.doc.A.Shape = Part.makeBox(200, 100, 90)
    case.doc.recompute()
    case.more("floor", 0)
    now = case.members()
    check("the names are not moved to the other body", all(m.startswith("A") for n in ("inlet", "outlet") for m in now[n]), now)
    check("the change is asked about", case.reviews()["inlet"] in ("pending_review", "invalidated"), case.reviews())


def joint():
    """two solids of one body, face on face: the names keep their sides"""
    shape = Part.makeCompound([Part.makeBox(50, 50, 50), Part.makeBox(50, 50, 50, V(50, 0, 0))])
    case = Model("Joint")
    case.feature("Pair", shape)
    faces = [(i, f) for i, f in enumerate(case.doc.Pair.Shape.Faces, 1) if abs(f.CenterOfMass.x - 50) < 1e-6]
    check("control: two faces in the joint", len(faces) == 2, len(faces))
    for name, (index, _face) in zip(("left", "right"), faces):
        case.must("SEM.SURFACE.CREATE", name=name, role="wall", members=["Pair.Face%d" % index])
    case.must("SEM.SURFACE.CREATE", name="top", role="wall", members=case.faces("Pair", lambda c, f: c.z > 49))
    got = [[m.subelement for m in case.table.membership(case.table.find_by_export_name(n).sem_id, case.graph.head).members]
           for n in ("left", "right")]
    check("each side keeps its name", got == [["Face%d" % i] for i, _f in faces], got)
    check("nothing goes to review", all(r.review_state.value == "unreviewed" for r in case.table.regions.values()))


if is_main("p38_same_place_check"):
    watchdog(400)
    code = finish(quiet, both, accepted, cut, joint)
    sys.stdout.flush()
    os._exit(code)
