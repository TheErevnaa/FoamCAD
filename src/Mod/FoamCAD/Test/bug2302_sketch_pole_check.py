# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2302 native check (FoamCADCmd): an interior B-spline pole is constrained with `pole`, named, bound to a
parameter with PARAM.BIND.SKETCH, and follows PARAM.SET + PARAM.REGENERATE.
Run:  FoamCADCmd Test/bug2302_sketch_pole_check.py
"""
import FoamApp
import Part
from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001


def main():
    V = FoamApp.Vector
    env = Env("bug2302")
    sk = env.doc.addObject("Sketcher::SketchObject", "Spline")
    curve = Part.BSplineCurve()
    curve.buildFromPoles([V(0, 0, 0), V(10, 20, 0), V(25, 20, 0), V(40, 0, 0)])
    sk.addGeometry(curve, False)
    sk.exposeInternalGeometry(0)
    env.doc.recompute()
    check(env.run("PARAM.REGISTER", name="Bulge", value=mm(20.0), minimum=mm(1.0)).succeeded, "register Bulge")
    r = env.run("CAD.SKETCH.CONSTRAINT.ADD", sketch="Spline", constraint="distance_y", geometry=0, pole=1,
                value=mm(20.0), name="bulge_y")
    check(r.succeeded, f"distance_y on pole 1 of the spline: {r.message}")
    r = env.run("PARAM.BIND.SKETCH", parameter="bulge", object="Spline", constraint="bulge_y")
    check(r.succeeded, f"bind Bulge -> bulge_y: {r.message}")
    r = env.run("PARAM.REGENERATE", values={"bulge": mm(28.0)})
    check(r.succeeded, f"regenerate Bulge = 28: {r.message}")
    pole_y = [p.y for p in env.obj("Spline").Geometry[0].getPoles()]
    check(abs(pole_y[1] - 28.0) < 1e-4, f"pole 1 moved to y = 28 ({pole_y})")
    finish("BUG2302")


main()
