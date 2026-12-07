# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2724 / 2725 / 2726 / 2728: the follow-ups of the degenerate-loft scan (BUG-2722), over the MCP server.

- BUG-2724: the station-spacing rule measured every step along one averaged normal, so an elbow whose sections
  each turn 90 degrees was refused as LOFT_STATION_SPACING. Elbow lofts (3 x 90, 4 x 90 and 3 x 120 degrees, round
  sections) that OpenCascade builds right are valid in ``document_inspect`` with the volume of the swept elbow, and
  CAD.LOFT builds one; sections at one station, side by side in one plane, or out of order along an elbow are
  still LOFT_STATION_SPACING, in the document and through CAD.LOFT.
- BUG-2726: a guided loft (CAD.LOFT ``guides``, a Gordon surface) through a section of no size, a section that
  crosses itself, sections that cross each other or guides that all but coincide was built as one valid face that
  is pinched or folded through itself. CAD.LOFT and CAD.SURFACE.NETWORK refuse them with the loft pre-check codes,
  ``document_inspect`` reports such features already in a document (and what is built on them) not valid with
  ``degenerate_loft``, and re-attaching a section of a sound guided loft to one that crosses its neighbour is
  refused with the loft untouched. A sound guided loft builds and is valid.
- BUG-2725: the scan reads each loft's sections once: a repeat ``document_inspect`` / ``invalid_names`` describes no
  section, an edited section is described again (its loft only), and the verdict follows the edit both ways.
- BUG-2728: OpenCascade's wire compatibility step (Part::Loft CheckCompatibility, on by default) reverses a polygon
  section wrongly when the sections turn about 70 degrees or more per step: square-section elbows (3 x 90, 4 x 90,
  3 x 70 and 4 x 80 degrees) come out folded through themselves, with about half the volume or less, and are
  reported valid. ``document_inspect`` reports such a Part::Loft (and a PartDesign loft, if folded) not valid with
  LOFT_FAILED; CAD.LOFT (plain, thin, seams, re-loft) builds the same sections right, with the volume of the loft
  paired start to start, and refuses to build the folded one when the step is asked for.

