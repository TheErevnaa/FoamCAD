# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-C (BUG-2765 Sketcher half, BUG-2844): every new typed Sketcher op over MCP, headless.

A stdio MCP server runs, step by step (workflow_put + workflow_run per step), every op the Sketch tab's stock
tools now have: Attach, Reorient, Merge, Mirror Sketch, Oblong (RECTANGLE corner_radius), Point (GEOMETRY.CREATE
point), 3-point circle and arc (GEOMETRY.CREATE through), Polyline, Slot, Arc Slot, Polygon, Split, Join, Carbon
Copy, Construction, Driving/Reference, and chamfer by distance and angle. Pass: every step commits, its artifact
carries what was asked (the solver status shows no conflict), the new sketches are in document_inspect, and a bad
call is refused over MCP with its reason.

Run: python Distribution/run_checks.py --filter sketch_native_mcp_p24_check --no-units --no-native
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcp_journey_common as J  # noqa: E402

lane = J.Lane("sketch_native_mcp_p24_check")
OUT = Path(os.environ.get("P24_CHECK_EVIDENCE") or tempfile.mkdtemp(prefix="p24-4c-")) / "sketch_native_mcp"
mm, S = J.mm, J.step
deg = lambda v: J.codec()[3](float(v), "deg")  # noqa: E731
P = lambda x, y: [mm(x), mm(y)]  # noqa: E731

STEPS = [
    S("CAD.PRIMITIVE.CREATE", "Box", kind="box", name="Box", length=mm(20), width=mm(20), height=mm(10)),
    S("CAD.SKETCH.CREATE", "SkA", name="SkA", plane="XY"),
    S("CAD.SKETCH.CREATE", "SkB", name="SkB", plane="XY"),
    S("CAD.SKETCH.GEOMETRY.CREATE", "Point", sketch="SkA", geometry="point", center=P(30, 30)),
    S("CAD.SKETCH.SLOT", "Slot", sketch="SkA", points=[P(0, 0), P(10, 0)], radius=mm(2)),
    S("CAD.SKETCH.ARC_SLOT", "ArcSlot", sketch="SkA", center=P(0, 20), radius=mm(8), start_angle=deg(10),
      end_angle=deg(120), width=mm(3), ends="flat"),
    S("CAD.SKETCH.POLYGON", "Polygon", sketch="SkA", sides=5, center=P(-20, 0), corner=P(-15, 0)),
    S("CAD.SKETCH.POLYLINE", "Polyline", sketch="SkA", points=[P(40, 0), P(50, 0), P(50, 6)], closed=True),
    S("CAD.SKETCH.GEOMETRY.CREATE", "Circle3", sketch="SkA", geometry="circle",
      through=[P(60, 0), P(64, 4), P(68, 0)]),
    S("CAD.SKETCH.GEOMETRY.CREATE", "Arc3", sketch="SkA", geometry="arc",
      through=[P(60, 20), P(64, 24), P(68, 20)]),
    S("CAD.SKETCH.RECTANGLE", "Oblong", sketch="SkB", points=[P(0, 0), P(12, 6)], corner_radius=mm(1.5)),
    S("CAD.SKETCH.GEOMETRY.CREATE", "L1", sketch="SkB", geometry="line", start=P(20, 0), end=P(30, 0)),
    # SkB: the oblong is geometry 0..7 and its 2 corner points 8..9, so the line is 10
    S("CAD.SKETCH.SPLIT", "Split", sketch="SkB", geometry=10, point=P(24, 0)),
    S("CAD.SKETCH.JOIN", "Join", sketch="SkB", geometry=[10, 11], continuity="g0"),
    S("CAD.SKETCH.GEOMETRY.CREATE", "L2", sketch="SkB", geometry="line", start=P(40, 0), end=P(50, 0)),
    S("CAD.SKETCH.GEOMETRY.CREATE", "L3", sketch="SkB", geometry="line", start=P(40, 0), end=P(40, 8)),
    {"step_id": "Chamfer"},  # built in the run: its two lines' indices come from the steps before it
    S("CAD.SKETCH.CONSTRUCTION", "Cons", sketch="SkA", geometry=[0], construction=True),
    S("CAD.SKETCH.CONSTRAINT.ADD", "Dim", sketch="SkB", constraint="distance", geometry=0, value=mm(9)),
    {"step_id": "Drive"},  # built in the run: the dimension's number comes from the Dim step
    S("CAD.SKETCH.MERGE", "Merge", sketches=["SkA", "SkB"], name="Merged"),
    S("CAD.SKETCH.MIRROR_SKETCH", "Mirror", sketch="SkA", about="y_axis", name="Mirrored"),
    S("CAD.SKETCH.CREATE", "SkC", name="SkC", plane="XY"),
    S("CAD.SKETCH.CARBON_COPY", "Copy", sketch="SkC", source="SkA", construction=True),
    S("CAD.SKETCH.REORIENT", "Reorient", sketch="SkC", plane="XZ", reverse=True, offset=mm(4)),
    S("CAD.SKETCH.CREATE", "SkD", name="SkD", plane="XY"),
    S("CAD.SKETCH.ATTACH", "Attach", sketch="SkD", support=["Box.Face6"]),
]
KINDS = {"Point": "sketch_geometry", "Slot": "sketch_slot", "ArcSlot": "sketch_arc_slot",
         "Polygon": "sketch_polygon", "Polyline": "sketch_polyline", "Circle3": "sketch_geometry",
         "Arc3": "sketch_geometry", "Oblong": "sketch_rectangle", "Split": "sketch_split", "Join": "sketch_join",
         "Chamfer": "sketch_chamfer", "Cons": "sketch_construction", "Drive": "sketch_constraint_driving",
         "Merge": "sketch_merge", "Mirror": "sketch_mirror_sketch", "Copy": "sketch_carbon_copy",
         "Reorient": "sketch_reorient", "Attach": "sketch_attach"}


