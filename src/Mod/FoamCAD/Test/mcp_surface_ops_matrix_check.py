"""Gate P2: every surfacing operation's advanced options and refusals through the real stdio MCP server.

    python Distribution/run_checks.py --no-units --filter mcp_surface_ops_matrix

Headless ownership only, like mcp_batch_matrix_check (whose Server and
run_recipe it reuses): each family gets a fresh `foamcad.agent.mcp` process,
builds its fixture through workflow_put/execution_step, then

- positive: each advanced option set (loft guides and start/end conditions;
  sweep laws, modes and two sections; network boundaries with fill_type;
  blend tensions; trim by a projected curve and by a solid; extend; offset;
  thicken sides; sew with heal; match with max_deformation and locks;
  DIRECT.REPLACE_FACE.NURBS with a certified bound; helix and iso curves)
  commits one step and creates a valid object;
- negative: each refused request fails its step with a message naming the
  problem, and leaves the revision and every object exactly as before; the
  history gains one uncommitted journal entry (dispatch._record).

operation_examples / surfacing_corpus (mcp_operation_examples_check,
mcp_surfacing_check) already cover each operation's plain form.
"""
import json
import math
import os
import sys
import time

import mcp_batch_matrix_check as B  # purges foamcad and puts this tree's module first
from foamcad.agent.job import JobStep
from foamcad.facade import Quantity

passed = failed = 0
records = []


def check(label, condition, detail=None):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    records.append({"check": label, "pass": bool(condition), "detail": detail})
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, "" if condition or detail is None else " -- %s" % detail),
          flush=True)


def mm(v):
    return Quantity(round(float(v), 6), "mm")


def deg(v):
    return Quantity(v, "deg")


def pt(x, y, z):
    return [mm(x), mm(y), mm(z)]


def spline(name, points, closed=False):
    return ("CAD.CURVE.CREATE", dict(kind="spline", name=name, closed=closed, points=[pt(*p) for p in points]))


def polyline(name, points):
    return ("CAD.CURVE.CREATE", dict(kind="polyline", name=name, points=[pt(*p) for p in points]))


def circle(name, cx, cy, cz, r, n=12):
    return spline(name, [(cx + r * math.cos(2 * math.pi * k / n), cy + r * math.sin(2 * math.pi * k / n), cz)
                         for k in range(n)], closed=True)


def lift(y, half=20.0, height=4.0):
    return height * math.sin(math.pi * y / (2 * half))


def patch(name, x0, x1, halves=(20.0, 20.0)):
    """Two rails at x0 and x1 lofted into one open B-spline face (y from 0)."""
    rails = []
    for x, half in zip((x0, x1), halves):
        rails.append(spline("%s%d" % (name, x), [(x, y, lift(y, half)) for y in
                                                 (0, half / 2, half, 1.5 * half, 2 * half)]))
    return rails + [("CAD.LOFT", dict(name=name, sections=[r[1]["name"] for r in rails], solid=False))]