Run with FoamCADCmd (run_checks.py --filter bug2724). Judged by [PASS]/[FAIL] lines; writes its record to
BUG2724_EVIDENCE (a file path) when set.
"""
import json
import math
import os
import sys
import tempfile
from pathlib import Path

import FoamApp
import Part

try:
    import foamcad  # noqa: F401 - the build's copy, when FoamCADCmd has it on the path
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

fails, records = [], []
RADIUS, BEND = 5.0, 40.0  # section radius and elbow radius (mm)
SIDE = 10.0  # side of the square sections (BUG-2728)
SQUARE_ELBOWS = (("Sq90x3", 90, 3), ("Sq90x4", 90, 4), ("Sq70x3", 70, 3), ("Sq80x4", 80, 4))


def check(label, ok, detail=""):
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, json.dumps(detail, default=str)[:500]), flush=True)
    records.append({"check": label, "pass": bool(ok), "detail": json.dumps(detail, default=str)[:3000]})
    ok or fails.append(label)
    return ok


def build_model(path):
    doc = FoamApp.newDocument("B2724")
    vec = FoamApp.Vector

    def ring(name, degrees, at=0.0, radius=RADIUS):
        """A circle across the elbow's path at `degrees` round the bend (its start on the outside of the bend)."""
        obj = doc.addObject("Part::Circle", name)
        obj.Radius = radius
        turn = FoamApp.Rotation(vec(0, 0, 1), degrees) * FoamApp.Rotation(vec(1, 0, 0), 90)
        t = math.radians(degrees)
        obj.Placement = FoamApp.Placement(vec(at + BEND * math.cos(t), BEND * math.sin(t), 0), turn)
        return obj

    def flat(name, x, y, z, radius=RADIUS):
        obj = doc.addObject("Part::Circle", name)
        obj.Radius = radius
        obj.Placement.Base = vec(x, y, z)
        return obj

    def loft(name, sections, reference=False):
        obj = doc.addObject("Part::Loft", name)
        obj.Sections, obj.Solid = sections, True
        if reference:  # the same sections paired start to start, without OCC's wire re-alignment
            obj.CheckCompatibility = False
            loft(name + "Ref", sections).CheckCompatibility = False
            obj.CheckCompatibility = True
        return obj

    # BUG-2724: elbows OCC builds right, and the spacing faults that must stay refused
    loft("Elbow90", [ring(f"e{k}", 90 * k) for k in range(3)])
    loft("Elbow90x4", [ring(f"f{k}", 90 * k, 200) for k in range(4)], reference=True)
    loft("Elbow120", [ring(f"g{k}", 120 * k, 400) for k in range(3)], reference=True)
    loft("Elbow60", [ring(f"h{k}", 60 * k, 600) for k in range(3)], reference=True)
    loft("ElbowOrder", [ring(f"o{k}", degrees, 800) for k, degrees in enumerate((0, 90, 45, 135))])
    loft("SameStation", [flat("s0", 1000, 0, 0), flat("s1", 1000, 0, 30, 4.0), flat("s2", 1000, 0, 30, 3.0)])
    loft("SideBySide", [flat("p0", 1200, 0, 0), flat("p1", 1220, 0, 0), flat("p2", 1220, 0, 30)])
    for k in range(3):  # sections for CAD.LOFT
        ring(f"ce{k}", 90 * k, 1400)
    for k, degrees in enumerate((0, 90, 45, 135)):
        ring(f"co{k}", degrees, 1600)

    # BUG-2728: square sections round the bend (at z = 500), lofted with OCC's compatibility step on and off
    def square(name, degrees, at, side=SIDE):
        t = math.radians(degrees)
        centre, across = vec(at + BEND * math.cos(t), BEND * math.sin(t), 500), vec(-math.sin(t), math.cos(t), 0)
        u, h = vec(0, 0, 1), side / 2.0
        v = across.cross(u)
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = Part.makePolygon([centre + u * a + v * b
                                      for a, b in ((-h, -h), (h, -h), (h, h), (-h, h), (-h, -h))])
        return obj

    for index, (name, turn, count) in enumerate(SQUARE_ELBOWS):
        loft(name, [square(f"{name}r{k}", turn * k, 200 * index) for k in range(count)], reference=True)
        for k in range(count):  # sections for CAD.LOFT
            square(f"{name}c{k}", turn * k, 1000 + 200 * index)
    for index, tag in enumerate(("on", "off", "thin", "seam", "relo")):  # 3 x 70 degrees: CAD.LOFT's own cases
        for k in range(3):
            square(f"sq{tag}{k}", 70 * k, 2000 + 200 * index)
    loft("SqRelo", [doc.getObject(f"sqrelo{k}") for k in range(3)])

    def sketch(body, name, degrees, at):
        sk = body.newObject("Sketcher::SketchObject", name)
        t, h = math.radians(degrees), SIDE / 2.0
        sk.Placement = FoamApp.Placement(vec(at + BEND * math.cos(t), BEND * math.sin(t), 500),
                                         FoamApp.Rotation(vec(0, 0, 1), degrees) * FoamApp.Rotation(vec(1, 0, 0), 90))
        corners = [vec(-h, -h, 0), vec(h, -h, 0), vec(h, h, 0), vec(-h, h, 0)]
        for k in range(4):
            sk.addGeometry(Part.LineSegment(corners[k], corners[(k + 1) % 4]), False)
        return sk

    body = doc.addObject("PartDesign::Body", "SqBody")
    pd = body.newObject("PartDesign::AdditiveLoft", "SqPD")
    pd.Profile = sketch(body, "sqpd0", 0, 3200)
    pd.Sections = [sketch(body, "sqpd1", 90, 3200), sketch(body, "sqpd2", 180, 3200)]

    # BUG-2726: curves of guided lofts, in the plane z = 0 at y >= 300
    def line(name, a, b):
        obj = doc.addObject("Part::Line", name)
        obj.X1, obj.Y1, obj.Z1, obj.X2, obj.Y2, obj.Z2 = (*a, *b)
        return obj

    def curve(name, points):
        spline = Part.BSplineCurve()
        spline.interpolate([vec(*p) for p in points])
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = spline.toShape()
        return obj

    s0, s1, s2 = (line(f"S{k}", (0, 300 + 60 * k, 0), (200, 300 + 60 * k, 0)) for k in range(3))
    ga, gb = line("Ga", (0, 300, 0), (0, 420, 0)), line("Gb", (200, 300, 0), (200, 420, 0))
    line("Gm", (100, 300, 0), (100, 420, 0))
    line("Gn", (100.00001, 300, 0), (100.00001, 420, 0))
    dip = curve("Dip", [(0, 340, 0), (100, 270, 0), (200, 340, 0)])  # crosses S0 between the guides
    bow = curve("Bow", [(0, 360, 0), (150, 360, 30), (100, 360, -30), (50, 360, 30), (200, 360, 0)])  # a loop
    size = 1.0e-4  # a section of no size: the guides run into one point
    pinch = line("Pinch", (100 - size / 2, 360, 0), (100 + size / 2, 360, 0))
    pa = curve("Pa", [(0, 300, 0), (100 - size / 2, 360, 0), (0, 420, 0)])
    pb = curve("Pb", [(200, 300, 0), (100 + size / 2, 360, 0), (200, 420, 0)])

    from foamcad.cad.network import NetworkSurfaceFeature

    def guided(name, sections, guides):
        obj = doc.addObject("Part::FeaturePython", name)
        NetworkSurfaceFeature.setup(obj, [(o, ["Edge1"]) for o in sections], [(o, ["Edge1"]) for o in guides],
                                    8, 0.01)
        return obj

    guided("RawSound", [s0, s1, s2], [ga, gb])
    fold = guided("RawFold", [s0, dip, s2], [ga, gb])
    guided("RawPinch", [s0, pinch, s2], [pa, pb])
    guided("RawBow", [s0, bow, s2], [ga, gb])
    thick = doc.addObject("Part::Extrusion", "OnFold")  # something built on the folded surface
    thick.Base, thick.Dir, thick.Solid = fold, vec(0, 0, 5), False
    doc.recompute()
    doc.saveAs(str(path))
    FoamApp.closeDocument(doc.Name)


