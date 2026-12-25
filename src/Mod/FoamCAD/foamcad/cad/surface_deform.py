# SPDX-License-Identifier: LGPL-2.1-or-later
"""SF-9: surface body tools -- transform, fair, deform and flatten.

- ``CAD.SURFACE.TRANSFORM``: move, rotate or scale a surface body (a copy when asked); a uniform
  transform is exact, a non-uniform scale converts the faces to B-splines (reported).
- ``CAD.SURFACE.FAIR``: minimises the pole net's bending energy (squared second differences
  across both parameter directions) with a fidelity weight on the free poles. The outer
  ``hold`` rows (1 for G0, 2 for G1, 3 for G2) never move, so a faired face keeps its seams and
  tangents. The weight is searched so the largest sampled distance to the original surface stays
  within ``max_deviation``; the report says whether the bound or the energy minimum ended it.
- ``CAD.SURFACE.DEFORM``: bend, twist or free-form lattice. The map is applied to the poles of
  each untrimmed B-spline face; the surface is refined (knot insertion) until its sampled
  distance to the mapped original surface is within ``tolerance``, or the refusal says where.
- ``CAD.SURFACE.FLATTEN``: a plane, cylinder or cone face unrolls exactly (its outline is
  mapped through the pcurves). Any other untrimmed B-spline face is sampled on a grid and
  flattened with as-rigid-as-possible iterations; the strain of every mesh edge is reported and
  the flattening is refused above ``max_distortion`` per cent.

Each result is a FeaturePython linked to its source; editing the source recomputes it. The pure
helpers (maps, solvers, option parsers) have no FoamCAD dependency and are unit-tested.
"""

from __future__ import annotations

import json
import math

from ..facade.envelope import OperationArtifact  # noqa: F401 - kept for symmetry with sibling modules
from .containers import placed
from .face_links import followed
from .handlers import GeometryError, HandlerContext, _doc
from .safe_solid import solid_from_shell
from .surface_utils import _Feature, _faces_of, _finish, _links
from .units import UnitError, to_deg, to_mm, to_scalar

TRANSFORM = "CAD.SURFACE.TRANSFORM"
FAIR = "CAD.SURFACE.FAIR"
DEFORM = "CAD.SURFACE.DEFORM"
FLATTEN = "CAD.SURFACE.FLATTEN"

TRANSFORM_MODES = ("move", "rotate", "scale")
HOLDS = ("G0", "G1", "G2")
DEFORM_MODES = ("bend", "twist", "lattice")
BEND_LIMIT_DEG = 180.0
TWIST_LIMIT_DEG = 720.0
LATTICE_MIN, LATTICE_MAX = 2, 8
DEVIATION_SAMPLES = 17
DENSE_SAMPLES = 61
DENSE_ROUNDS = 6
DEFORM_SAMPLES = 21
MAX_REFINEMENTS = 12
MAX_POLES = 6000
FREE_MU, TIGHT_MU = 1e-9, 1e6
ARAP_ITERATIONS = 40
AUTO_SEAM_SMOOTHING = 4
MAX_AUTO_SEAMS = 24
MESH_MIN_TRIANGLES = 1200
GRID_MIN, GRID_MAX = 17, 65
DEVELOPABLE_STRAIN = 1e-3
OUTLINE_POINTS = 64


class SurfaceDeformError(ValueError):
    """The tool cannot build its result within its bound; the message says where and why."""


# ------------------------------------------------------------------ pure maps


def _unit(v):
    n = math.sqrt(sum(x * x for x in v))
    return tuple(x / n for x in v)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def frame(axis, direction):
    """Orthonormal (axis, direction, normal = axis x direction); direction loses its axis part."""
    a = _unit(axis)
    d = tuple(x - _dot(direction, a) * y for x, y in zip(direction, a))
    d = _unit(d)
    return a, d, _cross(a, d)


def bend_map(point, center, axis, direction, angle, length):
    """Bend about `axis`: material along `direction` curves through `angle` radians per `length` mm.

    The neutral surface (the plane through `center` spanned by axis and direction) keeps its
    lengths; a point h along the normal lies on the circle of radius R - h about the centre of
    curvature, R = length / angle.
    """
    if angle == 0.0:
        return tuple(point)
    a, d, n = frame(axis, direction)
    r = length / angle
    rel = tuple(p - c for p, c in zip(point, center))
    s, t, h = _dot(rel, d), _dot(rel, a), _dot(rel, n)
    phi = s / r
    out = []
    for k in range(3):
        out.append(center[k] + r * n[k] + t * a[k] + (r - h) * (math.sin(phi) * d[k] - math.cos(phi) * n[k]))
    return tuple(out)


def twist_map(point, center, axis, angle, length):
    """Twist about `axis`: a point `t` mm along it turns by angle * t / length radians."""
    a = _unit(axis)
    rel = tuple(p - c for p, c in zip(point, center))
    t = _dot(rel, a)
    phi = angle * t / length
    # Rodrigues rotation of the part of rel across the axis
    along = tuple(t * x for x in a)
    perp = tuple(r - x for r, x in zip(rel, along))
    cr = _cross(a, perp)
    rotated = tuple(p * math.cos(phi) + c * math.sin(phi) for p, c in zip(perp, cr))
    return tuple(center[k] + along[k] + rotated[k] for k in range(3))


def _bernstein(n, i, t):
    return math.comb(n, i) * t ** i * (1.0 - t) ** (n - i)


def lattice_map(point, box, counts, handles):
    """Free-form deformation: the handles' offsets blended by trivariate Bernstein weights.

    `box` is (minimum corner, size); `counts` the lattice points per axis; `handles`
    {(i, j, k): (dx, dy, dz)}. Parameters are clamped to the box.
    """
    lo, size = box
    st = [min(max((point[k] - lo[k]) / size[k], 0.0), 1.0) if size[k] else 0.0 for k in range(3)]
    move = [0.0, 0.0, 0.0]
    for (i, j, k), offset in handles.items():
        w = (_bernstein(counts[0] - 1, i, st[0]) * _bernstein(counts[1] - 1, j, st[1])
             * _bernstein(counts[2] - 1, k, st[2]))
        for c in range(3):
            move[c] += w * offset[c]
    return tuple(point[c] + move[c] for c in range(3))


# ------------------------------------------------------------------ pure solvers (numpy)


def _second_difference(n, periodic=False):
    """Second-difference matrix of n poles; a periodic direction (BUG-943) wraps around, so it has n rows."""
    import numpy as np  # noqa: PLC0415

    if periodic:
        d = np.zeros((n, n))
        for i in range(n):
            d[i, (i - 1) % n] += 1.0
            d[i, i] += -2.0
            d[i, (i + 1) % n] += 1.0
        return d
    d = np.zeros((max(n - 2, 0), n))
    for i in range(n - 2):
        d[i, i:i + 3] = (1.0, -2.0, 1.0)
    return d


def pole_energy(grid, periodic=(False, False)) -> float:
    """Sum of squared second differences of the pole net across u and across v (wrapping in a periodic direction)."""
    import numpy as np  # noqa: PLC0415

    g = np.asarray(grid, dtype=float)
    if periodic[0]:
        du = np.roll(g, -1, axis=0) - 2 * g + np.roll(g, 1, axis=0)
    else:
        du = g[:-2] - 2 * g[1:-1] + g[2:]
    if periodic[1]:
        dv = np.roll(g, -1, axis=1) - 2 * g + np.roll(g, 1, axis=1)
    else:
        dv = g[:, :-2] - 2 * g[:, 1:-1] + g[:, 2:]
    return float((du ** 2).sum() + (dv ** 2).sum())


def _fair_system(nu, nv, periodic=(False, False)):
    """A = DuT Du + DvT Dv over the flattened net (index i * nv + j); sparse when scipy is there."""
    import numpy as np  # noqa: PLC0415

    du, dv = _second_difference(nu, periodic[0]), _second_difference(nv, periodic[1])
    try:
        import scipy.sparse as sp  # noqa: PLC0415

        a_u = sp.kron(sp.csr_matrix(du), sp.identity(nv, format="csr"))
        a_v = sp.kron(sp.identity(nu, format="csr"), sp.csr_matrix(dv))
        return (a_u.T @ a_u + a_v.T @ a_v).tocsc(), True
    except ImportError:
        a_u = np.kron(du, np.eye(nv))
        a_v = np.kron(np.eye(nu), dv)
        return a_u.T @ a_u + a_v.T @ a_v, False


def fair_poles(grid, hold, mu, periodic=(False, False)):
    """Poles minimising bending energy + mu * (move of the free poles)^2; `hold` outer rows stay.

    mu -> 0 is the pure energy minimum with the held rows as boundary data; mu large leaves the
    net untouched. A *periodic* direction (a closed surface's seam, BUG-943) has no outer rows: it wraps,
    and nothing is held along it."""
    import numpy as np  # noqa: PLC0415

    g = np.asarray(grid, dtype=float)
    nu, nv = g.shape[:2]
    hold_u, hold_v = (0 if periodic[0] else hold), (0 if periodic[1] else hold)
    if (not periodic[0] and nu <= 2 * hold) or (not periodic[1] and nv <= 2 * hold):
        return g.copy()
    a, sparse = _fair_system(nu, nv, periodic)
    index = np.arange(nu * nv).reshape(nu, nv)
    free_mask = np.zeros((nu, nv), dtype=bool)
    free_mask[hold_u:nu - hold_u, hold_v:nv - hold_v] = True
    free, fixed = index[free_mask], index[~free_mask]
    flat = g.reshape(nu * nv, 3)
    if sparse:
        import scipy.sparse as sp  # noqa: PLC0415
        from scipy.sparse.linalg import splu  # noqa: PLC0415

        aff = a[free][:, free] + mu * sp.identity(len(free), format="csc")
        rhs = mu * flat[free] - a[free][:, fixed] @ flat[fixed]
        solved = splu(aff.tocsc()).solve(np.asarray(rhs))
    else:
        aff = a[np.ix_(free, free)] + mu * np.eye(len(free))
        rhs = mu * flat[free] - a[np.ix_(free, fixed)] @ flat[fixed]
        solved = np.linalg.solve(aff, rhs)
    out = flat.copy()
    out[free] = solved
    return out.reshape(nu, nv, 3)


