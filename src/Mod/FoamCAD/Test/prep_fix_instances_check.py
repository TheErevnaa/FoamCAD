# SPDX-License-Identifier: LGPL-2.1-or-later
"""PREP.FIX on some instances of a finding, native check (FoamCADCmd; PLAN-021 lane 1FG for lane 3A, A2-08).

A slab with a raised band 0.005 mm high: Check reports GEOM.SLIVER_FACES at Face4 and Face6 (the band's two
walls) and GEOM.SHORT_EDGES at their ends.  "Fix this one" (instances) and "Fix all except" (exclude) remove
one wall and a re-analyse still reports the other; one DOC.HISTORY.UNDO takes the fix back; the default
fixes both (today's Fix all); an unknown instance and a partial limit on a whole-body fix are refused and
change nothing.
Run:  FoamCADCmd Test/prep_fix_instances_check.py
"""
from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001

import Part  # noqa: E402
from FoamApp import Vector as V  # noqa: E402

from foamcad.prep import diagnose  # noqa: E402
from foamcad.prep import register_all as register_prep  # noqa: E402

S = 0.005
SLIVER = "GEOM.SLIVER_FACES"


def band():
    pts = [V(0, 0, 0), V(90, 0, 0), V(90, 0, 10), V(60, 0, 10), V(60, 0, 10 + S), V(30, 0, 10 + S),
           V(30, 0, 10), V(0, 0, 10), V(0, 0, 0)]
    return Part.Face(Part.makePolygon(pts)).extrude(V(0, 50, 0))


def main():
    env = Env("fixinstances")
    register_prep(env.facade)
    obj = env.doc.addObject("Part::Feature", "Band")
    obj.Shape = band()
    env.doc.recompute()

    def findings(name):
        # diagnose directly, as PREP.ANALYZE does: a facade read would sit on top of the fix and block its undo
        payload = diagnose.analyze(env.obj(name).Shape, name).to_dict()
        return {f["id"]: f for f in payload["findings"]}

    def sliver_walls(name):  # x of each sliver face's centre: 30 = Face6, 60 = Face4 of Band
        shape = env.obj(name).Shape
        faces = findings(name).get(SLIVER, {}).get("evidence", {}).get("faces", [])
        return sorted(round(shape.Faces[i - 1].CenterOfMass.x) for i in faces)

    def state():
        return env.graph.head, sorted(o.Name for o in env.doc.Objects)

    before = findings("Band")
    check(before.get(SLIVER, {}).get("evidence", {}).get("faces") == [4, 6] and "GEOM.SHORT_EDGES" in before,
          f"Check reports slivers Face4, Face6 and short edges: {[(k, v.get('evidence')) for k, v in before.items()]}")
    check(sliver_walls("Band") == [30, 60], f"the walls are at x = 30 and 60: {sliver_walls('Band')}")
    start = state()

    def fixed(label, expect, **params):
        head = env.graph.head
        r = env.run("PREP.FIX", target="Band", **params)
        ok = r.succeeded or r.needs_review
        name = r.created[0].identifier if ok and r.created else None
        walls = sliver_walls(name) if name else None
        check(ok and name and env.graph.get(env.graph.head).parent == head and walls == expect,
              f"{label}: one revision, slivers left at x = {walls} (want {expect}): {r.message}")
        report = next((a.payload for a in r.artifacts if a.kind == "fix_report"), {})
        print("    stages:", [(s["stage"], s["status"], s["message"][:160]) for s in report.get("stages", [])], flush=True)
        undo = env.run("DOC.HISTORY.UNDO")
        check(undo.succeeded and state()[1] == start[1] and sliver_walls("Band") == [30, 60],
              f"{label}: one DOC.HISTORY.UNDO restores the band ({undo.message})")
        return report

    def refused(label, code, fragment, **params):
        r = env.run("PREP.FIX", target="Band", quiet=True, **params)
        check(not (r.succeeded or r.needs_review) and r.error_code == code and fragment in (r.message or "")
              and state() == start, f"{label}: refused {r.error_code}, nothing changed: {r.message}")

    print("[1] Fix this one / Fix all except")
    report = fixed("instances Face6 (Fix this one)", [60], instances=[{"finding": SLIVER, "element": "Face6"}])
    check(report.get("limited") == {SLIVER: {"fix": ["Face6"], "leave": ["Face4"]}},
          f"the report says what was limited: {report.get('limited')}")
    fixed("exclude Face4 (Fix all except)", [60], exclude=[{"finding": SLIVER, "element": "Face4"}])
    fixed("instances Face6, min_feature given (no whole-body edge pass)", [60],
          instances=[{"finding": SLIVER, "element": "Face6"}], min_feature=mm(1))
    # Removing the x = 60 wall alone levels the whole band, which would take the x = 30 wall too: the stage
    # says so and nothing is fixed, rather than fixing the instance left alone.
    r = env.run("PREP.FIX", target="Band", instances=[{"finding": SLIVER, "element": "Face4"}])
    report = next((a.payload for a in r.artifacts if a.kind == "fix_report"), {})
    stage = (report.get("stages") or [{}])[0]
    check(stage.get("status") == "refused" and "left alone" in stage.get("message", "") and not r.created
          and sliver_walls("Band") == [30, 60],
          f"instances Face4: the stage refuses to take Face6 with it, nothing changes: {stage.get('message')}")
    start = state()

    print("[2] default unchanged")
    fixed("no instances (Fix all)", [], findings=[SLIVER])

    print("[3] refusals")
    refused("an unknown instance", "INVALID_INPUT", "Face4, Face6",
            instances=[{"finding": SLIVER, "element": "Face9"}])
    refused("a finding the body does not have", "INVALID_INPUT", "GEOM.THIN_GAP",
            exclude=[{"finding": "GEOM.THIN_GAP"}])
    refused("a partial limit on short edges (no per-edge fix)", "UNSUPPORTED_OPERATION", "whole body",
            instances=[{"finding": "GEOM.SHORT_EDGES", "element": "Edge12"}])
    refused("exclude a sliver while min_feature collapses every short edge", "UNSUPPORTED_OPERATION",
            "short edge", exclude=[{"finding": SLIVER, "element": "Face6"}], min_feature=mm(0.01))
    refused("every instance excluded", "", "excluded", findings=[SLIVER],
            exclude=[{"finding": SLIVER}])

    print("[4] PREP.REMOVE_SMALL faces")
    r = env.run("PREP.REMOVE_SMALL", target="Band", faces=[6])
    name = r.created[0].identifier if r.created else None
    check(name and sliver_walls(name) == [60], f"faces=[6] removes the x = 30 wall only: "
                                               f"{sliver_walls(name) if name else r.message}")
    finish("PREP_FIX_INSTANCES")


main()
