# SPDX-License-Identifier: LGPL-2.1-or-later
"""Envelope wrap of a dirty facet assembly (CF-5 / CR-13, Q18): pure numpy.

Plan III.3 CR-13 asks the wrap to say what it is: a *faceted watertight envelope*,
not an analytic B-Rep, with a stated resolution, deviation, retained passages,
normal orientation, manifoldness, components and memory budget. This module is the
kernel behind `PREP.WRAP.ENVELOPE`; it imports neither FoamCAD nor Gui, so it runs
(and is unit-tested) in plain CPython.

Method (a morphological closing of the surface, then surface nets):

1. every input triangle is sampled at half the resolution and the voxels (grid
   nodes) holding a sample are marked; triangle orientation is never read, so
   flipped, duplicated and overlapping facets cost nothing;
2. the marks are dilated by a ball of radius `r` (>= 1 voxel; `gap_close / 2`
   when larger), so gaps up to about `2 r` between facets are bridged;
3. the exterior is flood-filled from the padded boundary through 6-connected free
   voxels; whatever is not exterior is inside (sealed cavities are filled: a
   surface alone cannot say whether a sealed region is void or solid);
4. the inside is eroded by the same ball (closing, so the envelope does not grow
   by `r`), and every 2x2x2 cell whose inside or outside is not one connected piece
   is filled (these are the only places surface nets is not a manifold);
5. a 3x3x3-averaged field is contoured at 0.5 by surface nets, quads wound so the
   normal points out of the inside, split into triangles.

The result is verified, not assumed: every edge shared by exactly two faces with
opposite directions (watertight, manifold, consistently oriented), every vertex a
single fan, per-component signed volume > 0 (outward) and Euler characteristic.

Protected passages (points or boxes that must stay open to the exterior) are
tested on the finished field. A passage that closed makes the whole wrap fail with
the passage named and the clearance measured -- never a silent closure.
"""

from __future__ import annotations

import math
import time
import tracemalloc
from dataclasses import dataclass, field

import numpy as np

#: Bytes per grid node across the kernel's arrays (marks, dilation, flood, field, cell
#: ids and temporaries), measured generously so the estimate errs on refusing.
BYTES_PER_NODE = 30
#: Hard ceiling on the surface samples one wrap will generate.
MAX_SAMPLES = 60_000_000
#: Iso level of the averaged field the surface is contoured at. Marking every node that holds
#: a sample puts the true surface inside the outermost marked layer, so contouring at the voxel
#: boundary (0.5) leaves the envelope about half a voxel proud (measured: +13% volume on a cube);
#: 2/3 is the averaged value of a flat layer edge and puts a flat face on that layer.
ISO = 2.0 / 3.0
#: Samples kept per side for the deviation estimate.
DEVIATION_SAMPLES = 250_000


class WrapRefused(Exception):
    """The wrap was not done (budget, bad input, or a protected passage closed).

    `report` carries everything measured up to the refusal; nothing was produced.
    """

    def __init__(self, message: str, report: dict | None = None):
        super().__init__(message)
        self.report = report or {}


@dataclass(frozen=True)
class Passage:
    """A region that must remain open: a point, or a box (lo, hi in model mm)."""

    name: str
    lo: tuple
    hi: tuple

    @property
    def kind(self) -> str:
        return "point" if tuple(self.lo) == tuple(self.hi) else "box"


@dataclass
class WrapResult:
    vertices: np.ndarray
    faces: np.ndarray
    report: dict = field(default_factory=dict)


# ------------------------------------------------------------------ cube tables


def _cube_tables():
    """Per 2x2x2 corner configuration: is it a single manifold sheet, and the cheapest fill."""
    neighbours = [[c ^ (1 << b) for b in range(3)] for c in range(8)]

    def connected(corners: list) -> bool:
        if len(corners) <= 1:
            return True
        seen, stack = {corners[0]}, [corners[0]]
        while stack:
            c = stack.pop()
            for n in neighbours[c]:
                if n in corners and n not in seen:
                    seen.add(n)
                    stack.append(n)
        return len(seen) == len(corners)

    good = np.zeros(256, bool)
    for cfg in range(256):
        occ = [c for c in range(8) if cfg >> c & 1]
        emp = [c for c in range(8) if not cfg >> c & 1]
        good[cfg] = connected(occ) and connected(emp)
    fill = np.arange(256, dtype=np.uint8)
    for cfg in range(256):
        if good[cfg]:
            continue
        best = None
        for sup in range(256):
            if sup & cfg == cfg and good[sup]:
                key = (bin(sup).count("1"), sup)
                if best is None or key < best[0]:
                    best = (key, sup)
        fill[cfg] = best[1]
    return ~good, fill


_BAD_CUBE, _FILL_CUBE = _cube_tables()


# ------------------------------------------------------------------ small helpers


def _ball_offsets(radius: float) -> np.ndarray:
    n = int(math.floor(radius))
    rng = np.arange(-n, n + 1)
    grid = np.stack(np.meshgrid(rng, rng, rng, indexing="ij"), -1).reshape(-1, 3)
    return grid[(grid ** 2).sum(1) <= radius * radius + 1e-9].astype(np.int64)


