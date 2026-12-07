# SPDX-License-Identifier: LGPL-2.1-or-later
"""A7 FT-9 CAD.SHELL / DIRECT.SHELL: per-face wall thickness (headless).

Run:  foamcadcmd Test/a7_shell_check.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm  # noqa: E402


def face_with_normal(obj, nx, ny, nz):
    return next(i for i, f in enumerate(obj.Shape.Faces, 1)
                if abs(f.normalAt(0, 0).x - nx) + abs(f.normalAt(0, 0).y - ny) + abs(f.normalAt(0, 0).z - nz) < 1e-9)


def fresh(name):
    env = Env(name)
    env.box("Block", 40, 30, 20)
    return env, env.doc.Block


print("[1] per-face thickness on an open-top box")
env, block = fresh("A7ShellFaces")
top, bottom, left = face_with_normal(block, 0, 0, 1), face_with_normal(block, 0, 0, -1), face_with_normal(block, -1, 0, 0)
r = env.run("CAD.SHELL", base="Block", faces=[top], thickness=mm(2), face_thickness=[{"face": bottom, "thickness": mm(5)}])
if check(r.succeeded, "a 5 mm floor under 2 mm walls succeeds"):
    out = env.last(r)
    core = 36 * 26 * 15
    check(close(out.Shape.Volume, 24000 - core, 1e-4), f"shell volume = block - core ({24000 - core})")
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, "one valid solid")
    check(not out.Shape.isInside(V(20, 15, 12), 1e-6, True), "the cavity is open above the floor")
    check(out.Shape.isInside(V(20, 15, 3), 1e-6, True), "the 5 mm floor is solid at z=3")
    out.Thickness = 3
    env.doc.recompute()
    check(close(out.Shape.Volume, 24000 - 34 * 24 * 15, 1e-4), "default Thickness is live (3 mm walls, floor stays 5)")
env, block = fresh("A7ShellSide")
r = env.run("CAD.SHELL", base="Block", faces=[face_with_normal(block, 0, 0, 1)], thickness=mm(2),
            face_thickness=[{"face": face_with_normal(block, -1, 0, 0), "thickness": mm(6)}])
if check(r.succeeded, "a 6 mm side wall under 2 mm walls succeeds"):
    check(close(env.last(r).Shape.Volume, 24000 - (32 * 26 * 18), 1e-4), "volume matches the thicker side wall")
print("[2] closed skin and DIRECT.SHELL route")
env, block = fresh("A7ShellClosed")
r = env.run("CAD.SHELL", base="Block", thickness=mm(2), face_thickness=[{"face": face_with_normal(block, 0, 0, 1), "thickness": mm(4)}])
if check(r.succeeded, "a closed skin with a thick lid succeeds"):
    check(close(env.last(r).Shape.Volume, 24000 - 36 * 26 * 14, 1e-4), "closed skin volume with a 4 mm lid")
env, block = fresh("A7ShellDirect")
r = env.run("DIRECT.SHELL", base="Block", faces=[face_with_normal(block, 0, 0, 1)], thickness=mm(2),
            face_thickness=[{"face": face_with_normal(block, 0, 0, -1), "thickness": mm(5)}])
check(r.succeeded and close(env.last(r).Shape.Volume, 24000 - 36 * 26 * 15, 1e-4), "DIRECT.SHELL takes the same per-face thickness")
print("[3] refusals")
env, block = fresh("A7ShellRefuse")
top = face_with_normal(block, 0, 0, 1)
for label, kw, fragment in (
        ("an open face given a thickness", dict(faces=[top], face_thickness=[{"face": top, "thickness": mm(3)}]), "no wall"),
        ("a missing face", dict(faces=[top], face_thickness=[{"face": 99, "thickness": mm(3)}]), "does not exist"),
        ("walls that fill the solid", dict(faces=[top], face_thickness=[{"face": 1, "thickness": mm(45)}]), "fill the whole"),
):
    r = env.run("CAD.SHELL", base="Block", thickness=mm(2), quiet=True, **kw)
    check(not r.succeeded and fragment in r.message, f"{label} is refused: {r.message[:90]}")
# BUG-871: outward growth is supported (walls grow out of the base), it is no longer refused
r = env.run("CAD.SHELL", base="Block", faces=[top], inward=False, thickness=mm(2),
            face_thickness=[{"face": 1, "thickness": mm(3)}], name="OutShell", quiet=True)
check(r.succeeded and env.doc.getObject("OutShell").Shape.Volume > 0, "outward per-face growth commits: " + r.message[:90])
cyl = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(10), height=mm(20), position=(mm(100), mm(0), mm(0)))
cobj = env.doc.Cyl
topc = next(i for i, f in enumerate(cobj.Shape.Faces, 1) if abs(f.normalAt(0, 0).z - 1) < 1e-9)
r = env.run("CAD.SHELL", base="Cyl", faces=[topc], thickness=mm(2), face_thickness=[{"face": 1, "thickness": mm(3)}], name="CylShell", quiet=True)
# BUG-871: a curved wall owns the slab to its inward offset (was refused as "curved")
if check(r.succeeded, "a curved wall takes its own thickness: " + r.message[:90]):
    import math  # noqa: PLC0415
    want = math.pi * (100 * 20 - 49 * 18)  # side 3 mm, bottom 2 mm, top open
    got = env.doc.getObject("CylShell").Shape.Volume
    check(abs(got - want) < 1e-3 * want, f"cylinder: side 3 mm, bottom 2 mm: {got:.3f} = {want:.3f}")

finish("A7 SHELL CHECK")