def fair_within(grid, hold, deviation, bound, iterations=40, periodic=(False, False)):
    """The most faired net whose `deviation(poles)` stays within `bound`: (poles, mu, bound_reached).

    deviation falls as mu grows, so the smallest mu inside the bound is found by bisection on its
    logarithm. `bound_reached` is False when even the energy minimum is within the bound."""
    free = fair_poles(grid, hold, FREE_MU, periodic)
    if deviation(free) <= bound:
        return free, FREE_MU, False
    lo, hi = math.log(FREE_MU), math.log(TIGHT_MU)
    best = fair_poles(grid, hold, TIGHT_MU, periodic)
    for _ in range(iterations):
        mid = 0.5 * (lo + hi)
        trial = fair_poles(grid, hold, math.exp(mid), periodic)
        if deviation(trial) <= bound:
            hi, best = mid, trial
        else:
            lo = mid
    return best, math.exp(hi), True


def _triangle_frames(pts, tris):
    """Local isometric 2D coordinates of every triangle's corners."""
    import numpy as np  # noqa: PLC0415

    a, b, c = pts[tris[:, 0]], pts[tris[:, 1]], pts[tris[:, 2]]
    e1, e2 = b - a, c - a
    l1 = np.linalg.norm(e1, axis=1)
    x = (e1 * e2).sum(1) / l1
    y = np.linalg.norm(np.cross(e1, e2), axis=1) / l1
    local = np.zeros((len(tris), 3, 2))
    local[:, 1, 0] = l1
    local[:, 2, 0], local[:, 2, 1] = x, y
    return local


def _cotangents(local):
    """Cotangent of the corner opposite each edge (0-1, 1-2, 2-0) of every triangle, floored so that an
    obtuse corner cannot make the global ARAP system indefinite."""
    import numpy as np  # noqa: PLC0415

    cot = np.zeros((len(local), 3))
    for k in range(3):
        i, j, o = k, (k + 1) % 3, (k + 2) % 3
        u, v = local[:, i] - local[:, o], local[:, j] - local[:, o]
        cross = np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])
        cot[:, k] = (u * v).sum(1) / np.maximum(cross, 1e-300)
    return np.maximum(cot, 1e-4)


def _components(n, tris):
    """(count, label per vertex) of the triangle-connected pieces of a mesh."""
    import numpy as np  # noqa: PLC0415
    import scipy.sparse as sp  # noqa: PLC0415
    from scipy.sparse.csgraph import connected_components  # noqa: PLC0415

    rows = np.concatenate([tris[:, 0], tris[:, 1], tris[:, 2]])
    cols = np.concatenate([tris[:, 1], tris[:, 2], tris[:, 0]])
    graph = sp.coo_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, n))
    return connected_components(graph, directed=False)


def _orient_positive(flat, tris):
    """Mirror *flat* when its triangles run clockwise (the local frames are counter-clockwise)."""
    d1, d2 = flat[tris[:, 1]] - flat[tris[:, 0]], flat[tris[:, 2]] - flat[tris[:, 0]]
    if (d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]).sum() < 0:
        flat = flat.copy()
        flat[:, 1] *= -1.0
    return flat


def _lscm_piece(pts, tris):
    """Least-squares conformal map (Levy et al.) of one connected mesh, two far-apart vertices pinned."""
    import numpy as np  # noqa: PLC0415
    import scipy.sparse as sp  # noqa: PLC0415
    from scipy.sparse.linalg import spsolve  # noqa: PLC0415

    n, count = len(pts), len(tris)
    local = _triangle_frames(pts, tris)
    x, y = local[:, :, 0], local[:, :, 1]
    d_t = (x[:, 0] * y[:, 1] - y[:, 0] * x[:, 1] + x[:, 1] * y[:, 2] - y[:, 1] * x[:, 2]
           + x[:, 2] * y[:, 0] - y[:, 2] * x[:, 0])
    scale = 1.0 / np.sqrt(np.maximum(d_t, 1e-300))
    wr = np.stack([x[:, 2] - x[:, 1], x[:, 0] - x[:, 2], x[:, 1] - x[:, 0]], 1) * scale[:, None]
    wi = np.stack([y[:, 2] - y[:, 1], y[:, 0] - y[:, 2], y[:, 1] - y[:, 0]], 1) * scale[:, None]
    rows, cols, vals = [], [], []
    t_index = np.arange(count)
    for k in range(3):
        vk = tris[:, k]
        rows += [2 * t_index, 2 * t_index, 2 * t_index + 1, 2 * t_index + 1]
        cols += [vk, n + vk, n + vk, vk]
        vals += [wr[:, k], -wi[:, k], wr[:, k], wi[:, k]]
    a_full = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))),
                           shape=(2 * count, 2 * n))
    used = np.unique(tris)
    first = used[0]
    a = used[int(np.argmax(np.linalg.norm(pts[used] - pts[first], axis=1)))]
    b = used[int(np.argmax(np.linalg.norm(pts[used] - pts[a], axis=1)))]
    pinned = np.array([a, n + a, b, n + b])
    values = np.array([0.0, 0.0, float(np.linalg.norm(pts[b] - pts[a])), 0.0])
    free = np.setdiff1d(np.concatenate([used, n + used]), pinned)
    a_free, a_pin = a_full[:, free], a_full[:, pinned]
    normal = (a_free.T @ a_free).tocsc()
    # a tiny ridge keeps a single-triangle or already-flat piece solvable
    normal = normal + sp.identity(len(free), format="csc") * 1e-12
    solution = spsolve(normal, -(a_free.T @ (a_pin @ values)))
    flat = np.zeros((n, 2))
    flat[free % n, free // n] = np.asarray(solution).reshape(-1)
    flat[a], flat[b] = (0.0, 0.0), (values[2], 0.0)
    return _orient_positive(flat, tris)


def _arap_piece(pts, tris, start, iterations):
    """As-rigid-as-possible refinement of *start* (local-global iterations, sparse cotangent system)."""
    import numpy as np  # noqa: PLC0415
    import scipy.sparse as sp  # noqa: PLC0415
    from scipy.sparse.linalg import splu  # noqa: PLC0415

    n = len(pts)
    local = _triangle_frames(pts, tris)
    cot = _cotangents(local)
    ii, jj, ww = [], [], []
    for k in range(3):
        i, j = tris[:, k], tris[:, (k + 1) % 3]
        ii += [i, j, i, j]
        jj += [j, i, i, j]
        ww += [-cot[:, k], -cot[:, k], cot[:, k], cot[:, k]]
    lap = sp.coo_matrix((np.concatenate(ww), (np.concatenate(ii), np.concatenate(jj))), shape=(n, n)).tocsr()
    used = np.unique(tris)
    pin = used[0]
    free = used[used != pin]
    solver = splu(lap[free][:, free].tocsc())
    to_pin = lap[free][:, [pin]]
    flat = start.copy()
    for _ in range(iterations):
        cov = np.zeros((len(tris), 2, 2))
        for k in range(3):
            i, j = k, (k + 1) % 3
            dx = flat[tris[:, i]] - flat[tris[:, j]]
            du = local[:, i] - local[:, j]
            cov += cot[:, k, None, None] * dx[:, :, None] * du[:, None, :]
        u, _, vh = np.linalg.svd(cov)
        rot = u @ vh
        flip = np.linalg.det(rot) < 0
        if flip.any():
            u[flip, :, 1] *= -1.0
            rot = u @ vh
        rhs = np.zeros((n, 2))
        for k in range(3):
            i, j = k, (k + 1) % 3
            term = cot[:, k, None] * np.einsum("tab,tb->ta", rot, local[:, i] - local[:, j])
            np.add.at(rhs, tris[:, i], term)
            np.add.at(rhs, tris[:, j], -term)
        new = flat.copy()
        new[free] = solver.solve(rhs[free] - to_pin @ flat[[pin]])
        shift = float(np.abs(new - flat).max())
        flat = new
        if shift < 1e-9 * max(float(np.ptp(flat)), 1.0):
            break
    return flat


def lscm_flatten(pts, tris):
    """Least-squares conformal flattening of a triangle mesh: (n, 2) coordinates, pieces laid side by side."""
    return _flatten_pieces(pts, tris, 0)


def arap_flatten(pts, tris, iterations=ARAP_ITERATIONS):
    """Least-distortion flattening of a triangle mesh: an LSCM start refined by as-rigid-as-possible
    local-global iterations (Liu et al. 2008). (n, 2) coordinates; each connected piece is flattened alone and the
    pieces are laid side by side."""
    return _flatten_pieces(pts, tris, iterations)


def _flatten_pieces(pts, tris, iterations):
    import numpy as np  # noqa: PLC0415

    pts, tris = np.asarray(pts, dtype=float), np.asarray(tris, dtype=int)
    count, label = _components(len(pts), tris)
    flat = np.zeros((len(pts), 2))
    cursor = 0.0
    order = sorted(range(count), key=lambda c: int(np.flatnonzero(label == c)[0]))
    for piece in order:
        sub = tris[label[tris[:, 0]] == piece]
        if not len(sub):
            continue
        start = _lscm_piece(pts, sub)
        out = _arap_piece(pts, sub, start, iterations) if iterations else start
        verts = np.unique(sub)
        # turn the piece onto its principal axes (a pure rotation), so the outline is not left at ARAP's free angle
        centre = out[verts].mean(0)
        _, _, vt = np.linalg.svd(out[verts] - centre, full_matrices=False)
        axes = vt.copy()
        if np.linalg.det(axes) < 0:
            axes[1] *= -1.0
        out[verts] = (out[verts] - centre) @ axes.T
        out[verts] -= out[verts].min(0)
        out[verts, 0] += cursor
        flat[verts] = out[verts]
        cursor = float(flat[verts, 0].max()) + 0.05 * max(float(np.ptp(pts[verts], axis=0).max()), 1.0)
    return flat


def mesh_edges(tris):
    """The undirected edges of a triangle mesh as a sorted (m, 2) array."""
    import numpy as np  # noqa: PLC0415

    edges = np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]])
    return np.unique(np.sort(edges, axis=1), axis=0)


def boundary_loops(tris):
    """Closed vertex loops along the free edges of a triangle mesh (directed as the triangles run: an outer loop
    counter-clockwise, a hole clockwise)."""
    directed = set()
    for a, b, c in tris.tolist():
        directed.update(((a, b), (b, c), (c, a)))
    free = {}
    for (u, v) in directed:
        if (v, u) not in directed:
            free.setdefault(u, []).append(v)
    loops = []
    while free:
        start = next(iter(free))
        loop, here = [start], start
        while True:
            nexts = free.get(here)
            if not nexts:
                break
            there = nexts.pop()
            if not nexts:
                del free[here]
            if there == start:
                break
            loop.append(there)
            here = there
        if len(loop) >= 3:
            loops.append(loop)
    return loops