class Family:
    """One MCP server: a fixture, then positive and negative single-step runs."""

    def __init__(self, name, fixture):
        self.name = name
        self.server = B.Server(name)
        self.count = 0
        receipts = self.run(fixture)
        check(f"{name}: fixture of {len(fixture)} steps commits",
              len(receipts) == len(fixture) and all(self.committed(r) for r in receipts),
              [self.text(r)[:300] for r in receipts if not self.committed(r)])

    def run(self, ops):
        self.count += 1
        steps = [JobStep(op, params, step_id=f"s{i}") for i, (op, params) in enumerate(ops)]
        return B.run_recipe(self.server, f"{self.name}-{self.count}", steps, f"{self.name}-{self.count}")

    @staticmethod
    def committed(receipt):
        steps = receipt.get("result", {}).get("steps") or [{}]
        return receipt.get("status") != "failed" and steps[0].get("status") == "COMMITTED"

    @staticmethod
    def text(receipt):
        return json.dumps(receipt.get("result"), default=str)

    def positive(self, label, op, **params):
        """Run one step; it must commit and every object it creates must be valid."""
        receipt = self.run([(op, params)])[-1]
        created = [c["identifier"] for c in (receipt.get("result", {}).get("steps") or [{}])[0].get("created", [])]
        objects = self.server.snapshot()[2]
        ok = self.committed(receipt) and created and all(objects.get(c, (0, 0, False))[2] for c in created)
        check(f"{self.name}: {label} commits valid {created}", ok, self.text(receipt)[:500])
        return receipt

    def negative(self, label, needle, op, **params):
        """Run one step that must be refused, naming *needle*, with the model untouched."""
        before = self.server.snapshot()
        try:
            receipt = self.run([(op, params)])[-1]
        except AssertionError as refused:
            # BUG-291: workflow_put checks the step against the spec, so a bad value is refused
            # there, typed, before any step runs. Nothing may have changed either way.
            text = str(refused)
            check(f"{self.name}: refuses {label} at workflow_put ({text[:160]})",
                  "INVALID_INPUT" in text and needle in text, text[:500])
            after = self.server.snapshot()
            check(f"{self.name}: after refusing {label} at workflow_put the revision and objects are unchanged",
                  after[0] == before[0] and after[2] == before[2])
            return
        text = self.text(receipt)
        after = self.server.snapshot()
        message = next((s.get("message") for s in receipt.get("result", {}).get("steps", []) if s.get("message")), None)
        check(f"{self.name}: refuses {label} ({(message or text)[:160]})",
              receipt.get("status") == "failed" and needle in text, text[:500])
        added = self.server.tool("workflow_state")["history"][before[1]:]
        check(f"{self.name}: after refusing {label} the revision and objects are unchanged, one uncommitted entry",
              after[0] == before[0] and after[2] == before[2] and len(added) == 1
              and added[0]["status"] != "committed",
              {"revision": [before[0], after[0]], "objects_equal": after[2] == before[2],
               "added": [(e["command_id"], e["status"]) for e in added]})

    def faces(self, name):
        return next(o for o in self.server.tool("document_inspect")["objects"] if o["id"] == name)["faces"]

    def close(self):
        self.server.close()


def z_net(x, y):
    return 5 * math.sin(math.pi * x / 200) + 3 * math.sin(math.pi * y / 120)


def lofts():
    ys, xs = (0, 40, 80, 120), (0, 100, 200)
    fixture = [spline("P%d" % y, [(200 * k / 20, y, z_net(200 * k / 20, y)) for k in range(21)]) for y in ys]
    fixture += [spline("G%d" % x, [(x, 120 * k / 20, z_net(x, 120 * k / 20)) for k in range(21)]) for x in xs]
    fixture += [circle("C0", 0, 0, 0, 10), circle("C1", 0, 0, 30, 10)]
    f = Family("loft", fixture)
    try:
        sections, guides = ["P%d" % y for y in ys], ["G%d" % x for x in xs]
        f.positive("guides (Gordon loft through 4 sections and 3 guides)", "CAD.LOFT", name="Guided",
                   sections=sections, guides=guides)
        f.positive("start normal weight 2 and end g0", "CAD.LOFT", name="Conditioned", sections=["C0", "C1"],
                   start={"condition": "normal", "weight": 2.0}, end="g0", solid=False)
        f.positive("max_degree 9 solid", "CAD.LOFT", name="Degree9", sections=["C0", "C1"], max_degree=9, solid=True)
        f.negative("guides with solid", "solid do not apply with guides", "CAD.LOFT", name="Bad",
                   sections=sections, guides=guides, solid=True)
        f.negative("an unknown end condition", "end must be one of", "CAD.LOFT", name="Bad", sections=["C0", "C1"], end="g2")
        f.negative("a zero weight", "weight must be positive", "CAD.LOFT", name="Bad", sections=["C0", "C1"],
                   start={"condition": "normal", "weight": 0})
    finally:
        f.close()


