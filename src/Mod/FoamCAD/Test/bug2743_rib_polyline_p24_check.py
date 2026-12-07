# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2743 (High; lane report only, never independently verified): CAD.RIB on a polyline profile.

Lane fault (PLAN-023 L1-017): CAD.RIB fails with a raw "'Part.Wire' object has no attribute 'valueAt'"
(INVALID_GEOMETRY) for a CAD.CURVE polyline (Part::Polygon) profile, open 2-segment and 1-segment, GUI and MCP.
Acceptance (PLAN-024 wave 1, lane 1-G): Rib works on polyline profiles.

Fixtures as L1 pass 2: Box 20x20x20 with a CAD.CURVE polyline 'RibPath' in the plane y=10:
'rib_open' (0,10,30)-(10,10,25)-(20,10,30) and 'rib_line' (0,10,30)-(20,10,30); thickness 2 mm.
Run: python Distribution/run_checks.py --filter bug2743_rib_polyline_p24_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, finish, mm  # noqa: E402


def case(tag, pts, planar):
    env = Env("P24Rib2743" + tag)
    box = env.box("Box", 20, 20, 20)
    rc = env.run("CAD.CURVE.CREATE", kind="polyline", name="RibPath", points=[tuple(mm(c) for c in p) for p in pts])
    if not check(rc.succeeded, f"[{tag}] fixture polyline commits"):
        return
    path = env.last(rc)
    print(f"    [{tag}] profile TypeId={path.TypeId} shape={path.Shape.ShapeType} edges={len(path.Shape.Edges)}")
    before = env.doc.getObject(box).Shape.Volume
    r = env.run("CAD.RIB", quiet=True, base=box, profile=path.Name, thickness=mm(2))
    msg = str(r.message)
    print(f"    [{tag}] -> {'committed' if r.succeeded else msg[:300]}")
    check("valueAt" not in msg and "object has no attribute" not in msg,
          f"[{tag}] no raw AttributeError reaches the user")
    if planar:
        if check(r.succeeded, f"[{tag}] a rib on the planar polyline profile commits"):
            out = env.last(r).Shape
            gain = out.Volume - before
            print(f"    [{tag}] volume gain {gain:.4f}")
            check(out.isValid() and len(out.Solids) == 1, f"[{tag}] one valid solid")
            check(0 < gain <= 20 * 10 * 2 + 1e-6, f"[{tag}] the web adds volume between the profile and the box top")
            check(out.isInside(V(10, 10, 22), 1e-6, True), f"[{tag}] the web fills (10, 10, 22) under the profile")
    else:
        # a single straight segment has no plane of its own: a rib or a refusal that asks for a plane / direction
        check(r.succeeded or ("profile" in msg.lower() or "plane" in msg.lower() or "direction" in msg.lower()),
              f"[{tag}] a straight one-segment profile either ribs or is refused with a located reason")


print("[1] open 2-segment polyline profile (rib_open)")
case("Open", [(0, 10, 30), (10, 10, 25), (20, 10, 30)], planar=True)
print("[2] one-segment polyline profile (rib_line)")
case("Line", [(0, 10, 30), (20, 10, 30)], planar=False)
finish("bug2743_rib_polyline_p24_check")