def cut_mesh(pts, tris, cuts):
    """(points, triangles, origin) of the mesh opened along *cuts* (a set of frozenset({a, b}) edges): the vertices
    of a cut are duplicated per side so the sides separate; a cut that ends inside leaves a slit."""
    import numpy as np  # noqa: PLC0415

    pts, tris = np.asarray(pts, dtype=float), np.asarray(tris, dtype=int)
    parent = {}

    def find(key):
        root = key
        while parent.setdefault(root, root) != root:
            root = parent[root]
        while parent[key] != root:
            parent[key], key = root, parent[key]
        return root

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    owner = {}
    for t, tri in enumerate(tris.tolist()):
        for k in range(3):
            find((t, tri[k]))
            u, v = tri[k], tri[(k + 1) % 3]
            key = (min(u, v), max(u, v))
            if key in owner and frozenset(key) not in cuts:
                other = owner[key]
                union((t, u), (other, u))
                union((t, v), (other, v))
            else:
                owner.setdefault(key, t)
    new_id, origin = {}, []
    out = np.empty_like(tris)
    for t, tri in enumerate(tris.tolist()):
        for k in range(3):
            root = find((t, tri[k]))
            if root not in new_id:
                new_id[root] = len(origin)
                origin.append(tri[k])
            out[t, k] = new_id[root]
    origin = np.array(origin, dtype=int)
    return pts[origin], out, origin


def _edge_graph(pts, tris):
    import numpy as np  # noqa: PLC0415
    import scipy.sparse as sp  # noqa: PLC0415

    edges = mesh_edges(tris)
    length = np.linalg.norm(pts[edges[:, 0]] - pts[edges[:, 1]], axis=1)
    n = len(pts)
    graph = sp.coo_matrix((np.concatenate([length, length]),
                           (np.concatenate([edges[:, 0], edges[:, 1]]), np.concatenate([edges[:, 1], edges[:, 0]]))),
                          shape=(n, n)).tocsr()
    return graph, length


def seam_edges(pts, tris, seams, tolerance=None):
    """Mesh edges (a set of frozenset({a, b})) along each seam polyline of 3D points: every point snaps to its
    nearest vertex and consecutive vertices are joined by the shortest path along the mesh edges."""
    import numpy as np  # noqa: PLC0415
    from scipy.sparse.csgraph import dijkstra  # noqa: PLC0415

    pts, tris = np.asarray(pts, dtype=float), np.asarray(tris, dtype=int)
    graph, length = _edge_graph(pts, tris)
    reach = float(length.max()) * 2.0 if tolerance is None else float(tolerance)
    found = set()
    for number, seam in enumerate(seams, 1):
        vertices = []
        for p in seam:
            d = np.linalg.norm(pts - np.asarray(p, dtype=float), axis=1)
            v = int(d.argmin())
            if d[v] > reach:
                raise SurfaceDeformError(f"seam {number} does not lie on the face: a point is {d[v]:.4g} mm "
                                         f"from the nearest mesh vertex (allowed {reach:.4g} mm)")
            if not vertices or vertices[-1] != v:
                vertices.append(v)
        for a, b in zip(vertices, vertices[1:]):
            _, pred = dijkstra(graph, indices=a, return_predecessors=True)
            here = b
            while here != a:
                before = int(pred[here])
                if before < 0:
                    raise SurfaceDeformError(f"seam {number} joins two parts of the face that are not connected")
                found.add(frozenset((before, here)))
                here = before
    return found


def _vertex_strain(pts, flat, tris):
    """Largest strain of the edges around each vertex."""
    import numpy as np  # noqa: PLC0415

    out = np.zeros(len(pts))
    for k in range(3):
        i, j = tris[:, k], tris[:, (k + 1) % 3]
        strain = np.abs(np.linalg.norm(flat[i] - flat[j], axis=1)
                        / np.maximum(np.linalg.norm(pts[i] - pts[j], axis=1), 1e-300) - 1.0)
        np.maximum.at(out, i, strain)
        np.maximum.at(out, j, strain)
    return out


def _next_auto_seam(pts, tris, cuts, flat, cpts, ctris, origin):
    """The shortest mesh path from the most strained interior vertex to the boundary or an earlier seam, as a set
    of edges; empty when there is nowhere to cut."""
    import numpy as np  # noqa: PLC0415
    from scipy.sparse.csgraph import dijkstra  # noqa: PLC0415

    graph, _ = _edge_graph(pts, tris)
    target = np.zeros(len(pts), dtype=bool)
    for loop in boundary_loops(tris):
        target[loop] = True
    for cut in cuts:
        target[list(cut)] = True
    score = np.zeros(len(pts))
    np.maximum.at(score, origin, _vertex_strain(cpts, flat, ctris))
    # smoothed over a few rings, so the cut starts where a whole region is strained rather than at one
    # strained sliver next to the boundary
    adjacency = graph.astype(bool).astype(float)
    degree = np.maximum(np.asarray(adjacency.sum(1)).ravel(), 1.0)
    for _ in range(AUTO_SEAM_SMOOTHING):
        score = (adjacency @ score + score) / (degree + 1.0)
    score[target] = -1.0
    if score.max() <= 0.0:
        return set()
    source = int(score.argmax())
    dist, pred = dijkstra(graph, indices=source, return_predecessors=True)
    reachable = np.flatnonzero(target & np.isfinite(dist))
    if not len(reachable):
        return set()
    here = int(reachable[dist[reachable].argmin()])
    path = set()
    while here != source:
        before = int(pred[here])
        path.add(frozenset((before, here)))
        here = before
    return path


def unfold_mesh(pts, tris, cuts=(), auto_seams=0, max_strain=None, iterations=ARAP_ITERATIONS):
    """Flatten a mesh opened along *cuts*. When *auto_seams* is positive and the largest edge strain exceeds
    *max_strain*, up to that many further seams are cut, each from the most strained interior vertex to the
    nearest boundary or earlier seam, re-flattening after every cut. Returns a dict: flat, points and triangles
    of the cut mesh, origin (cut vertex -> source vertex), stats, pieces, cuts (all seam edges), auto (the
    automatic seams, as edge lists)."""
    import numpy as np  # noqa: PLC0415

    pts, tris = np.asarray(pts, dtype=float), np.asarray(tris, dtype=int)
    cuts, auto = set(cuts), []
    while True:
        cpts, ctris, origin = cut_mesh(pts, tris, cuts)
        flat = arap_flatten(cpts, ctris, iterations)
        stats = strain_stats(cpts, flat, ctris)
        if len(auto) >= auto_seams or max_strain is None or (stats["max_strain"] <= max_strain and not stats["flipped"]):
            break
        path = _next_auto_seam(pts, tris, cuts, flat, cpts, ctris, origin)
        if not path:
            break
        cuts |= path
        auto.append(sorted(tuple(sorted(e)) for e in path))
    count, _ = _components(len(cpts), ctris)
    return {"flat": flat, "points": cpts, "triangles": ctris, "origin": origin, "stats": stats,
            "pieces": list(range(count)), "cuts": cuts, "auto": auto}


def strain_stats(pts, flat, tris) -> dict:
    """Edge strain |flat length / 3D length - 1| and the area ratio of a flattening."""
    import numpy as np  # noqa: PLC0415

    pts, tris = np.asarray(pts, dtype=float), np.asarray(tris, dtype=int)
    flat = np.asarray(flat, dtype=float)
    worst, mean, count, worst_vertex = 0.0, 0.0, 0, 0
    for k in range(3):
        i, j = tris[:, k], tris[:, (k + 1) % 3]
        l3 = np.linalg.norm(pts[i] - pts[j], axis=1)
        l2 = np.linalg.norm(flat[i] - flat[j], axis=1)
        strain = np.abs(l2 / np.maximum(l3, 1e-300) - 1.0)
        if strain.max() > worst:
            worst, worst_vertex = float(strain.max()), int(i[int(strain.argmax())])
        mean += float(strain.sum())
        count += len(strain)
    a3 = 0.5 * np.linalg.norm(np.cross(pts[tris[:, 1]] - pts[tris[:, 0]], pts[tris[:, 2]] - pts[tris[:, 0]]), axis=1)
    d1, d2 = flat[tris[:, 1]] - flat[tris[:, 0]], flat[tris[:, 2]] - flat[tris[:, 0]]
    a2 = 0.5 * np.abs(d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0])
    # principal stretches of each triangle's map (singular values of its Jacobian); a negative flat area is a fold
    local = _triangle_frames(pts, tris)
    e1, e2 = local[:, 1] - local[:, 0], local[:, 2] - local[:, 0]
    f1, f2 = flat[tris[:, 1]] - flat[tris[:, 0]], flat[tris[:, 2]] - flat[tris[:, 0]]
    det_local = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
    inv = np.stack([np.stack([e2[:, 1], -e2[:, 0]], 1), np.stack([-e1[:, 1], e1[:, 0]], 1)], 1) / det_local[:, None, None]
    fm = np.stack([np.stack([f1[:, 0], f2[:, 0]], 1), np.stack([f1[:, 1], f2[:, 1]], 1)], 1)
    jac = fm @ inv
    sv = np.linalg.svd(jac, compute_uv=False)
    signed = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
    return {"max_strain": worst, "mean_strain": mean / max(count, 1), "worst_vertex": worst_vertex,
            "area_ratio": float(a2.sum() / a3.sum()), "flipped": int((signed < -1e-12 * max(a2.sum(), 1e-300)).sum()),
            "max_stretch": float(sv[:, 0].max()), "min_stretch": float(sv[:, 1].min())}


def unroll_cylinder(radius, u, v):
    """Cylinder (u angle, v height) to the plane: (radius * u, v)."""
    return radius * u, v


def unroll_cone(radius, semi_angle, u, v):
    """Cone (u angle, v along the generator from the radius-`radius` circle) to the plane sector."""
    s = abs(radius / math.sin(semi_angle) + v)
    phi = u * abs(math.sin(semi_angle))
    return s * math.cos(phi), s * math.sin(phi)


# ------------------------------------------------------------------ options


def _vector(raw, key, op):
    if not isinstance(raw, (list, tuple)) or len(raw) != 3 or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in raw):
        raise GeometryError(f"{op}: {key} must be a direction [x, y, z]; got {raw!r}")
    if not any(raw):
        raise GeometryError(f"{op}: {key} must not be the zero vector")
    return tuple(float(v) for v in raw)


def _point(raw, key, op):
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise GeometryError(f"{op}: {key} must be an [x, y, z] point of lengths; got {raw!r}")
    try:
        return tuple(to_mm(c) for c in raw)
    except UnitError as exc:
        raise GeometryError(f"{op}: {key}: {exc}") from None


