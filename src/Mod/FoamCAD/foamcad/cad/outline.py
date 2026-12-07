# SPDX-License-Identifier: LGPL-2.1-or-later
"""Outline (silhouette) rendering from calibrated pinhole cameras: mask, contours, depth, normals.

Pure Python plus numpy (no FoamCAD, Qt or Coin import), so the projection and contour maths is testable in
plain CPython. The document side (which objects, tessellation and its cache, rendering at other parameter
values) is `foamcad.agent.render_outline`; this module takes triangles in world mm.

Camera convention (`camera.PinholeCamera`): ``x = K (R X + t)``, X in world mm; the camera looks along +z of
its own frame (x right, y down); image pixels from the top-left, y down, pixel (i, j) centred at (u, v) = (i, j).
Mask pixel (i, j) is set when the model covers that pixel's centre. Contours are traced at the 0.5 level
between pixel centres, so a filled pixel range i0..i1 has its outline at u = i0 - 0.5 and i1 + 0.5: the
outline of the true silhouette to within half a pixel.
"""

from __future__ import annotations

import base64

from .camera import CameraError, PinholeCamera
from .render import encode_png, rasterize

OUTPUTS = ("mask", "contours", "both")
MAX_CAMERAS = 32
MAX_SIZE = 8192


class OutlineError(ValueError):
    """The request is not usable; the message names the field."""


def parse_cameras(cameras) -> list[PinholeCamera]:
    if not isinstance(cameras, list) or not cameras:
        raise OutlineError("cameras must be a non-empty list of {K, R, t, width, height}")
    if len(cameras) > MAX_CAMERAS:
        raise OutlineError(f"at most {MAX_CAMERAS} cameras per call, got {len(cameras)}")
    out = []
    for index, data in enumerate(cameras):
        try:
            out.append(PinholeCamera.from_dict(data, max_size=MAX_SIZE))
        except CameraError as exc:
            raise OutlineError(f"cameras[{index}]: {exc}") from None
    return out


def parse_tessellation(value) -> tuple[float | None, float | None]:
    """(linear mm, angular rad) from {linear?, angular?}; None means the default."""
    if value is None:
        return None, None
    if not isinstance(value, dict) or set(value) - {"linear", "angular"}:
        raise OutlineError("tessellation must be {linear: mm, angular: radians}")
    out = []
    for key, low, high in (("linear", 1e-4, 1e4), ("angular", 1e-3, 1.0)):
        item = value.get(key)
        if item is not None and (isinstance(item, bool) or not isinstance(item, (int, float))
                                 or not low <= float(item) <= high):
            raise OutlineError(f"tessellation.{key} must be a number in [{low:g}, {high:g}]")
        out.append(None if item is None else float(item))
    return out[0], out[1]


def triangle_normals(vertices, triangles):
    """Unit normals (M, 3) of world triangles (zero for a degenerate one)."""
    import numpy as np

    a, b, c = (vertices[triangles[:, k]] for k in range(3))
    normals = np.cross(b - a, c - a)
    lengths = np.linalg.norm(normals, axis=1)
    return normals / np.where(lengths > 0, lengths, 1.0)[:, None]


def rasterize_view(vertices, triangles, camera: PinholeCamera):
    """(depth (H, W) camera z in mm, inf where empty; triangle index (H, W), -1 where empty)."""
    u, v, z = camera.project(vertices)
    # rasterize samples pixel j at j + 0.5; this convention puts pixel centres at whole numbers
    return rasterize(u + 0.5, v + 0.5, z, triangles, camera.width, camera.height, perspective=True)


def bbox(mask):
    """[xmin, ymin, xmax, ymax] of the set pixels (inclusive), None when empty."""
    import numpy as np

    cols, rows = np.flatnonzero(mask.any(axis=0)), np.flatnonzero(mask.any(axis=1))
    if not len(cols):
        return None
    return [int(cols[0]), int(rows[0]), int(cols[-1]), int(rows[-1])]


# -- contours (marching squares at 0.5 between pixel centres) ---------------------------------------------