def sweeps():
    def square(name, half, z):
        return polyline(name, [(-half, -half, z), (half, -half, z), (half, half, z), (-half, half, z), (-half, -half, z)])
    fixture = [square("Square", 5, 0), square("Big", 8, 100), polyline("Line", [(0, 0, 0), (0, 0, 100)]),
               spline("Curve", [(0, 0, 0), (10, 0, 30), (0, 0, 60), (-10, 0, 100)])]
    f = Family("sweep", fixture)
    try:
        f.positive("scale law and 90 deg twist", "CAD.SWEEP", name="Law", profile="Square", path="Line",
                   scale=[[0, 1], [0.5, 1.6], [1, 1]], twist=deg(90), solid=True)
        f.positive("mode fixed with a taper and 60 deg twist", "CAD.SWEEP", name="Fixed", profile="Square",
                   path="Curve", mode="fixed", scale=[[0, 1], [1, 0.5]], twist=deg(60), solid=True)
        f.positive("mode binormal", "CAD.SWEEP", name="Binormal", profile="Square", path="Curve", mode="binormal",
                   binormal=[0, 1, 0], solid=True)
        f.positive("two sections along one path", "CAD.SWEEP", name="TwoSections", sections=["Square", "Big"],
                   path="Line", solid=True)
        f.negative("a twist without a unit", "twist must be an angle Quantity", "CAD.SWEEP", name="Bad", profile="Square", path="Line",
                   twist=90)
        f.negative("mode with frenet", "mode or frenet", "CAD.SWEEP", name="Bad", profile="Square", path="Line",
                   mode="fixed", frenet=True)
        f.negative("binormal without its mode", "binormal is required", "CAD.SWEEP", name="Bad", profile="Square",
                   path="Line", binormal=[0, 1, 0])
        f.negative("a scale law reaching zero", "positive everywhere", "CAD.SWEEP", name="Bad", profile="Square",
                   path="Line", scale=[[0, 1], [1, 0]])
    finally:
        f.close()


def networks():
    def side(name, a, b, bulge):
        (x0, y0), (x1, y1) = a, b
        return spline(name, [(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, bulge * math.sin(math.pi * t))
                             for t in (0, 1 / 3, 2 / 3, 1)])
    fixture = [side("A", (0, 0), (100, 0), 6), side("Bq", (100, 0), (100, 80), 4),
               side("Cq", (100, 80), (0, 80), 6), side("D", (0, 80), (0, 0), 4)]
    f = Family("network", fixture)
    try:
        quad = ["A", "Bq", "Cq", "D"]
        for kind in ("coons", "curved", "stretch"):
            f.positive(f"4 boundaries, fill_type {kind}", "CAD.SURFACE.NETWORK", name="Quad_" + kind,
                       boundaries=quad, fill_type=kind)
        f.negative("fill_type 'smooth'", "fill_type must be one of", "CAD.SURFACE.NETWORK", name="Bad", boundaries=quad,
                   fill_type="smooth")
        f.negative("one boundary", "boundaries must be a list of 2 to 4", "CAD.SURFACE.NETWORK", name="Bad", boundaries=["A"])
        f.negative("samples on a boundary fill", "samples applies to profiles", "CAD.SURFACE.NETWORK", name="Bad",
                   boundaries=quad, samples=8)
    finally:
        f.close()


def arc(x, radius, zc, n=9):
    return [(x, radius * math.cos(a), zc + radius * math.sin(a)) for a in (math.pi * (k / (n - 1) - 0.5) for k in range(n))]


