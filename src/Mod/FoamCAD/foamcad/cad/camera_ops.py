# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.CAMERA.*: exact, named cameras on the document, the photo-match solve, and a headless render.

``CAD.CAMERA.SET`` stores a named camera (eye, target, up, perspective or orthographic, fov or focal length,
ortho height or pixels-per-mm scale, image size) on the document with an optional reference photo and its
overlay opacity. ``CAD.CAMERA.GET`` reads them, ``CAD.CAMERA.DELETE`` removes one, ``CAD.CAMERA.SOLVE`` fits a
perspective camera to picked 3D points and their pixels in a photo (Match Photo Camera), and
``CAD.CAMERA.RENDER`` writes a PNG from a camera with the headless renderer (no GUI needed), optionally at a
stated pixels-per-mm scale and with a scale bar. The GUI Camera panel, Match Photo tool and ``view_capture``
use the same `camera.Camera`, so a picture from any of them agrees with the others.

The maths is in ``camera.py`` and ``render.py`` (pure, unit-tested); this module is the facade glue.
"""

from __future__ import annotations

import json
import math
import os

from ..facade.dispatch import HandlerContext
from ..facade.envelope import OperationArtifact
from . import camera as cam
from .handlers import GeometryError, _doc

STORE_KEY = "FoamCAD.Cameras"
#: Where files saved before BUG-2779 kept their named views (Save View); read as cameras, never written.
VIEWS_KEY = "FoamCAD.NamedViews"
#: A named view's draw style: the modes Std_DrawStyle (the viewer's override mode) takes.
VIEW_STYLES = ("As Is", "Point", "Wireframe", "Hidden Line", "No Shading", "Shaded", "Flat Lines")
#: The undoable carrier of the store (BUG-3070): a hidden object whose string property holds the JSON. A change
#: to it is recorded in the command's transaction, so storing, changing or deleting a camera is one undo step.
STORE_OBJECT = "FoamCADCameras"
STORE_PROPERTY = "FoamCADCameras"
CAMERA_FIELDS = ("eye", "target", "up", "projection", "fov", "focal_length", "sensor_height", "ortho_height",
                 "scale", "width", "height")
MAX_NAME = 60
#: Written into every saved store (BUG-3218): the older file's Meta named views are in it, so Meta is no longer
#: read. A tab cannot be in a camera name (``_name`` collapses whitespace), so it never meets a camera.
MERGED_KEY = "	legacy-views-merged"


# -- the store (a hidden document object, JSON; travels with the saved file and is undoable) -----------------
#
# Every named camera is here: CAD.CAMERA.SET / SOLVE, view_capture save_camera and the named views (Save View,
# view_named; BUG-2779), so each lists and applies the others. A named view's draw style and shown objects ride
# on its record as ``view``.
#
# Files saved before BUG-3070 keep their cameras in ``Document.Meta[STORE_KEY]``, and files saved before
# BUG-2779 their named views in ``Document.Meta[VIEWS_KEY]``; no transaction records Meta. Both are read from
# there while the document has no store object (a camera wins over a view of the same name); the first store
# writes them, with the change, into the object, and the object wins from then on. Meta is left as it was, so
# Undo of that first store (which removes the object) shows the file's cameras and views again.


def _parse(text) -> dict:
    try:
        raw = json.loads(text or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    store = {}
    for name, value in raw.items():
        if isinstance(value, dict) and isinstance(value.get("camera"), dict):
            store[str(name)] = {"camera": value["camera"], "photo": value.get("photo")}
            if isinstance(value.get("view"), dict):
                store[str(name)]["view"] = value["view"]
    return store


def _legacy_views(meta) -> dict:
    """The named views an older file kept in Meta, as store records (BUG-2779); unreadable ones are left out.

    A view saved with its structured camera (``exact``, BUG-902) keeps it; an older one is read from Coin's
    Inventor text at the default image size."""
    try:
        raw = json.loads(meta.get(VIEWS_KEY, "") or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    store = {}
    for name, value in raw.items():
        if not isinstance(value, dict) or not isinstance(value.get("camera"), str):
            continue
        camera = None
        if isinstance(value.get("exact"), dict):
            try:
                camera = stored_form(cam.Camera.from_dict(
                    {k: v for k, v in value["exact"].items() if k not in ("focal_length", "scale")}))
            except (cam.CameraError, TypeError, ValueError):
                camera = None
        if camera is None:
            camera = camera_from_inventor(value["camera"])
        if camera is None:
            continue
        store[str(name)] = {"camera": camera, "photo": None}
        view = {}
        if value.get("style") in VIEW_STYLES:
            view["style"] = value["style"]
        if isinstance(value.get("hidden"), list):
            view["hidden"] = sorted(str(n) for n in value["hidden"])
            view["shown"] = sorted(str(n) for n in value.get("shown", ()) or ())
        if view:
            store[str(name)]["view"] = view
    return store


def _rotate(axis_angle, vector):
    """`vector` turned by the rotation (axis x, y, z, angle in radians), Rodrigues' formula."""
    x, y, z, angle = axis_angle
    length = math.sqrt(x * x + y * y + z * z)
    if length < 1e-12:
        return tuple(vector)
    k = (x / length, y / length, z / length)
    c, s = math.cos(angle), math.sin(angle)
    dot = sum(a * b for a, b in zip(k, vector))
    cross = (k[1] * vector[2] - k[2] * vector[1], k[2] * vector[0] - k[0] * vector[2],
             k[0] * vector[1] - k[1] * vector[0])
    return tuple(v * c + cr * s + kk * dot * (1 - c) for v, cr, kk in zip(vector, cross, k))


