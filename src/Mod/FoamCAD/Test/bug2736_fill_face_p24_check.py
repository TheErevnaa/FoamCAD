# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2736 (Critical): CAD.SURFACE.FILL with a whole planar face object as the boundary.

Baseline fault (PLAN-023 L3-001, confirmed by V1): a 10x10 face object as ``boundary`` commits a closed 2-face
"solid" (area 200, volume 0, solids 1). Acceptance (PLAN-024 wave 1, lane 1-C): Fill of a whole face gives one
face or a clear refusal, never a zero-volume solid. The closed polyline control must keep giving one face, area 100.

Run: python Distribution/run_checks.py --filter bug2736_fill_face_p24_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish  # noqa: E402
import Part  # noqa: E402


def feature(env, name, shape):
    obj = env.doc.addObject("Part::Feature", name)
    obj.Shape = shape
    env.doc.recompute()
    return obj


print("[1] whole planar face object as the Fill boundary")
env = Env("P24Fill2736")
feature(env, "P1", Part.makePlane(10, 10))
r = env.run("CAD.SURFACE.FILL", quiet=True, boundary="P1", name="FillObj")
if r.succeeded:
    s = env.last(r).Shape
    print(f"    result: faces={len(s.Faces)} solids={len(s.Solids)} area={s.Area:.4f} volume={s.Volume:.4f}"
          f" closed={s.isClosed() if hasattr(s, 'isClosed') else '?'}")
    check(len(s.Solids) == 0, f"no solid is made from one face (solids={len(s.Solids)})")
    check(len(s.Faces) == 1, f"the result is one face (faces={len(s.Faces)})")
    check(close(s.Area, 100.0, 1e-6), f"area equals the face's 100 mm2 (area={s.Area:.4f})")
else:
    msg = str(r.message)
    print(f"    refused: {msg[:300]}")
    check("face" in msg.lower() and "Traceback" not in msg, "a refusal names the cause (a face boundary): " + msg[:160])

print("[2] control: a closed 10x10 polyline gives one face, area 100")
env = Env("P24Fill2736b")
feature(env, "Sq1", Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 10, 0), V(0, 10, 0), V(0, 0, 0)]))
r = env.run("CAD.SURFACE.FILL", boundary="Sq1", name="FillWire")
if check(r.succeeded, "closed polyline Fill commits"):
    s = env.last(r).Shape
    check(len(s.Faces) == 1 and len(s.Solids) == 0 and close(s.Area, 100.0, 1e-6),
          f"one face, no solid, area 100 (faces={len(s.Faces)} solids={len(s.Solids)} area={s.Area:.4f})")
finish("bug2736_fill_face_p24_check")
