# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-42 blueprint underlays: the options panel's preview frame and point picks.

The underlay itself is made and changed by ``CAD.REFERENCE.IMAGE``. While the
panel is open this module draws a view-only outline where the picture will
sit (nothing in the document changes until Done) and turns clicks in the
view into points on the underlay's plane for the two-point scale. The
outline cannot be picked, so it never takes a click meant for the model.
"""

from __future__ import annotations

import math

try:
    from . import doc_scoped as _ds
except ImportError:  # pragma: no cover - flat import path
    import doc_scoped as _ds  # type: ignore[no-redef]

TYPE = "Image::ImagePlane"


def _take_out(entry):
    root, node, _ = entry
    try:
        root.removeChild(node)
    except Exception:  # noqa: BLE001 - not in the scene any more
        pass


# Document name -> (scene root, outline node, corners) while a frame is shown. The root (``getSceneGraph()``
# holds a reference) is kept rather than the view, which may close first; the entry goes with its document
# (BUG-2576), so a new document of the same name draws its own frame.
_ACTIVE = _ds.KeyedStore(lambda _name, entry: _take_out(entry))


def underlays(document):
    """The document's image planes, by name."""
    return [obj.Name for obj in document.Objects if obj.TypeId == TYPE]


def selected_underlay(document, selection):
    """The selected underlay, else the document's only one, else None."""
    picked = [obj.Name for obj in selection if getattr(obj, "TypeId", "") == TYPE]
    if len(picked) == 1:
        return picked[0]
    names = underlays(document)
    return names[0] if not picked and len(names) == 1 else None


def corners(placement, width, height):
    """The outline's five points (closed) for a picture of `width` x `height` at `placement`."""
    import FoamApp  # noqa: PLC0415

    w, h = width / 2.0, height / 2.0
    return [tuple(placement.multVec(FoamApp.Vector(x, y, 0)))
            for x, y in ((-w, -h), (w, -h), (w, h), (-w, h), (-w, -h))]


def ray_plane(origin, direction, base, normal):
    """Where the ray meets the plane through `base` with `normal`, or None if parallel -- pure."""
    dot = sum(d * n for d, n in zip(direction, normal))
    if abs(dot) < 1e-12:
        return None
    t = sum((b - o) * n for b, o, n in zip(base, origin, normal)) / dot
    return tuple(o + d * t for o, d in zip(origin, direction))


def distance(p1, p2):
    return math.dist(p1, p2)


def view_point(view, position, placement):
    """The point on the underlay plane under a viewport position (Coin pixels)."""
    import FoamApp  # noqa: PLC0415

    near = view.getPoint(*position)
    if view.getCameraType() == "Perspective":
        eye = FoamApp.Vector(*view.getCameraNode().position.getValue().getValue())
        direction = near - eye
    else:
        direction = view.getViewDirection()
    normal = placement.Rotation.multVec(FoamApp.Vector(0, 0, 1))
    return ray_plane(tuple(near), tuple(direction), tuple(placement.Base), tuple(normal))


def show_frame(document, view, points):
    """Draw (or move) the outline through `points`."""
    from pivy import coin  # noqa: PLC0415

    entry = _ACTIVE.get(document.Name)
    if entry is None:
        node = coin.SoSeparator()
        pick = coin.SoPickStyle()
        pick.style = coin.SoPickStyle.UNPICKABLE
        style = coin.SoDrawStyle()
        style.lineWidth = 2
        color = coin.SoBaseColor()
        color.rgb = (1.0, 0.55, 0.0)
        coords = coin.SoCoordinate3()
        lines = coin.SoLineSet()
        for child in (pick, style, color, coords, lines):
            node.addChild(child)
        root = view.getSceneGraph()
        root.addChild(node)
        entry = (root, node, None)
    root, node, _ = entry
    node.getChild(3).point.setValues(0, len(points), [list(p) for p in points])
    node.getChild(4).numVertices.setValue(len(points))
    _ACTIVE[document.Name] = (root, node, list(points))


def clear_frame(document_name):
    """Remove the outline; True if there was one."""
    entry = _ACTIVE.pop(document_name, None)
    if entry is None:
        return False
    _take_out(entry)
    return True


def active(document_name):
    """The outline's points while the panel is open, else None (for checks)."""
    entry = _ACTIVE.get(document_name)
    return entry[2] if entry else None