def camera_from_inventor(text, width: int = 1280, height: int = 960) -> dict | None:
    """The stored camera for Coin's camera text (``View3DInventorPy.getCamera()``), or None if it is not one.

    Coin looks along -Z and up +Y of the camera's orientation from its position; the target is the focal
    distance ahead. A perspective camera's heightAngle is its vertical field of view, an orthographic one's
    height its view height. Pure."""
    if not isinstance(text, str):
        return None
    projection = ("orthographic" if "OrthographicCamera" in text else
                  "perspective" if "PerspectiveCamera" in text else None)
    if projection is None:
        return None
    fields = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] in ("position", "orientation", "focalDistance", "heightAngle", "height"):
            try:
                fields[parts[0]] = [float(v) for v in parts[1:]]
            except ValueError:
                return None
    try:
        position = tuple(fields["position"][:3])
        orientation = tuple(fields.get("orientation", [0.0, 0.0, 1.0, 0.0])[:4])
        focal = fields.get("focalDistance", [5.0])[0]
        if len(position) != 3 or len(orientation) != 4 or not focal > 0:
            return None
        look = _rotate(orientation, (0.0, 0.0, -1.0))
        data = {"eye": list(position), "target": [p + d * focal for p, d in zip(position, look)],
                "up": list(_rotate(orientation, (0.0, 1.0, 0.0))), "projection": projection,
                "width": int(width), "height": int(height)}
        if projection == "orthographic":
            data["ortho_height"] = fields["height"][0]
        else:
            data["fov"] = math.degrees(fields.get("heightAngle", [math.pi / 4])[0])
        return stored_form(cam.Camera.from_dict(data))
    except (KeyError, IndexError, cam.CameraError, TypeError, ValueError):
        return None


def _store_object(doc):
    getter = getattr(doc, "getObject", None)
    obj = getter(STORE_OBJECT) if getter is not None else None
    return obj if obj is not None and STORE_PROPERTY in (getattr(obj, "PropertiesList", None) or ()) else None


