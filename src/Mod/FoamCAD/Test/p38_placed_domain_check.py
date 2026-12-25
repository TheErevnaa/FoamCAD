# SPDX-License-Identifier: LGPL-2.1-or-later
"""Enclosures, obstacle cuts, refinement and overset regions stand round the bodies where the model shows them, whatever
moved containers hold the bodies (PLAN-038, enclosure part of F-11-3).

Every wanted number is calculated. The lines marked (control) have nothing moved above the bodies and pass before the
cure as well. Run: Distribution/run_checks.py --filter p38_placed_domain_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import p38_placed_cases as cases  # noqa: E402
from p38_placed_cases import SHAPES, Refused, V, at, bounds, box, case, made, mm, payload, world  # noqa: E402

SIZE = (100, 50, 40)
#: Two 100 x 50 x 40 boxes: x 450..500, z 50..90, one at y 10..110 and one at y 300..400
FIRST, SECOND = at(500, 10, 50, (0, 0, 1), 90), at(500, 300, 50, (0, 0, 1), 90)
AIR = (1000, 1000, 1000)
AIR_AT = at(0, -400, -400)


def one(model):
    model.put("A", SIZE, FIRST)


def two(model):
    one(model)
    model.put("B", SIZE, SECOND)


def in_air(model):
    two(model)
    model.top("Air", AIR, AIR_AT)


def outside(model, shape, *names):
    """mm3 of the bodies outside *shape*."""
    return sum(s.Volume for n in names for s in world(model.doc.getObject(n)).cut(shape).Solids)


def enclosures():
    def around(op, *names, **params):
        def act(model):
            shape = world(made(model, model.run("CFD.ENCLOSURE." + op, around=list(names), **params), "Enclosure"))
            found = box(shape)
            return {"box": found, "centre": [(found[i] + found[i + 3]) / 2 for i in range(3)],
                    "outside": outside(model, shape, *names)}
        return act

    case("Box enclosure of one body", one, around("BOX", "A"), {"box": [450, 10, 50, 500, 110, 90], "outside": 0})
    case("Box enclosure of two bodies", two, around("BOX", "A", "B"),
         {"box": [450, 10, 50, 500, 400, 90], "outside": 0})
    case("Cylinder enclosure", one, around("CYLINDER", "A"), {"centre": [475, 60, 70], "outside": 0})
    case("Sphere enclosure", one, around("SPHERE", "A"), {"centre": [475, 60, 70], "outside": 0})

    def custom(model):
        result = model.run("CFD.ENCLOSURE.CUSTOM", around=["A"], shape="Air")
        gaps = payload(result, "enclosure")["custom"]["clearances"]
        return {"clearances": [gaps[k] for k in ("xmin", "xmax", "ymin", "ymax", "zmin", "zmax")],
                "box": box(world(made(model, result, "Enclosure")))}

    want = {"clearances": [450, 500, 410, 490, 450, 510], "box": [0, -400, -400, 1000, 600, 600]}
    case("Clearances in a given solid", in_air, custom, want)
    case("Given solid that is itself held in a container", lambda m: (one(m), m.put("Air", AIR, AIR_AT)), custom, want)
    case("Given solid away from the body is refused",
         lambda m: (one(m), m.top("Air", (400, 400, 400), at(-100, -200, -200))), custom, Refused)

    def with_cut(model):
        result = model.run("CFD.ENCLOSURE.BOX", around=["A"], padding={k: mm(20) for k in ("-x", "+x", "-y", "+y", "-z", "+z")},
                           subtract_obstacles=True)
        return fluid(model, made(model, result, "Fluid"))

    case("Box enclosure with the body taken out", one, with_cut,
         {"box": [430, -10, 30, 520, 130, 110], "volume": 90 * 140 * 80 - 200000, "solid in A": False})


def fluid(model, obj):
    shape = world(obj)
    return {"box": box(shape), "volume": sum(s.Volume for s in shape.Solids),
            "solid in A": shape.isInside(V(475, 60, 70), 1e-6, False),
            "solid in B": shape.isInside(V(475, 350, 70), 1e-6, False),
            "solid at the origin": shape.isInside(V(20, 5, 5), 1e-6, False)}


def obstacles():
    def cut(**params):
        return lambda model: fluid(model, made(model, model.run("CFD.SUBTRACT_OBSTACLE", enclosure="Air", **params), "Fluid"))

    air = [0, -400, -400, 1000, 600, 600]
    first = {"box": air, "volume": 1e9 - 2e5, "solid in A": False, "solid in B": True, "solid at the origin": True}
    case("Obstacle hole", in_air, cut(obstacle="A"), first)
    case("Obstacle hole, the enclosure held in a container too", lambda m: (one(m), m.put("Air", AIR, AIR_AT)),
         cut(obstacle="A"), first)
    case("Obstacle holes of two bodies", in_air, cut(obstacles=["A", "B"]),
         {**first, "volume": 1e9 - 4e5, "solid in B": False})

    def overlapping(model):
        model.put("A", SIZE, FIRST)
        model.put("B", SIZE, at(510, 100, 50, (0, 0, 1), 90), tip=2)  # apart before the Parts are moved
        model.top("Air", AIR, AIR_AT)

    case("Obstacles that overlap are refused", overlapping, cut(obstacles=["A", "B"]), Refused)


def regions():
    def refinement(**params):
        def act(model):
            made_ = made(model, model.run("CFD.REFINEMENT_VOLUME", around=["A"], margin=mm(5), **params), "Refinement")
            return {"box": box(world(made_)), "flow": getattr(made_, "FlowDirection", "")}
        return act

    case("Refinement box", one, refinement(), {"box": [445, 5, 45, 505, 115, 95]})
    case("Refinement box along a face's direction", one,
         refinement(flow_ref="A.Face1", extend={"downstream": mm(100)}),
         {"flow": "-y", "box": [445, -95, 45, 505, 115, 95]}, SHAPES)

    def overset(model):
        result = model.run("CFD.OVERSET_REGION", around=["A"], background="Air")
        return {"overlap": bounds(payload(result, "overset_region")["overlap"]),
                "box": box(world(made(model, result, "Overset")))}

    want = {"overlap": [450, 10, 50, 500, 110, 90], "box": [450, 10, 50, 500, 110, 90]}
    case("Overset region", in_air, overset, want)
    case("Overset region over a background held in a container", lambda m: (one(m), m.put("Air", AIR, AIR_AT)), overset, want)


if cases.wanted_to_run(__name__):
    raise SystemExit(cases.finish([enclosures, obstacles, regions]))
