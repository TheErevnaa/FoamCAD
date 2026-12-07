# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q18 fixtures: facet soups built with numpy only (no FoamCAD), shared by the unit tests,
the headless check and the live GUI check.

All triangles are (N, 3, 3) float arrays in mm.
"""

from __future__ import annotations

import numpy as np


def _quad(p0, p1, p2, p3, div=1):
    """A planar quad p0 p1 p2 p3 (counter-clockwise), cut into div x div cells, 2 triangles each."""
    p0, p1, p2, p3 = (np.asarray(p, float) for p in (p0, p1, p2, p3))
    out = []
    for i in range(div):
        for j in range(div):
            def pt(u, v):
                return (p0 * (1 - u) * (1 - v) + p1 * u * (1 - v) + p2 * u * v + p3 * (1 - u) * v)

            a, b = pt(i / div, j / div), pt((i + 1) / div, j / div)
            c, d = pt((i + 1) / div, (j + 1) / div), pt(i / div, (j + 1) / div)
            out.append([a, b, c])
            out.append([a, c, d])
    return np.array(out)


def box(lo, hi, div=1):
    """Closed box, outward-wound, each face cut into div x div cells."""
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    faces = [
        ((x0, y0, z0), (x0, y1, z0), (x0, y1, z1), (x0, y0, z1)),  # -x
        ((x1, y0, z0), (x1, y0, z1), (x1, y1, z1), (x1, y1, z0)),  # +x
        ((x0, y0, z0), (x0, y0, z1), (x1, y0, z1), (x1, y0, z0)),  # -y
        ((x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)),  # +y
        ((x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)),  # -z
        ((x0, y0, z1), (x0, y1, z1), (x1, y1, z1), (x1, y0, z1)),  # +z
    ]
    return np.concatenate([_quad(*f, div=div) for f in faces])


def flip(tris, every=3):
    """Reverse the winding of every `every`-th triangle (flipped facets)."""
    out = tris.copy()
    out[::every] = out[::every, ::-1]
    return out


def tunnel_block(size=(30.0, 20.0, 20.0), width=8.0):
    """A block with a square through-tunnel of `width` along x, centred in y and z.

    Returns (triangles, centre_point_of_tunnel, fluid_run_box (lo, hi)) -- the box lies inside the
    tunnel, off its walls.
    """
    lx, ly, lz = size
    cy, cz = ly / 2, lz / 2
    w = width / 2
    iy0, iy1, iz0, iz1 = cy - w, cy + w, cz - w, cz + w
    tris = []
    # outer four long faces
    tris.append(_quad((0, 0, 0), (lx, 0, 0), (lx, 0, lz), (0, 0, lz)))
    tris.append(_quad((0, ly, 0), (0, ly, lz), (lx, ly, lz), (lx, ly, 0)))
    tris.append(_quad((0, 0, 0), (0, ly, 0), (lx, ly, 0), (lx, 0, 0)))
    tris.append(_quad((0, 0, lz), (lx, 0, lz), (lx, ly, lz), (0, ly, lz)))
    # tunnel walls
    tris.append(_quad((0, iy0, iz0), (lx, iy0, iz0), (lx, iy0, iz1), (0, iy0, iz1)))
    tris.append(_quad((0, iy1, iz0), (0, iy1, iz1), (lx, iy1, iz1), (lx, iy1, iz0)))
    tris.append(_quad((0, iy0, iz0), (0, iy1, iz0), (lx, iy1, iz0), (lx, iy0, iz0)))
    tris.append(_quad((0, iy0, iz1), (lx, iy0, iz1), (lx, iy1, iz1), (0, iy1, iz1)))
    # end frames (outer rectangle minus the tunnel square), four trapezoids each
    for x in (0.0, lx):
        corners = [((x, 0, 0), (x, ly, 0), (x, iy1, iz0), (x, iy0, iz0)),
                   ((x, ly, 0), (x, ly, lz), (x, iy1, iz1), (x, iy1, iz0)),
                   ((x, ly, lz), (x, 0, lz), (x, iy0, iz1), (x, iy1, iz1)),
                   ((x, 0, lz), (x, 0, 0), (x, iy0, iz0), (x, iy0, iz1))]
        for c in corners:
            tris.append(_quad(*c))
    centre = (lx / 2, cy, cz)
    inset = 2.0 if width >= 5 else width * 0.2  # a run of fluid inside the walls (square corners round off)
    return (np.concatenate(tris), centre,
            ((1.0, iy0 + inset, iz0 + inset), (lx - 1.0, iy1 - inset, iz1 - inset)))


def hollow_box(lo, hi):
    """Just a closed box surface (its inside is a sealed cavity from the outside's point of view)."""
    return box(lo, hi)


def dirty_assembly(gap=0.3):
    """Q18 dirty facet assembly.

    A unit-10 cube (flipped facets), B beside it across `gap` mm (every facet duplicated), C a
    4x4x10 post overlapping A and sticking out of it (its top face cut in 0.5 mm cells with one
    cell missing: a 0.5 mm crack).

    Returns (triangles, expected_union_volume_mm3, expected_bridged_extra_mm3).
    """
    a = flip(box((0, 0, 0), (10, 10, 10), div=2), every=3)
    b0 = box((10 + gap, 0, 0), (20 + gap, 10, 10), div=2)
    b = np.concatenate([b0, b0])  # duplicated facets
    c = box((3, 3, 6), (7, 7, 16), div=1)
    # re-cut the top of C in 0.5 mm cells and drop one: replace the 2 top triangles
    top = _quad((3, 3, 16), (3, 7, 16), (7, 7, 16), (7, 3, 16), div=8)
    c = np.concatenate([c[:-2], top[1:]])
    union = 1000.0 + (4 * 4 * 6.0) + 1000.0  # A, post above A, B
    return np.concatenate([a, b, c]), union, gap * 10 * 10
