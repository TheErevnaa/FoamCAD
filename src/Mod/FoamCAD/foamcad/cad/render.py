# SPDX-License-Identifier: LGPL-2.1-or-later
"""A small headless renderer: triangles + an exact `camera.Camera` -> a PNG, with no GUI and no OpenGL.

Pure Python plus numpy. It exists so a capture from an exact camera (``view_capture`` with a ``camera``) works
without the FoamCAD window: the document's shapes are tessellated by the caller and drawn here with a z-buffer,
flat Lambert shading from a light at the eye, and an optional scale bar. Because both this renderer and the
GUI take the same `Camera`, the picture and the model-to-pixel scale agree.
"""

from __future__ import annotations

import math
import struct
import zlib

from .camera import Camera, scale_bar as _scale_bar

BACKGROUND = (245, 245, 245)
DEFAULT_COLOR = (170, 180, 195)
AMBIENT = 0.28

# 5x7 glyphs for the scale-bar label.
_FONT = {
    "0": "01110 10001 10011 10101 11001 10001 01110", "1": "00100 01100 00100 00100 00100 00100 01110",
    "2": "01110 10001 00001 00010 00100 01000 11111", "3": "11110 00001 00001 01110 00001 00001 11110",
    "4": "00010 00110 01010 10010 11111 00010 00010", "5": "11111 10000 11110 00001 00001 10001 01110",
    "6": "00110 01000 10000 11110 10001 10001 01110", "7": "11111 00001 00010 00100 01000 01000 01000",
    "8": "01110 10001 10001 01110 10001 10001 01110", "9": "01110 10001 10001 01111 00001 00010 01100",
    ".": "00000 00000 00000 00000 00000 01100 01100", " ": "00000 00000 00000 00000 00000 00000 00000",
    "m": "00000 00000 11010 10101 10101 10101 10101", "c": "00000 00000 01110 10000 10000 10001 01110",
    "k": "10000 10000 10010 10100 11000 10100 10010", "i": "00100 00000 01100 00100 00100 00100 01110",
    "n": "00000 00000 10110 11001 10001 10001 10001",
}


