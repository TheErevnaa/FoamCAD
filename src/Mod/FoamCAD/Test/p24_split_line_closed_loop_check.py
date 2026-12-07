# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 1-G, P24-W0E-002 (proposed, Medium): CAD.SPLIT_LINE project with a closed sketch inside a face.

Fault (wave 0 lane E): a closed, constrained 10 x 10 rectangle sketch centred on the 20 mm box's top face was
refused with "the project curve does not divide any face"; the kernel splitter does not divide a face by a loose
inner loop. Acceptance: the loop splits the face (one more face, same volume) whether the sketch lies on the face or
above it; ``through`` also splits the far face; a loop on a curved (cylinder) face splits it; ``faces`` given as an
index or a name gives the same result; a loop on no face is still refused with the reason.
Run: python Distribution/run_checks.py --filter p24_split_line_closed_loop_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from b1_env import Env, check, close, finish, make_sketch, mm, rect2, xy_plane, xz_plane, yz_plane  # noqa: E402


def split(tag, z, rect=(5, 5, 15, 15), **extra):
    env = Env("P24SplitLoop" + tag)
    env.box("Box", 20, 20, 20)
    make_sketch(env, "Rect", xy_plane(z), rect2(*rect))
    r = env.run("CAD.SPLIT_LINE", quiet=True, target="Box", tool="Rect", mode="project", **extra)
    print(f"    [{tag}] z={z} {extra} -> {'committed' if r.succeeded else str(r.message)[:240]}")
    if not r.succeeded:
        return None, r
    s = env.last(r).Shape
    print(f"    [{tag}] faces={len(s.Faces)} area={s.Area:.6f} volume={s.Volume:.6f} valid={s.isValid()}")
    return s, r


for tag, z in (("On", 20), ("Above", 25)):
    s, _ = split(tag, z)
    if check(s is not None, f"[{tag}] a closed rectangle {'on' if z == 20 else 'above'} the top face splits it"):
        check(len(s.Faces) == 7 and close(s.Area, 2400.0, 1e-9) and close(s.Volume, 8000.0, 1e-9) and s.isValid(),
              f"[{tag}] 7 faces, area 2400, volume 8000, valid")
        inner = [f for f in s.Faces if close(f.Area, 100.0, 1e-9) and abs(f.CenterOfMass.z - 20) < 1e-9]
        check(len(inner) == 1, f"[{tag}] the 10 x 10 patch is its own face on the top")

s, _ = split("Through", 25, through=True)
check(s is not None and len(s.Faces) == 8, "through=True also splits the bottom face (8 faces)")

results = [split("Faces" + t, 25, faces=f)[0] for t, f in (("Int", [6]), ("Name", ["Box.Face6"]), ("Str", "Box.Face6"))]
check(all(r is not None and len(r.Faces) == 7 for r in results), "faces=[6], ['Box.Face6'] and 'Box.Face6' agree (7 faces)")
s, r = split("OtherFace", 25, faces=[5])
# the refusal names the reason; the kernel words it "does not divide" or "nothing to imprint ... on the chosen faces"
check(s is None and ("does not divide" in str(r.message) or "on the chosen faces" in str(r.message)),
      "restricted to the bottom face (not facing the sketch): refused with the reason")

s, _ = split("Crossing", 25, rect=(5, 5, 15, 30))
check(s is not None and len(s.Faces) == 7, "a rectangle crossing the top face's edge still splits it")

s, r = split("Outside", 25, rect=(40, 40, 50, 50))
check(s is None and ("does not divide" in str(r.message) or "nothing to imprint" in str(r.message)),
      "a loop beside the part is refused with the reason")

# curved face: a 6 x 10 rectangle projected onto a radius-10 cylinder's side, once away from the side face's seam
# (+Y: exactly one more face) and once across it (+X, where Part puts the seam: the patch is cut in two by the seam)
PATCH = 2 * 10 * 0.3046926540153975 * 10  # arc 2r*asin(0.3) x height 10 = 60.94 mm2


def cylinder_split(tag, plane, side):
    env = Env("P24SplitLoopCyl" + tag)
    r0 = env.run("CAD.PRIMITIVE.CREATE", quiet=True, kind="cylinder", name="Cyl", radius=mm(10), height=mm(30))
    if not check(r0.succeeded, f"[{tag}] cylinder fixture ({str(r0.message)[:120]})"):
        return None, None
    make_sketch(env, "Loop", plane, rect2(-3, 10, 3, 20))
    r = env.run("CAD.SPLIT_LINE", quiet=True, target="Cyl", tool="Loop", mode="project")
    print(f"    [{tag}] -> {'committed' if r.succeeded else str(r.message)[:240]}")
    if not check(r.succeeded, f"[{tag}] a closed loop projected onto a cylinder side splits it"):
        return None, None
    s, base = env.last(r).Shape, env.doc.getObject("Cyl").Shape
    patch = [f for f in s.Faces if side(f.CenterOfMass) > 9 and f.Area < 70]
    print(f"    [{tag}] faces {len(base.Faces)} -> {len(s.Faces)}, volume {base.Volume:.6f} -> {s.Volume:.6f}, "
          f"patch faces {[round(f.Area, 4) for f in patch]}")
    check(close(s.Volume, base.Volume, 1e-9) and close(s.Area, base.Area, 1e-9) and s.isValid(),
          f"[{tag}] same volume and area, valid")
    check(close(sum(f.Area for f in patch), PATCH, 1e-6), f"[{tag}] the patch on the side has the projected area {PATCH:.4f}")
    return s, base


s, base = cylinder_split("PlusY", xz_plane(20), lambda c: c.y)
check(s is not None and len(s.Faces) == len(base.Faces) + 1, "[PlusY] one more face")
s, base = cylinder_split("Seam", yz_plane(20), lambda c: c.x)
check(s is not None and len(s.Faces) == len(base.Faces) + 2, "[Seam] the patch across the seam is two faces (seam kept)")
finish("p24_split_line_closed_loop_check")