def _length(params, key, op, required=True, default=None, positive=True):
    if key not in params:
        if required:
            raise GeometryError(f"{op}: {key} is required (a length such as '5 mm')")
        return default
    try:
        value = to_mm(params[key])
    except UnitError as exc:
        raise GeometryError(f"{op}: {key}: {exc}") from None
    if positive and value <= 0:
        raise GeometryError(f"{op}: {key} must be positive; got {value} mm")
    return value


def _angle(params, key, op):
    if key not in params:
        raise GeometryError(f"{op}: {key} is required (an angle such as '30 deg')")
    try:
        return to_deg(params[key])
    except UnitError as exc:
        raise GeometryError(f"{op}: {key}: {exc}") from None


def _flag(params, key, op, default=False):
    value = params.get(key, default)
    if not isinstance(value, bool):
        raise GeometryError(f"{op}: {key} must be true or false; got {value!r}")
    return value


def _number(raw, key, op):
    try:
        return float(raw) if isinstance(raw, (int, float, str)) and not isinstance(raw, bool) \
            else to_scalar(raw, bare_ok=True)
    except (ValueError, TypeError, UnitError):
        raise GeometryError(f"{op}: {key} must be a number; got {raw!r}") from None


def _world(params, op) -> bool:
    """BUG-2491: ``frame="world"``: the numbers are world ones and every source is taken to the world first."""
    from .partdesign import frame_option  # noqa: PLC0415

    return frame_option(params, op)


def transform_options(params) -> dict:
    mode = params.get("mode")
    if mode is None:
        raise GeometryError(f"{TRANSFORM}: mode is required: move, rotate or scale")
    mode = str(mode).lower()
    if mode not in TRANSFORM_MODES:
        raise GeometryError(f"{TRANSFORM}: mode must be move, rotate or scale; got {params.get('mode')!r}")
    out = {"mode": mode, "copy": _flag(params, "copy", TRANSFORM), "offset": None, "angle": None,
           "axis": (0.0, 0.0, 1.0), "factor": None, "world": _world(params, TRANSFORM),
           "center": _point(params["center"], "center", TRANSFORM) if "center" in params else None}
    if mode == "move":
        if "offset" not in params:
            raise GeometryError(f"{TRANSFORM}: offset is required for move ([dx, dy, dz] lengths)")
        out["offset"] = _point(params["offset"], "offset", TRANSFORM)
    elif mode == "rotate":
        out["angle"] = _angle(params, "angle", TRANSFORM)
        if "axis" in params:
            out["axis"] = _vector(params["axis"], "axis", TRANSFORM)
    else:
        if "factor" not in params:
            raise GeometryError(f"{TRANSFORM}: factor is required for scale (a number or [sx, sy, sz])")
        raw = params["factor"]
        values = [_number(x, "factor", TRANSFORM) for x in raw] if isinstance(raw, (list, tuple)) \
            else [_number(raw, "factor", TRANSFORM)] * 3
        if len(values) != 3 or any(v <= 0 for v in values):
            raise GeometryError(f"{TRANSFORM}: factor must be positive (a number or three of them); got {raw!r}")
        out["factor"] = tuple(values)
    return out


def fair_options(params) -> dict:
    hold = str(params.get("hold", "G1")).upper()
    if hold not in HOLDS:
        raise GeometryError(f"{FAIR}: hold must be G0, G1 or G2; got {params.get('hold')!r}")
    return {"hold": hold, "max_deviation": _length(params, "max_deviation", FAIR)}


def deform_options(params) -> dict:
    mode = params.get("mode")
    if mode is None:
        raise GeometryError(f"{DEFORM}: mode is required: bend, twist or lattice")
    mode = str(mode).lower()
    if mode not in DEFORM_MODES:
        raise GeometryError(f"{DEFORM}: mode must be bend, twist or lattice; got {params.get('mode')!r}")
    out = {"mode": mode, "axis": (0.0, 0.0, 1.0), "direction": (1.0, 0.0, 0.0), "angle": None, "length": None,
           "lattice": (3, 3, 3), "handles": {}, "world": _world(params, DEFORM),
           "center": _point(params["center"], "center", DEFORM) if "center" in params else None,
           "tolerance": _length(params, "tolerance", DEFORM, required=False, default=0.01)}
    if mode in ("bend", "twist"):
        out["angle"] = _angle(params, "angle", DEFORM)
        limit = BEND_LIMIT_DEG if mode == "bend" else TWIST_LIMIT_DEG
        if abs(out["angle"]) > limit:
            raise GeometryError(f"{DEFORM}: angle must be within +/-{limit:g} deg for {mode}; got {out['angle']:g}")
        out["length"] = _length(params, "length", DEFORM)
        if "axis" in params:
            out["axis"] = _vector(params["axis"], "axis", DEFORM)
        if mode == "bend":
            if "direction" in params:
                out["direction"] = _vector(params["direction"], "direction", DEFORM)
            if abs(_dot(_unit(out["axis"]), _unit(out["direction"]))) > 1.0 - 1e-9:
                raise GeometryError(f"{DEFORM}: direction must not be parallel to axis")
    else:
        lattice = params.get("lattice", (3, 3, 3))
        if (not isinstance(lattice, (list, tuple)) or len(lattice) != 3
                or not all(isinstance(n, int) and not isinstance(n, bool) and LATTICE_MIN <= n <= LATTICE_MAX
                           for n in lattice)):
            raise GeometryError(f"{DEFORM}: lattice must be three counts from {LATTICE_MIN} to {LATTICE_MAX}; "
                                f"got {lattice!r}")
        out["lattice"] = tuple(lattice)
        raw = params.get("handles")
        if not isinstance(raw, (list, tuple)) or not raw:
            raise GeometryError(f"{DEFORM}: lattice needs handles: a list of "
                                f"{{'index': [i, j, k], 'offset': [dx, dy, dz]}}")
        for handle in raw:
            index = handle.get("index") if isinstance(handle, dict) else None
            if (not isinstance(index, (list, tuple)) or len(index) != 3
                    or not all(isinstance(n, int) and not isinstance(n, bool) for n in index)):
                raise GeometryError(f"{DEFORM}: every handle needs an 'index' [i, j, k]; got {handle!r}")
            if not all(0 <= i < n for i, n in zip(index, lattice)):
                raise GeometryError(f"{DEFORM}: handle index {list(index)} is outside the lattice "
                                    f"{list(lattice)} (0-based)")
            out["handles"][tuple(index)] = _point(handle.get("offset"), "handle offset", DEFORM)
    return out


def flatten_options(params) -> dict:
    percent = 1.0
    if "max_distortion" in params:
        percent = _number(params["max_distortion"], "max_distortion", FLATTEN)
        if not 0 < percent <= 100:
            raise GeometryError(f"{FLATTEN}: max_distortion must be a percentage above 0 and up to 100; "
                                f"got {percent:g}")
    seams = params.get("seams") or []
    if not isinstance(seams, (list, tuple)):
        raise GeometryError(f"{FLATTEN}: seams must be a list of edge references ('Obj.EdgeN') or of point lists")
    kept = []
    for number, seam in enumerate(seams, 1):
        if isinstance(seam, str) and seam:
            kept.append(seam)
            continue
        if not isinstance(seam, (list, tuple)) or len(seam) < 2:
            raise GeometryError(f"{FLATTEN}: seam {number} needs an edge reference or at least two points")
        kept.append([list(_point(p, f"seam {number} point", FLATTEN)) for p in seam])
    auto = params.get("auto_seams", 0)
    if isinstance(auto, bool) or not isinstance(auto, int) or auto < 0 or auto > MAX_AUTO_SEAMS:
        raise GeometryError(f"{FLATTEN}: auto_seams must be a whole number from 0 to {MAX_AUTO_SEAMS}; got {auto!r}")
    return {"max_distortion": percent, "seams": kept, "auto_seams": auto,
            "tolerance": _length(params, "tolerance", FLATTEN, required=False, default=0.05)}


# ------------------------------------------------------------------ geometry


def _foamcad():
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    return FoamApp, Part


def _area(shape):
    return sum(f.Area for f in shape.Faces)


def _bbox(shape):
    b = shape.BoundBox
    return [[round(b.XMin, 6), round(b.YMin, 6), round(b.ZMin, 6)], [round(b.XMax, 6), round(b.YMax, 6), round(b.ZMax, 6)]]


def source_shape(links, world=False):
    """The linked bodies and faces as one shape (a copy); `world`: each in world coordinates (BUG-2491)."""
    _, Part = _foamcad()
    parts = []
    for obj, subs in links:
        subs = [s for s in subs if s]
        shape = obj.Shape
        if world:
            from .partdesign import to_world  # noqa: PLC0415

            shape = to_world(obj, shape)
        parts += [shape.getElement(s).copy() for s in subs] if subs else [shape.copy()]
    return parts[0] if len(parts) == 1 else Part.Compound(parts)


def _keep_planes(shape, tol=1e-7):
    """(shape, count): *shape* (a per-axis scaled copy, all B-spline) with every planar face back on a plane.

    A plane stays a plane under any affine map, but OCCT's general transform rewrites every face as a
    B-spline (E5, BUG-942). Each face that lies in a plane within 1e-7 mm is rebuilt on that plane from its
    own wires (same edges, so the neighbours stay sewn); a replacement that is not valid is skipped, and an
    invalid whole falls back to the all-B-spline shape. A face off the axes misses 1e-7 by rounding (BUG-3729:
    four of a tilted box's six faces), so Scale passes 1e-5."""
    _, Part = _foamcad()
    swaps = []
    for face in shape.Faces:
        try:
            plane = face.findPlane(tol)
        except Exception:  # noqa: BLE001 - not planar
            plane = None
        if plane is None:
            continue
        try:
            flat = Part.Face(plane, face.Wires)
        except Exception:  # noqa: BLE001 - keep the B-spline face
            continue
        # same wires, so the same region; the area is a sanity bound only (B-spline area integration is loose)
        if flat.isValid() and abs(flat.Area - face.Area) <= 1e-2 * max(face.Area, 1.0):
            swaps.append((face, flat))
    if not swaps:
        return shape, 0
    try:
        out = shape.replaceShape(swaps)
    except Exception:  # noqa: BLE001
        return shape, 0
    if not out.isValid() or len(out.Faces) != len(shape.Faces):
        return shape, 0
    return out, len(swaps)


