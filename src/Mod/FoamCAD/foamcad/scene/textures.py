# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica
# Ported from ShowRoom (SceneFX/textures.py, dtpanels/models.py), LGPL-2.1-or-later; modified for FoamCAD: the
# texture is part of CAD.APPEARANCE.SET (validated here, written only by the facade), the gallery is generated
# (PLAN-028 PI: ``texture_gen``, fixed seeds, shipped as PNG maps built at build time; no photos) and the box
# projection maths is pure so it is unit-tested.
"""Textures on shape objects (PLAN-028 A4): the App half.

A textured object carries the properties of ``model.TEXTURE_FIELDS``: ``TextureImage`` (the picture, embedded in
the document), ``TextureScale`` (the size of one tile, mm), ``TextureRotation`` and the hidden ``TextureSource``
(the gallery name or the file name the picture came from). The picture is laid on the object with a *box
projection*: every triangle takes the image from the axis it faces most, at real size, so nothing needs
unwrapping and nothing stretches; round shapes show a seam where the projection changes side.

Pure Python: the gallery pictures (``gallery_png``; colour, normal and roughness maps) are the PNGs the build
generates with ``texture_gen``, or drawn by it here when none ships;
``box_projection`` gives the texture coordinates the GUI's textured copy of the faces uses
(``Gui/scene_fx/texture_view.py``). Never imports Gui.
"""

from __future__ import annotations

import math
import os
import tempfile
import threading

from . import model as m

#: CAD.APPEARANCE.SET keys of the texture
KEY_TEXTURE, KEY_SCALE, KEY_ROTATION, KEY_FIT, KEY_DEFAULT_LOOK = (
    "texture", "texture_scale", "texture_rotation", "texture_fit", "default_look")
TEXTURE_KEYS = (KEY_TEXTURE, KEY_SCALE, KEY_ROTATION, KEY_FIT, KEY_DEFAULT_LOOK)
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp")
#: side of a gallery picture, pixels (tileable; PLAN-028 PI: the shipped maps' size)
GALLERY_PIXELS = 1024
#: BUG-4059: the GUI starts `warm_gallery` this long after start-up, once the first-use imports are done
WARM_AFTER_MS = 7000
#: tile size when the object gives none (empty shape)
FALLBACK_SCALE = 50.0
_OUTPUT_NO_RECOMPUTE = 8 | 16  # App::Prop_Output | Prop_NoRecompute: a texture never recomputes the body
_HIDDEN = 2  # editor mode: not shown in the property editor
#: the FileIncluded copy may be renamed by the document; the gallery file name says which picture it is
_GALLERY_PREFIX = "foamcad-texture-"
GALLERY_PREFIX = _GALLERY_PREFIX


class TextureError(ValueError):
    """A texture request refused with the reason (INVALID_INPUT)."""

    error_code = "INVALID_INPUT"


# --------------------------------------------------------------------------------------------- the request

def gallery_name(text) -> str | None:
    """The gallery picture `text` names ('wood', 'Brushed metal', 'carbon_fibre' ...), or None."""
    key = str(text).strip().lower().replace("_", " ").replace("-", " ")
    key = key.replace("fiber", "fibre")
    for name in m.TEXTURE_GALLERY:
        if name.lower() == key:
            return name
    return None