def load_store(source) -> dict:
    """{name: {"camera": dict, "photo": dict | None}}; damaged data reads as empty.

    `source` is the document (the store object, else the cameras an older file kept in its Meta), or a Meta
    mapping (the older store alone)."""
    if hasattr(source, "getObject"):
        obj = _store_object(source)
        if obj is not None:
            text = getattr(obj, STORE_PROPERTY, "")
            store = _parse(text)
            if _merged(text):
                return store
            # BUG-3218: a store made before the Meta views were carried over (a BUG-3070 build) still lists them;
            # the next save writes them into the store.
            return {**_legacy_views(getattr(source, "Meta", None) or {}), **store}
        source = getattr(source, "Meta", None) or {}
    return {**_legacy_views(source), **_parse(source.get(STORE_KEY, ""))}


def _merged(text) -> bool:
    try:
        raw = json.loads(text or "{}")
    except (TypeError, ValueError):
        return False
    return isinstance(raw, dict) and raw.get(MERGED_KEY) is True


def _save_store(doc, store: dict) -> None:
    """Write `store` into the store object (made on first use), inside the command's open transaction."""
    obj = _store_object(doc)
    if obj is None:
        obj = doc.addObject("App::FeaturePython", STORE_OBJECT)
        obj.addProperty("App::PropertyString", STORE_PROPERTY, "FoamCAD",
                        "Named cameras of this document, JSON (CAD.CAMERA.*; do not edit)")
        obj.Label = "FoamCAD cameras"
        try:
            obj.setPropertyStatus(STORE_PROPERTY, "Hidden")
        except Exception:  # noqa: BLE001 -- cosmetic only
            pass
        try:
            obj.Visibility = False
        except Exception:  # noqa: BLE001 -- a stand-in object
            pass
        view = getattr(obj, "ViewObject", None)
        if view is not None:
            try:
                view.ShowInTree = False
            except Exception:  # noqa: BLE001 -- cosmetic only
                pass
    setattr(obj, STORE_PROPERTY, json.dumps({**store, MERGED_KEY: True}, sort_keys=True))
    try:
        obj.purgeTouched()  # nothing recomputes from the store
    except Exception:  # noqa: BLE001
        pass


def stored_form(camera: cam.Camera) -> dict:
    """The camera as stored: the independent fields only (focal length and scale are derived, so they are
    dropped and `Camera.from_dict` reads the record back without a fov/focal or ortho/scale clash)."""
    data = camera.to_dict()
    data.pop("focal_length", None)
    data.pop("scale", None)
    return data


def _name(params, default="Camera") -> str:
    name = " ".join(str(params.get("name", default)).split())
    if not name or len(name) > MAX_NAME:
        raise GeometryError(f"camera name must be 1..{MAX_NAME} characters")
    return name


def plain(params: dict, tolerance=None) -> dict:
    """The camera numbers in the camera's own units (BUG-2300): fov in degrees, lengths in mm, scale and the
    solve tolerance as plain numbers.

    The facade's schema has fov and the lengths as Quantities (Contract A.3) and scale as declared
    dimensionless; a Quantity is converted here. A plain number -- a direct caller, or a stored or inline
    camera record, which is the camera's serialised form -- is taken as given. `tolerance` reads that key
    (the render's is a length, the solve's pixels).
    """
    from .units import to_deg, to_mm, to_scalar  # noqa: PLC0415

    out = dict(params)
    for key, read in (("fov", to_deg), ("focal_length", to_mm), ("sensor_height", to_mm),
                      ("ortho_height", to_mm), ("tolerance", tolerance or to_mm), ("scale", to_scalar),
                      ("scale_bar", to_mm)):
        value = out.get(key)
        if hasattr(value, "unit") and hasattr(value, "value"):
            out[key] = float(read(value))
    return out


def _pixels(value) -> float:
    from .units import to_scalar  # noqa: PLC0415

    return to_scalar(value)


def build_camera(given: dict, base: dict | None = None) -> cam.Camera:
    """A `Camera` from the fields in `given`, over `base` (a stored camera) where a field is not given.

    `fov`/`focal_length` and `ortho_height`/`scale` replace each other rather than clashing.
    """
    merged = dict(base or {})
    merged.pop("scale", None)
    merged.pop("focal_length", None)
    if "fov" in given or "focal_length" in given:
        merged.pop("fov", None)
    if "ortho_height" in given or "scale" in given:
        merged.pop("ortho_height", None)
    merged.update({k: v for k, v in plain(given).items() if k in CAMERA_FIELDS})
    if merged.get("projection", "perspective") == "orthographic":
        merged.pop("fov", None)
    try:
        return cam.Camera.from_dict(merged)
    except cam.CameraError as exc:
        raise GeometryError(f"camera: {exc}") from None