def blends():
    fixture = [spline(a, arc(x, r, zc)) for a, x, r, zc in
               (("InletMouth", 0, 20, 0), ("InletEnd", 60, 18, 0), ("OutletStart", 120, 18, 30), ("OutletEnd", 180, 16, 30))]
    fixture += [("CAD.LOFT", dict(name=n, sections=[a, b], solid=False))
                for n, a, b in (("Inlet", "InletMouth", "InletEnd"), ("Outlet", "OutletStart", "OutletEnd"))]
    f = Family("blend", fixture)
    try:
        # Each loft has one 55-58 mm edge: its r = 18 mm half circle at the gap.
        objects = {o["id"]: o for o in f.server.tool("document_inspect")["objects"]}

        def edge(name):
            return next(f"{name}.{e['reference']}" for e in objects[name]["edges"] if 55 <= e["length_mm"] <= 58)
        ein, eout = edge("Inlet"), edge("Outlet")
        f.positive("G2 with tensions 1.5 / 0.7 and supports", "CAD.SURFACE.BLEND", name="Tensioned",
                   first_edge=ein, first_face="Inlet.Face1", second_edge=eout, second_face="Outlet.Face1",
                   continuity="G2", first_tension=1.5, second_tension=0.7)
        f.positive("G1 with reverse", "CAD.SURFACE.BLEND", name="Reversed", first_edge=ein, second_edge=eout,
                   continuity="G1", reverse=True)
        f.negative("a zero tension", "first_tension must be a number (>= 0.05, <= 10)", "CAD.SURFACE.BLEND", name="Bad", first_edge=ein,
                   second_edge=eout, first_tension=0)
        f.negative("continuity G3", "continuity must be one of 'G1', 'G2'", "CAD.SURFACE.BLEND", name="Bad", first_edge=ein,
                   second_edge=eout, continuity="G3")
        f.negative("the same edge twice", "the same edge", "CAD.SURFACE.BLEND", name="Bad", first_edge=ein,
                   second_edge=ein)
    finally:
        f.close()


def utilities():
    fixture = patch("Patch", 0, 60) + patch("Taper", 100, 160, (20, 15)) + [
        circle("Ring", 30, 20, 30, 8),
        ("CAD.PRIMITIVE.CREATE", dict(kind="cylinder", name="Cutter", radius=mm(5), height=mm(40),
                                      position=pt(15, 20, -20))),
    ] + patch("Left", 0, 50)[:2] + patch("Right", 50, 100)[1:2]
    fixture += [("CAD.LOFT", dict(name="Left", sections=["Left0", "Left50"], solid=False)),
                ("CAD.LOFT", dict(name="Right", sections=["Left50", "Right100"], solid=False))]
    f = Family("utilities", fixture)
    try:
        f.positive("TRIM by a projected curve along -z, keep outside", "CAD.SURFACE.TRIM", name="Proj",
                   target="Patch", tool="Ring", direction=[0, 0, -1], keep=[pt(5, 5, lift(5))])
        f.positive("TRIM by a solid, discard inside", "CAD.SURFACE.TRIM", name="Holed", target="Patch",
                   tool="Cutter", discard=[pt(15, 20, lift(20))])
        taper = next(o for o in f.server.tool("document_inspect")["objects"] if o["id"] == "Taper")
        rails = [e for e in taper["edges"] if 30 <= e["length_mm"] <= 45]
        rail = "Taper." + min(rails, key=lambda e: e["length_mm"])["reference"]
        f.positive("EXTEND a rail edge by 10 mm", "CAD.SURFACE.EXTEND", name="Longer", edge=rail, length=mm(10))
        f.positive("OFFSET by -2 mm with a tolerance", "CAD.SURFACE.OFFSET", name="Skin", source="Patch",
                   distance=mm(-2), tolerance=mm(0.01))
        for side in ("normal", "reverse", "symmetric"):
            f.positive(f"THICKEN side {side}", "CAD.SURFACE.THICKEN", name="Slab_" + side, source="Patch",
                       thickness=mm(3), side=side)
        f.positive("SEW two patches with heal", "CAD.SURFACE.SEW", name="Sewn", sources=["Left", "Right"],
                   tolerance=mm(0.01), heal=True)
        f.negative("a pick off the target", "from the target", "CAD.SURFACE.TRIM", name="Bad", target="Patch",
                   tool="Cutter", keep=[pt(5, 5, 9)])
        f.negative("thicken side 'both'", "side", "CAD.SURFACE.THICKEN", name="Bad", source="Patch",
                   thickness=mm(2), side="both")
        f.negative("a non-boolean heal", "true or false", "CAD.SURFACE.SEW", name="Bad", sources=["Left", "Right"],
                   heal="yes")
        f.negative("a zero offset", "distance", "CAD.SURFACE.OFFSET", name="Bad", source="Patch", distance=mm(0))
        f.negative("an extension of zero length", "length", "CAD.SURFACE.EXTEND", name="Bad", edge=rail,
                   length=mm(0))
    finally:
        f.close()


