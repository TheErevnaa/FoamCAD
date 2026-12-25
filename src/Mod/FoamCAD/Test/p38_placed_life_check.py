# SPDX-License-Identifier: LGPL-2.1-or-later
"""What becomes of CFD volumes made from bodies in moved containers: an edited body, a moved container, save and reopen
(PLAN-038, F-11-3); fan and porous surfaces and a whole Part given as a body belong here too.

Every wanted number is calculated. The lines marked (control) have nothing moved above the bodies and pass before the
cure as well. Run: Distribution/run_checks.py --filter p38_placed_life_check
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402

import p38_placed_cases as cases  # noqa: E402
from p38_placed_cases import SHAPES, Refused, V, at, box, case, made, mm, payload, world  # noqa: E402
from foamcad.cfd.handlers import stale_derived_objects  # noqa: E402

SIZE = (100, 50, 40)
FIRST, TOUCHING = at(500, 10, 50, (0, 0, 1), 90), at(500, 110, 50, (0, 0, 1), 90)
ZONE = dict(axis=[0, 0, 1], base=[mm(475), mm(60), mm(55)], radius=mm(10), height=mm(20))
ZONE_BOX = [465, 50, 55, 485, 70, 75]


def beside(model, name, size, inset=0):
    """A parametric box *name* in the container of A, at A's own place, moved in by *inset* on each axis."""
    body = model.doc.getObject("A")
    obj = model.doc.addObject("Part::Box", name)
    body.getParentGeoFeatureGroup().addObject(obj)
    obj.Length, obj.Width, obj.Height = size
    obj.Placement = body.Placement.multiply(at(inset, inset, inset))
    model.doc.recompute()
    return obj


def ok(result):
    if not result.succeeded:
        raise Refused(str(result.message)[:300])
    return result


def stale(model):
    return sorted({row["object"] for row in stale_derived_objects(model.doc)})


def move_outermost(model, name):
    """Move the outermost container of *name* by 7 along X."""
    top = model.doc.getObject(name)
    while top.getParentGeoFeatureGroup() is not None:
        top = top.getParentGeoFeatureGroup()
    top.Placement = at(7).multiply(top.Placement)
    model.doc.recompute()


def edited():
    def fluid_in_a_part(model):
        model.put("A", SIZE, FIRST)
        beside(model, "F", SIZE)

    def split(model):
        ok(model.run("CFD.ROTATING_REGION", fluid="F", name="Rotor", outside_name="Outer", **ZONE))
        inside, outside = model.doc.getObject("Rotor"), model.doc.getObject("Outer")
        ok(model.run("CAD.FEATURE.SET", object="F", property="Height", value=mm(45)))
        fluid = world(model.doc.getObject("F"))
        return {"zone": box(world(inside)), "whole": box(world(outside).fuse(world(inside))),
                "sum": inside.Shape.Volume + outside.Shape.Volume, "in the fluid": world(inside).common(fluid).Volume
                - world(inside).Volume, "out of date": stale(model)}

    case("Zone halves after an edit of their fluid", fluid_in_a_part, split,
         {"zone": ZONE_BOX, "whole": [450, 10, 50, 500, 110, 95], "sum": 225000, "in the fluid": 0, "out of date": []},
         SHAPES, 0.05)

    def hollow(model):
        model.put("A", SIZE, FIRST)
        outer, inner = beside(model, "Outside", SIZE), beside(model, "Inside", (80, 30, 20), 10)
        cut = model.doc.addObject("Part::Cut", "Wall")
        outer.getParentGeoFeatureGroup().addObject(cut)
        cut.Base, cut.Tool = outer, inner
        model.doc.recompute()

    def extract(model):
        fluid = made(model, model.run("CFD.EXTRACT_INTERNAL", walls=["Wall"], name="Fluid"), "Fluid")
        ok(model.run("CAD.FEATURE.SET", object="Inside", property="Height", value=mm(25)))
        return {"box": box(world(fluid)), "volume": fluid.Shape.Volume, "out of date": stale(model)}

    case("Extracted fluid after an edit of its wall", hollow, extract,
         {"box": [460, 20, 60, 490, 100, 85], "volume": 60000, "out of date": []}, SHAPES)


def moved_container():
    cavity = Part.makeBox(*SIZE).cut(Part.makeBox(80, 30, 20, V(10, 10, 10)))

    def extracted(model):
        fluid = made(model, model.run("CFD.EXTRACT_INTERNAL", walls=["A"], name="Fluid"), "Fluid")
        before = stale(model)
        move_outermost(model, "A")
        return {"before": before, "after": stale(model) == [fluid.Name]}

    case("Extracted fluid is out of date once the container of its wall moves",
         lambda m: m.put("A", cavity, FIRST), extracted, {"before": [], "after": True}, SHAPES)

    def split(model):
        ok(model.run("CFD.ROTATING_REGION", fluid="A", name="Rotor", outside_name="Outer", **ZONE))
        before = stale(model)
        move_outermost(model, "A")
        return {"before": before, "after": stale(model)}

    case("Zone is out of date once the container of its fluid moves", lambda m: m.put("A", SIZE, FIRST), split,
         {"before": [], "after": ["Rotor"]}, SHAPES)