def transform(links, o):
    """Move, rotate or scale the linked surface bodies. Returns (shape, report)."""
    FoamApp, _ = _foamcad()
    shape = source_shape(links, o.get("world", False))
    box = shape.BoundBox
    center = FoamApp.Vector(*(o["center"] or (box.Center.x, box.Center.y, box.Center.z)))
    uniform = True
    if o["mode"] == "move":
        matrix = FoamApp.Matrix()
        matrix.move(FoamApp.Vector(*o["offset"]))
    elif o["mode"] == "rotate":
        matrix = FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Vector(*o["axis"]), o["angle"]),
                                   center).toMatrix()
    else:
        sx, sy, sz = o["factor"]
        uniform = abs(sx - sy) < 1e-12 and abs(sy - sz) < 1e-12
        scale = FoamApp.Matrix()
        scale.scale(sx, sy, sz)
        back, there = FoamApp.Matrix(), FoamApp.Matrix()
        back.move(center * -1)
        there.move(center)
        matrix = there * scale * back
    before = _area(shape)
    planes = 0
    if uniform:
        out = shape.copy()
        out.transformShape(matrix, True)
    else:
        out, planes = _keep_planes(shape.transformGeometry(matrix))
    if not out.isValid() and not shape.isNull():
        raise SurfaceDeformError("the transformed shape is invalid")
    area = _area(out)
    expected = (o["factor"][0] ** 2 if o["mode"] == "scale" and uniform else 1.0) * before
    nurbs = sum(1 for f in out.Faces if f.Surface.__class__.__name__ == "BSplineSurface") if not uniform else 0
    return out, {"mode": o["mode"], "copy": o["copy"], "uniform": uniform,
                 "converted_to_nurbs": nurbs > 0, "nurbs_faces": nurbs, "planes_kept": planes,
                 "faces": len(out.Faces),
                 "area_before_mm2": before, "area_after_mm2": area,
                 "area_error": abs(area - expected) / max(expected, 1e-12) if uniform else None,
                 "bbox_before": _bbox(shape), "bbox_after": _bbox(out)}


def _bspline_of(face, label):
    from .match import MatchError, surface_of  # noqa: PLC0415

    try:
        return surface_of(face, label)
    except MatchError as exc:
        raise SurfaceDeformError(str(exc)) from None


def _grid_of(surface):
    import numpy as np  # noqa: PLC0415

    return np.array([[(p.x, p.y, p.z) for p in row] for row in surface.getPoles()])


def _with_poles(surface, grid):
    FoamApp, _ = _foamcad()
    out = surface.copy()
    for i in range(grid.shape[0]):
        for j in range(grid.shape[1]):
            out.setPole(i + 1, j + 1, FoamApp.Vector(*grid[i, j]))
    return out


def _samples(surface, count):
    u0, u1, v0, v1 = surface.bounds()
    return [(u0 + (u1 - u0) * i / (count - 1), v0 + (v1 - v0) * j / (count - 1))
            for i in range(count) for j in range(count)]


def _max_distance(a, b, params):
    return max((a.value(u, v) - b.value(u, v)).Length for u, v in params)


def _curvature(surface, count=17):
    worst, square, n = 0.0, 0.0, 0
    for u, v in _samples(surface, count):
        try:
            k = max(abs(surface.curvature(u, v, "Max")), abs(surface.curvature(u, v, "Min")))
        except Exception:  # noqa: BLE001 - a singular sample is skipped
            continue
        worst, square, n = max(worst, k), square + k * k, n + 1
    return {"max_per_mm": worst, "rms_per_mm": math.sqrt(square / n) if n else 0.0}


def _boundary_shift(a, b, count=17):
    u0, u1, v0, v1 = a.bounds()
    worst = 0.0
    for k in range(count):
        f = k / (count - 1)
        for (u, v) in ((u0 + (u1 - u0) * f, v0), (u0 + (u1 - u0) * f, v1), (u0, v0 + (v1 - v0) * f),
                       (u1, v0 + (v1 - v0) * f)):
            worst = max(worst, (a.value(u, v) - b.value(u, v)).Length)
    return worst


def _fair_surface(face, label):
    """(B-spline surface, trimmed) for FAIR (E5, BUG-943): rational and trimmed faces are accepted; the
    surface is the face's whole underlying B-spline (a trimmed face is cut back out after fairing)."""
    s = face.Surface
    area = face.Area
    if s.TypeId != "Part::GeomBSplineSurface":
        try:
            nurbs = face.toNurbs().Faces[0]
        except Exception as exc:  # noqa: BLE001 - reported
            raise SurfaceDeformError(f"{label} cannot be converted to a B-spline surface ({exc})") from None
        s = nurbs.Surface
        # compare like with like: the converted face's own area, not the analytic face's (a rational sphere
        # patch integrates 0.4 % off its exact area, which read as a trim and sent a whole sphere to _retrim)
        area = nurbs.Area
    s = s.copy()
    trimmed = abs(s.toShape().Area - area) > 1e-6 * max(area, 1.0)
    return s, trimmed


def _retrim(face, surface):
    """(face, shift mm): *face*'s outline (holes too) cut back out of the faired *surface* through the edges' own
    curves on the face (the same (u, v) curves), and the largest distance the trim boundary moved."""
    _, Part = _foamcad()
    from .surface_utils import SurfaceUtilityError, _cut_holes  # noqa: PLC0415

    wires, shift = [], 0.0
    for wire in [face.OuterWire] + [w for w in face.Wires if not w.isSame(face.OuterWire)]:
        edges = []
        for edge in wire.Edges:
            c2d, a, b = face.curveOnSurface(edge)[:3]
            new = c2d.toShape(surface, a, b)
            shift = max(shift, max(edge.distToShape(Part.Vertex(p))[0] for p in new.discretize(9)))
            edges.append(new)
        wires.append(Part.Wire(Part.__sortEdges__(edges)))
    out = Part.Face(surface, wires[0])
    if out.Area > surface.toShape().Area * 0.999 and face.Area < surface.toShape().Area * 0.999:
        out = Part.Face(surface, wires[0].reversed())
    try:
        out = _cut_holes(out, wires[1:])
    except SurfaceUtilityError as exc:
        raise SurfaceDeformError(f"re-trimming the faired face: {exc}") from None
    if not out.isValid():
        out = out.copy()
        out.fix(1e-7, 1e-7, 1e-5)
    if out.isNull() or not out.isValid() or not out.Faces:
        raise SurfaceDeformError("the faired surface could not be trimmed back to the face's outline")
    return out.Faces[0], shift


def fair(faces, o):
    """Fair each face's pole net within the deviation bound. Returns (shape, report)."""
    _, Part = _foamcad()
    hold = HOLDS.index(o["hold"]) + 1
    out, rows = [], []
    for k, face in enumerate(faces):
        surface, trimmed = _fair_surface(face, f"face {k + 1}")
        grid = _grid_of(surface)  # E5 (BUG-943): a rational net is faired with its weights kept as they are
        periodic = (bool(surface.isUPeriodic()), bool(surface.isVPeriodic()))  # BUG-943: faired around the seam
        if (not periodic[0] and grid.shape[0] <= 2 * hold) or (not periodic[1] and grid.shape[1] <= 2 * hold):
            # BUG-2949: advise only a hold that fits; never "Hold G0" when G0 itself is refused
            open_rows = [n for n, p in zip(grid.shape, periodic) if not p]
            fits = [h for h in HOLDS[:hold - 1] if all(n > 2 * (HOLDS.index(h) + 1) for n in open_rows)]
            advice = (f"Hold {fits[-1]}, or rebuild the face with more poles" if fits else
                      f"No hold fits this face: rebuild it with at least {2 * hold + 1} poles in each open "
                      f"direction (for example loft through more sections)")
            raise SurfaceDeformError(
                f"face {k + 1} has {grid.shape[0]} x {grid.shape[1]} poles; holding {o['hold']} fixes "
                f"{hold} outer rows on each side, so nothing is free. {advice}")
        params = _samples(surface, DEVIATION_SAMPLES)
        original = surface.copy()

        def deviation(poles, surface=surface, original=original, params=params):
            return _max_distance(_with_poles(surface, poles), original, params)

        before = pole_energy(grid, periodic)
        dense = _samples(surface, DENSE_SAMPLES)
        bound = o["max_deviation"]
        for _ in range(DENSE_ROUNDS):
            poles, mu, bound_reached = fair_within(grid, hold, deviation, bound, periodic=periodic)
            faired = _with_poles(surface, poles)
            achieved = _max_distance(faired, original, dense)
            if achieved <= o["max_deviation"]:
                break
            bound *= o["max_deviation"] / achieved * 0.999  # the coarse samples missed a peak: tighten
        after = pole_energy(poles, periodic)
        rows.append({"face": k + 1, "periodic": [periodic[0], periodic[1]], "poles": [int(grid.shape[0]), int(grid.shape[1])],
                     "energy_before": before, "energy_after": after,
                     "energy_ratio": after / before if before > 1e-300 else 1.0,
                     "max_deviation_mm": achieved, "fidelity_weight": mu,
                     "stopped_by": "deviation_bound" if bound_reached else "energy_minimum",
                     "boundary_shift_mm": _boundary_shift(faired, original),
                     "rational": bool(surface.isURational() or surface.isVRational()), "trimmed": trimmed,
                     "curvature_before": _curvature(original), "curvature_after": _curvature(faired)})
        if trimmed:
            piece, shift = _retrim(face, faired)
            rows[-1]["trim_boundary_shift_mm"] = shift
            out.append(piece)
        else:
            out.append(faired.toShape())
    shape = out[0] if len(out) == 1 else Part.Compound([s for s in out])
    return shape, {"hold": o["hold"], "held_rows": hold, "max_deviation_bound_mm": o["max_deviation"],
                   "faces": rows, "max_deviation_mm": max(r["max_deviation_mm"] for r in rows)}


def _map_for(o, box):
    """The point map of a deform option set; `box` is the source bounding box."""
    center = o["center"] or (box.Center.x, box.Center.y, box.Center.z)
    if o["mode"] == "bend":
        angle = math.radians(o["angle"])
        return lambda p: bend_map(p, center, o["axis"], o["direction"], angle, o["length"])
    if o["mode"] == "twist":
        angle = math.radians(o["angle"])
        return lambda p: twist_map(p, center, o["axis"], angle, o["length"])
    lo = (box.XMin, box.YMin, box.ZMin)
    size = (box.XLength, box.YLength, box.ZLength)
    return lambda p: lattice_map(p, (lo, size), o["lattice"], o["handles"])


