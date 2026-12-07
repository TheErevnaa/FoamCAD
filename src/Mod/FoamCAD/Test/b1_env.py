# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared harness for the B1 solid-feature checks (FoamCADCmd): the A7 facade harness plus sketch helpers."""

from __future__ import annotations

from a7_env import Env, V, check, close, deg, failures, finish, mm, vec  # noqa: F401  (re-exported)

import FoamApp  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402,F401


def make_sketch(env, name, placement, items):
    """A Sketcher sketch at ``placement`` holding ``items`` (Part geometry in sketch coordinates)."""
    sk = env.doc.addObject("Sketcher::SketchObject", name)
    sk.Placement = placement
    for geo in items:
        sk.addGeometry(geo, False)
    env.doc.recompute()
    return sk


def yz_plane(x=0.0):
    """Sketch plane YZ at x: sketch X -> world Y, sketch Y -> world Z, normal -> world +X."""
    return FoamApp.Placement(V(x, 0, 0), FoamApp.Rotation(V(1, 1, 1), 120))


def xz_plane(y=0.0):
    return FoamApp.Placement(V(0, y, 0), FoamApp.Rotation(V(1, 0, 0), 90))


def xy_plane(z=0.0):
    return FoamApp.Placement(V(0, 0, z), FoamApp.Rotation())


def line2(a, b):
    return Part.LineSegment(V(a[0], a[1], 0), V(b[0], b[1], 0))


def rect2(x0, y0, x1, y1):
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return [line2(pts[i], pts[(i + 1) % 4]) for i in range(4)]


def circle2(cx, cy, r):
    return Part.Circle(V(cx, cy, 0), V(0, 0, 1), r)


def l_bracket(env, name="Bracket"):
    """A floor 100x60x10 with a 100x10x50 wall on its back edge: inner corner along X at y=10, z=10."""
    floor = env.box("Floor", 100, 60, 10)
    wall = env.box("Wall", 100, 10, 50, at=(0, 0, 10))
    r = env.run("CAD.BOOLEAN.FUSE", base=floor, tool=wall, name=name)
    return r.created[-1].identifier


def bbox_close(shape, lo, hi, tol=1e-6):
    b = shape.BoundBox
    return all(abs(a - e) <= tol for a, e in zip((b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax), (*lo, *hi)))