def matching():
    fixture = patch("Left", 0, 50)[:2] + patch("Right", 50, 100)[1:2]
    fixture += [("CAD.LOFT", dict(name="Left", sections=["Left0", "Left50"], solid=False)),
                ("CAD.LOFT", dict(name="Right", sections=["Left50", "Right100"], solid=False))]
    f = Family("match", fixture)
    try:
        f.positive("G1 within max_deformation 10 mm", "CAD.SURFACE.MATCH", name="Matched", target="Right",
                   reference="Left", continuity="G1", max_deformation=mm(10))
        f.positive("G2 on side v0 with u0 locked", "CAD.SURFACE.MATCH", name="Locked", target="Right",
                   reference="Left", continuity="G2", side="v0", locks=["u0"])
        f.negative("a unit-bare max_deformation", "Quantity", "CAD.SURFACE.MATCH", name="Bad", target="Right",
                   reference="Left", max_deformation=2.0)
        f.negative("continuity G3", "continuity must be one of 'G0', 'G1', 'G2'", "CAD.SURFACE.MATCH", name="Bad",
                   target="Right", reference="Left", continuity="G3")
        f.negative("a lock listed twice", "lists a side twice", "CAD.SURFACE.MATCH", name="Bad", target="Right",
                   reference="Left", side="v0", locks=["u0", "u0"])
        f.negative("target and reference the same face", "the same face", "CAD.SURFACE.MATCH", name="Bad",
                   target="Left", reference="Left")
    finally:
        f.close()


def replace_nurbs():
    # Three rails, so the patch has an interior pole row; the G0 locks on all
    # four sides make the edit refuse any move that would shift the boundary.
    rails = [spline("Rail%d" % x, [(x, y, lift(y)) for y in (0, 10, 20, 30, 40)]) for x in (0, 30, 60)]
    fixture = rails + [
        ("CAD.LOFT", dict(name="Patch", sections=[r[1]["name"] for r in rails], solid=False)),
        ("CAD.SURFACE.THICKEN", dict(name="Slab", source="Patch", thickness=mm(3), side="normal")),
        ("CAD.SURFACE.EDIT", dict(name="Dented", target="Patch.Face1", action="move_poles", poles=[[3, 2]],
                                  normal=mm(0.5), locks={side: "G0" for side in ("u0", "u1", "v0", "v1")})),
        ("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Plain", length=mm(10), width=mm(20), height=mm(30))),
    ]
    f = Family("replace_nurbs", fixture)
    try:
        # The slab face that is the patch itself: same area as the patch face.
        area = f.faces("Patch")[0]["area_mm2"]
        face = min(f.faces("Slab"), key=lambda fc: abs(fc["area_mm2"] - area))
        index = int(face["reference"][4:])
        check("replace_nurbs: the slab keeps the patch face (%s, area %.3f vs %.3f)"
              % (face["reference"], face["area_mm2"], area), abs(face["area_mm2"] - area) < 1e-3 * area)
        receipt = f.positive("identical replacement within 0.001 mm", "DIRECT.REPLACE_FACE.NURBS", name="Same",
                             base="Slab", face=index, replacement="Patch", replacement_face=1,
                             max_deviation=mm(0.001), boundary_tolerance=mm(0.001))
        receipt = f.positive("a 0.5 mm interior bump within 1 mm", "DIRECT.REPLACE_FACE.NURBS", name="Bumped",
                             base="Slab", face=index, replacement="Dented", replacement_face=1, max_deviation=mm(1))
        evidence = next((a["payload"] for a in (receipt.get("result", {}).get("steps") or [{}])[0].get("artifacts", [])
                         if a.get("kind") == "nurbs_replace_evidence"), {})
        bound, sampled = evidence.get("deviation_bound_mm") or 0, evidence.get("sampled_max_deviation_mm") or 0
        check("replace_nurbs: the bump carries a certified bound, sampled <= bound <= 1 mm (%.4g <= %.4g)"
              % (sampled, bound), evidence.get("certified_bound") is True and 0 < sampled <= bound <= 1.0, evidence)
        f.negative("the same bump over max_deviation 0.05 mm", "max_deviation", "DIRECT.REPLACE_FACE.NURBS",
                   name="Bad", base="Slab", face=index, replacement="Dented", replacement_face=1,
                   max_deviation=mm(0.05))
        f.negative("an analytic face", "DIRECT.REPLACE_FACE.ANALYTIC", "DIRECT.REPLACE_FACE.NURBS", name="Bad",
                   base="Plain", face=6, replacement="Patch", replacement_face=1)
        f.negative("a non-positive max_deviation", "must be positive", "DIRECT.REPLACE_FACE.NURBS", name="Bad",
                   base="Slab", face=index, replacement="Patch", replacement_face=1, max_deviation=mm(0))
    finally:
        f.close()


