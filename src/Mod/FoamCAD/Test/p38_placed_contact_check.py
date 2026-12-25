# SPDX-License-Identifier: LGPL-2.1-or-later
"""Interfaces, gaps, shared topology, CHT contact, openings, zones and cuts use the bodies where the model shows them,
whatever moved containers hold them (PLAN-038, the other CFD part of F-11-3).

Every wanted number is calculated. The lines marked (control) have nothing moved above the bodies and pass before the
cure as well. Run: Distribution/run_checks.py --filter p38_placed_contact_check
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import Part  # noqa: E402

import p38_placed_cases as cases  # noqa: E402
from p38_placed_cases import SHAPES, V, at, box, case, made, mm, payload, world  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402

SIZE = (100, 50, 40)
#: The 100 x 50 x 40 box at x 450..500, y 10..110, z 50..90, and one that touches it at y = 110 (contact 50 x 40)
FIRST, TOUCHING = at(500, 10, 50, (0, 0, 1), 90), at(500, 110, 50, (0, 0, 1), 90)
BOX_A, BOX_B = [450, 10, 50, 500, 110, 90], [450, 110, 50, 500, 210, 90]


def one(model):
    model.put("A", SIZE, FIRST)


def touching(model):
    one(model)
    model.put("B", SIZE, TOUCHING)


def places(model, *names):
    return {"%s stands" % n: box(world(model.doc.getObject(n))) for n in names}


def interfaces():
    def report(model):
        pair = payload(model.run("CFD.INTERFACE_REPORT", bodies=["A", "B"]), "interface_report")["pairs"][0]
        return {k: pair[k] for k in ("kind", "contact_area_mm2", "overlap_mm3")}

    case("Interface report of touching bodies", touching, report,
         {"kind": "conformal", "contact_area_mm2": 2000, "overlap_mm3": 0})

    def find(model):
        return payload(model.run("SEM.INTERFACE.FIND", bodies=["A", "B"], dry_run=True), "interface_proposals")["proposals"]

    def separation(model):
        got = [p for p in find(model) if p["sideA"] == ["A.Face4"] and p["sideB"] == ["A.Face3"]]
        return {"separation": got[0]["transform"].get("separationVector") if got else None}

    case("Direction of a periodic pair", touching, separation, {"separation": [50, 0, 0]}, SHAPES)

    def contact(model):
        return {"pairs in contact": len([p for p in find(model) if p["bodyA"] != p["bodyB"]
                                         and p["transform"]["type"] == "coincident"])}

    def cones(model):
        """Two cones that touch with their small ends (radius 5) at z = 70."""
        model.put("A", Part.makeCone(10, 5, 20), at(300, 0, 50))
        model.put("B", Part.makeCone(5, 10, 20), at(300, 0, 70))

    case("Find the interface of touching bodies", cones, contact, {"pairs in contact": 1}, SHAPES)

    def accept(model):
        ids = [p["id"] for p in find(model) if p["transform"]["type"] == "coincident"]
        result = model.run("SEM.INTERFACE.FIND", bodies=["A", "B"], accept=ids) if ids else None
        return {"check": payload(result, "interface_pair")["check"] if ids else "no pair found"}

    case("The found interface passes its check", cones, accept, {"check": "passed"}, SHAPES)

    def hints(model):
        got = payload(model.run("CFD.PROXIMITY_HINTS", bodies=["A", "B"], max_gap=mm(500)), "proximity_hints")
        return {"smallest gap": min(p["gap_mm"] for p in got["pairs"])}

    case("Proximity hints", lambda m: (one(m), m.put("B", SIZE, at(500, 300, 50, (0, 0, 1), 90))), hints,
         {"smallest gap": 190})


def joined():
    def share(model):
        shape = world(made(model, model.run("PREP.SHARE_TOPOLOGY", bodies=["A", "B"]), "SharedTopology"))
        return {"box": box(shape), "faces": len(shape.Faces), **places(model, "A", "B")}

    case("Share topology", touching, share,
         {"box": [450, 10, 50, 500, 210, 90], "faces": 11, "A stands": BOX_A, "B stands": BOX_B})

    def share_found(model):
        result = model.run("PREP.SHARE_TOPOLOGY")
        payload(result, "shared_topology")
        return places(model, "A", "B")

    def far_and_touching(model):
        """The controls stand at the top level: even an unmoved App::Part is taken for a body and hides its members."""
        put = model.top if model.held in cases.CONTROLS else model.put
        put("A", SIZE, FIRST)
        put("B", SIZE, TOUCHING)
        put("C", SIZE, at(2000, 0, 0))

    case("Share topology finds the touching bodies", far_and_touching, share_found, {"A stands": BOX_A, "B stands": BOX_B})

    def lapped(model):
        """B reaches 10 into A."""
        one(model)
        model.put("B", SIZE, at(500, 100, 50, (0, 0, 1), 90))

    def owned(model):
        payload(model.run("PREP.SHARE_TOPOLOGY", bodies=["A", "B"], overlap_owner="first"), "shared_topology")
        return places(model, "A", "B")

    case("Share topology keeps an overlap in the first body", lapped, owned,
         {"A stands": BOX_A, "B stands": [450, 110, 50, 500, 200, 90]}, SHAPES)

    def offset(model):
        """B is moved 20 along X: the contact is 30 x 40, so both bodies are imprinted."""
        one(model)
        model.put("B", SIZE, at(520, 110, 50, (0, 0, 1), 90))

    def cht(model):
        got = payload(model.run("CFD.CHT_SPLIT", fluid="A", solid="B"), "cht_contact")
        return {"contact": got["contact_area_mm2"], "paired": got["paired"], **places(model, "A", "B")}

    case("CHT split of a partial contact", offset, cht,
         {"contact": 1200, "paired": 1, "A stands": BOX_A, "B stands": [470, 110, 50, 520, 210, 90]}, SHAPES)


    def gap(model):
        got = payload(model.run("CFD.CHT_SPLIT", fluid="A", solid="B", close_gap=mm(0.1)), "cht_contact")
        return {"gap": got["measured_gap_mm"]}

    case("CHT split over a gap of 0.05", lambda m: (one(m), m.put("B", SIZE, at(500, 110.05, 50, (0, 0, 1), 90))), gap,
         {"gap": 0.05}, SHAPES, 1e-6)


def openings():
    pipe = Part.makeCylinder(20, 100).cut(Part.makeCylinder(15, 100))
    lying = at(500, 10, 50, (1, 0, 0), -90)  # along Y, y 10..110

    def tube(model):
        model.put("A", pipe, lying)

    def detect(model):
        got = payload(model.run("CFD.DETECT_OPENINGS", walls=["A"]), "opening_proposals")
        return {"centres": sorted(p["centre"] for p in got["proposals"])}

    case("Detect openings", tube, detect, {"centres": [[500, 10, 50], [500, 110, 50]]}, SHAPES)

    def fluid(op, **params):
        def act(model):
            shape = world(made(model, model.run(op, walls=["A"], **params), "Fluid"))
            return {"box": box(shape), "volume": shape.Volume}
        return act

    case("Cap all openings", tube, fluid("CFD.CAP_ALL_OPENINGS"),
         {"box": [485, 10, 35, 515, 110, 65], "volume": math.pi * 15 ** 2 * 100}, SHAPES, 0.05)
    sleeve = Part.makeShell([f for f in Part.makeCylinder(15, 100).Faces if not isinstance(f.Surface, Part.Plane)])
    case("Extract with capped openings", lambda m: m.put("A", sleeve, lying),
         fluid("CFD.EXTRACT_PREPARED", cap_openings=True),
         {"box": [485, 10, 35, 515, 110, 65], "volume": math.pi * 15 ** 2 * 100}, SHAPES, 0.05)
    hollow = Part.makeBox(*SIZE).cut(Part.makeBox(80, 30, 20, V(10, 10, 10)))
    case("Extract a closed cavity", lambda m: m.put("A", hollow, FIRST), fluid("CFD.EXTRACT_INTERNAL"),
         {"box": [460, 20, 60, 490, 100, 80], "volume": 48000}, SHAPES)


def zones():
    def air(model):
        """x 100..1100; the tipped plate lies outside it before its Part is moved."""
        fluid_ = model.top("Air", (1000, 1000, 1000), at(100, -400, -400))
        region = model.run("SEM.VOLUME.CREATE", name="Air", role="fluid_volume", members=[fluid_.Name])
        if not region.succeeded:
            raise cases.Refused(region.message)

    def baffle(model):
        air(model)
        result = model.run("CFD.BAFFLE_DEFINE", object="Plate")
        payload(result, "baffle")
        return {"said to be outside": any("not inside a fluid" in w for w in result.warnings)}

    plate = Part.makePlane(40, 40)
    case("Baffle inside the fluid", lambda m: m.put("Plate", plate, at(300, 300, 300)), baffle,
         {"said to be outside": False}, SHAPES)
    case("Baffle outside the fluid", lambda m: m.put("Plate", plate, at(50, 0, 0), tip=2), baffle,
         {"said to be outside": True}, SHAPES)

    def rotating(**params):
        def act(model):
            return {"box": box(world(made(model, model.run("CFD.ROTATING_REGION", **params), "Rotating")))}
        return act

    case("Rotating zone in a held fluid", one,
         rotating(fluid="A", axis=[0, 0, 1], base=[mm(475), mm(60), mm(50)], radius=mm(10), height=mm(20)),
         {"box": [465, 50, 50, 485, 70, 70]}, tolerance=0.05)
    shaft = Part.makeCylinder(5, 20)
    case("Rotating zone round a held shaft",
         lambda m: (m.put("Shaft", shaft, at(300, 100, 50, (0, 1, 0), 90)), m.top("Air", (1000, 1000, 1000), at(0, -400, -400))),
         rotating(fluid="Air", axis_from="Shaft.Face1"), {"box": [300, 95, 45, 320, 105, 55]}, SHAPES, 0.05)


def cuts():
    def half(model):
        result = model.run("CFD.SYMMETRY_CUT", object="A", plane="YZ", offset=mm(480), verify_symmetry=False)
        return {"box": box(world(made(model, result, "SymmetryHalf")))}

    case("Symmetry cut at X = 480", one, half, {"box": [480, 10, 50, 500, 110, 90]})

    def oblique(model):
        result = model.run("CFD.SYMMETRY_CUT", object="A", plane="Custom", normal=[0, 1, 0], offset=mm(60), verify_symmetry=False)
        return {"box": box(world(made(model, result, "SymmetryHalf")))}

    case("Symmetry cut by a normal at Y = 60", one, oblique, {"box": [450, 60, 50, 500, 110, 90]})

    rod = Part.makeCylinder(20, 100)

    def sector(model):
        result = model.run("CFD.PERIODIC_SECTOR", object="A", angle=Quantity(90.0, "deg"), axis="Y",
                           base=[mm(500), mm(0), mm(50)], verify_periodicity=False)
        return {"box": box(world(made(model, result, "PeriodicSector")))}

    case("Periodic sector about Y", lambda m: m.put("A", rod, at(500, 10, 50, (1, 0, 0), -90)), sector,
         {"box": [500, 10, 30, 520, 110, 50]}, SHAPES, 0.05)

    def middle(model):
        return {"box": box(world(made(model, model.run("CFD.MIDSURFACE", object="A"), "Midsurface")))}

    case("Midsurface of a plate", lambda m: m.put("A", (100, 50, 2), FIRST), middle, {"box": [450, 10, 51, 500, 110, 51]})


if cases.wanted_to_run(__name__):
    raise SystemExit(cases.finish([interfaces, joined, openings, zones, cuts]))