# Cell corners (dx, dy) and edges (corner a, corner b) in doubled coordinates of the cell's top-left corner.
_CORNERS = ((0, 0), (2, 0), (2, 2), (0, 2))  # tl, tr, br, bl
_EDGES = ((0, 1), (1, 2), (2, 3), (3, 0))  # top, right, bottom, left
_MID = tuple(((_CORNERS[a][0] + _CORNERS[b][0]) // 2, (_CORNERS[a][1] + _CORNERS[b][1]) // 2) for a, b in _EDGES)


def _case_table():
    """Per case (bit k = corner k set): directed segments (edge, edge), the set side always on the right."""
    table = []
    for case in range(16):
        inside = [bool(case >> k & 1) for k in range(4)]
        crossing = [e for e, (a, b) in enumerate(_EDGES) if inside[a] != inside[b]]
        if len(crossing) == 4:  # saddle: cut each set corner off on its own (set pixels 4-connected)
            pairs = [((k + 3) % 4, k) for k in range(4) if inside[k]]
        else:
            pairs = [tuple(crossing)] if crossing else []
        segments = []
        for e0, e1 in pairs:
            p, q = _MID[e0], _MID[e1]
            corner = next(_CORNERS[k] for k in range(4) if inside[k] and k in (*_EDGES[e0], *_EDGES[e1]))
            cross = (q[0] - p[0]) * (corner[1] - p[1]) - (q[1] - p[1]) * (corner[0] - p[0])
            segments.append((e0, e1) if cross > 0 else (e1, e0))
        table.append(tuple(segments))
    return tuple(table)


_TABLE = _case_table()


def contours(mask) -> list[dict]:
    """Closed image-space polylines around the set pixels of a boolean (H, W) mask.

    Each is ``{"points": [[u, v], ...], "closed": True, "hole": bool}`` in pixel coordinates (pixel centres
    at whole numbers). Walking the points, the set pixels are on the right in the image (y down), so an outer
    outline runs clockwise on screen and a hole counter-clockwise; `hole` says which. Collinear points are
    dropped, so a straight edge is two points.
    """
    import numpy as np

    padded = np.zeros((mask.shape[0] + 2, mask.shape[1] + 2), dtype=np.uint8)
    padded[1:-1, 1:-1] = mask.astype(bool)
    cases = (padded[:-1, :-1] | padded[:-1, 1:] << 1 | padded[1:, 1:] << 2 | padded[1:, :-1] << 3)
    following = {}
    ys, xs = np.nonzero((cases != 0) & (cases != 15))
    for y, x, case in zip(ys.tolist(), xs.tolist(), cases[ys, xs].tolist()):
        for e0, e1 in _TABLE[case]:
            start = (2 * x + _MID[e0][0], 2 * y + _MID[e0][1])
            following[start] = (2 * x + _MID[e1][0], 2 * y + _MID[e1][1])
    out = []
    while following:
        first, point = following.popitem()
        loop = [first]
        while point != first:
            loop.append(point)
            point = following.pop(point)
        kept = [loop[i] for i in range(len(loop)) if _turns(loop[i - 1], loop[i], loop[(i + 1) % len(loop)])]
        area2 = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(kept, kept[1:] + kept[:1]))
        # doubled coordinates of the padded grid -> pixel coordinates (pixel centres at whole numbers)
        out.append({"points": [[(px - 2) / 2.0, (py - 2) / 2.0] for px, py in kept], "closed": True,
                    "hole": bool(area2 < 0)})
    out.sort(key=lambda c: (c["hole"], -len(c["points"])))
    return out


def _turns(a, b, c) -> bool:
    return (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]) != 0


# -- encodings ------------------------------------------------------------------------------------------


def mask_png(mask) -> bytes:
    """The mask as an 8-bit greyscale PNG: 255 where the model is, 0 elsewhere."""
    import numpy as np

    return encode_png(np.where(mask, 255, 0).astype(np.uint8))


def float_block(array) -> dict:
    """A float array as {encoding: float32le, shape, data: base64} (row-major; NaN where empty)."""
    import numpy as np

    data = np.ascontiguousarray(array, dtype="<f4")
    return {"encoding": "float32le", "shape": list(data.shape), "data": base64.b64encode(data.tobytes()).decode()}


def render_views(vertices, triangles, cameras, *, output: str = "both", depth: bool = False,
                 normals: bool = False, write=None) -> list[dict]:
    """One result per camera for world triangles (vertices (N, 3) mm, triangles (M, 3) int).

    `write(index, kind, payload)` -> path, when given, stores the mask PNG bytes / depth / normals arrays in
    files and the result names the path instead of carrying the data.
    """
    import numpy as np

    vertices = np.asarray(vertices, dtype=float).reshape(-1, 3)
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    world_normals = triangle_normals(vertices, triangles) if normals and len(triangles) else None
    centroids = vertices[triangles].mean(axis=1) if normals and len(triangles) else None
    results = []
    for index, camera in enumerate(cameras):
        zbuffer, seen = rasterize_view(vertices, triangles, camera)
        mask = seen >= 0
        box = bbox(mask)
        item = {"camera": index, "width": camera.width, "height": camera.height, "area_px": int(mask.sum()),
                "bbox_px": box}
        if output in ("mask", "both"):
            png = mask_png(mask)
            item["mask"] = ({"format": "png", "path": write(index, "mask", png)} if write else
                            {"format": "png", "encoding": "base64", "data": base64.b64encode(png).decode()})
        if output in ("contours", "both"):
            item["contours"] = contours(mask)
        if depth:
            values = np.where(mask, zbuffer, np.nan)
            item["depth"] = ({"format": "npy", "unit": "mm", "path": write(index, "depth", values)} if write
                             else {"unit": "mm", **float_block(values)})
        if normals:
            image = np.full((camera.height, camera.width, 3), np.nan)
            if world_normals is not None:
                rot = np.array(camera.R)
                frame = world_normals @ rot.T  # camera frame: x right, y down, z forward
                ray = camera.to_camera_frame(centroids)
                frame = np.where(((frame * ray).sum(axis=1) > 0)[:, None], -frame, frame)  # toward the camera
                image[mask] = frame[seen[mask]]
            item["normals"] = ({"format": "npy", "frame": "camera", "path": write(index, "normals", image)}
                               if write else {"frame": "camera", **float_block(image)})
        results.append(item)
    return results