def encode_png(pixels) -> bytes:
    """A PNG from an (H, W, 3) uint8 RGB array, or an (H, W) uint8 array as 8-bit greyscale."""
    import numpy as np

    array = np.ascontiguousarray(pixels, dtype=np.uint8)
    height, width = array.shape[:2]
    colour_type = 0 if array.ndim == 2 else 2
    raw = b"".join(b"\x00" + array[row].tobytes() for row in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, colour_type, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def rasterize(sx, sy, depth, triangles, width: int, height: int, *, perspective: bool = True,
              depth_buffer=None, index_buffer=None, index_offset: int = 0):
    """Z-buffer triangles that are already in screen space; returns (depth_buffer, index_buffer).

    `sx`, `sy` are per-vertex pixel coordinates with pixel (i, j) covering [i, i+1) x [j, j+1) (sampled at its
    centre i + 0.5), `depth` the per-vertex distance in front of the eye (> 0; nearer wins). A triangle with a
    vertex at depth <= 0 is skipped. Perspective depth is interpolated linearly in 1/depth, orthographic depth
    linearly. `index_buffer` holds, per pixel, `index_offset` + the index of the triangle seen there (-1: none);
    pass both buffers back in to draw several meshes into one picture.
    """
    import numpy as np

    if depth_buffer is None:
        depth_buffer = np.full((height, width), np.inf)
    if index_buffer is None:
        index_buffer = np.full((height, width), -1, dtype=np.int64)
    tris = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    if not len(tris):
        return depth_buffer, index_buffer
    sx, sy, depth = (np.asarray(a, dtype=float) for a in (sx, sy, depth))
    tx, ty, td = sx[tris], sy[tris], depth[tris]
    with np.errstate(invalid="ignore"):
        xmin = np.maximum(np.floor(tx.min(axis=1)), 0)
        xmax = np.minimum(np.ceil(tx.max(axis=1)), width - 1)
        ymin = np.maximum(np.floor(ty.min(axis=1)), 0)
        ymax = np.minimum(np.ceil(ty.max(axis=1)), height - 1)
        area = (tx[:, 1] - tx[:, 0]) * (ty[:, 2] - ty[:, 0]) - (tx[:, 2] - tx[:, 0]) * (ty[:, 1] - ty[:, 0])
        keep = ((td > 1e-9).all(axis=1) & np.isfinite(tx).all(axis=1) & np.isfinite(ty).all(axis=1)
                & (xmin <= xmax) & (ymin <= ymax) & (np.abs(area) >= 1e-12))
    # Scanline fill, vectorised over every (triangle, pixel row) and then every covered pixel, so the cost follows
    # the pixels drawn rather than a Python loop over triangles. A pixel is covered when its centre is inside
    # the triangle or on its edge.
    flat_depth, flat_index = depth_buffer.reshape(-1), index_buffer.reshape(-1)
    ids = np.flatnonzero(keep)
    first_row = np.maximum(np.ceil(ty[ids].min(axis=1) - 0.5 - 1e-9), 0).astype(np.int64)
    last_row = np.minimum(np.floor(ty[ids].max(axis=1) - 0.5 + 1e-9), height - 1).astype(np.int64)
    rows_per = np.maximum(last_row - first_row + 1, 0)
    bounds = np.searchsorted(np.cumsum(rows_per), np.arange(0, int(rows_per.sum()) + 1, 400_000)[1:], side="right")
    for part in np.split(np.arange(len(ids)), bounds):
        if not len(part):
            continue
        tri = np.repeat(ids[part], rows_per[part])
        if not len(tri):
            continue
        starts = np.cumsum(rows_per[part]) - rows_per[part]
        row = np.repeat(first_row[part], rows_per[part]) + (np.arange(len(tri)) - np.repeat(starts, rows_per[part]))
        cy = row + 0.5
        left, right = np.full(len(tri), np.inf), np.full(len(tri), -np.inf)
        for a, b in ((0, 1), (1, 2), (2, 0)):
            xa, ya, xb, yb = tx[tri, a], ty[tri, a], tx[tri, b], ty[tri, b]
            spans = (np.minimum(ya, yb) <= cy + 1e-9) & (cy - 1e-9 <= np.maximum(ya, yb)) & (ya != yb)
            with np.errstate(divide="ignore", invalid="ignore"):
                x = np.where(spans, xa + (cy - ya) * (xb - xa) / np.where(ya != yb, yb - ya, 1.0), np.nan)
            left = np.where(spans, np.minimum(left, x), left)
            right = np.where(spans, np.maximum(right, x), right)
        first_col = np.maximum(np.ceil(left - 0.5 - 1e-9), 0)
        last_col = np.minimum(np.floor(right - 0.5 + 1e-9), width - 1)
        cols_per = np.where(np.isfinite(left) & np.isfinite(right), np.maximum(last_col - first_col + 1, 0), 0)
        cols_per = cols_per.astype(np.int64)
        pix_tri = np.repeat(tri, cols_per)
        if not len(pix_tri):
            continue
        col_starts = np.cumsum(cols_per) - cols_per
        col = (np.repeat(first_col.astype(np.int64), cols_per)
               + (np.arange(len(pix_tri)) - np.repeat(col_starts, cols_per)))
        pix_row = np.repeat(row, cols_per)
        px, py = col + 0.5, pix_row + 0.5
        x0, x1, x2 = tx[pix_tri, 0], tx[pix_tri, 1], tx[pix_tri, 2]
        y0, y1, y2 = ty[pix_tri, 0], ty[pix_tri, 1], ty[pix_tri, 2]
        a = area[pix_tri]
        w0 = np.clip(((x1 - px) * (y2 - py) - (x2 - px) * (y1 - py)) / a, 0.0, 1.0)
        w1 = np.clip(((x2 - px) * (y0 - py) - (x0 - px) * (y2 - py)) / a, 0.0, 1.0)
        w2 = np.clip(1.0 - w0 - w1, 0.0, 1.0)
        d0, d1, d2 = td[pix_tri, 0], td[pix_tri, 1], td[pix_tri, 2]
        z = 1.0 / (w0 / d0 + w1 / d1 + w2 / d2) if perspective else w0 * d0 + w1 * d1 + w2 * d2
        pixel = pix_row * width + col
        np.minimum.at(flat_depth, pixel, z)
        won = z <= flat_depth[pixel]
        flat_index[pixel[won]] = index_offset + pix_tri[won]
    return depth_buffer, index_buffer


def _project(verts, camera: Camera):
    """(sx, sy, depth) of world points (N, 3) for `camera`, as `rasterize` takes them."""
    import math

    import numpy as np

    right, up, back = camera.basis()
    cam = (np.asarray(verts, dtype=float) - np.array(camera.eye)) @ np.array([right, up, back]).T
    depth = -cam[:, 2]  # x right, y up, z back
    if camera.projection == "orthographic":
        per_mm = camera.height / camera.ortho_height
        return camera.width / 2.0 + cam[:, 0] * per_mm, camera.height / 2.0 - cam[:, 1] * per_mm, depth
    focal = camera.height / (2.0 * math.tan(math.radians(camera.fov) / 2.0))
    safe = np.where(depth > 1e-9, depth, np.nan)
    return camera.width / 2.0 + focal * cam[:, 0] / safe, camera.height / 2.0 - focal * cam[:, 1] / safe, depth


def _unproject(camera: Camera, rows, cols, depth):
    """World points (N, 3) of pixel centres (rows, cols) at view depths `depth`: the inverse of `_project`."""
    import math

    import numpy as np

    right, up, back = (np.array(v) for v in camera.basis())
    px, py = cols + 0.5 - camera.width / 2.0, camera.height / 2.0 - (rows + 0.5)
    if camera.projection == "orthographic":
        x, y = px * camera.ortho_height / camera.height, py * camera.ortho_height / camera.height
    else:
        focal = camera.height / (2.0 * math.tan(math.radians(camera.fov) / 2.0))
        x, y = px * depth / focal, py * depth / focal
    return np.array(camera.eye) + x[:, None] * right + y[:, None] * up - depth[:, None] * back


def _box(meshes):
    import numpy as np

    points = np.concatenate([np.asarray(m[0], dtype=float) for m in meshes if len(m[1])])
    return points.min(axis=0), points.max(axis=0)


class _ShadowMap:
    """Depth of every mesh seen from a light (directional: orthographic over the meshes' box; spot: a perspective
    cone from its location); `shadowed(points, slope)` says which points something nearer the light hides."""

    def __init__(self, meshes, direction, size: int, location=None, cutoff_deg: float = 45.0):
        import numpy as np

        low, high = _box(meshes)
        centre, diagonal = (low + high) / 2.0, max(float(np.linalg.norm(high - low)), 1e-6)
        direction = np.asarray(direction, dtype=float) / max(float(np.linalg.norm(direction)), 1e-12)
        up = (0.0, 0.0, 1.0) if abs(direction[2]) < 0.9 else (0.0, 1.0, 0.0)
        if location is None:
            self.camera = Camera(eye=tuple(centre - direction * diagonal), target=tuple(centre), up=up,
                                 projection="orthographic", ortho_height=diagonal * 1.02, width=size, height=size)
            self.texel = diagonal * 1.02 / size
        else:
            fov = min(max(2.0 * cutoff_deg, 1.0), 170.0)
            self.camera = Camera(eye=tuple(float(c) for c in location),
                                 target=tuple(np.asarray(location, dtype=float) + direction), up=up, fov=fov,
                                 width=size, height=size)
            self.texel = 2.0 * math.tan(math.radians(fov) / 2.0) / size  # per mm of depth
        self.depth = np.full((size, size), np.inf)
        for verts, tris, *_rest in meshes:
            if len(tris):
                sx, sy, depth = _project(verts, self.camera)
                self.depth, _index = rasterize(sx, sy, depth, tris, size, size, perspective=location is not None,
                                               depth_buffer=self.depth)

    def shadowed(self, points, slope=None):
        import numpy as np

        sx, sy, depth = _project(points, self.camera)
        size = self.camera.width
        with np.errstate(invalid="ignore"):
            ok = np.isfinite(sx) & np.isfinite(sy) & (depth > 0) & (sx >= 0) & (sx < size) & (sy >= 0) & (sy < size)
        col = np.where(ok, np.floor(np.nan_to_num(sx)), 0).astype(np.int64).clip(0, size - 1)
        row = np.where(ok, np.floor(np.nan_to_num(sy)), 0).astype(np.int64).clip(0, size - 1)
        texel = self.texel if self.camera.projection == "orthographic" else self.texel * np.maximum(depth, 0.0)
        bias = texel * (1.5 + (np.minimum(slope, 6.0) if slope is not None else 0.0))
        return ok & (depth > self.depth[row, col] + bias)


def _lit_pixels(camera: Camera, depth_buffer, index_buffer, normals, bases, shine, facing, meshes, scene):
    """(rows, cols, RGB floats) of the pixels `index_buffer` shows, lit by the headlight and the scene's lights."""
    import numpy as np

    rows, cols = np.nonzero(index_buffer >= 0)
    tri = index_buffer[rows, cols]
    points = _unproject(camera, rows, cols, depth_buffer[rows, cols])
    n = normals[tri]
    if camera.projection == "orthographic":
        to_eye = np.broadcast_to(np.array(camera.basis()[2]), points.shape)
    else:
        to_eye = np.array(camera.eye) - points
        to_eye = to_eye / np.maximum(np.linalg.norm(to_eye, axis=1), 1e-12)[:, None]
    shininess = shine[tri]
    exponent = 1.0 + 127.0 * shininess
    head = facing[tri]
    diffuse = np.repeat((AMBIENT + (1.0 - AMBIENT) * head)[:, None], 3, axis=1)
    specular = np.repeat((shininess * head ** exponent)[:, None], 3, axis=1)
    darkness = float(scene.get("shadow_darkness", 0.5))
    for light in scene.get("lights", ()):
        if not light.on:
            continue
        aim = np.asarray(light.direction, dtype=float)
        reach = np.ones(len(points))
        if light.kind == "Directional":
            to_light = np.broadcast_to(-aim, points.shape)
        else:
            to_light = np.asarray(light.location, dtype=float) - points
            to_light = to_light / np.maximum(np.linalg.norm(to_light, axis=1), 1e-12)[:, None]
            if light.kind == "Spot":
                along = -(to_light @ aim)
                reach = np.where(along >= math.cos(math.radians(light.cutoff_deg)),
                                 np.clip(along, 0.0, 1.0) ** (128.0 * light.drop_off), 0.0)
        ndl = np.clip(np.einsum("ij,ij->i", n, to_light), 0.0, 1.0)
        if scene.get("shadows") and light.casting:
            shadow = _ShadowMap(meshes, aim, int(scene.get("map_size", 1024)),
                                None if light.kind == "Directional" else light.location, light.cutoff_deg)
            slope = np.sqrt(np.maximum(1.0 - ndl ** 2, 0.0)) / np.maximum(ndl, 0.05)
            reach = reach * np.where(shadow.shadowed(points, slope), 1.0 - darkness, 1.0)
        tint = light.intensity * np.asarray(light.color, dtype=float)
        diffuse += (ndl * reach)[:, None] * tint
        half = to_light + to_eye
        half = half / np.maximum(np.linalg.norm(half, axis=1), 1e-12)[:, None]
        gloss = np.clip(np.einsum("ij,ij->i", n, half), 0.0, 1.0) ** exponent
        specular += (shininess * gloss * reach * (ndl > 0))[:, None] * tint
    return rows, cols, bases[tri] * diffuse + 255.0 * specular


def _catcher(image, camera: Camera, index_buffer, meshes, scene) -> None:
    """The shadow catcher: the meshes' shadow along ``scene["catcher_direction"]`` on an invisible ground at their
    lowest point darkens the background there by the shadow darkness."""
    import numpy as np

    rows, cols = np.nonzero(index_buffer < 0)
    if not len(rows):
        return
    z0 = float(_box(meshes)[0][2])
    back = np.array(camera.basis()[2])
    if camera.projection == "orthographic":
        origin = _unproject(camera, rows, cols, np.zeros(len(rows)))
        ray = np.broadcast_to(-back, origin.shape)
    else:
        origin = np.broadcast_to(np.array(camera.eye, dtype=float), (len(rows), 3))
        ray = _unproject(camera, rows, cols, np.ones(len(rows))) - origin
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (z0 - origin[:, 2]) / ray[:, 2]
    hit = np.flatnonzero(np.isfinite(t) & (t > 0))
    if not len(hit):
        return
    points = origin[hit] + t[hit][:, None] * ray[hit]
    dark = hit[_ShadowMap(meshes, scene["catcher_direction"], int(scene.get("map_size", 1024))).shadowed(points)]
    keep = 1.0 - float(scene.get("shadow_darkness", 0.5))
    image[rows[dark], cols[dark]] = (image[rows[dark], cols[dark]] * keep).astype(np.uint8)


def render(meshes, camera: Camera, *, background=BACKGROUND, bar: dict | None = None, scene: dict | None = None):
    """Render `meshes` -> (H, W, 3) uint8 image.

    `meshes` is a list of ``(vertices (N, 3), triangles (M, 3) int, color (r, g, b)[, shininess 0..1])`` in
    world mm. `bar` is a `camera.scale_bar` result to draw at the lower left. `scene` (BUG-4303) adds the
    document's display scene: ``lights`` (`scene.fx.Light`), ``shadows`` (cast by the lights whose ``casting`` is
    true, onto every mesh), ``shadow_darkness``, ``shadow_catcher`` with its ``catcher_direction``, ``map_size``.
    With no scene and no shininess the picture is the plain headlight one.
    """
    import numpy as np

    width, height = camera.width, camera.height
    image = np.empty((height, width, 3), dtype=np.uint8)
    image[:] = background
    depth_buffer, index_buffer = None, None
    right, up, back = camera.basis()
    eye = np.array(camera.eye)
    ortho = camera.projection == "orthographic"
    view_dir = -np.array(back)
    colours = []
    lit = bool(scene) or any(len(m) > 3 and m[3] for m in meshes)
    normal_list, base_list, shine_list, facing_list = [], [], [], []

    for vertices, triangles, color, *more in meshes:
        verts = np.asarray(vertices, dtype=float)
        tris = np.asarray(triangles, dtype=int)
        if not len(tris):
            continue
        sx, sy, depth = _project(verts, camera)
        base = np.array(color if color is not None else DEFAULT_COLOR, dtype=float)
        a, b, c = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]
        normals = np.cross(b - a, c - a)
        lengths = np.linalg.norm(normals, axis=1)
        lengths[lengths == 0] = 1.0
        normals = normals / lengths[:, None]
        if ortho:
            toward = np.broadcast_to(-view_dir, normals.shape)
        else:
            centre = (a + b + c) / 3.0
            toward = eye - centre
            toward = toward / np.maximum(np.linalg.norm(toward, axis=1), 1e-12)[:, None]
        signed = np.einsum("ij,ij->i", normals, toward)
        facing = np.abs(signed)
        shade = AMBIENT + (1.0 - AMBIENT) * facing
        offset = sum(len(c) for c in colours)
        colours.append(np.clip(base[None, :] * shade[:, None], 0, 255).astype(np.uint8))
        if lit:  # BUG-4303: the normal turned to the eye (two-sided, as the headlight shading), per triangle
            normal_list.append(normals * np.where(signed < 0, -1.0, 1.0)[:, None])
            base_list.append(np.repeat(base[None, :], len(tris), axis=0))
            shine_list.append(np.full(len(tris), float(more[0] or 0.0) if more else 0.0))
            facing_list.append(facing)
        depth_buffer, index_buffer = rasterize(sx, sy, depth, tris, width, height, perspective=not ortho,
                                               depth_buffer=depth_buffer, index_buffer=index_buffer,
                                               index_offset=offset)
    if index_buffer is not None:
        seen = index_buffer >= 0
        if lit:
            rows, cols, rgb = _lit_pixels(camera, depth_buffer, index_buffer, np.concatenate(normal_list),
                                          np.concatenate(base_list), np.concatenate(shine_list),
                                          np.concatenate(facing_list), meshes, scene or {})
            image[rows, cols] = np.clip(rgb, 0, 255).astype(np.uint8)
        else:
            image[seen] = np.concatenate(colours)[index_buffer[seen]]
        if scene and scene.get("shadow_catcher"):
            _catcher(image, camera, index_buffer, meshes, scene)
    if bar is not None:
        _draw_bar(image, bar)
    return image