def cut_from_air():
    """The fluid is built from the enclosure and the body in place: it follows the body's container."""
    def in_air(model):
        model.put("A", SIZE, FIRST)
        model.top("Air", (1000, 1000, 1000), at(0, -400, -400))

    def hole(shape):
        """The box of what the 1000 mm cube lacks."""
        return box(Part.makeBox(1000, 1000, 1000, V(0, -400, -400)).cut(shape))

    def follow(model):
        fluid = made(model, model.run("CFD.SUBTRACT_OBSTACLE", enclosure="Air", obstacle="A"), "Fluid")
        first, shown = hole(world(fluid)), model.doc.getObject("A").Visibility
        move_outermost(model, "A")
        return {"first": first, "moved": hole(world(fluid)), "the body is hidden": not shown}

    case("Obstacle hole after the container of the body moved", in_air, follow,
         {"first": [450, 10, 50, 500, 110, 90], "moved": [457, 10, 50, 507, 110, 90], "the body is hidden": True})

    def named(model):
        result = ok(model.run("CFD.SUBTRACT_OBSTACLE", enclosure="Air", obstacles=["A", "B"], name_walls="per_obstacle"))
        return {"walls": sorted(len(r["faces"]) for r in payload(result, "face_provenance")["wall_regions"])}

    case("Obstacle walls named per body",
         lambda m: (in_air(m), m.put("B", SIZE, at(500, 300, 50, (0, 0, 1), 90))), named, {"walls": [6, 6]})

    def undone(model):
        model.doc.UndoMode = 1
        names = {o.Name for o in model.doc.Objects}
        fluid = made(model, model.run("CFD.SUBTRACT_OBSTACLE", enclosure="Air", obstacle="A"), "Fluid").Name
        model.doc.undo()
        left = sorted({o.Name for o in model.doc.Objects} - names)
        model.doc.redo()
        return {"left": left, "hole": hole(world(model.doc.getObject(fluid)))}

    case("Obstacle hole undone and done again", in_air, undone,
         {"left": [], "hole": [450, 10, 50, 500, 110, 90]})

    def half_follows(model):
        half = made(model, model.run("CFD.SYMMETRY_CUT", object="A", plane="YZ", offset=mm(480), verify_symmetry=False),
                    "SymmetryHalf")
        move_outermost(model, "A")
        return {"box": box(world(half))}

    case("Symmetry half moves with the container of its body", lambda m: m.put("A", SIZE, FIRST), half_follows,
         {"box": [487, 10, 50, 507, 110, 90]}, ("moved part", "nested part"))


def reopened():
    def touching(model):
        model.put("A", SIZE, FIRST)
        model.put("B", SIZE, TOUCHING)

    def with_fluid(model):
        touching(model)
        model.put("C", SIZE, at(1000, 10, 50, (0, 0, 1), 90))

    def saved(model):
        shared = made(model, model.run("PREP.SHARE_TOPOLOGY", bodies=["A", "B"]), "SharedTopology").Name
        ok(model.run("CFD.ROTATING_REGION", fluid="C", name="Rotor", outside_name="Outer",
                     **{**ZONE, "base": [mm(975), mm(60), mm(55)]}))
        handle, path = tempfile.mkstemp(suffix=".foamcad")
        os.close(handle)
        old = model.doc.Name
        try:
            model.doc.saveCopy(path)
            again = FoamApp.openDocument(path)
            try:
                read = {n: box(world(again.getObject(n))) for n in (shared, "Rotor")}
                again.getObject(shared).touch()
                again.recompute()
                return {"compound": read[shared], "zone": read["Rotor"],
                        "compound after a recompute": box(world(again.getObject(shared))),
                        "out of date": [r["object"] for r in stale_derived_objects(again)]}
            finally:
                FoamApp.closeDocument(again.Name)
                FoamApp.setActiveDocument(old)
        finally:
            for left in Path(path).parent.glob(Path(path).stem + "*"):
                left.unlink()

    both = [450, 10, 50, 500, 210, 90]
    case("Saved and opened again", with_fluid, saved,
         {"compound": both, "zone": [965, 50, 55, 985, 70, 75], "compound after a recompute": both, "out of date": []}, tolerance=0.05)

    def undone(model):
        model.doc.UndoMode = 1
        shared = made(model, model.run("PREP.SHARE_TOPOLOGY", bodies=["A", "B"]), "SharedTopology").Name
        model.doc.undo()
        gone = model.doc.getObject(shared) is None
        model.doc.redo()
        return {"gone": gone, "compound": box(world(model.doc.getObject(shared)))}

    case("Share topology undone and done again", touching, undone, {"gone": True, "compound": both})


def surfaces():
    sheet = Part.makePlane(40, 40)

    def across(op):
        def act(model):
            fluid = model.top("Air", (1000, 1000, 1000), at(100, -400, -400))
            ok(model.run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=[fluid.Name]))
            result = ok(model.run(op, object="Sheet", name="Sheet"))
            return {"said to be outside": any("not inside a fluid" in w for w in result.warnings)}
        return act

    for op, name in (("CFD.FAN_SURFACE", "Fan surface"), ("CFD.POROUS_JUMP", "Porous jump")):
        case(name + " inside the fluid", lambda m: m.put("Sheet", sheet, at(300, 300, 300)), across(op),
             {"said to be outside": False}, SHAPES)
        case(name + " outside the fluid", lambda m: m.put("Sheet", sheet, at(50, 0, 0), tip=2), across(op),
             {"said to be outside": True}, SHAPES)


def whole_parts():
    def touching(model):
        model.put("A", SIZE, FIRST)
        model.put("B", SIZE, TOUCHING)

    def share(model):
        return {"faces": len(made(model, model.run("PREP.SHARE_TOPOLOGY", bodies=["A_part", "B"]),
                                  "SharedTopology").Shape.Faces)}

    def cht(model):
        return payload(model.run("CFD.CHT_SPLIT", fluid="A_part", solid="B"), "cht_contact")

    case("Share topology refuses a Part given as a body", touching, share, Refused)
    case("CHT split refuses a Part given as a body", touching, cht, Refused)


if cases.wanted_to_run(__name__):
    raise SystemExit(cases.finish([edited, moved_container, cut_from_air, reopened, surfaces, whole_parts]))
