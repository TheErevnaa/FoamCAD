# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-42: blueprint underlays (``CAD.REFERENCE.IMAGE``).

An underlay is a stock ``Image::ImagePlane``: a picture on a plane with no
Shape, so the exporters never write it (they take objects whose Shape has
faces) and naming it in an export is refused. The image file is embedded in
the document. This op adds what a drawing underlay needs on top:

- create: ``file`` on ``plane`` XY / XZ / YZ at ``offset`` along the plane's
  free axis (+Z / +Y / +X), centred on the origin. ``width`` and ``height``
  default to the picture's pixel size at 1 px = 1 mm; giving one keeps the
  picture's aspect ratio. The pixel size is read from the PNG / JPEG / BMP
  header; another format needs both.
- edit (``target``): change any of those, ``opacity`` (0..1), ``lock``, or
  ``scale`` = {"points": [p1, p2], "distance": length}: two points picked on
  the drawing and the real distance between them. The underlay grows about
  p1 so p1 stays on the same spot of the picture.
- a locked underlay refuses plane / offset / size / scale edits unless the
  same command passes ``lock: false``; in the GUI it is not selectable, so it
  never takes a pick meant for the model.

The header reader and the frame/scale maths are pure and unit-tested.
"""

from __future__ import annotations

import math
import struct

from ..facade.envelope import OperationArtifact
from .handlers import GeometryError, HandlerContext, _doc, _object, _recompute, _record
from .units import UnitError, to_mm, to_scalar

OP = "CAD.REFERENCE.IMAGE"
TYPE = "Image::ImagePlane"
#: plane -> (rotation axis, angle deg, index of the free axis).
#: XY: picture x -> X, y -> Y; XZ: x -> X, y -> Z; YZ: x -> Y, y -> Z.
PLANES = {"XY": ((0, 0, 1), 0.0, 2), "XZ": ((1, 0, 0), 90.0, 1), "YZ": ((1, 1, 1), 120.0, 0)}
DEFAULT_OPACITY = 0.5
_GEOMETRIC = ("plane", "offset", "width", "height", "scale")


# ------------------------------------------------------------------ pure


#: BUG-3319 (W7-X7): what a picture file starts with, by kind (the formats the underlay's image reader takes).
_SIGNATURES = (
    ("PNG", (b"\x89PNG\r\n\x1a\n",)),
    ("JPEG", (b"\xff\xd8\xff",)),
    ("BMP", (b"BM",)),
    ("GIF", (b"GIF87a", b"GIF89a")),
    ("TIFF", (b"II*\x00", b"MM\x00*")),
    ("ICO", (b"\x00\x00\x01\x00",)),
    ("XPM", (b"/* XPM */",)),
    ("PNM", (b"P1", b"P2", b"P3", b"P4", b"P5", b"P6")),
)
NOT_A_PICTURE = ("is not a picture file (PNG, JPEG, BMP, GIF, TIFF or SVG): its content does not start like any "
                 "of them, whatever its name says")


def picture_kind(data: bytes):
    """'PNG', 'JPEG', 'BMP', 'GIF', 'TIFF', 'SVG', ... from the first bytes of a file, or None for anything else."""
    for kind, heads in _SIGNATURES:
        if any(data.startswith(head) for head in heads):
            return kind
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "WEBP"
    text = data[:4096].lstrip(b"\xef\xbb\xbf").lstrip().lower()
    if text.startswith((b"<?xml", b"<svg", b"<!--", b"<!doctype svg")) and b"<svg" in data[:65536].lower():
        return "SVG"
    return None


def image_size(data: bytes):
    """(width, height) in pixels from a PNG, JPEG or BMP header, else None."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        return struct.unpack(">II", data[16:24])
    if data[:2] == b"BM" and len(data) >= 26:
        width, height = struct.unpack("<ii", data[18:26])
        return width, abs(height)
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 <= len(data):
            if data[i] != 0xFF:
                return None
            marker = data[i + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            length = struct.unpack(">H", data[i + 2:i + 4])[0]
            # SOF0..SOF15 except DHT (C4), JPG (C8) and DAC (CC).
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack(">HH", data[i + 5:i + 9])
                return width, height
            i += 2 + length
    return None


def fit_size(pixels, width=None, height=None):
    """(width, height) in mm: pixels at 1 px = 1 mm, or one side with the aspect kept."""
    if width is not None and height is not None:
        return width, height
    if pixels is None or not all(pixels):
        raise ValueError("the picture's pixel size could not be read (PNG, JPEG or BMP); "
                         "give both width and height")
    px, py = pixels
    if width is not None:
        return width, width * py / px
    if height is not None:
        return height * px / py, height
    return float(px), float(py)


def scale_about(base, p1, p2, distance):
    """(factor, new base): scale so |p2 - p1| becomes `distance`, p1 fixed.

    All points are in the underlay's own 2D plane coordinates.
    """
    measured = math.dist(p1, p2)
    if measured < 1e-9:
        raise ValueError("the two scale points are the same point on the underlay")
    if distance <= 0:
        raise ValueError(f"the real distance must be positive; got {distance} mm")
    factor = distance / measured
    return factor, tuple(a + (b - a) * factor for a, b in zip(p1, base))


# ------------------------------------------------------------------ handler


def _length(params, key, positive=False):
    try:
        value = to_mm(params[key])
    except UnitError as exc:
        raise GeometryError(f"{OP}: {key}: {exc}") from None
    if positive and value <= 0:
        raise GeometryError(f"{OP}: {key} must be positive; got {value} mm")
    return value


def _opacity(params):
    raw = params["opacity"]
    # BUG-264 NEW-7: a dimensionless Quantity (the agent API's ratio) is a number too.
    try:
        value = None if isinstance(raw, bool) else to_scalar(raw, bare_ok=True)
    except UnitError:
        value = None
    if value is None or not 0 <= value <= 1:
        raise GeometryError(f"{OP}: opacity must be a number from 0 to 1; got {raw!r}")
    return float(value)


def _plane(params):
    plane = str(params["plane"]).upper()
    if plane not in PLANES:
        raise GeometryError(f"{OP}: plane must be XY, XZ or YZ; got {params['plane']!r}")
    return plane


def _rotation(FoamApp, plane):
    axis, angle, _ = PLANES[plane]
    return FoamApp.Rotation(FoamApp.Vector(*axis), angle)


def _file(params):
    import os  # noqa: PLC0415

    path = str(params["file"])
    if not os.path.isfile(path):
        raise GeometryError(f"{OP}: no image file {path!r}")
    with open(path, "rb") as handle:
        head = handle.read(65536)
    if picture_kind(head) is None:  # BUG-3319: a text file named .png made an underlay of nothing
        raise GeometryError(f"{OP}: {os.path.basename(path)} {NOT_A_PICTURE}")
    return path, image_size(head)


def _scale(params):
    raw = params["scale"]
    if not isinstance(raw, dict) or set(raw) != {"points", "distance"}:
        raise GeometryError(f"{OP}: scale must be {{\"points\": [p1, p2], \"distance\": length}}")
    points = raw["points"]
    if not isinstance(points, (list, tuple)) or len(points) != 2 or not all(
            isinstance(p, (list, tuple)) and len(p) == 3 for p in points):
        raise GeometryError(f"{OP}: scale points must be two [x, y, z] points of lengths")
    try:
        p1, p2 = (tuple(to_mm(c) for c in p) for p in points)
        distance = to_mm(raw["distance"])
    except UnitError as exc:
        raise GeometryError(f"{OP}: scale: {exc}") from None
    return p1, p2, distance


def _size(editing, now, pixels, path, width, height):
    """The underlay's new (width, height) in mm, or None to keep it.

    A new picture takes its own aspect (and, on an edit, keeps the underlay's
    width unless a size is given); resizing one side of an existing picture
    keeps the underlay's current aspect.
    """
    if not editing:
        return fit_size(pixels, width, height)
    if path is not None:
        return fit_size(pixels, width if width is not None or height is not None else now[0], height)
    if width is not None and height is not None:
        return width, height
    if width is not None:
        return width, width * now[1] / now[0]
    if height is not None:
        return height * now[0] / now[1], height
    return None


def _ensure_properties(obj):
    for prop, kind, doc in (
            ("UnderlayOpacity", "App::PropertyFloat", "Opacity of the underlay, 0 (hidden) to 1"),
            ("UnderlayLocked", "App::PropertyBool", "A locked underlay refuses moves and is not pickable"),
            ("UnderlayPlane", "App::PropertyString", "The plane the underlay lies on: XY, XZ or YZ")):
        if prop not in obj.PropertiesList:
            obj.addProperty(kind, prop, "Underlay", doc)


def _apply_view(obj):
    view = getattr(obj, "ViewObject", None)
    if view is None:
        return
    view.Transparency = int(round(100 * (1 - obj.UnderlayOpacity)))
    view.Selectable = not obj.UnderlayLocked
    mode = 1 if obj.UnderlayLocked else 0  # read-only in the property editor
    for prop in ("Placement", "XSize", "YSize"):
        obj.setEditorMode(prop, mode)


def reference_image(ctx: HandlerContext) -> None:
    """CAD.REFERENCE.IMAGE (SM-42): create or edit a blueprint underlay."""
    import FoamApp  # noqa: PLC0415

    params = ctx.command.params
    doc = _doc(ctx)
    editing = "target" in params
    if editing:
        obj = _object(ctx, str(params["target"]))
        if obj.TypeId != TYPE:
            raise GeometryError(f"{OP}: {obj.Name} is a {obj.TypeId}, not an image underlay")
        if "name" in params:
            raise GeometryError(f"{OP}: name is for a new underlay; drop it or drop target")
    elif "file" not in params:
        raise GeometryError(f"{OP}: give file to place a new underlay, or target to edit one")
    if "lock" in params and not isinstance(params["lock"], bool):
        raise GeometryError(f"{OP}: lock must be true or false; got {params['lock']!r}")
    opacity = _opacity(params) if "opacity" in params else None
    plane = _plane(params) if "plane" in params else None
    offset = _length(params, "offset") if "offset" in params else None
    width = _length(params, "width", positive=True) if "width" in params else None
    height = _length(params, "height", positive=True) if "height" in params else None
    scale = _scale(params) if "scale" in params else None
    path, pixels = _file(params) if "file" in params else (None, None)

    if editing:
        locked = bool(getattr(obj, "UnderlayLocked", False))
        moves = [key for key in _GEOMETRIC if key in params]
        if locked and moves and params.get("lock") is not False:
            raise GeometryError(f"{OP}: {obj.Name} is locked; pass lock: false to change "
                                f"{', '.join(moves)}")
        current = obj.UnderlayPlane if getattr(obj, "UnderlayPlane", "") in PLANES else "XY"
        now = (obj.XSize.getValueAs("mm").Value, obj.YSize.getValueAs("mm").Value)
    else:
        current, now = None, None
    try:
        size = _size(editing, now, pixels, path, width, height)
    except ValueError as exc:
        raise GeometryError(f"{OP}: {exc}") from None

    # Work out the final frame and size before anything changes, so a refused
    # scale leaves no half-made underlay.
    target_plane = plane or current or "XY"
    base = obj.Placement.Base if editing else FoamApp.Vector()
    if plane is not None and plane != current:
        base = FoamApp.Vector()  # a new plane starts at its origin
    if offset is not None:
        base[PLANES[target_plane][2]] = offset
    # An edit without plane keeps the underlay's own rotation (a stock image
    # plane may lie anywhere until it is given a plane).
    rotation = _rotation(FoamApp, target_plane) if plane is not None or not editing         else obj.Placement.Rotation
    placement = FoamApp.Placement(base, rotation)
    report = {}
    if scale is not None:
        p1, p2, distance = scale
        local = [placement.inverse().multVec(FoamApp.Vector(*p)) for p in (p1, p2)]
        try:
            factor, (bx, by) = scale_about((0.0, 0.0), (local[0].x, local[0].y),
                                           (local[1].x, local[1].y), distance)
        except ValueError as exc:
            raise GeometryError(f"{OP}: scale: {exc}") from None
        size = tuple(side * factor for side in (size or now))
        placement = FoamApp.Placement(placement.multVec(FoamApp.Vector(bx, by, 0)), rotation)
        report["scale_factor"] = factor

    if not editing:
        obj = doc.addObject(TYPE, params.get("name", "Underlay"))
    _ensure_properties(obj)
    if not editing:
        obj.UnderlayOpacity = DEFAULT_OPACITY
    if path is not None:
        obj.ImageFile = path
    if size is not None:
        obj.XSize, obj.YSize = size
    obj.UnderlayPlane = target_plane
    obj.Placement = placement
    if opacity is not None:
        obj.UnderlayOpacity = opacity
    if "lock" in params:
        obj.UnderlayLocked = params["lock"]
    _apply_view(obj)
    _recompute(ctx, obj)
    _record(ctx, obj, created=not editing)
    report.update({"underlay": obj.Name, "plane": obj.UnderlayPlane,
                   "width_mm": obj.XSize.getValueAs("mm").Value,
                   "height_mm": obj.YSize.getValueAs("mm").Value,
                   "opacity": obj.UnderlayOpacity, "locked": obj.UnderlayLocked})
    ctx.artifacts.append(OperationArtifact(kind="underlay", payload=report))


REFERENCE_IMAGE_HANDLERS = {OP: reference_image}