def curves():
    fixture = [("CAD.PRIMITIVE.CREATE", dict(kind="box", name="Box", length=mm(20), width=mm(20), height=mm(10)))]
    f = Family("curves", fixture)
    try:
        f.positive("helix along X, left-handed", "CAD.CURVE.CREATE", kind="helix", name="Helix", radius=mm(5),
                   pitch=mm(2), height=mm(10), axis="X", position=pt(0, 40, 0), left_handed=True)
        f.positive("u iso curve on a box face", "CAD.CURVE.CREATE", kind="iso", name="Iso", face="Box.Face6",
                   direction="u", parameter=0.25)
        f.negative("a zero pitch", "pitch", "CAD.CURVE.CREATE", kind="helix", name="Bad", radius=mm(5), pitch=mm(0),
                   height=mm(10))
        f.negative("an iso parameter 1.5", "parameter must be a number (>= 0, <= 1)", "CAD.CURVE.CREATE", kind="iso", name="Bad", face="Box.Face6",
                   parameter=1.5)
        f.negative("an iso on an edge", "Face", "CAD.CURVE.CREATE", kind="iso", name="Bad", face="Box.Edge1")
    finally:
        f.close()


FAMILIES = (lofts, sweeps, networks, blends, utilities, matching, replace_nurbs, curves)


def main(output):
    B.OUT = output
    output.mkdir(parents=True, exist_ok=False)
    started = time.perf_counter()
    only = [a for a in os.environ.get("FOAMCAD_SURFACE_OPS_ONLY", "").split(",") if a]
    for case in FAMILIES:
        if only and case.__name__ not in only:
            continue
        try:
            case()
        except Exception as exc:  # a crashed family is a failure, not a skip
            check(f"{case.__name__} ran to the end", False, repr(exc))
    summary = {"passed": passed, "failed": failed, "seconds": round(time.perf_counter() - started, 1), "checks": records}
    (output / "results.json").write_text(json.dumps(summary, indent=1, default=str), encoding="utf-8")
    print("MCP SURFACE OPS MATRIX: %d pass, %d fail" % (passed, failed), flush=True)
    return failed == 0 and passed > 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    from _native import check_output_root  # BUG-3289
    sys.exit(0 if main(check_output_root() / "mcp-surface-ops-matrix") else 1)