def _camera_arg(ctx, store: dict, value, params) -> cam.Camera:
    """`value` is a stored camera name or an inline camera object."""
    if isinstance(value, str):
        if value not in store:
            raise GeometryError(f"no camera {value!r}; stored: {sorted(store)}")
        return build_camera({k: params[k] for k in CAMERA_FIELDS if k in params}, store[value]["camera"])
    if isinstance(value, dict):
        return build_camera(value)
    raise GeometryError("camera must be a stored camera name or an object {eye, target, ...}")


# -- shapes ----------------------------------------------------------------------------------------------


def _visible_shapes(doc, names=None):
    """[(object, shape in world frame)] of the visible (or named) objects that have faces."""
    import Part

    found = []
    if names:
        objs = []
        for name in names:
            obj = doc.getObject(str(name))
            if obj is None:
                raise GeometryError(f"no object {name!r} in {doc.Name!r}")
            objs.append(obj)
    else:
        objs = [o for o in doc.Objects if getattr(o, "Visibility", True)]
    for obj in objs:
        try:
            shape = Part.getShape(obj)
        except Exception:  # noqa: BLE001 - not a shape object (a sketch group, a spreadsheet)
            continue
        if shape is None or shape.isNull() or not shape.Faces:
            continue
        placement = getattr(obj, "Placement", None)
        if placement is not None and hasattr(obj, "getGlobalPlacement"):
            parents = obj.getGlobalPlacement().multiply(placement.inverse())
            if not parents.isIdentity():
                shape = shape.transformed(parents.toMatrix())
        found.append((obj, shape))
    return found


def _bounds(shapes):
    boxes = [s.BoundBox for _o, s in shapes]
    if not boxes:
        raise GeometryError("nothing to frame: no visible object has faces")
    return (min(b.XMin for b in boxes), min(b.YMin for b in boxes), min(b.ZMin for b in boxes),
            max(b.XMax for b in boxes), max(b.YMax for b in boxes), max(b.ZMax for b in boxes))


def scene_bounds(doc, names=None):
    """The world box of the visible (or named) objects with faces: what `fit` frames."""
    return _bounds(_visible_shapes(doc, names))


def _color(obj):
    vo = getattr(obj, "ViewObject", None)
    try:
        r, g, b = vo.ShapeColor[:3]
        return tuple(int(round(c * 255)) for c in (r, g, b))
    except Exception:  # noqa: BLE001 - headless: no view provider
        pass
    stored = getattr(obj, "FoamCADColor", None)  # BUG-4303: CAD.APPEARANCE.SET's colour, kept headless too
    try:
        r, g, b = tuple(stored)[:3]
        return tuple(int(round(float(c) * 255)) for c in (r, g, b))
    except (TypeError, ValueError):
        return None


def _shininess(obj):
    """BUG-4303: CAD.APPEARANCE.SET's stored shininess (0..1), None when it never set one."""
    try:
        value = getattr(obj, "FoamCADShininess", None)
        return None if value is None else min(max(float(value), 0.0), 1.0)
    except (TypeError, ValueError):
        return None


#: BUG-4303: the shadow map side of the headless render, per ShadowQuality (the GUI's sizes, capped for numpy)
RENDER_MAP_SIZES = {"Low": 512, "Medium": 1024, "High": 2048}