def _length(value, key) -> float:
    if hasattr(value, "unit") and hasattr(value, "value"):
        from ..cad import units  # noqa: PLC0415

        value = units.to_mm(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise TextureError(f"{key} must be a length (mm), not {value!r}")
    if float(value) <= 0:
        raise TextureError(f"{key} must be above 0 mm")
    return float(value)


def _angle(value, key) -> float:
    if hasattr(value, "unit") and hasattr(value, "value"):
        from ..cad import units  # noqa: PLC0415

        value = units.to_deg(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise TextureError(f"{key} must be an angle (deg), not {value!r}")
    return float(value) % 360.0


def parse_request(params: dict) -> dict | None:
    """The texture part of CAD.APPEARANCE.SET params, checked: None when no texture key is given.

    {"texture": None | "none" | gallery name | image path, "scale": mm | None, "rotation": deg | None,
    "fit": bool, "default_look": bool}. ``texture`` None leaves the picture as it is (a tile size or rotation
    alone changes the texture the objects have)."""
    if all(params.get(key) is None for key in TEXTURE_KEYS):
        return None
    out = {"texture": None, "scale": None, "rotation": None, "fit": False, "default_look": False}
    for key, name in ((KEY_FIT, "fit"), (KEY_DEFAULT_LOOK, "default_look")):
        value = params.get(key)
        if value is not None:
            if not isinstance(value, bool):
                raise TextureError(f"{key} must be true or false")
            out[name] = value
    texture = params.get(KEY_TEXTURE)
    if texture is not None:
        if not isinstance(texture, str) or not texture.strip():
            raise TextureError(f"{KEY_TEXTURE} must be 'none', a gallery name ({', '.join(m.TEXTURE_GALLERY)}) "
                               "or the path of an image file")
        text = texture.strip()
        if text.lower() == m.TEXTURE_NONE.lower():
            out["texture"] = m.TEXTURE_NONE
        elif gallery_name(text) is not None:
            out["texture"] = gallery_name(text)
        else:
            out["texture"] = check_image(text)
    if params.get(KEY_SCALE) is not None:
        out["scale"] = _length(params[KEY_SCALE], KEY_SCALE)
    if params.get(KEY_ROTATION) is not None:
        out["rotation"] = _angle(params[KEY_ROTATION], KEY_ROTATION)
    if out["default_look"] and out["texture"] not in (None, m.TEXTURE_NONE):
        raise TextureError(f"{KEY_DEFAULT_LOOK} takes the texture away; it cannot be given with a texture")
    if out["fit"] and out["scale"] is not None:
        raise TextureError(f"{KEY_FIT} sizes the tile from the object; give it or {KEY_SCALE}, not both")
    return out


def check_image(path: str) -> str:
    """`path` if it is an image file FoamCAD can lay on a body, else TextureError with the reason."""
    if not os.path.isabs(path):
        raise TextureError(f"texture {path!r} is neither a gallery name ({', '.join(m.TEXTURE_GALLERY)}) nor "
                           "the full path of an image file")
    if os.path.splitext(path)[1].lower() not in IMAGE_SUFFIXES:
        raise TextureError(f"texture {path!r} is not an image ({', '.join(IMAGE_SUFFIXES)})")
    if not os.path.isfile(path):
        raise TextureError(f"texture image {path!r} does not exist")
    return path


# ------------------------------------------------------------------------------------------ on the object

def has_texture(obj) -> bool:
    props = getattr(obj, "PropertiesList", None) or ()
    return m.TEXTURE_IMAGE in props and bool(getattr(obj, m.TEXTURE_IMAGE, ""))


def _number(value) -> float:
    return float(getattr(value, "Value", value) or 0.0)


def texture_of(obj) -> dict:
    """{"texture": gallery name / file name / "None", "scale": mm, "rotation": deg} of `obj`."""
    if not has_texture(obj):
        return {"texture": m.TEXTURE_NONE, "scale": None, "rotation": None}
    return {"texture": source_name(obj), "scale": _number(getattr(obj, m.TEXTURE_SCALE, 0.0)),
            "rotation": _number(getattr(obj, m.TEXTURE_ROTATION, 0.0))}


def source_name(obj) -> str:
    """The gallery name of the texture of `obj`, or the file name of the user's image."""
    source = str(getattr(obj, m.TEXTURE_SOURCE, "") or "")
    if source.startswith(_GALLERY_PREFIX):
        named = gallery_name(source[len(_GALLERY_PREFIX):].rsplit(".", 1)[0])
        if named:
            return named
    return source or os.path.basename(str(getattr(obj, m.TEXTURE_IMAGE, "") or ""))


def nice(value: float) -> float:
    """`value` rounded to one significant figure (ShowRoom's tidy tile size)."""
    if value <= 0 or not math.isfinite(value):
        return FALLBACK_SCALE
    return float("%.1g" % value)


def default_scale(obj, preferred: float = 0.0) -> float:
    """The tile size of a new texture: the preference when above 0, else half the object's diagonal, rounded."""
    if preferred and preferred > 0:
        return float(preferred)
    try:
        size = float(obj.Shape.BoundBox.DiagonalLength) / 2.0
    except Exception:  # noqa: BLE001 - an object without a usable shape
        size = 0.0
    if size <= 0 or size > 1e6:
        return FALLBACK_SCALE
    return nice(size)


def _add(obj, name, doc, attributes=_OUTPUT_NO_RECOMPUTE):
    if name in (getattr(obj, "PropertiesList", None) or ()):
        return
    obj.addProperty(m.TEXTURE_PROPERTY_TYPES[name], name, "FoamCAD Texture", doc, attributes)


def apply_texture(obj, image_path: str, source: str, scale: float, rotation: float = 0.0) -> None:
    """Give `obj` the texture `image_path` (copied into the document) at `scale` mm a tile, rotated `rotation`."""
    _add(obj, m.TEXTURE_IMAGE, "Image laid on the object in the 3D view (kept inside the document)")
    _add(obj, m.TEXTURE_SCALE, "Size of one repetition of the image")
    _add(obj, m.TEXTURE_ROTATION, "Rotation of the image on the faces")
    _add(obj, m.TEXTURE_SOURCE, "Gallery name or file the texture was made from")
    try:
        obj.setEditorMode(m.TEXTURE_SOURCE, _HIDDEN)
    except Exception:  # noqa: BLE001 - cosmetic only
        pass
    setattr(obj, m.TEXTURE_IMAGE, image_path)
    setattr(obj, m.TEXTURE_SOURCE, source)
    setattr(obj, m.TEXTURE_SCALE, float(scale))
    setattr(obj, m.TEXTURE_ROTATION, float(rotation))


def set_tile(obj, scale: float | None = None, rotation: float | None = None) -> None:
    if scale is not None:
        setattr(obj, m.TEXTURE_SCALE, float(scale))
    if rotation is not None:
        setattr(obj, m.TEXTURE_ROTATION, float(rotation))


def remove_texture(obj) -> bool:
    """Take the texture properties off `obj` (undone with the command); True if it had any."""
    props = list(getattr(obj, "PropertiesList", None) or ())
    found = [name for name in m.TEXTURE_FIELDS if name in props]
    for name in found:
        obj.removeProperty(name)
    return bool(found)


def snapshot(obj) -> tuple:
    if m.TEXTURE_IMAGE not in (getattr(obj, "PropertiesList", None) or ()):
        return ()
    return (source_name(obj), round(_number(getattr(obj, m.TEXTURE_SCALE, 0.0)), 9),
            round(_number(getattr(obj, m.TEXTURE_ROTATION, 0.0)), 9))


def apply_request(obj, request: dict, image_for, preferred_scale: float = 0.0) -> None:
    """Carry out a `parse_request` answer on one body. `image_for(texture)` -> (image path, source name)."""
    texture = request["texture"]
    if request["default_look"] or texture == m.TEXTURE_NONE:
        remove_texture(obj)
        return
    if texture is None:  # a tile size or rotation alone changes the texture the object has
        if not has_texture(obj):
            raise TextureError(f"{getattr(obj, 'Label', obj.Name)} has no texture: give {KEY_TEXTURE} first")
        set_tile(obj, default_scale(obj) if request["fit"] else request["scale"], request["rotation"])
        return
    previous = texture_of(obj)
    if request["fit"]:
        scale = default_scale(obj)
    else:
        scale = request["scale"] or previous["scale"] or default_scale(obj, preferred_scale)
    rotation = request["rotation"] if request["rotation"] is not None else (previous["rotation"] or 0.0)
    path, source = image_for(texture)
    apply_texture(obj, path, source, scale, rotation)


def image_for(texture: str, folder: str | None = None) -> tuple[str, str]:
    """(path of the picture to embed, TextureSource) for a gallery name or an image path."""
    if gallery_name(texture):
        return write_gallery(texture, folder), _GALLERY_PREFIX + _slug(gallery_name(texture)) + ".png"
    return texture, os.path.basename(texture)


# ----------------------------------------------------------------------------------- the box projection

def box_projection(points, index, normals=None, max_triangles=400000, pause=None, every=256):
    """Unshared triangles of a face set with box-projected texture coordinates in mm.

    `points` [(x, y, z)], `index` the coordinate index of the face set (polygons ended by -1; a polygon with more
    than three corners contributes its first triangle, as the view providers send triangles only), `normals`
    per-vertex normals (or None: the triangle's own). Returns (points, normals, uv, triangle count).

    `pause()` is called after every `every` triangles: a worker thread passes one that lets the GIL go, so the GUI
    thread, which takes the GIL many times in one event-loop turn, does not wait up to the 5 ms switch interval
    each time (PLAN-028 lane R: a 366 ms GUI block while texturing the pavilion)."""
    vectors = list(normals) if normals is not None and len(normals) == len(points) else None
    out_points, out_normals, out_uv = [], [], []
    count, i, n = 0, 0, len(index)
    while i + 2 < n:
        a, b, c = index[i], index[i + 1], index[i + 2]
        if a < 0 or b < 0 or c < 0:
            i += 1
            continue
        i += 3
        while i < n and index[i] >= 0:  # a polygon with more corners: skip the rest
            i += 1
        i += 1  # the -1 that ends the face
        pa, pb, pc = points[a], points[b], points[c]
        ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
        vx, vy, vz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        ax, ay, az = abs(nx), abs(ny), abs(nz)
        if vectors is not None:  # the side from the surface normal: steadier than the triangle's on curved faces
            sx, sy, sz = vectors[a]
            if sx * nx + sy * ny + sz * nz < 0:
                nx, ny, nz = -nx, -ny, -nz
        for corner in (a, b, c):
            x, y, z = points[corner]
            if ax >= ay and ax >= az:
                uv = (y if nx >= 0 else -y, z)
            elif ay >= az:
                uv = (-x if ny >= 0 else x, z)
            else:
                uv = (x if nz >= 0 else -x, y)
            out_points.append((x, y, z))
            out_uv.append(uv)
            if vectors is not None:
                out_normals.append(tuple(vectors[corner]))
        if vectors is None:
            length = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            out_normals += [(nx / length, ny / length, nz / length)] * 3
        count += 1
        if count >= max_triangles:
            break
        if pause is not None and count % every == 0:
            pause()
    return out_points, out_normals, out_uv, count


# ------------------------------------------------------------------------------- the procedural gallery

def _slug(name: str) -> str:
    return name.lower().replace(" ", "-")


def shipped_folder() -> str:
    """The folder of the generated gallery maps the build ships (``Resources/textures`` beside the module)."""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                        "Resources", "textures")


def shipped_map(name: str, kind: str = "color") -> str | None:
    """Path of the shipped `kind` map ("color", "normal", "roughness") of gallery picture `name`, or None."""
    from . import texture_gen  # noqa: PLC0415 - numpy only when a picture is wanted

    picture = gallery_name(name)
    if picture is None:
        return None
    path = os.path.join(shipped_folder(), texture_gen.map_files(picture)[kind])
    return path if os.path.isfile(path) else None


_GALLERY_CACHE: dict = {}
#: BUG-4059: (picture, size) -> Event of a draw in progress, so a second caller waits for it instead of drawing too
_DRAWING: dict = {}
_GALLERY_LOCK = threading.Lock()
_FILE_LOCK = threading.Lock()
_WARM: list = []  # the gallery warm thread, once started


def gallery_png(name: str, size: int = GALLERY_PIXELS) -> bytes:
    """The gallery picture `name` as PNG bytes: tileable, drawn from fixed seeds (the same bytes every time).

    Drawn once per process; a caller that asks while another thread draws it (``warm_gallery``) waits for that."""
    picture = gallery_name(name)
    if picture is None:
        raise TextureError(f"no gallery picture {name!r}; the gallery has {', '.join(m.TEXTURE_GALLERY)}")
    key = (picture, size)
    while True:
        with _GALLERY_LOCK:
            if key in _GALLERY_CACHE:
                return _GALLERY_CACHE[key]
            drawing, mine = _DRAWING.get(key), False
            if drawing is None:
                drawing, mine = _DRAWING.setdefault(key, threading.Event()), True
        if not mine:
            drawing.wait()  # then the cache has it, or that draw failed and this caller draws it
            continue
        try:
            data = _draw(picture, size)
            with _GALLERY_LOCK:
                _GALLERY_CACHE[key] = data
            return data
        finally:
            with _GALLERY_LOCK:
                _DRAWING.pop(key, None)
            drawing.set()


def warm_gallery(folder: str | None = None) -> threading.Thread:
    """BUG-4059: draw and write every gallery picture on a worker thread (once per process); the thread.

    The GUI starts it after start-up, so CAD.APPEARANCE.SET -- from the Appearance form, a command or MCP -- finds
    the picture drawn instead of drawing it on the GUI thread (about 340 ms each on first use). The worker lets the
    GIL go after every row (`_draw`). A picture that fails here is drawn, and its error raised, by the real call."""
    with _GALLERY_LOCK:
        if _WARM and (_WARM[0].is_alive() or not _WARM[0].failed):
            return _WARM[0]

        def run():
            for name in m.TEXTURE_GALLERY:
                try:
                    write_gallery(name, folder)
                except Exception:  # noqa: BLE001 - the real call draws it again and reports
                    thread.failed = True

        thread = threading.Thread(target=run, name="foamcad-texture-gallery", daemon=True)
        thread.failed = False
        _WARM[:] = [thread]
    thread.start()
    return thread


def _draw(picture: str, size: int) -> bytes:
    """PLAN-028 PI: the shipped colour map when it has `size` pixels (generated at build time), else drawn here by
    ``texture_gen`` from the same fixed seeds."""
    from . import texture_gen  # noqa: PLC0415

    if size == texture_gen.SHIPPED_PIXELS:
        path = shipped_map(picture)
        if path is not None:
            with open(path, "rb") as handle:
                return handle.read()
    return texture_gen.png(texture_gen.maps(picture, size)["color"])


def gallery_roughness(name: str) -> float:
    """PLAN-028 PI: the mean of gallery picture `name`'s roughness map, 0 (mirror) .. 1 (matt)."""
    from . import texture_gen  # noqa: PLC0415

    return texture_gen.ROUGHNESS[gallery_name(name)]


def write_gallery(name: str, folder: str | None = None) -> str:
    """Write the gallery picture `name` to `folder` (a temporary folder by default); its path."""
    picture = gallery_name(name)
    if picture is None:
        raise TextureError(f"no gallery picture {name!r}")
    folder = folder or os.path.join(tempfile.gettempdir(), "foamcad-textures")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, _GALLERY_PREFIX + _slug(picture) + ".png")
    data = gallery_png(picture)
    with _FILE_LOCK:  # the warm thread and a caller never write one file at once (BUG-4059)
        try:
            with open(path, "rb") as handle:
                if handle.read() == data:
                    return path
        except OSError:
            pass
        with open(path, "wb") as handle:
            handle.write(data)
    return path


