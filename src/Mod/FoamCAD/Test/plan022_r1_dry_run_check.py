# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-022 R1: workflow_run {dry_run: true, values?} over the MCP server as an outside client calls it.

For each of 21 loft recipes -- sound ones and the degenerate ones (a corner radius of half the side, a section of no
size, zero and negative station spacing, open and closed sections mixed, a section that crosses itself) -- the
recipe is dry-run, then run for real: the dry run's ``would_build`` and per-step statuses must equal the real run's,
document_inspect must be identical before and after the dry run at the same revision, and every loft step must carry
a ``deviation`` block. A 5-station loft dry run is timed (gate: under 1 s headless). ``values`` is checked on a
parameter recipe.

Run with FoamCADCmd (run_checks.py --filter plan022_r1_dry_run). Writes its record to PLAN022_EVIDENCE when set.
"""
import json, math, os, sys, tempfile, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
work = Path(tempfile.mkdtemp(prefix="p022r1-"))
sys.argv = ["mcp_entry.py", "--checkpoints", str(work / "cp")]

from foamcad.agent import mcp  # noqa: E402
from foamcad.agent.codec import OutputRef, encode  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402

server = mcp.Server(mcp._service_from_arguments())
fails, ident, record = [], [0], {"recipes": {}}


def call(tool, **arguments):
    ident[0] += 1
    reply = json.loads(json.dumps(server.dispatch({"jsonrpc": "2.0", "id": ident[0], "method": "tools/call",
                                                   "params": {"name": tool, "arguments": arguments}}), default=str))
    result = reply.get("result", {})
    return not result.get("isError"), result.get("structuredContent", reply)


def check(label, ok, detail=""):
    print("[%s] %s %s" % ("PASS" if ok else "FAIL", label, json.dumps(detail, default=str)[:400]), flush=True)
    ok or fails.append(label)


def step(op, sid, **params):
    return {"command_id": op, "schema_version": 1, "step_id": sid, "params": encode(params)}


mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
deg = lambda v: Quantity(float(v), "deg")  # noqa: E731


def sketch(name, z, points, closed=True):
    out = [step("CAD.SKETCH.CREATE", name, name=name, station={"axis": "Z", "offset": mm(z)})]
    for i in range(len(points) if closed else len(points) - 1):
        a, b = points[i], points[(i + 1) % len(points)]
        out.append(step("CAD.SKETCH.GEOMETRY.CREATE", f"{name}_l{i}", sketch=OutputRef(name), geometry="line",
                        start=[mm(a[0]), mm(a[1])], end=[mm(b[0]), mm(b[1])]))
    return out


def rect(name, z, w, h=None):
    h = w if h is None else h
    return sketch(name, z, [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)])


def polygon(name, z, r, n):
    return sketch(name, z, [(r * math.cos(2 * math.pi * k / n), r * math.sin(2 * math.pi * k / n)) for k in range(n)])


def rounded(name, z, w, h, r, keep_zero=True):
    """A rounded rectangle; at r = half the side its straight edges have zero length (kept when keep_zero)."""
    out = [step("CAD.SKETCH.CREATE", name, name=name, station={"axis": "Z", "offset": mm(z)})]
    hw, hh = w / 2, h / 2
    lines = [((-hw + r, -hh), (hw - r, -hh)), ((hw, -hh + r), (hw, hh - r)), ((hw - r, hh), (-hw + r, hh)),
             ((-hw, hh - r), (-hw, -hh + r))]
    arcs = [((hw - r, -hh + r), -90, 0), ((hw - r, hh - r), 0, 90), ((-hw + r, hh - r), 90, 180),
            ((-hw + r, -hh + r), 180, 270)]
    for i in range(4):
        a, b = lines[i]
        if keep_zero or math.dist(a, b) > 1e-9:
            out.append(step("CAD.SKETCH.GEOMETRY.CREATE", f"{name}_l{i}", sketch=OutputRef(name), geometry="line",
                            start=[mm(a[0]), mm(a[1])], end=[mm(b[0]), mm(b[1])]))
        c, s0, s1 = arcs[i]
        out.append(step("CAD.SKETCH.GEOMETRY.CREATE", f"{name}_a{i}", sketch=OutputRef(name), geometry="arc",
                        center=[mm(c[0]), mm(c[1])], radius=mm(r), start_angle=deg(s0), end_angle=deg(s1)))
    return out


def loft(names, **options):
    return step("CAD.LOFT", "loft", name="Lft", sections=[OutputRef(n) for n in names], **{"solid": True, **options})


square = [(-10, -10), (10, -10), (10, 10), (-10, 10)]
bow = [(-10, -10), (10, 10), (10, -10), (-10, 10)]
RECIPES = {
    "two_rects": rect("A", 0, 20) + rect("B", 30, 10) + [loft("AB")],
    "three_taper": rect("A", 0, 30) + rect("B", 30, 20) + rect("C", 60, 10) + [loft("ABC")],
    "five_stations": (rect("A", 0, 30) + rect("B", 20, 26) + rect("C", 40, 22, 18) + rect("D", 60, 16)
                      + rect("E", 80, 10) + [loft("ABCDE")]),
    "rect_to_triangle": rect("A", 0, 20) + sketch("B", 30, [(-10, -10), (10, -10), (0, 10)]) + [loft("AB")],
    "rounded_to_rect": rounded("A", 0, 40, 40, 8) + rect("B", 30, 30) + rounded("C", 60, 40, 40, 8) + [loft("ABC")],
    "rounded_three": (rounded("A", 0, 54.5, 54.5, 10) + rounded("B", 30, 54.5, 54.5, 20)
                      + rounded("C", 60, 54.5, 54.5, 10) + [loft("ABC")]),
    "rounded_half_side_no_zero_edge": (rounded("A", 0, 54.5, 54.5, 10) + rounded("B", 30, 54.5, 54.5, 27.25, False)
                                       + rounded("C", 60, 54.5, 54.5, 10) + [loft("ABC")]),
    "listed_top_down": rect("A", 60, 30) + rect("B", 30, 20) + rect("C", 0, 10) + [loft("ABC")],
    "ruled_three": rect("A", 0, 30) + rect("B", 30, 20) + rect("C", 60, 25) + [loft("ABC", ruled=True)],
    "rect_to_hexagon": rect("A", 0, 20) + polygon("B", 30, 12, 6) + [loft("AB")],
    "hexagons": polygon("A", 0, 15, 6) + polygon("B", 25, 10, 6) + polygon("C", 50, 15, 6) + [loft("ABC")],
    "four_mixed_sizes": (rect("A", 0, 20, 40) + rect("B", 20, 30, 30) + rect("C", 40, 40, 20) + rect("D", 60, 30)
                         + [loft("ABCD")]),
    "open_surfaces": (sketch("A", 0, square, closed=False) + sketch("B", 30, square, closed=False)
                      + [loft("AB", solid=False)]),
    "max_degree_three": rect("A", 0, 20) + rect("B", 30, 15) + rect("C", 60, 20) + [loft("ABC", max_degree=3)],
    # Degenerate: refused before OCC (the real build refuses them the same way).
    "rounded_half_side_zero_edge": (rounded("A", 0, 54.5, 54.5, 10) + rounded("B", 30, 54.5, 54.5, 27.25)
                                    + rounded("C", 60, 54.5, 54.5, 10) + [loft("ABC")]),
    "zero_size_section": rect("A", 0, 20) + rect("B", 30, 1e-6) + rect("C", 60, 20) + [loft("ABC")],
    "negative_spacing": rect("A", 0, 20) + rect("B", 30, 15) + rect("C", 20, 10) + rect("D", 50, 10) + [loft("ABCD")],
    "zero_spacing": rect("A", 0, 20) + rect("B", 30, 15) + rect("C", 30, 10) + rect("D", 60, 10) + [loft("ABCD")],
    "coincident_two": rect("A", 0, 20) + rect("B", 0, 10) + [loft("AB")],
    "open_and_closed": rect("A", 0, 20) + sketch("B", 30, square, closed=False) + [loft("AB")],
    "self_crossing_section": rect("A", 0, 20) + sketch("B", 30, bow) + [loft("AB")],
}
DEGENERATE = {"zero_size_section": "LOFT_SECTION_DEGENERATE",
              "negative_spacing": "LOFT_STATION_SPACING", "zero_spacing": "LOFT_STATION_SPACING",
              "coincident_two": "LOFT_STATION_SPACING", "open_and_closed": "LOFT_SECTIONS_INCOMPATIBLE",
              "self_crossing_section": "LOFT_SECTION_SELF_INTERSECTING"}

server.dispatch({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "p022r1", "version": "1"}}})


def verdict_of_real(result):
    return [(s.get("step_id"), "ok" if s.get("committed") else "skipped" if s.get("status") == "skipped" else "failed")
            for s in result.get("steps", [])]


agree = 0
for name, steps in RECIPES.items():
    revision = call("workflow_state")[1]["revision"]
    ok, put = call("workflow_put", name=name, steps=steps, expected_revision=revision)
    if not ok:
        check(f"{name}: workflow_put accepts the recipe", False, put)
        continue
    revision = call("workflow_state")[1]["revision"]
    _, before = call("document_inspect")
    started = time.perf_counter()
    ok, dry = call("workflow_run", name=name, expected_revision=revision, dry_run=True)
    wall = time.perf_counter() - started
    _, after = call("document_inspect")
    state = call("workflow_state")[1]
    check(f"{name}: dry run answers", ok and dry.get("dry_run") is True and dry.get("revision") == revision, dry)
    check(f"{name}: document_inspect identical before and after the dry run, same revision",
          before == after and state["revision"] == revision, state["revision"])
    loft_rows = [s for s in dry.get("steps", []) if s.get("kind") == "CAD.LOFT"]
    deviation = (loft_rows[0].get("deviation") if loft_rows else None) or {}
    if loft_rows and loft_rows[0].get("status") != "skipped":
        check(f"{name}: the loft step carries a deviation block",
              {"max_mm", "max_rel", "per_span", "sections", "compatible"} <= set(deviation), deviation)
    check(f"{name}: every dry-run step has step_id, kind, object, status, seconds",
          all({"step_id", "kind", "object", "status", "seconds"} <= set(s) for s in dry.get("steps", [])),
          [sorted(s) for s in dry.get("steps", [])][:2])
    ok, real = call("workflow_run", name=name, expected_revision=revision)
    dry_verdict = [(s.get("step_id"), s.get("status")) for s in dry.get("steps", [])]
    real_verdict = verdict_of_real(real)
    # PLAN-024 BUG-2819: a real run that failed is a normal reply with isError set, so ok follows its verdict
    same = ok == (real.get("ok") is True) and dry.get("would_build") == real.get("ok") and dry_verdict == real_verdict
    agree += bool(same)
    expected = DEGENERATE.get(name)
    code = ((dry.get("error") or {}).get("code"))
    record["recipes"][name] = {"would_build": dry.get("would_build"), "real_ok": real.get("ok"), "code": code,
                               "real_code": (real.get("error") or {}).get("code"), "dry_seconds": dry.get("seconds"),
                               "wall_seconds": round(wall, 4), "deviation": deviation,
                               "loft_seconds": loft_rows[0].get("seconds") if loft_rows else None}
    check(f"{name}: dry-run verdict equals the real build's (would_build={dry.get('would_build')})", same,
          {"dry": dry_verdict[-2:], "real": real_verdict[-2:]})
    if name == "rounded_half_side_zero_edge":
        error = dry.get("error") or {}
        check(f"{name}: the zero-length line is refused at its sketch step as INVALID_INPUT, with a hint, in both",
              error.get("code") == "INVALID_INPUT" and error.get("kind") == "CAD.SKETCH.GEOMETRY.CREATE"
              and "half the side" in (error.get("hint") or "") and (real.get("error") or {}).get("code") == "INVALID_INPUT"
              and real["error"].get("step_id") == error.get("step_id"), error)
    elif expected:
        check(f"{name}: refused before OCC as {expected} in both", code == expected
              and (real.get("error") or {}).get("code") == expected and deviation.get("max_mm") is None,
              {"dry": dry.get("error"), "real": real.get("error")})
    else:
        check(f"{name}: builds, with a measured deviation", dry.get("would_build") is True
              and isinstance(deviation.get("max_mm"), float) and len(deviation.get("per_span", [])) >= 1,
              {k: deviation.get(k) for k in ("max_mm", "max_rel", "compatible")})
check(f"dry-run verdict equals the real build on {agree}/{len(RECIPES)} loft recipes (gate: >= 20, all)",
      agree == len(RECIPES) and agree >= 20, agree)

flags = {n: record["recipes"].get(n, {}).get("deviation", {}).get("compatible") for n in
         ("two_rects", "rect_to_triangle", "rounded_to_rect")}
check("mismatched edge counts build and are reported compatible: false", flags == {
    "two_rects": True, "rect_to_triangle": False, "rounded_to_rect": False}, flags)
ruled = record["recipes"].get("ruled_three", {}).get("deviation", {})
check("a ruled loft lies on its rule surface (max_mm ~ 0)", isinstance(ruled.get("max_mm"), float)
      and ruled["max_mm"] < 1e-3, ruled.get("max_mm"))
circle = record["recipes"].get("rounded_half_side_no_zero_edge", {}).get("deviation", {})
check("deviation measures the side surface, not the end caps (rounded rect -> circle: 1.74 mm exact, not the 27 mm "
      "radius)", isinstance(circle.get("max_mm"), float) and 1.5 < circle["max_mm"] < 2.0, circle.get("max_mm"))
smooth = record["recipes"].get("four_mixed_sizes", {}).get("deviation", {})
check("a smooth loft through changing sections deviates from its rule surface (max_mm > 0.01), per span",
      (smooth.get("max_mm") or 0) > 0.01 and len(smooth.get("per_span", [])) == 3, smooth.get("per_span"))

# Timing: a 5-station loft dry run, headless.
timings = []
revision = call("workflow_state")[1]["revision"]
call("workflow_put", name="five_timed", steps=RECIPES["five_stations"], expected_revision=revision)
revision = call("workflow_state")[1]["revision"]
for _ in range(3):
    started = time.perf_counter()
    ok, dry = call("workflow_run", name="five_timed", expected_revision=revision, dry_run=True)
    timings.append({"wall_s": round(time.perf_counter() - started, 4), "reported_s": dry.get("seconds")})
record["five_station_timing"] = timings
check("a 5-station loft dry run takes under 1 s headless (best of 3 calls)",
      min(t["wall_s"] for t in timings) < 1.0, timings)

# values: a parameter recipe checked at other values, the document untouched.
revision = call("workflow_state")[1]["revision"]
ok, put = call("workflow_put", name="param", expected_revision=revision, steps=[
    step("PARAM.REGISTER", "width", name="Width", value=mm(20), minimum=mm(5), maximum=mm(100))])
revision = call("workflow_state")[1]["revision"]
ok, inside = call("workflow_run", name="param", expected_revision=revision, dry_run=True,
                  values={"Width": encode(mm(40))})
check("values inside the range: would_build, a 'values' step that is ok",
      ok and inside.get("would_build") is True and inside["steps"][-1]["step_id"] == "values"
      and inside["steps"][-1]["status"] == "ok", inside)
ok, outside = call("workflow_run", name="param", expected_revision=revision, dry_run=True,
                   values={"Width": encode(mm(500))})
check("values out of range: the 'values' step fails with PARAM_OUT_OF_RANGE",
      ok and outside.get("would_build") is False and (outside.get("error") or {}).get("code") == "PARAM_OUT_OF_RANGE"
      and outside["error"]["step_id"] == "values", outside.get("error"))
ok, unknown = call("workflow_run", name="param", expected_revision=revision, dry_run=True,
                   values={"Depth": encode(mm(5))})
check("values naming an unknown parameter: MISSING_REFERENCE",
      ok and (unknown.get("error") or {}).get("code") == "MISSING_REFERENCE", unknown.get("error"))
ok, refused = call("workflow_run", name="param", expected_revision=revision, values={"Width": encode(mm(40))})
check("values without dry_run is refused (model_rebuild sets values for real)", not ok, refused)
check("the dry runs left the revision alone", call("workflow_state")[1]["revision"] == revision)
ok, stale = call("workflow_run", name="param", expected_revision="bogus", dry_run=True)
check("a dry run with a stale expected_revision is STALE_REVISION", not ok and stale.get("code") == "STALE_REVISION",
      stale.get("code"))

record["agree"], record["fails"] = agree, fails
if os.environ.get("PLAN022_EVIDENCE"):
    Path(os.environ["PLAN022_EVIDENCE"], "r1_dry_run_record.json").write_text(json.dumps(record, indent=1,
                                                                                         default=str))
print("plan022_r1_dry_run: %d fail" % len(fails), flush=True)
if fails:
    raise SystemExit(1)