def render_scene(doc, objects=()):
    """BUG-4303: (scene, report) of the document's display scene for `render.render`, and what the render drew.

    The scene lights (on, within the GUI's light budget) light the picture; Shadows casts the shadows of the
    lights with CastShadows on onto every body; the shadow catcher darkens the ground under the model. What the
    headless renderer does not draw (ambient occlusion, soft shadow borders, textures, transparency, grids) is
    named in ``not_drawn``, so a caller never takes the picture for the GUI's."""
    from ..scene import fx, model, objects as scene_objects  # noqa: PLC0415 - pure scene contract

    settings = fx.read_settings(fx.scene_object(doc))
    lights = [fx.read_light(o) for o in fx.light_objects(doc)]
    kept, dropped = fx.light_budget(lights, model.STOCK_LIGHTS)
    kept = [light for light in kept if light.on]
    shadows = settings.shadows and any(light.casting for light in kept)
    scene = {"lights": kept, "shadows": shadows, "shadow_darkness": settings.shadow_darkness,
             "shadow_catcher": settings.catcher,
             "catcher_direction": fx.clamp_elevation(fx.catcher_direction(kept)),
             "map_size": RENDER_MAP_SIZES.get(settings.shadow_quality, 1024)}
    not_drawn = []
    if settings.ao:
        not_drawn.append("ambient_occlusion")
    if (shadows or settings.catcher) and settings.shadow_softness > 0:
        not_drawn.append("shadow_softness")
    if any(getattr(o, "TextureImage", "") for o in objects):
        not_drawn.append("textures")
    if any(getattr(o, "FoamCADTransparency", 0) for o in objects):
        not_drawn.append("transparency")
    if any(getattr(g, "Visibility", True) for g in scene_objects.grids_of(doc)):
        not_drawn.append("grid")
    report = {"lights": [light.name for light in kept], "left_out": [light.name for light in dropped],
              "shadows": shadows, "shadow_catcher": settings.catcher, "not_drawn": not_drawn}
    return (scene if kept or settings.catcher else None), report


def _meshes(shapes, tolerance: float):
    import numpy as np

    out = []
    for obj, shape in shapes:
        points, facets = shape.tessellate(tolerance)
        if not facets:
            continue
        verts = np.array([(p.x, p.y, p.z) for p in points], dtype=float)
        out.append((verts, np.array(facets, dtype=int), _color(obj), _shininess(obj)))
    return out


# -- handlers --------------------------------------------------------------------------------------------


def camera_for_set(params: dict, store: dict, bounds) -> cam.Camera:
    """The camera CAD.CAMERA.SET stores for `params` over the cameras in `store`.

    `bounds(names)` is the world box fit frames (`names` None: every visible object). The GUI Camera panel
    previews with this too (BUG-2749/2750), so its preview is the camera Done stores.
    """
    name = _name(params)
    base = store[name]["camera"] if name in store else None
    if params.get("from") is not None:
        source = str(params["from"])
        if source not in store:
            raise GeometryError(f"no camera {source!r} to start from; stored: {sorted(store)}")
        base = store[source]["camera"]
    camera = build_camera({k: params[k] for k in CAMERA_FIELDS if k in params}, base) if (
        base is not None or "eye" in params) else None
    if camera is None:
        raise GeometryError("CAD.CAMERA.SET: give eye and target (or from= an existing camera)")
    if params.get("fit") not in (None, False):
        names = None if params["fit"] is True else list(params["fit"])
        camera = camera.fit(bounds(names))
    return camera


def view_state(value) -> dict | None:
    """A named view's display state {style?, hidden?, shown?} (BUG-2779), checked; None for false (remove)."""
    if value is False or value is None:
        return None
    if not isinstance(value, dict):
        raise GeometryError("view must be {style?, hidden?, shown?} or false")
    unknown = sorted(set(value) - {"style", "hidden", "shown"})
    if unknown:
        raise GeometryError(f"view does not take {', '.join(unknown)}; it takes style, hidden, shown")
    state = {}
    if "style" in value:
        if value["style"] not in VIEW_STYLES:
            raise GeometryError(f"view style must be one of {', '.join(VIEW_STYLES)}")
        state["style"] = value["style"]
    for key in ("hidden", "shown"):
        if key in value:
            if not isinstance(value[key], list) or not all(isinstance(n, str) for n in value[key]):
                raise GeometryError(f"view {key} must be a list of object names")
            state[key] = sorted(value[key])
    return state