# ----------------------------------------------------------------------------- PLAN-028 PC: your texture folder
#: The Scene preference naming the folder whose pictures join the texture gallery (TX19, upstream UserTextureDir).
USER_FOLDER_KEY = "UserTextureDir"


def image_label(file_name: str) -> str:
    """'oak_floor-darkWalnut.jpg' -> 'oak floor dark Walnut': the tile label of a picture (as upstream)."""
    stem = os.path.splitext(os.path.basename(file_name))[0].replace("_", " ").replace("-", " ")
    return "".join(" " + ch if ch.isupper() and i and stem[i - 1].islower() else ch for i, ch in enumerate(stem))


def user_images(folder: str | None) -> list[tuple[str, str]]:
    """(path, label) of every picture in `folder`, by file name; [] for no folder or one that cannot be read."""
    if not folder:
        return []
    try:
        names = sorted(n for n in os.listdir(folder) if n.lower().endswith(IMAGE_SUFFIXES))
    except OSError:
        return []
    return [(os.path.join(folder, n), image_label(n)) for n in names if os.path.isfile(os.path.join(folder, n))]


def texture_choices(start_name: str, user: list[tuple[str, str]]) -> tuple[list[str], dict, str]:
    """The Appearance texture choices: None, the gallery, the user's pictures, then the body's own picture when
    it is none of them. Returns (names, {user label: path}, the name the body starts on).

    A user label that repeats an earlier name gets ' (2)', ' (3)' ...; a body textured from a user picture
    starts on that picture's label (its TextureSource is the file name)."""
    names = [m.TEXTURE_NONE, *m.TEXTURE_GALLERY]
    paths = {}
    start = start_name
    for path, label in user:
        unique, n = label, 2
        while unique in names:
            unique, n = "%s (%d)" % (label, n), n + 1
        names.append(unique)
        paths[unique] = path
        if start_name == os.path.basename(path) and start == start_name and start_name not in names[:-1]:
            start = unique
    if start not in names:
        names.append(start)
    return names, paths, start