def _dilate_by_distance(coords: np.ndarray, shape: tuple, limit: int, reach: int, out: np.ndarray) -> None:
    """The same nodes as `_dilate_sparse`: those whose squared distance to a node of `coords` is at most `limit`,
    found exactly, in whole numbers, one axis after the other."""
    near = np.full(shape, 1 << 30, np.int32)
    near[coords[:, 0], coords[:, 1], coords[:, 2]] = 0
    for axis in range(3):
        line = np.moveaxis(near, axis, 0)
        before = line.copy()
        for step in range(1, min(reach, len(line) - 1) + 1):
            np.minimum(line[step:], before[:-step] + step * step, out=line[step:])
            np.minimum(line[:-step], before[step:] + step * step, out=line[:-step])
    out |= near <= limit


def _dilate_sparse(coords: np.ndarray, shape: tuple, offsets: np.ndarray, out: np.ndarray) -> None:
    """OR the ball `offsets` around every (M, 3) node of `coords` into `out` (clipped)."""
    reach = int(np.abs(offsets).max())
    if 2 * len(coords) * len(offsets) > 3 * reach * math.prod(shape):
        # F-16-13: a wide ball around every node took minutes; its cost here grows with the reach, not its cube
        _dilate_by_distance(coords, shape, int((offsets ** 2).sum(1).max()), reach, out)
        return
    chunk = max(1, 4_000_000 // len(offsets))
    hi = np.array(shape) - 1
    for start in range(0, len(coords), chunk):
        block = coords[start:start + chunk].astype(np.int64)
        for off in offsets:
            p = block + off
            ok = ((p >= 0) & (p <= hi)).all(1)
            p = p[ok]
            out[p[:, 0], p[:, 1], p[:, 2]] = True


def _flood(blocked_in: np.ndarray) -> np.ndarray:
    """6-connected nodes reachable from node (0, 0, 0) through not-blocked nodes."""
    shape = blocked_in.shape
    blocked = np.pad(blocked_in, 1, constant_values=True)
    sy, sz = blocked.shape[1] * blocked.shape[2], blocked.shape[2]
    offs = np.array([sy, -sy, sz, -sz, 1, -1], dtype=np.int64)
    flat = blocked.reshape(-1)
    start = (1 * blocked.shape[1] + 1) * blocked.shape[2] + 1
    reached = np.zeros(blocked.shape, bool)
    rflat = reached.reshape(-1)
    if flat[start]:
        return reached[1:-1, 1:-1, 1:-1].copy()
    flat[start] = True
    rflat[start] = True
    frontier = np.array([start], dtype=np.int64)
    while len(frontier):
        nb = (frontier[:, None] + offs[None, :]).reshape(-1)
        nb = nb[~flat[nb]]
        if not len(nb):
            break
        nb = np.unique(nb)
        flat[nb] = True
        rflat[nb] = True
        frontier = nb
    return reached[1:-1, 1:-1, 1:-1].copy()


def _components(n: int, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Connected-component label (smallest member index) of n nodes joined by edges a-b."""
    label = np.arange(n, dtype=np.int64)
    if not len(a):
        return label
    while True:
        la, lb = label[a], label[b]
        low = np.minimum(la, lb)
        if np.array_equal(la, lb):
            break
        np.minimum.at(label, la, low)
        np.minimum.at(label, lb, low)
        while True:  # pointer jumping
            jumped = label[label]
            if np.array_equal(jumped, label):
                break
            label = jumped
    return label


def _sample_triangles(tris: np.ndarray, spacing: float, emit) -> int:
    """Call emit((K, 3) points) over lattice samples of every triangle; returns the count."""
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    nu = np.maximum(1, np.ceil(np.linalg.norm(b - a, axis=1) / spacing)).astype(np.int64)
    nv = np.maximum(1, np.ceil(np.linalg.norm(c - a, axis=1) / spacing)).astype(np.int64)
    nw = np.maximum(1, np.ceil(np.linalg.norm(c - b, axis=1) / spacing)).astype(np.int64)
    n = np.maximum(np.maximum(nu, nv), nw)
    total = 0
    for value in np.unique(n):
        idx = np.nonzero(n == value)[0]
        i, j = np.meshgrid(np.arange(value + 1), np.arange(value + 1), indexing="ij")
        keep = (i + j) <= value
        u = (i[keep] / value)[None, :, None]
        v = (j[keep] / value)[None, :, None]
        per = u.shape[1]
        step = max(1, 2_000_000 // per)
        for s in range(0, len(idx), step):
            sel = idx[s:s + step]
            pts = (a[sel][:, None, :] * (1 - u - v) + b[sel][:, None, :] * u + c[sel][:, None, :] * v)
            emit(pts.reshape(-1, 3))
            total += pts.shape[0] * pts.shape[1]
    return total


def sample_count(tris: np.ndarray, spacing: float) -> int:
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    n = np.maximum(1, np.ceil(np.maximum(np.maximum(
        np.linalg.norm(b - a, axis=1), np.linalg.norm(c - a, axis=1)),
        np.linalg.norm(c - b, axis=1)) / spacing)).astype(np.int64)
    return int(((n + 1) * (n + 2) // 2).sum())


def _surface_points(tris: np.ndarray, spacing: float, limit: int) -> np.ndarray:
    """A decimated point sample of the triangle surface (at most about `limit` points)."""
    count = sample_count(tris, spacing)
    stride = max(1, count // limit)
    chunks: list = []
    _sample_triangles(tris, spacing, lambda p: chunks.append(p[::stride].copy()))
    return np.concatenate(chunks) if chunks else np.zeros((0, 3))


def _nearest(points: np.ndarray, targets: np.ndarray) -> np.ndarray:
    """Distance from each of `points` to the nearest of `targets`."""
    if not len(points) or not len(targets):
        return np.zeros(len(points))
    try:
        from scipy.spatial import cKDTree  # noqa: PLC0415

        return cKDTree(targets).query(points, workers=-1)[0]
    except ImportError:
        out = np.empty(len(points))
        step = max(1, 4_000_000 // len(targets))
        for s in range(0, len(points), step):
            d = ((points[s:s + step, None, :] - targets[None, :, :]) ** 2).sum(2)
            out[s:s + step] = np.sqrt(d.min(1))
        return out


def _coverage_radius(tris: np.ndarray, spacing: float) -> float:
    """Largest distance from any point of the triangles to the nearest lattice sample.

    `_sample_triangles` cuts each triangle into `n` lattice divisions; every lattice cell is a
    triangle similar to it at 1/n scale, so no surface point is farther from a sample than the
    cell circumradius (never more than its longest edge).
    """
    if not len(tris):
        return 0.0
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    la, lb, lc = (np.linalg.norm(b - c, axis=1), np.linalg.norm(c - a, axis=1),
                  np.linalg.norm(a - b, axis=1))
    longest = np.maximum(np.maximum(la, lb), lc)
    area2 = np.linalg.norm(np.cross(b - a, c - a), axis=1)
    circum = np.where(area2 > 1e-12, la * lb * lc / np.where(area2 > 1e-12, 2.0 * area2, 1.0), longest)
    n = np.maximum(1, np.ceil(longest / spacing))
    return float((np.minimum(circum, longest) / n).max())


def _region_report(mask: np.ndarray, origin: np.ndarray, h: float, limit: int = 20,
                   max_nodes: int = 3_000_000, shells: "np.ndarray | None" = None) -> tuple:
    """(total, rows) for the 6-connected regions of a node mask: size, bbox, extent, width.

    Rows are the `limit` largest. Above `max_nodes` the nodes are counted, not labelled.  With
    `shells` (the marked surface band) a region is kept only when a ray from it towards -x crosses
    an even number of shell runs: odd means the space between two nested surfaces is the material
    of a closed solid, even means it is a void inside it.
    """
    count = int(mask.sum())
    if not count:
        return 0, []
    if count > max_nodes:
        return -1, [{"voxels": count, "volume_mm3": count * h ** 3, "note": "too large to label"}]
    coords = np.argwhere(mask).astype(np.int64)
    index = np.full(mask.shape, -1, np.int64)
    index[tuple(coords.T)] = np.arange(len(coords))
    a_list, b_list = [], []
    for axis in range(3):
        lo = [slice(None)] * 3
        hi = [slice(None)] * 3
        lo[axis], hi[axis] = slice(0, -1), slice(1, None)
        both = mask[tuple(lo)] & mask[tuple(hi)]
        a_list.append(index[tuple(lo)][both])
        b_list.append(index[tuple(hi)][both])
    label = _components(len(coords), np.concatenate(a_list), np.concatenate(b_list))
    rows = []
    for cid in np.unique(label):
        sel = coords[label == cid]
        if shells is not None:
            x, y, z = (int(v) for v in sel[0])
            line = shells[: x + 1, y, z]
            runs = int((line[1:] & ~line[:-1]).sum() + (1 if line[0] else 0))
            if runs % 2:
                continue
        lo_i, hi_i = sel.min(0), sel.max(0)
        size = (hi_i - lo_i + 1) * h
        rows.append({
            "voxels": int(len(sel)), "volume_mm3": float(len(sel)) * h ** 3,
            "bbox_min": [float(x) for x in origin + lo_i * h],
            "bbox_max": [float(x) for x in origin + hi_i * h],
            "extent_mm": float(size.max()), "width_mm": float(size.min()),
        })
    rows.sort(key=lambda r: -r["voxels"])
    return len(rows), rows[:limit]


# ------------------------------------------------------------------ mesh checks


def check_mesh(vertices: np.ndarray, faces: np.ndarray) -> dict:
    """Watertight / manifold / oriented / components / volume of an indexed triangle mesh."""
    nv, nf = len(vertices), len(faces)
    out = {"vertices": nv, "triangles": nf}
    if not nf:
        out.update(watertight=False, manifold=False, oriented=False, components=0,
                   component_list=[], signed_volume_mm3=0.0)
        return out
    he_a = faces.reshape(-1)
    he_b = np.roll(faces, -1, axis=1).reshape(-1)
    face_of = np.repeat(np.arange(nf), 3)
    corner = np.tile(np.arange(3), nf)
    key_dir = he_a.astype(np.int64) * nv + he_b
    lo, hi = np.minimum(he_a, he_b).astype(np.int64), np.maximum(he_a, he_b).astype(np.int64)
    key_und = lo * nv + hi
    _, inv, cnt = np.unique(key_und, return_inverse=True, return_counts=True)
    edge_count = cnt[inv]
    boundary = int((cnt == 1).sum())
    nonmanifold_edges = int((cnt > 2).sum())
    directed_unique = len(np.unique(key_dir)) == len(key_dir)
    watertight = boundary == 0
    edge_manifold = nonmanifold_edges == 0
    oriented = watertight and edge_manifold and directed_unique
    degenerate = int((faces[:, 0] == faces[:, 1]).sum() + (faces[:, 1] == faces[:, 2]).sum()
                     + (faces[:, 0] == faces[:, 2]).sum())

    # vertex fans: corners of one vertex are one fan when linked across shared edges
    vertex_manifold = True
    fans_bad = 0
    if edge_manifold and watertight:
        order = np.argsort(inv, kind="stable")
        sorted_edge = inv[order]
        first = np.nonzero(np.r_[True, sorted_edge[1:] != sorted_edge[:-1]])[0]
        h1, h2 = order[first], order[first + 1]  # the two half-edges of every edge
        # half-edge h = (face f, corner c) starts at vertex faces[f, c], ends at faces[f, c+1]
        cid1_a, cid2_a = face_of[h1] * 3 + corner[h1], face_of[h2] * 3 + corner[h2]
        cid1_b, cid2_b = face_of[h1] * 3 + (corner[h1] + 1) % 3, face_of[h2] * 3 + (corner[h2] + 1) % 3
        # opposite directions: start of h1 == end of h2
        a1, a2 = cid1_a, cid2_b
        b1, b2 = cid1_b, cid2_a
        label = _components(nf * 3, np.concatenate([a1, b1]), np.concatenate([a2, b2]))
        corner_vertex = faces.reshape(-1)
        pair = np.unique(np.stack([corner_vertex.astype(np.int64), label], 1), axis=0)
        per_vertex = np.bincount(pair[:, 0], minlength=nv)
        used = np.bincount(corner_vertex, minlength=nv) > 0
        fans_bad = int(((per_vertex > 1) & used).sum())
        vertex_manifold = fans_bad == 0
    manifold = edge_manifold and vertex_manifold and degenerate == 0

    # components by face adjacency through shared vertices of the edge graph
    label_v = _components(nv, np.concatenate([faces[:, 0], faces[:, 1], faces[:, 2]]).astype(np.int64),
                          np.concatenate([faces[:, 1], faces[:, 2], faces[:, 0]]).astype(np.int64))
    face_comp = label_v[faces[:, 0]]
    tri = vertices[faces]
    vol6 = np.einsum("ij,ij->i", tri[:, 0], np.cross(tri[:, 1], tri[:, 2]))
    comps = []
    for cid in np.unique(face_comp):
        m = face_comp == cid
        cv = np.unique(faces[m])
        # edges of this component
        ne = int(len(np.unique(key_und[np.repeat(m, 3)])))
        chi = len(cv) - ne + int(m.sum())
        vol = float(vol6[m].sum() / 6.0)
        comps.append({"triangles": int(m.sum()), "volume_mm3": vol, "euler_characteristic": int(chi),
                      "genus": (2 - chi) // 2 if chi % 2 == 0 else None, "outward": vol > 0})
    out.update(
        watertight=bool(watertight), manifold=bool(manifold), oriented=bool(oriented),
        boundary_edges=boundary, nonmanifold_edges=nonmanifold_edges, bad_vertex_fans=fans_bad,
        degenerate_triangles=degenerate,
        components=len(comps), component_list=comps,
        signed_volume_mm3=float(vol6.sum() / 6.0),
        all_outward=all(c["outward"] for c in comps),
    )
    return out


# ------------------------------------------------------------------ surface nets


def _surface_nets(inside: np.ndarray, f: np.ndarray, origin: np.ndarray, h: float):
    nx, ny, nz = inside.shape
    cshape = (nx - 1, ny - 1, nz - 1)
    ncell = int(np.prod(cshape))
    accum = np.zeros((ncell, 3), np.float64)
    count = np.zeros(ncell, np.int32)
    quads: list = []  # (4 cell-id arrays, flip mask)

    def cid(i, j, k):
        return (i * cshape[1] + j) * cshape[2] + k

    for axis in range(3):
        sl_lo = [slice(None)] * 3
        sl_hi = [slice(None)] * 3
        sl_lo[axis] = slice(0, -1)
        sl_hi[axis] = slice(1, None)
        cross = inside[tuple(sl_lo)] != inside[tuple(sl_hi)]
        i, j, k = (g.astype(np.int64) for g in np.nonzero(cross))
        if not len(i):
            continue
        idx = (i, j, k)
        hi_idx = [i, j, k]
        hi_idx[axis] = hi_idx[axis] + 1
        f0, f1 = f[idx], f[tuple(hi_idx)]
        denom = f1 - f0
        t = np.where(np.abs(denom) > 1e-9, (ISO - f0) / np.where(np.abs(denom) > 1e-9, denom, 1.0), 0.5)
        t = np.clip(t, 0.0, 1.0)
        pos = np.stack([i, j, k], 1).astype(np.float64)
        pos[:, axis] += t
        pos = pos * h + origin
        flip = ~inside[idx]  # low node outside: normal must be -axis
        b_ax, c_ax = (axis + 1) % 3, (axis + 2) % 3
        coord = [i, j, k]
        cells = []
        for db, dc in ((-1, -1), (0, -1), (0, 0), (-1, 0)):
            cc = list(coord)
            cc[b_ax] = coord[b_ax] + db
            cc[c_ax] = coord[c_ax] + dc
            cells.append(cid(*cc))
        for c in cells:
            np.add.at(accum, c, pos)
            np.add.at(count, c, 1)
        quads.append((cells, flip))
    has = count > 0
    vid = np.full(ncell, -1, np.int64)
    vid[has] = np.arange(int(has.sum()))
    vertices = accum[has] / count[has][:, None]
    tri_list = []
    for cells, flip in quads:
        q = np.stack([vid[c] for c in cells], 1)
        q = np.where(flip[:, None], q[:, ::-1], q)
        d02 = np.linalg.norm(vertices[q[:, 0]] - vertices[q[:, 2]], axis=1)
        d13 = np.linalg.norm(vertices[q[:, 1]] - vertices[q[:, 3]], axis=1)
        use02 = d02 <= d13
        t1 = np.where(use02[:, None], q[:, [0, 1, 2]], q[:, [1, 2, 3]])
        t2 = np.where(use02[:, None], q[:, [0, 2, 3]], q[:, [1, 3, 0]])
        tri_list.extend([t1, t2])
    faces = np.concatenate(tri_list) if tri_list else np.zeros((0, 3), np.int64)
    return vertices, faces.astype(np.int64)


def _box_blur(g: np.ndarray) -> np.ndarray:
    for axis in range(3):
        out = np.zeros_like(g)
        lo = [slice(None)] * 3
        mid = [slice(None)] * 3
        hi = [slice(None)] * 3
        lo[axis], mid[axis], hi[axis] = slice(0, -2), slice(1, -1), slice(2, None)
        out[tuple(mid)] = (g[tuple(lo)] + g[tuple(mid)] + g[tuple(hi)]) / 3.0
        g = out
    return g


def _repair_cells(inside: np.ndarray) -> int:
    """Fill 2x2x2 cells that are not one connected sheet; returns the voxels added."""
    added = 0
    for _ in range(64):
        cfg = np.zeros(tuple(s - 1 for s in inside.shape), np.uint8)
        for c in range(8):
            dx, dy, dz = c & 1, (c >> 1) & 1, (c >> 2) & 1
            cfg |= inside[dx:inside.shape[0] - 1 + dx, dy:inside.shape[1] - 1 + dy,
                          dz:inside.shape[2] - 1 + dz].astype(np.uint8) << c
        bad = np.nonzero(_BAD_CUBE[cfg])
        if not len(bad[0]):
            return added
        want = _FILL_CUBE[cfg[bad]]
        for c in range(8):
            sel = (want >> c & 1).astype(bool)
            if sel.any():
                dx, dy, dz = c & 1, (c >> 1) & 1, (c >> 2) & 1
                x, y, z = bad[0][sel] + dx, bad[1][sel] + dy, bad[2][sel] + dz
                added += int((~inside[x, y, z]).sum())
                inside[x, y, z] = True
    return added


# ------------------------------------------------------------------ entry point


#: Bytes per output triangle across surface nets, the mesh check and the deviation samples.
BYTES_PER_TRIANGLE = 900
#: Bytes per deviation sample (points, copies, the nearest-point structure).
BYTES_PER_DEVIATION_SAMPLE = 200


def deviation_samples(budget_mb: float) -> int:
    return int(min(DEVIATION_SAMPLES, max(20_000, budget_mb * 1e6 / 4 / BYTES_PER_DEVIATION_SAMPLE)))


def estimate_memory_mb(extent: np.ndarray, resolution: float, radius: float,
                       area: float = 0.0, budget_mb: float = 1024.0) -> tuple:
    """Peak memory (MB) and grid dims: the grid, the output surface (area / h^2 cells), the samples."""
    pad = int(math.ceil(radius)) + 3
    dims = np.ceil(extent / resolution).astype(np.int64) + 2 * pad + 1
    grid = float(np.prod(dims.astype(np.float64))) * BYTES_PER_NODE
    surface = 2.5 * area / (resolution * resolution) * BYTES_PER_TRIANGLE
    samples = 2 * deviation_samples(budget_mb) * BYTES_PER_DEVIATION_SAMPLE
    return (grid + surface + samples) / 1e6, tuple(int(d) for d in dims)


def wrap_envelope(triangles, *, resolution: float, gap_close: float = 0.0, passages=(),
                  memory_budget_mb: float = 1024.0) -> WrapResult:
    """Wrap `triangles` ((N, 3, 3) mm) into a watertight oriented manifold envelope.

    Raises `WrapRefused` (with the partial report) when the budget is exceeded, the
    input is unusable, or a protected passage did not stay open.
    """
    t0 = time.perf_counter()
    started_trace = not tracemalloc.is_tracing()
    if started_trace:
        tracemalloc.start()
    try:
        return _wrap(np.asarray(triangles, np.float64), float(resolution), float(gap_close),
                     tuple(passages), float(memory_budget_mb), t0)
    finally:
        if started_trace:
            tracemalloc.stop()


def _wrap(tris, h, gap_close, passages, budget_mb, t0) -> WrapResult:
    if not (h > 0 and math.isfinite(h)):
        raise WrapRefused(f"PREP.WRAP.ENVELOPE: resolution must be a positive length, got {h}.")
    if gap_close < 0 or not math.isfinite(gap_close):
        raise WrapRefused(f"PREP.WRAP.ENVELOPE: gap_close must be >= 0, got {gap_close}.")
    if tris.ndim != 3 or tris.shape[1:] != (3, 3) or not len(tris):
        raise WrapRefused("PREP.WRAP.ENVELOPE: no triangles to wrap (nothing selected, or the "
                          "selection carries no facets).")
    if not np.isfinite(tris).all():
        raise WrapRefused("PREP.WRAP.ENVELOPE: the input contains non-finite coordinates.")
    area2 = np.linalg.norm(np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]), axis=1)
    degenerate = int((area2 <= 1e-12).sum())

    radius = max(1.0, gap_close / (2.0 * h))
    lo, hi = tris.reshape(-1, 3).min(0), tris.reshape(-1, 3).max(0)
    extent = hi - lo
    area = float(area2.sum() / 2.0)
    est_mb, dims = estimate_memory_mb(extent, h, radius, area, budget_mb)
    n_samples = sample_count(tris, h / 2.0)
    report = {
        "operation": "PREP.WRAP.ENVELOPE",
        "result_kind": "tessellated_envelope",
        "analytic_brep": False,
        "resolution_mm": h, "gap_close_mm": gap_close,
        "effective_gap_close_mm": 2.0 * radius * h,
        "min_open_channel_mm": 2.0 * (radius + 1.0) * h,
        "input_triangles": int(len(tris)), "degenerate_input_triangles": degenerate,
        "grid_dims": dims, "grid_nodes": int(np.prod(dims)),
        "memory_budget_mb": budget_mb, "memory_estimate_mb": round(est_mb, 2),
        "surface_samples": n_samples,
        "bbox_min": [float(x) for x in lo], "bbox_max": [float(x) for x in hi],
    }
    if est_mb > budget_mb or n_samples > MAX_SAMPLES:
        need = h
        for _ in range(200):
            need *= 1.1
            e, _d = estimate_memory_mb(extent, need, max(1.0, gap_close / (2.0 * need)), area, budget_mb)
            if e <= budget_mb * 0.9 and sample_count(tris, need / 2.0) <= MAX_SAMPLES:
                break
        report["suggested_resolution_mm"] = round(need, 4)
        raise WrapRefused(
            f"PREP.WRAP.ENVELOPE: a {dims[0]}x{dims[1]}x{dims[2]} grid at resolution {h:g} mm needs about "
            f"{est_mb:.0f} MB (and {n_samples:,} surface samples) against a {budget_mb:g} MB budget. "
            f"Raise the resolution to about {need:.3g} mm or raise the memory budget.", report)

    pad = int(math.ceil(radius)) + 3
    origin = lo - pad * h
    shape = tuple(int(d) for d in dims)

    # 1. mark the voxels holding a surface sample
    marks = np.zeros(shape, bool)

    def emit(points):
        idx = np.rint((points - origin) / h).astype(np.int64)
        marks[idx[:, 0], idx[:, 1], idx[:, 2]] = True

    _sample_triangles(tris, h / 2.0, emit)
    report["marked_voxels"] = int(marks.sum())

    # 2. dilate (bridge gaps), 3. exterior flood
    offsets = _ball_offsets(radius)
    raw_exterior = _flood(marks)  # BUG-734: what the input itself leaves open to the outside
    coords = np.argwhere(marks)
    band = marks.copy()
    _dilate_sparse(coords, shape, offsets, band)
    del coords
    exterior = _flood(band)
    inside = ~exterior
    cavity_mask = ~exterior & ~band
    report["sealed_cavity_voxels_filled"] = int(cavity_mask.sum())
    total, rows = _region_report(cavity_mask, origin, h, shells=band)
    report["sealed_cavities"] = rows
    report["sealed_cavities_total"] = total
    del cavity_mask

    # 4. erode by the same ball (closing), then make every cell one manifold sheet
    boundary = np.zeros(shape, bool)
    for axis in range(3):
        for sign in (1, -1):
            sl_src = [slice(None)] * 3
            sl_dst = [slice(None)] * 3
            if sign == 1:
                sl_src[axis], sl_dst[axis] = slice(1, None), slice(0, -1)
            else:
                sl_src[axis], sl_dst[axis] = slice(0, -1), slice(1, None)
            boundary[tuple(sl_dst)] |= inside[tuple(sl_src)]
    boundary &= exterior
    cut = np.zeros(shape, bool)
    _dilate_sparse(np.argwhere(boundary), shape, offsets, cut)
    inside &= ~cut
    del cut, boundary, band
    # keep the marked surface itself inside only where the closing kept it
    report["cell_fill_voxels"] = _repair_cells(inside)
    # BUG-734: space that was open to the outside in the input but is inside the envelope now
    # (a channel or gap narrower than the closing, a crack bridged), region by region.
    closed_mask = raw_exterior & inside
    del raw_exterior
    total, rows = _region_report(closed_mask, origin, h)
    report["closed_regions"] = rows
    report["closed_regions_total"] = total
    del closed_mask

    # 5. contour
    f = _box_blur(inside.astype(np.float32))
    vertices, faces = _surface_nets(inside, f, origin, h)
    if not len(faces):
        raise WrapRefused("PREP.WRAP.ENVELOPE: the wrap is empty (the surface is smaller than the "
                          "resolution). Lower the resolution.", report)
    mesh = check_mesh(vertices, faces)

    # protected passages, on the finished field
    reach = _flood(inside)
    passage_report = []
    closed = []
    spacing = max(h / 2.0, 1e-9)
    ndev = deviation_samples(budget_mb)
    surface_pts = None
    for p in passages:
        plo, phi = np.asarray(p.lo, float), np.asarray(p.hi, float)
        i0 = np.maximum(np.ceil((plo - origin) / h - 1e-9), 0).astype(int)
        i1 = np.minimum(np.floor((phi - origin) / h + 1e-9), np.array(shape) - 1).astype(int)
        if (i1 < i0).any():  # smaller than a voxel: test the nearest node
            i0 = i1 = np.clip(np.rint(((plo + phi) / 2 - origin) / h).astype(int), 0, np.array(shape) - 1)
        block = reach[i0[0]:i1[0] + 1, i0[1]:i1[1] + 1, i0[2]:i1[2] + 1]
        open_fraction = float(block.mean()) if block.size else 0.0
        is_open = bool(block.size) and bool(block.all())
        if surface_pts is None:
            surface_pts = _surface_points(tris, spacing, ndev)
        centre = (plo + phi) / 2
        exempt = 0
        if not is_open and p.kind == "box" and block.size:
            # BUG-732: closing rounds the corners of a square channel, so a box that fills the
            # channel (touching its walls) has unreachable nodes in the corners. Those nodes
            # are forgiven only within the closing corner-rounding bound of the input surface,
            # and only when the box centre is open: a channel that really closed fails both.
            bad = np.argwhere(~block) + i0
            near = _nearest(origin + bad * h, surface_pts) <= 0.73 * (radius + 0.5) * h + 0.5 * h
            mid = np.clip(np.rint((centre - origin) / h).astype(int), 0, np.array(shape) - 1)
            if bool(near.all()) and bool(reach[mid[0], mid[1], mid[2]]):
                is_open, exempt = True, int(len(bad))
        clearance = float(_nearest(centre[None, :], surface_pts)[0])
        entry = {"name": p.name, "kind": p.kind, "lo": [float(x) for x in plo],
                 "hi": [float(x) for x in phi], "nodes_tested": int(block.size),
                 "open_fraction": open_fraction, "open": is_open,
                 "clearance_mm": clearance, "wall_rounding_nodes_forgiven": exempt}
        if not is_open:
            entry["closes_because"] = (
                f"clearance {clearance:.4g} mm around the passage is below the wrap's "
                f"minimum open channel {report['min_open_channel_mm']:.4g} mm "
                f"(resolution {h:g}, gap close {gap_close:g})")
            closed.append(entry)
        passage_report.append(entry)
    report["passages"] = passage_report
    report["passages_all_open"] = not closed
    if closed:
        report["mesh"] = mesh
        names = ", ".join(repr(c["name"]) for c in closed)
        worst = min(c["clearance_mm"] for c in closed)
        raise WrapRefused(
            f"PREP.WRAP.ENVELOPE: protected passage {names} would close at resolution {h:g} mm "
            f"(gap close {gap_close:g} mm; {min(c['open_fraction'] for c in closed):.0%} of its nodes stay open): the measured clearance is {worst:.4g} mm and the wrap "
            f"keeps only channels wider than about {report['min_open_channel_mm']:.4g} mm. "
            f"Lower the resolution (about {max(worst / 2.5, 1e-6):.3g} mm or less) and the gap close, "
            f"or remove the passage from the protected list. Nothing was created.", report)

    # deviation (sampled Hausdorff, both directions)
    if surface_pts is None:
        surface_pts = _surface_points(tris, spacing, ndev)
    env_pts = _surface_points(vertices[faces], spacing, ndev)
    # Input surface lying wholly inside the envelope (an overlapped part's inner faces, a
    # sealed cavity's contents) is covered by it, not deviated from: only the rest is measured.
    core = inside.copy()
    for axis in range(3):
        lo_s, hi_s = [slice(None)] * 3, [slice(None)] * 3
        lo_s[axis], hi_s[axis] = slice(0, -1), slice(1, None)
        core[tuple(hi_s)] &= inside[tuple(lo_s)]
        core[tuple(lo_s)] &= inside[tuple(hi_s)]
    node = np.clip(np.rint((surface_pts - origin) / h).astype(np.int64), 0, np.array(shape) - 1)
    enclosed = core[node[:, 0], node[:, 1], node[:, 2]]
    del core
    d_in = _nearest(surface_pts[~enclosed], env_pts) if (~enclosed).any() else np.zeros(1)
    d_env = _nearest(env_pts, surface_pts)
    report["deviation"] = {
        "method": "sampled Hausdorff, point samples every resolution/2 on both surfaces",
        "input_to_envelope_max_mm": float(d_in.max()), "input_to_envelope_rms_mm": float(np.sqrt((d_in ** 2).mean())),
        "envelope_to_input_max_mm": float(d_env.max()), "envelope_to_input_rms_mm": float(np.sqrt((d_env ** 2).mean())),
        "hausdorff_mm": float(max(d_in.max(), d_env.max())),
        "sample_spacing_mm": spacing,
        "samples_input": int(len(surface_pts)), "samples_input_enclosed": int(enclosed.sum()),
        "samples_envelope": int(len(env_pts)),
    }
    # BUG-733: the sampled value is a lower bound of the true Hausdorff distance. Every surface
    # point lies within a lattice cell circumradius of a sample, so adding the two coverage
    # radii to the sampled maxima gives a rigorous upper bound -- unless the samples were
    # thinned to fit the budget, when the coverage is only estimated.
    env_tris = vertices[faces]
    thinned = {"in": sample_count(tris, spacing) > ndev, "env": sample_count(env_tris, spacing) > ndev}
    cover = {"in": _coverage_radius(tris, spacing), "env": _coverage_radius(env_tris, spacing)}
    for key, tri_set in (("in", tris), ("env", env_tris)):
        if thinned[key]:  # decimated samples: the mean spacing of the kept ones is the radius
            area = float(np.linalg.norm(np.cross(
                tri_set[:, 1] - tri_set[:, 0], tri_set[:, 2] - tri_set[:, 0]), axis=1).sum() / 2.0)
            cover[key] = max(cover[key], 1.2 * math.sqrt(area / max(ndev, 1)))
    report["deviation"].update(
        upper_bound_mm=float(max(d_in.max() + cover["in"], d_env.max() + cover["env"])),
        coverage_input_mm=cover["in"], coverage_envelope_mm=cover["env"],
        bound_rigorous=not (thinned["in"] or thinned["env"]),
    )
    report["mesh"] = mesh
    report["watertight"] = mesh["watertight"]
    report["manifold"] = mesh["manifold"]
    report["oriented"] = bool(mesh["oriented"] and mesh.get("all_outward", False))
    report["components"] = mesh["components"]
    report["triangles"] = mesh["triangles"]
    report["vertices"] = mesh["vertices"]
    report["volume_mm3"] = mesh["signed_volume_mm3"]
    peak = tracemalloc.get_traced_memory()[1] if tracemalloc.is_tracing() else 0
    report["memory_peak_mb"] = round(peak / 1e6, 2)
    report["seconds"] = round(time.perf_counter() - t0, 3)
    return WrapResult(vertices=vertices, faces=faces, report=report)


def write_binary_stl(path, vertices: np.ndarray, faces: np.ndarray) -> None:
    """Binary STL of the envelope (the hand-off to PREP.MESH_TO_SOLID, a separate step)."""
    tri = vertices[faces].astype("<f4")
    normal = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    norm = np.linalg.norm(normal, axis=1, keepdims=True)
    normal = np.divide(normal, norm, out=np.zeros_like(normal), where=norm > 0).astype("<f4")
    rec = np.zeros(len(tri), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["n"], rec["v"] = normal, tri
    with open(path, "wb") as fh:
        fh.write(b"FoamCAD wrap envelope".ljust(80, b" "))
        fh.write(np.uint32(len(tri)).tobytes())
        fh.write(rec.tobytes())