def set_camera(ctx: HandlerContext) -> None:
    """CAD.CAMERA.SET: store a named camera (and an optional photo to match, and a named view's display state).

    ``rename_from`` moves that record to ``name`` (Named Views › Rename), with any other field changed too."""
    params = ctx.command.params
    doc = _doc(ctx)
    store = load_store(doc)
    name = _name(params)
    old = params.get("rename_from")
    if old is not None:
        old = _name({"name": old})
        if old not in store:
            raise GeometryError(f"no camera {old!r} to rename; stored: {sorted(store)}")
        if name != old and name in store:
            raise GeometryError(f"a camera named {name!r} already exists; delete it or pick another name")
        store[name] = store.pop(old)
    view = view_state(params["view"]) if "view" in params else None
    camera = camera_for_set(params, store, lambda names: scene_bounds(doc, names))
    photo = store[name]["photo"] if name in store else None
    if "photo" in params:
        photo = _photo(params["photo"], camera)
    if "view" not in params:
        view = (store.get(name) or {}).get("view")
    store[name] = {"camera": stored_form(camera), "photo": photo}
    if view:
        store[name]["view"] = view
    _save_store(doc, store)
    payload = {"name": name, "camera": camera.to_dict(), "photo": photo, "view": view, "names": sorted(store)}
    if old is not None:
        payload["renamed_from"] = old
    ctx.artifacts.append(OperationArtifact(kind="camera", payload=payload))


def _photo(value, camera: cam.Camera):
    if value in (None, False):
        return None
    if not isinstance(value, dict) or not isinstance(value.get("file"), str):
        raise GeometryError("photo must be {file, opacity?}")
    path = value["file"]
    if not os.path.isfile(path):
        raise GeometryError(f"photo file not found: {path}")
    opacity = float(value.get("opacity", 0.5))
    if not 0.0 <= opacity <= 1.0:
        raise GeometryError("photo opacity must be 0..1")
    return {"file": path, "opacity": opacity}


def get_camera(ctx: HandlerContext) -> None:
    """CAD.CAMERA.GET: one stored camera, or every one."""
    doc = _doc(ctx)
    store = load_store(doc)
    name = ctx.command.params.get("name")
    if name is not None and str(name) not in store:
        raise GeometryError(f"no camera {name!r}; stored: {sorted(store)}")
    shown = {str(name): store[str(name)]} if name is not None else store
    ctx.artifacts.append(OperationArtifact(kind="cameras", payload={"cameras": shown, "names": sorted(store)}))


def delete_camera(ctx: HandlerContext) -> None:
    doc = _doc(ctx)
    store = load_store(doc)
    name = _name(ctx.command.params)
    if name not in store:
        raise GeometryError(f"no camera {name!r}; stored: {sorted(store)}")
    del store[name]
    _save_store(doc, store)
    ctx.artifacts.append(OperationArtifact(kind="camera_deleted", payload={"name": name, "names": sorted(store)}))