def main():
    work = Path(tempfile.mkdtemp(prefix="b2724-"))
    build_model(work / "model.FCStd")
    sys.argv = ["mcp_entry.py", "--document", str(work / "model.FCStd"), "--checkpoints", str(work / "cp")]
    from foamcad.agent import mcp
    from foamcad.agent.codec import encode
    from foamcad.cad import handlers, loft_precheck
    from foamcad.facade import Quantity

    server = mcp.Server(mcp._service_from_arguments())
    ident = [0]

    def call(tool, **arguments):
        ident[0] += 1
        reply = json.loads(json.dumps(server.dispatch({"jsonrpc": "2.0", "id": ident[0], "method": "tools/call",
                                                       "params": {"name": tool, "arguments": arguments}}),
                                      default=str))
        result = reply.get("result", {})
        return (not result.get("isError") and "error" not in reply), result.get("structuredContent", reply)

    def revision():
        return call("workflow_state")[1]["revision"]

    def step(command_id, step_id, **params):
        return {"command_id": command_id, "schema_version": 1, "step_id": step_id, "params": encode(params)}

    def run(name, steps):
        ok, put = call("workflow_put", name=name, steps=steps, expected_revision=revision())
        if not ok:
            return False, put
        return call("workflow_run", name=name, expected_revision=revision())

    def objects():
        return {o["id"]: o for o in call("document_inspect")[1]["objects"]}

    server.dispatch({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "b2724", "version": "1"}}})

    def brief(entry):
        return {k: entry.get(k) for k in ("valid", "failed_checks", "loft_fault", "state", "invalid_since",
                                          "volume_mm3", "faces")}

    def wrong(entry, code, loft):
        fault = entry.get("loft_fault") or {}
        return (entry.get("valid") is False and "degenerate_loft" in (entry.get("failed_checks") or ())
                and fault.get("code") == code and fault.get("loft") == loft)

    def face_count(entry):
        return len(entry.get("faces") or ())

    def sound(entry):
        return (entry.get("valid") is True and "degenerate_loft" not in (entry.get("failed_checks") or ())
                and "loft_fault" not in entry and not entry.get("state"))

    def refused(result, code):
        error = result.get("error") or {}
        return result.get("ok") is False and error.get("code") == code

    # ---------------------------------------------------------------- BUG-2724: elbows
    seen = objects()
    area = math.pi * RADIUS ** 2
    # a loft through three sections is a parabola through their centres: the swept volume is 8/3 * bend * area
    swept = 8.0 / 3.0 * BEND * area
    elbow = seen["Elbow90"]
    check("BUG-2724 fixture: OCC builds the 3 x 90 degree elbow right (one solid, the swept volume within 0.5 %)",
          elbow.get("solids") == 1 and abs(elbow.get("volume_mm3", 0.0) - swept) <= 0.005 * swept,
          {"volume_mm3": elbow.get("volume_mm3"), "swept_mm3": round(swept, 3)})
    check("BUG-2724: the 3 x 90 degree elbow is valid, with no loft fault (was LOFT_STATION_SPACING)",
          sound(elbow), brief(elbow))
    for name, turn in (("Elbow90x4", "4 x 90"), ("Elbow120", "3 x 120"), ("Elbow60", "3 x 60")):
        entry, reference = seen[name], seen[name + "Ref"].get("volume_mm3", 0.0)
        check(f"BUG-2724: the {turn} degree elbow is valid, with no loft fault, and the solid its sections make "
              f"paired start to start (volume within 0.5 %)",
              sound(entry) and entry.get("solids") == 1 and reference > 2 * BEND * area
              and abs(entry.get("volume_mm3", 0.0) - reference) <= 0.005 * reference,
              {**brief(entry), "reference_mm3": reference})
    check("BUG-2724: elbow sections listed out of order (0, 90, 45, 135 degrees) are still LOFT_STATION_SPACING",
          wrong(seen["ElbowOrder"], "LOFT_STATION_SPACING", "ElbowOrder")
          and seen["ElbowOrder"]["loft_fault"].get("station") == 2
          and "behind" in seen["ElbowOrder"]["loft_fault"].get("message", ""), brief(seen["ElbowOrder"]))
    check("BUG-2724: two sections at one station are still not valid (here the kernel itself refuses the loft)",
          seen["SameStation"].get("valid") is not True and bool(seen["SameStation"].get("failed_checks")),
          brief(seen["SameStation"]))
    check("BUG-2724: two sections side by side in one plane are still LOFT_STATION_SPACING",
          wrong(seen["SideBySide"], "LOFT_STATION_SPACING", "SideBySide"), brief(seen["SideBySide"]))
    ok, built = run("elbow", [step("CAD.LOFT", "loft", name="CadElbow", sections=["ce0", "ce1", "ce2"])])
    made = objects().get("CadElbow", {})
    check("BUG-2724: CAD.LOFT builds the 3 x 90 degree elbow, valid, with the swept volume",
          ok and built.get("ok") is True and sound(made) and abs(made.get("volume_mm3", 0.0) - swept) <= 0.005 * swept,
          built.get("error") or brief(made))
    names = set(objects())
    ok, result = run("order", [step("CAD.LOFT", "loft", name="CadOrder", sections=["co0", "co1", "co2", "co3"])])
    check("BUG-2724: CAD.LOFT still refuses elbow sections listed out of order as LOFT_STATION_SPACING",
          refused(result, "LOFT_STATION_SPACING") and set(objects()) == names, result.get("error") or result)
    ok, result = run("same", [step("CAD.LOFT", "loft", name="CadSame", sections=["s0", "s1", "s2"])])
    check("BUG-2724: CAD.LOFT still refuses two sections at one station as LOFT_STATION_SPACING",
          refused(result, "LOFT_STATION_SPACING") and set(objects()) == names, result.get("error") or result)

    # ---------------------------------------------------------------- BUG-2728: polygon sections round a bend
    seen = objects()
    square_swept = 8.0 / 3.0 * BEND * SIDE ** 2  # as for the round elbow: a parabola through three centres

    def near(value, reference, share=0.005):
        return reference > 0 and abs((value or 0.0) - reference) <= share * reference

    check("BUG-2728 fixture: the 3 x 90 degree square elbow paired start to start has the swept volume (0.5 %)",
          near(seen["Sq90x3Ref"].get("volume_mm3"), square_swept) and sound(seen["Sq90x3Ref"]),
          {**brief(seen["Sq90x3Ref"]), "swept_mm3": round(square_swept, 3)})
    for name, turn, count in SQUARE_ELBOWS:
        entry, reference = seen[name], seen[name + "Ref"]
        volumes = {"volume_mm3": entry.get("volume_mm3"), "reference_mm3": reference.get("volume_mm3")}
        check(f"BUG-2728 fixture: OCC builds the {count} x {turn} degree square elbow wrong with its compatibility "
              f"step on (volume off the reference by more than 20 %) and with no error state",
              not near(entry.get("volume_mm3"), reference.get("volume_mm3"), 0.2) and not entry.get("state"),
              {**volumes, "state": entry.get("state")})
        check(f"BUG-2728: the folded {count} x {turn} degree square elbow (Part::Loft) is not valid (LOFT_FAILED), "
              f"and the one paired start to start is valid",
              wrong(entry, "LOFT_FAILED", name) and sound(reference), {**brief(entry), **volumes})
    pd, pd_body = seen["SqPD"], seen["SqBody"]
    check("BUG-2728: a PartDesign loft over the 3 x 90 degree square elbow is never valid and wrong: it has the "
          "swept volume and is valid, or is not valid (LOFT_FAILED), and its Body with it",
          (near(pd.get("volume_mm3"), square_swept) and sound(pd) and sound(pd_body))
          or (wrong(pd, "LOFT_FAILED", "SqPD") and wrong(pd_body, "LOFT_FAILED", "SqPD")),
          {"loft": brief(pd), "body": brief(pd_body), "swept_mm3": round(square_swept, 3)})
    check("BUG-2728: invalid_names lists the folded lofts and not their references",
          {n for n, _, _ in SQUARE_ELBOWS} <= set(handlers.invalid_names(FoamApp.ActiveDocument))
          and not {n + "Ref" for n, _, _ in SQUARE_ELBOWS} & set(handlers.invalid_names(FoamApp.ActiveDocument)),
          sorted(handlers.invalid_names(FoamApp.ActiveDocument)))
    for name, turn, count in SQUARE_ELBOWS:
        reference = seen[name + "Ref"].get("volume_mm3", 0.0)
        ok, built = run(f"sq{name}", [step("CAD.LOFT", "loft", name="Cad" + name,
                                           sections=[f"{name}c{k}" for k in range(count)])])
        made = objects().get("Cad" + name, {})
        check(f"BUG-2728: CAD.LOFT builds the {count} x {turn} degree square elbow right: valid, one solid, the "
              f"reference volume within 0.5 %",
              ok and built.get("ok") is True and sound(made) and made.get("solids") == 1
              and near(made.get("volume_mm3"), reference),
              built.get("error") or {**brief(made), "reference_mm3": reference, "warnings": built.get("warnings")})
    names, turned = set(objects()), seen["Sq70x3Ref"].get("volume_mm3", 0.0)  # the 3 x 70 degree reference
    ok, result = run("sqon", [step("CAD.LOFT", "loft", name="CadSqOn", check_compatibility=True,
                                   sections=["sqon0", "sqon1", "sqon2"])])
    check("BUG-2728: CAD.LOFT with check_compatibility true refuses the folded loft (LOFT_FAILED) and leaves "
          "nothing behind", refused(result, "LOFT_FAILED") and set(objects()) == names, result.get("error") or result)
    ok, built = run("sqoff", [step("CAD.LOFT", "loft", name="CadSqOff", check_compatibility=False,
                                   sections=["sqoff0", "sqoff1", "sqoff2"])])
    made = objects().get("CadSqOff", {})
    check("BUG-2728: CAD.LOFT with check_compatibility false builds the 3 x 70 degree square elbow right",
          ok and built.get("ok") is True and sound(made) and near(made.get("volume_mm3"), turned),
          built.get("error") or {**brief(made), "reference_mm3": turned})
    wall = 1.0
    hollow = turned * (1.0 - ((SIDE - 2 * wall) / SIDE) ** 2)  # the same path, the wall's share of the section
    ok, built = run("sqthin", [step("CAD.LOFT", "loft", name="CadSqThin", thin=Quantity(wall, "mm"),
                                    thin_side="inside", sections=["sqthin0", "sqthin1", "sqthin2"])])
    made = objects().get("CadSqThin", {})
    check("BUG-2728: a thin CAD.LOFT over the 3 x 70 degree square elbow (1 mm wall, inside) is valid with the "
          "volume of the reference's wall within 2 %",
          ok and built.get("ok") is True and sound(made) and near(made.get("volume_mm3"), hollow, 0.02),
          built.get("error") or {**brief(made), "wall_mm3": round(hollow, 3)})
    ok, built = run("sqseam", [step("CAD.LOFT", "loft", name="CadSqSeam",
                                    sections=["sqseam0", "sqseam1", "sqseam2"],
                                    seams=[f"sqseam{k}.Vertex1" for k in range(3)])])
    made = objects().get("CadSqSeam", {})
    check("BUG-2728: CAD.LOFT with seams over the 3 x 70 degree square elbow is valid with the reference volume "
          "within 2 %",
          ok and built.get("ok") is True and sound(made) and near(made.get("volume_mm3"), turned, 0.02),
          built.get("error") or {**brief(made), "reference_mm3": turned})
    ok, built = run("sqrelo", [step("CAD.LOFT", "loft", target="SqRelo", normalize={"tolerance": Quantity(0.5, "mm")})])
    made = objects().get("SqRelo", {})
    check("BUG-2728: re-lofting the folded 3 x 70 degree square elbow in place (normalize) is never valid and "
          "wrong: it ends valid with the reference volume within 5 %, or the loft stays not valid",
          (built.get("ok") is True and sound(made) and near(made.get("volume_mm3"), turned, 0.05))
          or made.get("valid") is False, {"error": built.get("error"), **brief(made), "reference_mm3": turned})

    # ---------------------------------------------------------------- BUG-2726: guided lofts
    seen = objects()
    raw = {n: seen[n] for n in ("RawSound", "RawFold", "RawPinch", "RawBow")}
    check("BUG-2726 fixture: the Gordon builder made every guided loft one face with no error state (the "
          "wrong-but-valid case, not a recompute failure)",
          all(face_count(e) == 1 and not e.get("state") for e in raw.values()),
          {n: brief(e) for n, e in raw.items()})
    check("BUG-2726: a sound guided loft in the document is valid, with no loft fault", sound(raw["RawSound"]),
          brief(raw["RawSound"]))
    check("BUG-2726: a guided loft whose sections cross each other is not valid (degenerate_loft, "
          "LOFT_STATION_SPACING)", wrong(raw["RawFold"], "LOFT_STATION_SPACING", "RawFold"), brief(raw["RawFold"]))
    check("BUG-2726: a guided loft through a section of no size is not valid (LOFT_SECTION_DEGENERATE)",
          wrong(raw["RawPinch"], "LOFT_SECTION_DEGENERATE", "RawPinch"), brief(raw["RawPinch"]))
    check("BUG-2726: a guided loft through a section that crosses itself is not valid "
          "(LOFT_SECTION_SELF_INTERSECTING)", wrong(raw["RawBow"], "LOFT_SECTION_SELF_INTERSECTING", "RawBow"),
          brief(raw["RawBow"]))
    check("BUG-2726: what is built on the folded guided loft is not valid either, since that loft",
          wrong(seen["OnFold"], "LOFT_STATION_SPACING", "RawFold")
          and seen["OnFold"].get("invalid_since") == "RawFold", brief(seen["OnFold"]))

    names = set(seen)
    for label, code, params in (
            ("sections that cross each other", "LOFT_STATION_SPACING",
             dict(sections=["S0", "Dip", "S2"], guides=["Ga", "Gb"])),
            ("a section of no size", "LOFT_SECTION_DEGENERATE", dict(sections=["S0", "Pinch", "S2"],
                                                                  guides=["Pa", "Pb"])),
            ("a section that crosses itself", "LOFT_SECTION_SELF_INTERSECTING",
             dict(sections=["S0", "Bow", "S2"], guides=["Ga", "Gb"])),
            ("two guides 1e-5 mm apart", "LOFT_STATION_SPACING",
             dict(sections=["S0", "S1", "S2"], guides=["Ga", "Gm", "Gn", "Gb"])),
            ("the same section twice", "LOFT_STATION_SPACING",
             dict(sections=["S0", "S1", "S1", "S2"], guides=["Ga", "Gb"]))):
        ok, result = run("guided_bad", [step("CAD.LOFT", "loft", name="GuidedBad", **params)])
        check(f"BUG-2726: CAD.LOFT guides over {label} is refused as {code}", refused(result, code),
              result.get("error") or result)
    ok, result = run("network_bad", [step("CAD.SURFACE.NETWORK", "net", name="NetBad", profiles=["S0", "Dip", "S2"],
                                          guides=["Ga", "Gb"])])
    check("BUG-2726: CAD.SURFACE.NETWORK (the same Gordon builder) refuses crossing profiles as "
          "LOFT_STATION_SPACING", refused(result, "LOFT_STATION_SPACING"), result.get("error") or result)
    check("BUG-2726: the refused builders left no object behind", set(objects()) == names,
          sorted(set(objects()) - names))
    ok, result = run("guided_good", [step("CAD.LOFT", "loft", name="Guided", sections=["S0", "S1", "S2"],
                                          guides=["Ga", "Gb"])])
    good = objects().get("Guided", {})
    check("BUG-2726: CAD.LOFT guides over sound sections builds one valid face of the right area (200 x 120 mm)",
          ok and result.get("ok") is True and sound(good) and face_count(good) == 1
          and abs(good["faces"][0].get("area_mm2", 0.0) - 24000.0) <= 1.0, result.get("error") or brief(good))
    ok, result = run("reattach", [step("CAD.FEATURE.EDIT", "edit", object="Guided", reattach_property="Profiles",
                                       reattach_replace="S1", reattach_to="Dip", on_failure="refuse")])
    after = objects().get("Guided", {})
    check("BUG-2726: re-attaching a section of the guided loft to one that crosses its neighbour is refused, "
          "naming the fold", result.get("ok") is False
          and "touch or cross" in str((result.get("error") or {}).get("message")), result.get("error") or result)
    check("BUG-2726: the refused edit left the guided loft as it was (same area, valid)",
          sound(after) and after.get("faces") == good.get("faces"), brief(after))

    # ---------------------------------------------------------------- BUG-2725: one read per loft
    doc = FoamApp.ActiveDocument if FoamApp.ActiveDocument is not None else next(iter(FoamApp.listDocuments().values()))
    lofts = [o.Name for o in loft_precheck.features(doc)]
    described = []
    readers = {name: getattr(loft_precheck, name) for name in ("describe", "describe_curve")}

    def counting(name):
        def reader(target, *rest):
            described.append(getattr(target, "Name", target))
            return readers[name](target, *rest)
        return reader

    for name in readers:
        setattr(loft_precheck, name, counting(name))
    try:
        first = sorted(handlers.invalid_names(doc))
        objects()
        described.clear()
        again = sorted(handlers.invalid_names(doc))
        repeat = objects()
        check(f"BUG-2725: a repeat invalid_names and document_inspect over {len(lofts)} lofts describe no section",
              described == [] and again == first and len(lofts) >= 16, {"described": described[:8], "lofts": lofts})
        check("BUG-2725: the reused verdicts are the same ones (the wrong lofts stay not valid, the sound stay "
              "valid)", all(n in again for n in ("ElbowOrder", "SameStation", "SideBySide", "RawFold", "RawPinch",
                                                 "RawBow"))
              and not any(n in again for n in ("Elbow90", "Elbow90x4", "Elbow120", "RawSound", "Guided"))
              and sound(repeat["Elbow90"]) and wrong(repeat["RawFold"], "LOFT_STATION_SPACING", "RawFold"), again)
        # a section edited in the document itself (as the GUI or a script does): Elbow60's middle ring
        doc.getObject("h1").Radius = 1e-6
        doc.recompute()
        described.clear()
        after = sorted(handlers.invalid_names(doc))
        check("BUG-2725: after one section is edited only its lofts are read again, and the verdict follows the edit",
              sorted(set(after) - set(first)) == ["Elbow60", "Elbow60Ref"]
              and sorted(described) == ["h0", "h0", "h1", "h1", "h2", "h2"],
              {"described": described, "new": sorted(set(after) - set(first))})
        described.clear()
        shrunk = objects()
        check("BUG-2725: the new verdict is reused in turn (document_inspect: LOFT_SECTION_DEGENERATE, no section "
              "described)", wrong(shrunk["Elbow60"], "LOFT_SECTION_DEGENERATE", "Elbow60") and described == []
              and sorted(handlers.invalid_names(doc)) == after, {"described": described, **brief(shrunk["Elbow60"])})
        doc.getObject("h1").Radius = RADIUS
        doc.recompute()
        check("BUG-2725: giving the section its size back makes the loft valid again",
              sorted(handlers.invalid_names(doc)) == first and sound(objects()["Elbow60"]),
              sorted(handlers.invalid_names(doc)))
    finally:
        for name, reader in readers.items():
            setattr(loft_precheck, name, reader)

    if os.environ.get("BUG2724_EVIDENCE"):
        Path(os.environ["BUG2724_EVIDENCE"]).write_text(json.dumps({"fails": fails, "checks": records}, indent=1))
    print("bug2724_loft_followup: %d pass, %d fail" % (len(records) - len(fails), len(fails)), flush=True)
    if fails:
        raise SystemExit(1)


main()