def _refine(surface, directions="uv"):
    """Insert a knot at every span midpoint in the chosen directions ("u", "v" or "uv")."""
    pairs = (("u", surface.getUKnots(), surface.insertUKnot), ("v", surface.getVKnots(), surface.insertVKnot))
    for name, knots, insert in pairs:
        if name in directions:
            for a, b in list(zip(knots, knots[1:])):
                insert(0.5 * (a + b), 1, 1e-9)


def _shared_edges(shape):
    """How many edges of *shape* bound two faces (the seams)."""
    _, Part = _foamcad()
    return sum(1 for e in shape.Edges if len(shape.ancestorsOfType(e, Part.Face)) >= 2)


def resew(sources, deformed, tolerance):
    """(shape, report): the deformed faces sewn again where their sources met (E5, BUG-944).

    Every face is mapped on its own, so two neighbours' common edge no longer is one edge (and after
    refinement the two copies differ by up to the deform tolerance). The seams of the source (its faces sewn
    at the same tolerance) are the target; the deformed faces are sewn at twice the tolerance plus the
    sewing's own precision, and a closed source shell gives a solid again. A sew that loses a seam,
    drops a face or is invalid falls back to the separate faces and says so.
    """
    _, Part = _foamcad()
    if len(deformed) == 1:
        return deformed[0], {"resewn": None, "note": "one face; nothing to sew"}
    source = Part.Compound([f.copy() for f in sources])
    source.sewShape(tolerance)
    expected = _shared_edges(source)
    loose = Part.Compound(deformed)
    if expected == 0:
        return loose, {"resewn": None, "source_seams": 0, "note": "the source faces do not meet; kept separate"}
    sewn = Part.Compound([f.copy() for f in deformed])
    sewn.sewShape(2.0 * tolerance + 1e-7)
    seams = _shared_edges(sewn)
    report = {"source_seams": expected, "seams": seams, "sew_tolerance_mm": 2.0 * tolerance + 1e-7}
    if len(sewn.Faces) != len(deformed) or not sewn.isValid() or seams < expected:
        return loose, dict(report, resewn=False, note=f"sewing kept {seams} of {expected} seams "
                                                      f"(valid {sewn.isValid()}); the faces are left separate")
    shells = sewn.Shells
    shape = shells[0] if len(shells) == 1 else sewn
    closed = len(shells) == 1 and all(len(shape.ancestorsOfType(e, Part.Face)) >= 2 for e in shape.Edges)
    if closed and source.Shells and source.Shells[0].isClosed():
        solid = solid_from_shell(shape)
        if solid.isValid() and solid.Volume < 0:
            solid.reverse()
        if solid.isValid():
            shape = solid
    return shape, dict(report, resewn=True, shells=len(shells), solid=shape.ShapeType == "Solid",
                       max_edge_tolerance_mm=max(e.Tolerance for e in shape.Edges))


def deform(faces, o):
    """Bend, twist or lattice-deform the faces; refine until within the tolerance. Returns (shape, report)."""
    FoamApp, Part = _foamcad()
    box = Part.Compound(faces).BoundBox
    mapping = _map_for(o, box)
    out, rows = [], []
    for k, face in enumerate(faces):
        base = _bspline_of(face, f"face {k + 1}")
        params = _samples(base, DEFORM_SAMPLES)
        def measure(surface):
            grid = _grid_of(surface)
            moved = grid.copy()
            for i in range(grid.shape[0]):
                for j in range(grid.shape[1]):
                    moved[i, j] = mapping(tuple(grid[i, j]))
            deformed = _with_poles(surface, moved)
            worst, where = 0.0, None
            for u, v in params:
                p, p0 = deformed.value(u, v), base.value(u, v)
                err = (p - FoamApp.Vector(*mapping((p0.x, p0.y, p0.z)))).Length
                if err > worst:
                    worst, where = err, p
            return worst, where, moved, deformed

        surface, rounds = base.copy(), 0
        worst, where, moved, deformed = measure(surface)
        while worst > o["tolerance"]:
            if rounds >= MAX_REFINEMENTS:
                full = True
            else:
                # adaptive: refine only the direction that lowers the error most (u, v or both)
                trials = []
                for directions in ("u", "v", "uv"):
                    trial = surface.copy()
                    _refine(trial, directions)
                    count = len(trial.getUKnots()) * len(trial.getVKnots())
                    if trial.NbUPoles * trial.NbVPoles > MAX_POLES:
                        continue
                    trials.append((measure(trial), trial, count))
                full = not trials
            if full:
                raise SurfaceDeformError(
                    f"face {k + 1}: the deformed surface is {worst:.3g} mm from the exact map at "
                    f"({where.x:.4g}, {where.y:.4g}, {where.z:.4g}) after {rounds} refinement(s), above the "
                    f"tolerance {o['tolerance']:g} mm; use a smaller {'angle' if o['mode'] != 'lattice' else 'offset'}, "
                    f"raise tolerance"
                    + (f", or Rebuild the face with more poles first (it is degree {base.UDegree} x {base.VDegree})"
                       if min(base.UDegree, base.VDegree) < 3 else ""))
            # the cheapest trial that reaches the tolerance, else the one with the lowest error
            ok = [t for t in trials if t[0][0] <= o["tolerance"]]
            best = min(ok, key=lambda t: t[1].NbUPoles * t[1].NbVPoles) if ok else min(trials, key=lambda t: t[0][0])
            (worst, where, moved, deformed), surface = best[0], best[1]
            rounds += 1
        rows.append({"face": k + 1, "poles": [int(moved.shape[0]), int(moved.shape[1])], "refinements": rounds,
                     "max_error_mm": worst})
        out.append(deformed.toShape())
    shape, sewing = resew(faces, out, o["tolerance"])
    return shape, {"mode": o["mode"], "tolerance_mm": o["tolerance"], "faces": rows, "sewing": sewing,
                   "max_error_mm": max(r["max_error_mm"] for r in rows),
                   "area_before_mm2": sum(f.Area for f in faces), "area_after_mm2": _area(shape),
                   "bbox_before": _bbox(Part.Compound(faces)), "bbox_after": _bbox(shape)}


# ---- flatten


def _outline_loops(face, mapper):
    """Unrolled outline loops of an analytic face: lists of edges' 2D point lists, unwrapped in u."""
    FoamApp, Part = _foamcad()
    surf = face.Surface
    loops = []
    for wire in [face.OuterWire] + [w for w in face.Wires if not w.isSame(face.OuterWire)]:
        pieces = []
        for edge in wire.OrderedEdges:
            curve, t0, t1 = face.curveOnSurface(edge)
            uv = [curve.value(t0 + (t1 - t0) * i / (OUTLINE_POINTS - 1)) for i in range(OUTLINE_POINTS)]
            pieces.append([(p.x, p.y) for p in uv])
        # chain in the wire's traversal (a reversed edge runs its pcurve backward), u unwrapped
        chain = []
        for edge, piece in zip(wire.OrderedEdges, pieces):
            if edge.Orientation == "Reversed":
                piece = piece[::-1]
            if chain and mapper.periodic:
                n = round((chain[-1][-1][0] - piece[0][0]) / (2 * math.pi))
                piece = [(u + 2 * math.pi * n, v) for u, v in piece]
            chain.append(piece)
        loops.append(chain)
    return loops


class _Mapper:
    """Unrolls (u, v) of one analytic surface."""

    def __init__(self, face):
        s = face.Surface
        kind = s.TypeId
        self.periodic = kind != "Part::GeomPlane"
        if kind == "Part::GeomPlane":
            self.fn = lambda u, v: (u, v)
        elif kind == "Part::GeomCylinder":
            self.fn = lambda u, v, r=s.Radius: unroll_cylinder(r, u, v)
        elif kind == "Part::GeomCone":
            if abs(math.sin(s.SemiAngle)) < 1e-9:
                raise SurfaceDeformError("the cone has a zero half angle; it is a cylinder")
            u0, u1, v0, v1 = face.ParameterRange
            lo, hi = s.Radius / math.sin(s.SemiAngle) + v0, s.Radius / math.sin(s.SemiAngle) + v1
            if lo * hi <= 0:
                raise SurfaceDeformError("the cone's apex lies inside the face; split the face before the apex "
                                         "and flatten the two parts")
            self.fn = lambda u, v, r=s.Radius, a=s.SemiAngle: unroll_cone(r, a, u, v)
        else:
            raise SurfaceDeformError(f"{kind} is not unrolled analytically")


def _flat_face(loops, mapper):
    FoamApp, Part = _foamcad()
    wires = []
    for chain in loops:
        edges = []
        for piece in chain:
            pts = [FoamApp.Vector(*mapper.fn(u, v), 0.0) for u, v in piece]
            a, b = pts[0], pts[-1]
            direction = (b - a)
            if direction.Length > 1e-12 and all(
                    (p - a).cross(direction).Length <= 1e-9 * max(direction.Length, 1.0) * max(direction.Length, 1.0)
                    for p in pts):
                edges.append(Part.makeLine(a, b))
            else:
                curve = Part.BSplineCurve()
                curve.interpolate(Points=pts)
                edges.append(curve.toShape())
        wires.append(Part.Wire(Part.__sortEdges__(edges)))
    face = Part.Face(wires[0]) if len(wires) == 1 else Part.makeFace(wires, "Part::FaceMakerBullseye")
    return face


def _is_grid_face(face):
    """A B-spline face that is the whole of its surface (one four-edge wire): meshed by its parameter grid."""
    if face.Surface.TypeId != "Part::GeomBSplineSurface" or len(face.Wires) != 1 or len(face.Edges) != 4:
        return False
    u0, u1, v0, v1 = face.ParameterRange
    s0, s1, t0, t1 = face.Surface.bounds()
    tol = 1e-7 * max(abs(s1 - s0), abs(t1 - t0), 1.0)
    return abs(u0 - s0) < tol and abs(u1 - s1) < tol and abs(v0 - t0) < tol and abs(v1 - t1) < tol


def _grid_mesh(face):
    """(points, triangles) of an untrimmed B-spline face sampled on its parameter grid."""
    import numpy as np  # noqa: PLC0415

    surface = _bspline_of(face, "the face")
    n_u = max(GRID_MIN, min(GRID_MAX, 3 * surface.NbUPoles))
    n_v = max(GRID_MIN, min(GRID_MAX, 3 * surface.NbVPoles))
    u0, u1, v0, v1 = surface.bounds()
    pts = np.array([tuple(surface.value(u0 + (u1 - u0) * i / (n_u - 1), v0 + (v1 - v0) * j / (n_v - 1)))
                    for i in range(n_u) for j in range(n_v)])
    tris = []
    for i in range(n_u - 1):
        for j in range(n_v - 1):
            a = i * n_v + j
            b = a + n_v
            tris += [(a, b, b + 1), (a, b + 1, a + 1)]
    return pts, np.array(tris)


