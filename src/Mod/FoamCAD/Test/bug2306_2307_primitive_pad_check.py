# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2306 / 2307 native check (FoamCADCmd): CAD.PAD along the normal of an XZ polyline profile, and a
CAD.PRIMITIVE.CREATE torus with `angle`.
Closed forms (mm^3): pad 20 x 10 profile x 5 = 1000; half torus R=10 r=2: pi*r^2 * pi*R = 394.784...
Run:  FoamCADCmd Test/bug2306_2307_primitive_pad_check.py
"""
import math

import FoamApp
from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001

from foamcad.facade import Quantity  # noqa: E402


def main():
    env = Env("bug2306")
    poly = env.doc.addObject("Part::Polygon", "Profile")
    V = FoamApp.Vector
    poly.Nodes = [V(0, 0, 0), V(20, 0, 0), V(20, 0, 10), V(0, 0, 10), V(0, 0, 0)]
    env.doc.recompute()
    for index, direction in enumerate(([0, 1, 0], [0, -1, 0], (0, 1, 0), "normal")):
        r = env.run("CAD.PAD", profile="Profile", length=mm(5), direction=direction, name=f"Pad{index}")
        check(r.succeeded, f"CAD.PAD direction {direction!r} on an XZ polyline: {r.message}")
        shape = env.obj(f"Pad{index}").Shape if r.succeeded else None
        check(shape is not None and abs(shape.Volume - 1000.0) < 1e-3, "pad volume is 20 x 10 x 5 = 1000")
    # a direction is dimensionless: lengths as its components are refused with the reason, not guessed at
    r = env.run("CAD.PAD", profile="Profile", length=mm(5), direction=(mm(0), mm(1), mm(0)), name="Metric", quiet=True)
    check(not r.succeeded and "not a number" in r.message, f"a direction written in mm is refused: {r.message}")
    r = env.run("CAD.PAD", profile="Profile", length=mm(5), direction=[1, 0, 0], name="InPlane", quiet=True)
    check(not r.succeeded and "no thickness" in r.message, f"a direction in the profile plane is still refused: {r.message}")

    r = env.run("CAD.PRIMITIVE.CREATE", kind="torus", name="Half", radius1=mm(10), radius2=mm(2),
                angle=Quantity(180.0, "deg"))
    check(r.succeeded, f"torus with angle: {r.message}")
    if r.succeeded:
        expected = math.pi * 2.0 ** 2 * math.pi * 10.0
        check(abs(env.obj("Half").Shape.Volume - expected) < 0.01 * expected,
              f"half torus volume {env.obj('Half').Shape.Volume:.3f} = {expected:.3f}")
    r = env.run("CAD.PRIMITIVE.CREATE", kind="box", name="B", length=mm(1), width=mm(1), height=mm(1), angle=Quantity(180.0, "deg"), quiet=True)
    check(not r.succeeded and "no sweep angle" in r.message, f"a box refuses angle with a reason: {r.message}")
    finish("BUG2306_2307")


main()