def _draw_bar(image, bar: dict) -> None:
    """A black scale bar with end ticks and its label, lower left, 4 px thick."""
    import numpy as np

    height, width, _ = image.shape
    length = max(int(round(bar["length_px"])), 1)
    x0, y0 = 16, height - 24
    ink = np.array((20, 20, 20), dtype=np.uint8)
    image[y0:y0 + 4, x0:x0 + length] = ink
    image[y0 - 5:y0 + 9, x0:x0 + 2] = ink
    image[y0 - 5:y0 + 9, x0 + length - 2:x0 + length] = ink
    cursor, top = x0, y0 - 16
    for char in bar["label"]:
        rows = _FONT.get(char, _FONT[" "]).split()
        for r, row in enumerate(rows):
            for col, bit in enumerate(row):
                if bit == "1":
                    image[top + 2 * r:top + 2 * r + 2, cursor + 2 * col:cursor + 2 * col + 2] = ink
        cursor += 12
    return None


def render_png(meshes, camera: Camera, path: str, *, scale_bar: bool | float = False, background=BACKGROUND,
               scene: dict | None = None) -> dict:
    """Render and write a PNG; `scale_bar` True draws an automatic bar, a number a bar of that many mm; `scene` as
    `render` takes it."""
    bar = None
    if scale_bar is not False and scale_bar is not None:
        bar = _scale_bar(camera, None if scale_bar is True else float(scale_bar))
    image = render(meshes, camera, background=background, bar=bar, scene=scene)
    with open(path, "wb") as handle:
        handle.write(encode_png(image))
    return {"path": path, "width": camera.width, "height": camera.height,
            "pixels_per_mm": camera.scale_at_target, "scale_bar": bar}