def step_result(result, step_id):
    return next((s for s in result.get("steps", []) if s.get("step_id") == step_id), {})


def payload(step, kind):
    found = [a["payload"] for a in step.get("artifacts", []) if a.get("kind") == kind]
    return found[-1] if found else {}


c = J.Client(OUT / "server", checkpoints=False, reply_timeout=180)
try:
    # The chamfer's two lines and the dimension's number depend on what ran before: each step runs as its own
    # recipe, in order, and those two take their indices from the artifacts so far.
    counts, dimension = {}, None
    for number, st in enumerate(STEPS):
        sid = st["step_id"]
        if sid == "Chamfer":
            st = S("CAD.SKETCH.CHAMFER", "Chamfer", sketch="SkB", edges=[counts["SkB"] - 2, counts["SkB"] - 1],
                   distance=mm(2), angle=deg(30))
        if sid == "Drive":
            st = S("CAD.SKETCH.CONSTRAINT.DRIVING", "Drive", sketch="SkB", constraint=dimension, driving=False)
        result, error = J.run_recipe(c, f"r{number}-{sid}", [st])
        sr = step_result(result, sid) if not error else {}
        ok = bool(not error and result.get("ok") and sr.get("committed"))
        detail = "" if ok else (sr.get("message") or str(result)[:300])
        for art in sr.get("artifacts", []):
            body = art.get("payload") or {}
            if body.get("sketch") and (body.get("status") or {}).get("geometry") is not None:
                counts[body["sketch"]] = body["status"]["geometry"]
            elif body.get("sketch") and "geometry_index" in body:  # GEOMETRY.CREATE: the new one is the last
                counts[body["sketch"]] = body["geometry_index"] + 1
            if sid == "Dim" and "constraint_index" in body:
                dimension = body["constraint_index"]
        if sid in KINDS:
            info = payload(sr, KINDS[sid])
            stat = info.get("status") or {}
            lane.check(ok and info and not stat.get("conflicting") and not stat.get("malformed"),
                       f"{sid}: {st['command_id']} committed over MCP, solver status clean",
                       detail or {k: info.get(k) for k in list(info)[:6]})
            if sid == "Chamfer":
                lane.check(ok and abs(info.get("distance2_mm", 0) - 2 * 0.5 / 0.8660254037844386) < 1e-9,
                           "Chamfer: angle 30 deg at the 90 deg corner gives distance2 2 sin30 / sin120",
                           info.get("distance2_mm"))
            if sid == "Drive":
                lane.check(ok and info.get("driving") == {str(dimension): False},
                           "Drive: the dimension is now reference", info.get("driving"))
        elif not ok:
            lane.check(False, f"{sid}: {st['command_id']} committed", detail)
    names = {o.get("id") for o in c.tool("document_inspect")[0].get("objects", [])}
    lane.check({"Merged", "Mirrored"} <= names, "Merge and Mirror Sketch made new sketches (document_inspect)",
               sorted(n for n in names if n))
    bad, error = J.run_recipe(c, "bad-polygon", [S("CAD.SKETCH.POLYGON", "Bad", sketch="SkA", sides=2,
                                                   center=P(0, 0), corner=P(5, 0))])
    text = str(bad)
    lane.check(error or not bad.get("ok"), "a 2-sided polygon is refused over MCP", text[:200])
    lane.check("sides" in text, "the refusal names the bad key", text[:200])
    bad, error = J.run_recipe(c, "bad-chamfer", [S("CAD.SKETCH.CHAMFER", "Bad", sketch="SkB", edges=[0, 1],
                                                   distance=mm(1), distance2=mm(1), angle=deg(30))])
    lane.check((error or not bad.get("ok")) and "angle" in str(bad), "chamfer with angle and distance2 refused",
               str(bad)[:200])
finally:
    c.close()
if lane.finish(OUT):
    raise RuntimeError("; ".join(lane.failed))