def _tessellated_mesh(face, tolerance):
    """(points, triangles) of any face (trimmed, periodic, any surface type) from OCCT's mesher, refined until it
    has at least MESH_MIN_TRIANGLES triangles so the strain is measured on a mesh finer than the surface detail."""
    import numpy as np  # noqa: PLC0415

    diag = max(face.BoundBox.DiagonalLength, 1e-9)
    deflection = max(diag * 2e-3, tolerance * 0.5)
    pts = tris = None
    for _ in range(7):
        verts, facets = face.tessellate(deflection)
        pts = np.array([(v.x, v.y, v.z) for v in verts], dtype=float)
        tris = np.array(facets, dtype=int)
        if len(tris) >= MESH_MIN_TRIANGLES or deflection < diag * 1e-5:
            break
        deflection *= 0.5
    if not len(tris):
        raise SurfaceDeformError("the face has no triangulation; it cannot be flattened")
    area = 0.5 * np.linalg.norm(np.cross(pts[tris[:, 1]] - pts[tris[:, 0]], pts[tris[:, 2]] - pts[tris[:, 0]]), axis=1)
    tris = tris[area > 1e-12 * diag * diag]
    return pts, tris


def _simplify_loop(points, tolerance):
    """Douglas-Peucker thinning of a closed polygon (list of (x, y)), keeping corners; returns the kept points."""
    import numpy as np  # noqa: PLC0415

    pts = np.asarray(points, dtype=float)
    if len(pts) <= 8:
        return pts
    far = int(np.linalg.norm(pts - pts[0], axis=1).argmax())
    keep = np.zeros(len(pts), dtype=bool)
    keep[0] = keep[far] = True
    stack = [(0, far), (far, len(pts))]
    while stack:
        lo, hi = stack.pop()
        a, b = pts[lo], pts[hi % len(pts)]
        if hi - lo < 2:
            continue
        chord = b - a
        size = float(np.linalg.norm(chord))
        seg = pts[lo + 1:hi]
        if size < 1e-12:
            dist = np.linalg.norm(seg - a, axis=1)
        else:
            dist = np.abs(chord[0] * (seg[:, 1] - a[1]) - chord[1] * (seg[:, 0] - a[0])) / size
        k = int(dist.argmax())
        if dist[k] > tolerance:
            keep[lo + 1 + k] = True
            stack += [(lo, lo + 1 + k), (lo + 1 + k, hi)]
    return pts[keep]


def _signed_area(poly):
    import numpy as np  # noqa: PLC0415

    x, y = poly[:, 0], poly[:, 1]
    return 0.5 * float((x * np.roll(y, -1) - np.roll(x, -1) * y).sum())


def _inside(point, poly):
    import numpy as np  # noqa: PLC0415

    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, np.roll(poly, -1, axis=0)):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _outline_shape(flat, tris, tolerance):
    """The flattened mesh as faces: a mesh boundary loop that runs counter-clockwise is an outline, a clockwise one a
    hole of the outline that contains it; separate pieces make a compound."""
    FoamApp, Part = _foamcad()
    polys = []
    for loop in boundary_loops(tris):
        poly = _simplify_loop(flat[loop], tolerance * 0.25)
        area = _signed_area(poly)
        if len(poly) >= 3 and abs(area) > tolerance * tolerance:
            polys.append((poly, area))
    outers = [p for p, a in polys if a > 0]
    holes = [p for p, a in polys if a < 0]
    if not outers:
        raise SurfaceDeformError("the flattened mesh has no outline: a closed surface needs a seam; give `seams` "
                                 "or `auto_seams`")

    def wire(poly):
        vecs = [FoamApp.Vector(float(x), float(y), 0.0) for x, y in poly]
        return Part.makePolygon(vecs + [vecs[0]])

    faces = []
    for outer in outers:
        mine = [h for h in holes if _inside(h[0], outer)]
        wires = [wire(outer)] + [wire(h) for h in mine]
        faces.append(Part.Face(wires[0]) if len(wires) == 1 else Part.makeFace(wires, "Part::FaceMakerBullseye"))
    return faces[0] if len(faces) == 1 else Part.makeCompound(faces)


def _seam_points(o):
    for seam in o["seams"]:
        if isinstance(seam, str):
            raise SurfaceDeformError(f"seam {seam!r} was not resolved to points")
    return o["seams"]


def _mesh_flatten(face, o):
    """Least-distortion unfolding of a face: LSCM start, ARAP refinement, user and automatic seams, strain
    reported. Returns (flat shape, stats dict, seam report)."""
    import numpy as np  # noqa: PLC0415

    pts, tris = _grid_mesh(face) if _is_grid_face(face) else _tessellated_mesh(face, o["tolerance"])
    # the face's own seam edges (a periodic face closed on itself) are cut first: the mesh is one piece there
    lines = [[(p.x, p.y, p.z) for p in e.discretize(Number=max(8, min(400, int(e.Length / o["tolerance"] / 4) + 2)))]
             for e in face.Edges if e.isSeam(face)]
    lines += _seam_points(o)
    cuts = seam_edges(pts, tris, lines) if lines else set()
    limit = o["max_distortion"] / 100.0
    # a requested number of automatic seams is cut whatever the strain; none requested, none cut
    result = unfold_mesh(pts, tris, cuts=cuts, auto_seams=o["auto_seams"], max_strain=0.0 if o["auto_seams"] else limit)
    stats, flat, cpts, ctris = result["stats"], result["flat"], result["points"], result["triangles"]
    if stats["flipped"]:
        raise SurfaceDeformError(
            f"the unfolding overlaps itself ({stats['flipped']} folded triangles); cut a seam through the "
            f"gathered region (seams) or let auto_seams choose one")
    if stats["max_strain"] > limit:
        w = cpts[stats["worst_vertex"]]
        seamed = f" even with {len(result['cuts'])} seam edges" if result["cuts"] else ""
        raise SurfaceDeformError(
            f"the face is not developable within {o['max_distortion']:g} %: the largest edge strain is "
            f"{stats['max_strain'] * 100:.3g} % near ({w[0]:.4g}, {w[1]:.4g}, {w[2]:.4g}){seamed} (mean "
            f"{stats['mean_strain'] * 100:.3g} %, area ratio {stats['area_ratio']:.4f}); raise max_distortion "
            f"to flatten it anyway, or cut seams (seams, auto_seams) so it can open")
    shape = _outline_shape(flat, ctris, o["tolerance"])
    edges = mesh_edges(tris)
    length = np.linalg.norm(pts[edges[:, 0]] - pts[edges[:, 1]], axis=1)
    lookup = {(int(a), int(b)): float(l) for (a, b), l in zip(edges, length)}
    seam_length = sum(lookup.get((min(e), max(e)), 0.0) for e in (tuple(c) for c in result["cuts"]))
    seam_report = {"edges": len(result["cuts"]), "length_mm": seam_length, "automatic": len(result["auto"]),
                   "pieces": len(result["pieces"]), "triangles": int(len(ctris))}
    return shape, stats, seam_report


def flatten(face, o):
    """Unroll one face to the XY plane. Returns (face, report)."""
    FoamApp, Part = _foamcad()
    o = dict(o, seams=o.get("seams") or [], auto_seams=o.get("auto_seams") or 0)
    kind = face.Surface.TypeId
    seam_report = None
    if kind in ("Part::GeomPlane", "Part::GeomCylinder", "Part::GeomCone") and not (o["seams"] or o["auto_seams"]):
        mapper = _Mapper(face)
        flat = _flat_face(_outline_loops(face, mapper), mapper)
        method, strain = "analytic_unroll", None
    else:
        flat, strain, seam_report = _mesh_flatten(face, o)
        method = "arap_mesh"
    box = flat.BoundBox
    flat.translate(FoamApp.Vector(-box.XMin, -box.YMin, -box.ZMin))
    if not flat.isValid():
        raise SurfaceDeformError("the flattened outline is not a valid face (the unfolding overlaps itself); cut more "
                                 "seams (seams, auto_seams)")
    report = {"method": method, "surface": kind, "area_source_mm2": face.Area, "area_flat_mm2": flat.Area,
              "area_error": abs(flat.Area - face.Area) / max(face.Area, 1e-12),
              "bbox_flat": _bbox(flat), "max_distortion_percent": o["max_distortion"]}
    if strain is not None:
        report["distortion"] = {"max_strain_percent": strain["max_strain"] * 100.0,
                                "mean_strain_percent": strain["mean_strain"] * 100.0,
                                "area_ratio": strain["area_ratio"],
                                "max_stretch": strain["max_stretch"], "min_stretch": strain["min_stretch"],
                                "folded_triangles": strain["flipped"]}
        report["seams"] = seam_report
        report["developable"] = strain["max_strain"] < DEVELOPABLE_STRAIN
    else:
        report["developable"] = True
    return flat, report


def resolve_seams(ctx, seams, tolerance):
    """Edge references ('Obj.EdgeN', or 'Obj' for every edge of a curve object) in *seams* become point lists."""
    from .surface_utils import _object  # noqa: PLC0415

    out = []
    for seam in seams:
        if not isinstance(seam, str):
            out.append(seam)
            continue
        name, _, sub = seam.partition(".")
        obj = _object(ctx, name)
        edges = list(obj.Shape.Edges)
        if sub:
            if not (sub.startswith("Edge") and sub[4:].isdigit() and 1 <= int(sub[4:]) <= len(edges)):
                raise GeometryError(f"{FLATTEN}: {seam} is not an edge of {name}")
            edges = [edges[int(sub[4:]) - 1]]
        if not edges:
            raise GeometryError(f"{FLATTEN}: {seam} has no edges to use as a seam")
        for edge in edges:
            count = max(8, min(400, int(edge.Length / max(tolerance, 1e-3) / 4) + 2))
            out.append([[p.x, p.y, p.z] for p in edge.discretize(Number=count)])
    return out


# ------------------------------------------------------------------ features


def _assign(obj, shape):
    """Set the feature's shape keeping its Location: a FeaturePython drops it when only Shape is set."""
    placement = placed(obj, shape.Placement)
    obj.Shape = shape
    obj.Placement = placement


