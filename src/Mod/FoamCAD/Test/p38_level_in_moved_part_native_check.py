# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-21-23: BIM elements made on a level that is in a moved, turned part stand where they were given.

The numbers given are the model's, as for every other operation: each element stands where the same one without a level
stands, and is filed in the level and its part. Headless; run through Distribution/run_checks.py.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from p38_l21d_scene import Scene, V, check, mm, point, run_scenes, said  # noqa: E402

import FoamApp  # noqa: E402

KINDS = {
    "wall": ("CAD.BIM.WALL", dict(start=point(100, 0, 0), end=point(4000, 500, 0))),
    "column": ("CAD.BIM.STRUCTURE", dict(kind="column", position=point(200, 300, 0))),
    "slab": ("CAD.BIM.STRUCTURE", dict(kind="slab", position=point(200, 300, 0))),
    "beam": ("CAD.BIM.STRUCTURE", dict(kind="beam", start=point(0, 0, 3000), end=point(3000, 0, 3000))),
    "stairs": ("CAD.BIM.STAIRS", dict(origin=point(500, 0, 0))),
    "grid": ("CAD.BIM.GRID", dict(x_count=2, y_count=2, origin=point(100, 200, 0))),
}


def points(obj):
    """The corners of `obj` as the model shows them."""
    holder = obj.getParentGeoFeatureGroup()
    place = holder.getGlobalPlacement() if holder is not None else FoamApp.Placement()
    return sorted(tuple(round(c, 3) + 0.0 for c in place.multVec(v.Point)) for v in obj.Shape.Vertexes)


def elements(scene, operation, params):
    before = {o.Name for o in scene.doc.Objects}
    result = scene.run(operation, **params)
    if not result.succeeded:
        return said(result)
    # the path of a railing is hidden and at the model's origin; the grid has no solids
    return [o for o in scene.doc.Objects if o.Name not in before and getattr(o, "Shape", None)
            and (o.Shape.Solids or (operation == "CAD.BIM.GRID" and o.Shape.Vertexes))]


def on_a_level(place):
    scene = Scene()
    level = scene.made("CAD.BIM.LEVEL", label="Ground", elevation=mm(0))
    part = scene.doc.addObject("App::Part", "House")
    part.addObject(level)
    part.Placement = place
    scene.doc.recompute()
    where = "in a moved part" if not place.isIdentity() else "control: in a part that stands at the origin"
    for kind, (operation, params) in KINDS.items():
        free, held = elements(scene, operation, params), elements(scene, operation, dict(params, level=level.Name))
        both = free and held and not isinstance(free, str) and not isinstance(held, str)
        check("%s, %s: both are made" % (where, kind), both, (free, held))
        if not both:
            continue
        check("%s, %s: stands where it was given" % (where, kind), [points(o) for o in held] == [points(o) for o in free],
              ([points(o)[:2] for o in held], [points(o)[:2] for o in free]))
        check("%s, %s: is in the level and its part" % (where, kind),
              all((o in level.Group or "Rail" in o.Label or "Pipe" in o.Name) and o.getParentGeoFeatureGroup() is part
                  for o in held), ([o.Name for o in level.Group], [(o.Name, o.Label) for o in held]))
    check("%s: the level stayed in its part" % where, level.getParentGeoFeatureGroup() is part, level.InList)


def moved():
    on_a_level(FoamApp.Placement(V(1000, 2000, 300), FoamApp.Rotation(V(0, 0, 1), 30)))


def at_the_origin():
    on_a_level(FoamApp.Placement())


raise SystemExit(run_scenes("P38 LEVEL IN MOVED PART", (moved, at_the_origin)))
