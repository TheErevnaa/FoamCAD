# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5238 / 5242 native check (FoamCADCmd): a house cut out of its wind tunnel.

* CFD.ENCLOSURE.BOX with subtract_obstacles warns how many faces no surface names; with tag_faces only the walls;
* the save's check has the blocking finding; SEM.SURFACE.CREATE remainder_of clears it, and the next cut's warning;
* obstacle_surface names the walls in the same step: no warning; without the cut it is refused;
* the taper signs are what the texts say (pad and pocket widen with a positive angle, a policy pull narrows).
Run:  FoamCADCmd Test/bug5238_unnamed_faces_check.py
"""
import os
import tempfile

from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001

import FoamApp  # noqa: E402

from foamcad.cfd import register_all as register_cfd  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402
from foamcad.publish import foammesh_handoff  # noqa: E402

SIDES = {"-z": "ground", "+x": "outlet", "-x": "inlet", "-y": "farfield", "+y": "farfield", "+z": "farfield"}


def model(name):
    env = Env(name)
    register_cfd(env.facade)
    register_direct(env.facade)
    house = env.doc.addObject("Part::Box", "House")
    house.Length, house.Width, house.Height = 400.0, 300.0, 250.0
    env.doc.recompute()
    return env


def unnamed(result):
    return [w for w in result.warnings if "belong to no surface" in w]


def domain(env, **extra):
    return env.run("CFD.ENCLOSURE.BOX", around=["House"], subtract_obstacles=True,
                   margins=dict.fromkeys(("upstream", "downstream", "side", "top", "bottom"), "3 m"), **extra)


def fluid(env):
    return next(o for o in env.doc.Objects if o.TypeId == "Part::Cut")


def saved(env):
    folder = tempfile.mkdtemp(prefix="bug5238-")
    path = os.path.join(folder, "house.foamcad")
    env.doc.saveAs(path)
    foammesh_handoff.stage_section(env.doc, env.regions, env.graph.head)
    return foammesh_handoff.saved_check(env.doc, path)


def sketch(env, name, half, z=0.0):
    import Part
    import Sketcher  # noqa: F401
    item = env.doc.addObject("Sketcher::SketchObject", name)
    points = [FoamApp.Vector(x * half, y * half, 0) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    for i in range(4):
        item.addGeometry(Part.LineSegment(points[i], points[(i + 1) % 4]), False)
    item.Placement.Base = FoamApp.Vector(0, 0, z)
    env.doc.recompute()
    return item


def width(shape, z):
    """Inner loop width where the plane at z has two loops, else the face's width."""
    face = next(f for f in shape.Faces if abs(f.CenterOfMass.z - z) < 1e-6 and f.BoundBox.ZLength < 1e-6)
    return min(w.BoundBox.XLength for w in face.Wires)


def main():
    env = model("bug5238a")
    r = domain(env)
    check(r.succeeded, f"margins given as text: {r.message}")
    found = unnamed(r)
    check(len(found) == 1 and found[0].startswith("12 face(s)") and "6 of them on the obstacle" in found[0],
          f"the cut warns about 12 faces, 6 on the house: {found}")
    name = fluid(env).Name
    check(found and f"remainder_of={name}" in found[0], "the warning gives the call that names them")

    env = model("bug5238b")
    r = domain(env, tag_faces=SIDES)
    found = unnamed(r)
    check(len(found) == 1 and found[0].startswith("6 face(s)"), f"with the outer sides tagged only the walls: {found}")
    before = saved(env)
    check(before and before["blocking"] == 1 and "6 face(s)" in before["findings"][0], f"the save reports it: {before}")
    r = env.run("SEM.SURFACE.CREATE", name="walls", role="wall", remainder_of=[fluid(env).Name])
    check(r.succeeded, f"naming call: {r.message}")
    after = saved(env)
    check(after == {"blocking": 0, "findings": []}, f"after naming the save is clean: {after}")

    env = model("bug5238c")
    r = domain(env, tag_faces=SIDES, obstacle_surface="walls")
    check(r.succeeded and not unnamed(r), f"obstacle_surface names the walls, no warning: {r.message} {r.warnings}")
    names = {region.display_name: str(region.role.value) for region in env.regions.regions.values()}
    check(names.get("walls") == "wall", f"the surface is called walls: {names}")
    check(saved(env) == {"blocking": 0, "findings": []}, "and the save is clean")
    r = env.run("CFD.ENCLOSURE.BOX", quiet=True, around=["House"], obstacle_surface="walls")
    check(not r.succeeded and "subtract_obstacles" in r.message, f"without the cut it is refused: {r.message}")

    env = model("bug5238d")
    r = env.run("CFD.ENCLOSURE.BOX", around=["House"], margins={"side": mm(100)}, name="Air")
    r = env.run("CFD.SUBTRACT_OBSTACLE", enclosure=r.created[-1].identifier, obstacle="House")
    check(r.succeeded and len(unnamed(r)) == 1, f"CFD.SUBTRACT_OBSTACLE on its own warns too: {r.message}")

    for angle in (10.0, -10.0):
        env = model("bug5242")
        sketch(env, "S", 20.0)
        env.run("CAD.PAD", profile="S", length=mm(10), taper=Quantity(angle, "deg"), name="P")
        pad = next(o for o in env.doc.Objects if o.TypeId == "PartDesign::Pad").Shape
        check((width(pad, 10.0) > 40.0) == (angle > 0), f"CAD.PAD taper {angle:g}: far end {width(pad, 10.0):.3f} of 40")
        env = model("bug5242p")
        sketch(env, "S", 40.0)
        base = env.run("CAD.PAD", profile="S", length=mm(20)).created[-1].identifier
        sketch(env, "Q", 12.0, 20.0)
        env.run("CAD.POCKET", profile="Q", base=base, depth=mm(10), taper=Quantity(angle, "deg"))
        cut = env.obj(base).Shape
        check((width(cut, 10.0) > 24.0) == (angle > 0), f"CAD.POCKET taper {angle:g}: floor {width(cut, 10.0):.3f} of 24")
        env = model("bug5242r")
        sketch(env, "S", 20.0)
        r = env.run("DIRECT.PULL.SKETCH_REGION", base="S", distance=mm(10), taper=Quantity(angle, "deg"),
                    result_policy="new_body")
        pulled = env.obj(r.created[-1].identifier).Shape
        check((width(pulled, 10.0) < 40.0) == (angle > 0),
              f"DIRECT.PULL.SKETCH_REGION new_body taper {angle:g}: far end {width(pulled, 10.0):.3f} of 40")
    finish("BUG5238")


main()