class _OptionFeature(_Feature):
    """Source link plus option properties; the options are read back on every recompute."""

    OP = ""
    GROUP = ""
    #: (property, type, option key, doc, enum choices or None)
    FIELDS: tuple = ()
    VIEW = None

    def __init__(self, obj):
        obj.Proxy = self

    @classmethod
    def setup(cls, obj, links, opts):
        FoamApp, _ = _foamcad()
        obj.addProperty("App::PropertyLinkSubList", "Source", cls.GROUP, "Linked faces or bodies")
        for prop, typ, key, doc, choices in cls.FIELDS:
            obj.addProperty(typ, prop, cls.GROUP, doc)
            if choices:
                setattr(obj, prop, list(choices))
        obj.Source = links
        for prop, typ, key, doc, choices in cls.FIELDS:
            value = opts.get(key)
            if value is None:
                continue
            if typ == "App::PropertyVector":
                value = FoamApp.Vector(*value)
            elif typ == "App::PropertyString":
                value = cls.pack(key, value)
            setattr(obj, prop, value)
        obj.addProperty("App::PropertyString", "Achieved", cls.GROUP, "Measured result (read-only)")
        obj.setEditorMode("Achieved", 1)
        if opts.get("world"):  # BUG-2491: only a frame="world" feature has it, so older ones replay unchanged
            obj.addProperty("App::PropertyString", "Frame", cls.GROUP,
                            "world: the numbers are world coordinates and the sources are taken to the world")
            obj.Frame = "world"
        cls(obj)

    @staticmethod
    def world(obj) -> bool:
        return "Frame" in obj.PropertiesList and obj.Frame == "world"

    @classmethod
    def placed(cls, obj, shape):
        """The built shape in `obj`'s own frame: a world-frame build goes back through `result_from_world`."""
        if not cls.world(obj):
            return shape
        from .partdesign import result_from_world  # noqa: PLC0415

        return result_from_world(obj, shape)

    @staticmethod
    def pack(key, value):
        return json.dumps(value)

    @classmethod
    def read(cls, obj):
        opts = {}
        for prop, typ, key, doc, choices in cls.FIELDS:
            if prop not in obj.PropertiesList:
                continue
            value = getattr(obj, prop)
            if typ == "App::PropertyVector":
                value = (value.x, value.y, value.z)
            elif typ == "App::PropertyLength" or typ == "App::PropertyAngle":
                value = float(value)
            elif typ == "App::PropertyString":
                value = cls.unpack(key, value)
            opts[key] = value
        return opts

    @staticmethod
    def unpack(key, value):
        return json.loads(value) if value else None


class SurfaceTransformFeature(_OptionFeature):
    OP, GROUP = TRANSFORM, "Transform"
    FIELDS = (("Mode", "App::PropertyEnumeration", "mode", "move, rotate or scale", TRANSFORM_MODES),
              ("Copy", "App::PropertyBool", "copy", "Keep the source visible", None),
              ("Offset", "App::PropertyVector", "offset", "Move offset (mm)", None),
              ("Angle", "App::PropertyAngle", "angle", "Rotation angle", None),
              ("Axis", "App::PropertyVector", "axis", "Rotation axis direction", None),
              ("Factor", "App::PropertyVector", "factor", "Scale factors (x, y, z)", None),
              ("Center", "App::PropertyVector", "center", "Centre of the rotation or scale (mm)", None),
              ("HasCenter", "App::PropertyBool", "has_center", "Use Center (else the bounding box centre)", None))

    @classmethod
    def setup(cls, obj, links, opts):
        super().setup(obj, links, {**opts, "has_center": opts["center"] is not None})

    @followed()
    def execute(self, obj):
        o = self.read(obj)
        o["center"] = o["center"] if o.pop("has_center") else None
        mode = o["mode"]
        o["offset"] = o["offset"] if mode == "move" else None
        o["angle"] = o["angle"] if mode == "rotate" else None
        o["factor"] = o["factor"] if mode == "scale" else None
        o["world"] = self.world(obj)
        shape, report = transform(list(obj.Source), o)
        _assign(obj, self.placed(obj, shape))
        obj.Achieved = f"{o['mode']}: {len(shape.Faces)} face(s)"


class SurfaceFairFeature(_OptionFeature):
    OP, GROUP = FAIR, "Fair"
    FIELDS = (("Hold", "App::PropertyEnumeration", "hold", "Continuity kept at the outer rows", HOLDS),
              ("MaxDeviation", "App::PropertyLength", "max_deviation", "Largest allowed distance to the original", None))

    @followed()
    def execute(self, obj):
        shape, report = fair(_faces_of(list(obj.Source)), self.read(obj))
        _assign(obj, shape)
        obj.Achieved = f"deviation {report['max_deviation_mm']:.4g} mm"


class SurfaceDeformFeature(_OptionFeature):
    OP, GROUP = DEFORM, "Deform"
    FIELDS = (("Mode", "App::PropertyEnumeration", "mode", "bend, twist or lattice", DEFORM_MODES),
              ("Angle", "App::PropertyAngle", "angle", "Bend or twist angle", None),
              ("Length", "App::PropertyLength", "length", "Length the angle acts over", None),
              ("Axis", "App::PropertyVector", "axis", "Bend or twist axis direction", None),
              ("Direction", "App::PropertyVector", "direction", "Direction of the bend", None),
              ("Center", "App::PropertyVector", "center", "Centre (mm)", None),
              ("HasCenter", "App::PropertyBool", "has_center", "Use Center (else the bounding box centre)", None),
              ("Lattice", "App::PropertyString", "lattice", "Lattice counts [nx, ny, nz]", None),
              ("Handles", "App::PropertyString", "handles", "Lattice handles (JSON)", None),
              ("Tolerance", "App::PropertyLength", "tolerance", "Largest allowed distance to the exact map", None))

    @staticmethod
    def pack(key, value):
        if key == "handles":
            return json.dumps([{"index": list(k), "offset": list(v)} for k, v in value.items()])
        return json.dumps(list(value))

    @staticmethod
    def unpack(key, value):
        return json.loads(value) if value else None

    @classmethod
    def setup(cls, obj, links, opts):
        super().setup(obj, links, {**opts, "has_center": opts["center"] is not None})

    @followed()
    def execute(self, obj):
        o = self.read(obj)
        o["center"] = o["center"] if o.pop("has_center") else None
        if o["mode"] == "lattice":
            o["lattice"] = tuple(o["lattice"])
            o["handles"] = {tuple(h["index"]): tuple(h["offset"]) for h in o["handles"]}
        else:
            o["lattice"], o["handles"] = (3, 3, 3), {}
        shape, report = deform(_faces_of(list(obj.Source), self.world(obj)), o)
        _assign(obj, self.placed(obj, shape))
        obj.Achieved = f"error {report['max_error_mm']:.4g} mm"


class SurfaceFlattenFeature(_OptionFeature):
    OP, GROUP = FLATTEN, "Flatten"
    FIELDS = (("MaxDistortion", "App::PropertyFloat", "max_distortion", "Largest allowed edge strain (%)", None),
              ("Tolerance", "App::PropertyLength", "tolerance", "Outline tolerance", None),
              ("Seams", "App::PropertyString", "seams", "Seam polylines (JSON list of point lists)", None),
              ("AutoSeams", "App::PropertyInteger", "auto_seams", "Most seams cut automatically", None))

    @followed()
    def execute(self, obj):
        faces = _faces_of(list(obj.Source))
        if len(faces) != 1:
            raise SurfaceDeformError("flatten takes one face")
        flat, report = flatten(faces[0], self.read(obj))
        obj.Shape = flat
        obj.Achieved = report["method"]


# ------------------------------------------------------------------ handlers


def _on_flat(handles, faces):
    """F-5-8: a flat body has one layer of lattice points across it; a handle in another layer had no effect at all."""
    _, Part = _foamcad()
    box = Part.Compound(faces).BoundBox
    size = (box.XLength, box.YLength, box.ZLength)
    out = {}
    for index, offset in handles.items():
        index = tuple(i if length > 1e-6 * box.DiagonalLength else 0 for i, length in zip(index, size))
        out[index] = tuple(a + b for a, b in zip(out.get(index, (0.0, 0.0, 0.0)), offset))
    return out


def _run(ctx, op, parse, compute, feature, one_face=False, default_name=""):
    params = ctx.command.params
    opts = parse(params)
    links = _links(ctx, "source", op)
    faces = _faces_of(links, opts.get("world", False))
    if opts.get("handles"):
        opts["handles"] = _on_flat(opts["handles"], faces)
    if one_face and len(faces) != 1:
        raise GeometryError(f"{op}: source must name exactly one face ('Obj.FaceN'); got {len(faces)}")
    try:
        if compute is transform:
            shape, report = transform(links, opts)
        else:
            shape, report = compute(faces[0] if one_face else faces, opts)
    except SurfaceDeformError as exc:
        raise GeometryError(f"{op}: {exc}") from None
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", default_name))
    feature.setup(obj, links, opts)
    hide = not (op == TRANSFORM and opts["copy"])
    if hide:
        for source, _ in links:  # BUG-2237: the App property, so a scheduled (headless worker) run hides it too
            source.Visibility = False
    _finish(ctx, obj, op, f"{default_name.lower()}_report", {k: v for k, v in report.items()})


def surface_transform(ctx: HandlerContext) -> None:
    """CAD.SURFACE.TRANSFORM (SF-9): move, rotate or scale a surface body, optionally as a copy."""
    _run(ctx, TRANSFORM, transform_options, transform, SurfaceTransformFeature, default_name="Transform")


def surface_fair(ctx: HandlerContext) -> None:
    """CAD.SURFACE.FAIR (SF-9): smooth a surface within a deviation bound."""
    _run(ctx, FAIR, fair_options, fair, SurfaceFairFeature, default_name="Fair")


def surface_deform(ctx: HandlerContext) -> None:
    """CAD.SURFACE.DEFORM (SF-9): bend, twist or lattice-deform a surface body."""
    _run(ctx, DEFORM, deform_options, deform, SurfaceDeformFeature, default_name="Deform")


def surface_flatten(ctx: HandlerContext) -> None:
    """CAD.SURFACE.FLATTEN (SF-9): unroll a developable face; otherwise a least-distortion unfolding."""
    def parse(params):
        o = flatten_options(params)
        o["seams"] = resolve_seams(ctx, o["seams"], o["tolerance"])
        return o

    _run(ctx, FLATTEN, parse, flatten, SurfaceFlattenFeature, one_face=True, default_name="Flatten")


DEFORM_HANDLERS = {TRANSFORM: surface_transform, FAIR: surface_fair, DEFORM: surface_deform,
                   FLATTEN: surface_flatten}