def solve_camera(ctx: HandlerContext) -> None:
    """CAD.CAMERA.SOLVE: fit a perspective camera to picked points and their pixels (Match Photo Camera)."""
    from .reference_image import image_size

    params = plain(ctx.command.params, tolerance=_pixels)
    doc = _doc(ctx)
    store = load_store(doc)
    name = _name(params, "Photo camera")
    points, pixels = params.get("points"), params.get("pixels")
    if not points or not pixels:
        raise GeometryError("CAD.CAMERA.SOLVE: give points [[x,y,z]...] and pixels [[px,py]...]")
    photo = params.get("photo")
    width, height = params.get("width"), params.get("height")
    if photo is not None:
        photo = _photo(photo if isinstance(photo, dict) else {"file": photo}, None)
        if width is None or height is None:
            with open(photo["file"], "rb") as handle:
                size = image_size(handle.read(64 * 1024))
            if size is None:
                raise GeometryError("CAD.CAMERA.SOLVE: cannot read the photo's size; give width and height")
            width, height = size
    if width is None or height is None:
        raise GeometryError("CAD.CAMERA.SOLVE: give the photo or its width and height in pixels")
    try:
        camera, rms = cam.solve(points, pixels, int(width), int(height),
                                fov=None if params.get("fov") is None else float(params["fov"]),
                                sensor_height=float(params.get("sensor_height", cam.DEFAULT_SENSOR_HEIGHT)))
    except cam.CameraError as exc:
        raise GeometryError(f"CAD.CAMERA.SOLVE: {exc}") from None
    tolerance = float(params.get("tolerance", 3.0))
    if rms > tolerance:
        raise GeometryError(f"CAD.CAMERA.SOLVE: the best camera still misses the picked pixels by {rms:.2f} px "
                            f"RMS (tolerance {tolerance:g}); check the point/pixel pairs")
    store[name] = {"camera": stored_form(camera), "photo": photo or (store.get(name) or {}).get("photo")}
    _save_store(doc, store)
    ctx.artifacts.append(OperationArtifact(kind="camera", payload={
        "name": name, "camera": camera.to_dict(), "photo": store[name]["photo"], "rms_px": rms,
        "points": len(points)}))


def render_camera(ctx: HandlerContext) -> None:
    """CAD.CAMERA.RENDER: a PNG from a stored or inline camera, no GUI needed."""
    from . import render

    params = plain(ctx.command.params)
    doc = _doc(ctx)
    store = load_store(doc)
    path = params.get("path")
    if not isinstance(path, str) or not os.path.isabs(path) or not path.lower().endswith(".png"):
        raise GeometryError("CAD.CAMERA.RENDER: path must be an absolute .png path")
    shapes = _visible_shapes(doc, params.get("objects"))
    if not shapes:
        raise GeometryError("CAD.CAMERA.RENDER: no visible object has faces to draw")
    value = params.get("camera", "Camera" if "Camera" in store else None)
    if value is None:
        raise GeometryError("CAD.CAMERA.RENDER: give camera (a stored name or an object); none is stored")
    camera = _camera_arg(ctx, store, value, {})
    if "width" in params or "height" in params:
        camera = camera.with_size(int(params.get("width", camera.width)), int(params.get("height", camera.height)))
    box = _bounds(shapes)
    if params.get("fit"):
        camera = camera.fit(box)
    if params.get("scale") is not None:
        try:
            camera = camera.with_scale(float(params["scale"]))
        except cam.CameraError as exc:
            raise GeometryError(f"CAD.CAMERA.RENDER: {exc}") from None
    diagonal = math.dist(box[:3], box[3:]) or 1.0
    tolerance = float(params.get("tolerance", diagonal / 2000.0))
    bar = params.get("scale_bar", False)
    scene, drawn = render_scene(doc, [o for o, _s in shapes])
    try:
        info = render.render_png(_meshes(shapes, tolerance), camera, path,
                                 scale_bar=bar if bar is not True else True, scene=scene)
    except cam.CameraError as exc:
        raise GeometryError(f"CAD.CAMERA.RENDER: {exc}") from None
    if drawn["not_drawn"]:  # BUG-4303: say what the headless picture leaves out
        ctx.warnings.append("The headless render does not draw " + ", ".join(drawn["not_drawn"]).replace("_", " ")
                            + "; capture from a live GUI session for those")
    ctx.artifacts.append(OperationArtifact(kind="camera_render", payload={
        **info, "camera": camera.to_dict(), "objects": [o.Name for o, _s in shapes], "renderer": "headless",
        "scene": drawn}))


CAMERA_HANDLERS = {"CAD.CAMERA.SET": set_camera, "CAD.CAMERA.GET": get_camera,
                   "CAD.CAMERA.DELETE": delete_camera, "CAD.CAMERA.SOLVE": solve_camera,
                   "CAD.CAMERA.RENDER": render_camera}
