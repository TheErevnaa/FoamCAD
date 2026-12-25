# SPDX-License-Identifier: LGPL-2.1-or-later
"""Measure, interference, clearance, wall thickness, compare, draft and the prep reports give the places the model
shows, whatever moved containers hold the bodies (PLAN-038 F-10-1, prep part of F-11-3).

Every wanted number is calculated. The lines marked (control) have nothing moved above the bodies and pass before the
cure as well. Run: Distribution/run_checks.py --filter p38_placed_measure_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import Part  # noqa: E402

import p38_placed_cases as cases  # noqa: E402
from p38_placed_cases import SHAPES, V, at, bounds, case, mm, payload  # noqa: E402

SIZE, CUBE = (100, 50, 40), (10, 10, 10)
#: The 100 x 50 x 40 box standing at x 450..500, y 10..110, z 50..90
STAND = at(500, 10, 50, (0, 0, 1), 90)


def one(model):
    model.put("A", SIZE, STAND)


def apart(model):
    """x 0..10 and x 130..140: gap 120, centres 130."""
    model.put("A", CUBE)
    model.put("B", CUBE, at(130))


def alike(model):
    """The same two bodies, tipped alike: at one place before their Parts are moved."""
    model.put("A", CUBE, tip=0)
    model.put("B", CUBE, at(130), tip=0)


def overlapping(model):
    """x 200..210 and x 205..215: 500 mm3 in common."""
    model.put("A", CUBE, at(200))
    model.put("B", CUBE, at(205))


def tilted(model):
    model.put("A", CUBE)
    model.put("B", CUBE, at(130, 0, 0, (0, 1, 0), 30))


def measured(*entities, **params):
    return lambda model: payload(model.run("CAD.MEASURE", **({"entities": list(entities)} if entities else {}), **params),
                                 "measurement")


def measure():
    distances = {"min_distance_mm": 120, "centre_distance_mm": 130}
    case("Measure two bodies", apart, measured("A", "B"), distances)
    case("Measure two faces", apart, measured("A.Face6", "B.Face6"), distances, SHAPES)
    case("Measure the angle of two faces", tilted, measured("A.Face6", "B.Face6"), {"angle_deg": 30}, SHAPES)

    def body(model):
        got = measured(target="A")(model)
        return {"volume": got["volume_mm3"], "centre": got["center_of_mass_mm"], "box": bounds(got["bounding_box_mm"])}

    case("Measure one body", one, body,
         {"volume": 200000, "centre": [475, 60, 70], "box": [450, 10, 50, 500, 110, 90]})

    def section(model):
        got = measured(target="A", section_plane="XY", section_offset=mm(60))(model)["section"]
        return {"area": got["area_mm2"], "centre": got["centroid_mm"]}

    case("Measure the section at Z = 60", one, section, {"area": 5000, "centre": [475, 60, 60]})


def pairs():
    def clearance(model):
        got = payload(model.run("CAD.CLEARANCE", targets=["A", "B"]), "clearance_report")
        points = got["pairs"][0]["witness_points_mm"]
        return {"clearance": got["minimum_clearance_mm"], "x of the points": sorted(p[0] for p in points)}

    case("Clearance", apart, clearance, {"clearance": 120, "x of the points": [10, 130]})

    def interference(model):
        got = payload(model.run("CAD.INTERFERENCE", targets=["A", "B"]), "interference_report")
        return {"count": got["interference_count"], "common": got["pairs"][0]["common_volume_mm3"]}

    case("Interference of bodies apart", alike, interference, {"count": 0, "common": 0})
    case("Interference of bodies that overlap", overlapping, interference, {"count": 1, "common": 500})

    def compare(model):
        got = payload(model.run("CAD.COMPARE.BODIES", target="A", reference="B"), "part_comparison")
        return {"identical": got["identical"], "common": got["volume"]["common"], "added": got["volume"]["added"]}

    case("Compare bodies apart", alike, compare, {"identical": False, "common": 0, "added": 1000})
    case("Compare bodies at one place", lambda m: (m.put("A", SIZE, STAND), m.put("B", SIZE, STAND)), compare,
         {"identical": True, "common": 200000, "added": 0})


def body_reports():
    def thickness(model):
        got = payload(model.run("CAD.WALL_THICKNESS", target="A"), "wall_thickness_report")
        low, high = (450, 10, 50), (500, 110, 90)
        points = [c["point_mm"] for c in got["candidates"]]
        return {"points on the body": bool(points) and all(
            lo - 1e-3 <= c <= hi + 1e-3 for p in points for lo, c, hi in zip(low, p, high))}

    case("Wall thickness points", one, thickness, {"points on the body": True})

    def draft(model):
        got = payload(model.run("CAD.ANALYZE.DRAFT", target="A", pull_direction="Z"), "draft_analysis")
        return {r["face"]: r["max_deg"] for r in got["faces"]}

    case("Draft along Z", one, draft,
         {"Face1": 0, "Face2": 0, "Face3": 0, "Face4": 0, "Face5": -90, "Face6": 90}, SHAPES)


def prep():
    def deviation(model):
        got = payload(model.run("PREP.ANALYZE", target="A", reference="B", surface_quality=["deviation"]), "deviation")
        return {"max": got["max_mm"]}

    case("Deviation from a reference 290 mm away",
         lambda m: (m.put("A", SIZE, STAND), m.put("B", SIZE, at(500, 300, 50, (0, 0, 1), 90))), deviation, {"max": 290})

    drilled = Part.makeBox(*SIZE).cut(Part.makeCylinder(3, 40, V(30, 25, 0)))

    def hole(model):
        got = payload(model.run("PREP.DEFEATURE.HOLE", target="A", max_diameter=mm(8)), "prep_review")
        return {"centre": got["findings"][0]["centre"]}

    case("Place of a removed hole", lambda m: m.put("A", drilled, STAND), hole, {"centre": [475, 40, 70]}, SHAPES)

    solid = Part.makeBox(*SIZE)
    tray = Part.Shell([f for f in solid.Faces if f.CenterOfMass.z < 39])

    def opening(model):
        got = payload(model.run("PREP.ANALYZE", target="A"), "diagnosis")
        return {"centres": [o["centre_mm"] for o in got["openings"]]}

    case("Place of an opening", lambda m: m.put("A", tray, STAND), opening, {"centres": [[475, 60, 90]]}, SHAPES)


if cases.wanted_to_run(__name__):
    raise SystemExit(cases.finish([measure, pairs, body_reports, prep]))
