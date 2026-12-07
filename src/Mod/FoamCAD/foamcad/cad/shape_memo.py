# SPDX-License-Identifier: LGPL-2.1-or-later
"""Bounding box and volume of a shape that only moved (BUG-672).

A placement-only edit changes a body's Location, not its TShape, so its volume is unchanged and its bounding
box is the old one shifted. Measuring it again (BoundBox + Volume of a big assembly body: 0.3 s airliner,
1.3 s quadcopter, twice per move) is the cost the edit was paying. The memo remembers the last slow
measurement per shape (OCCT ``isPartner``: same TShape, any location) and answers for the same shape at a
new translation. Same rotation only; anything else is measured.

Bounded: at most ``LIMIT`` shapes, only measurements slower than ``MIN_COST_S``, and entries of a closed
document are dropped, so it never keeps a closed model's geometry alive.
"""
from __future__ import annotations

LIMIT = 16
MIN_COST_S = 0.05
_ROTATION_TOLERANCE = 1e-9

_ENTRIES: list[dict] = []
stats = {"hits": 0, "stores": 0}


def _alive(document) -> bool:
    try:
        document.Name  # noqa: B018 - a closed FoamCAD document raises on any attribute
    except Exception:  # noqa: BLE001
        return False
    return True


def _pose(shape):
    placement = shape.Placement
    base = placement.Base
    return (float(base.x), float(base.y), float(base.z)), tuple(float(v) for v in placement.Rotation.Q)


def _same_rotation(a, b) -> bool:
    direct = all(abs(x - y) <= _ROTATION_TOLERANCE for x, y in zip(a, b))
    flipped = all(abs(x + y) <= _ROTATION_TOLERANCE for x, y in zip(a, b))  # q and -q are one rotation
    return direct or flipped


def _identity(base, rotation) -> bool:
    return base == (0.0, 0.0, 0.0) and rotation in ((0.0, 0.0, 0.0, 1.0), (0.0, 0.0, 0.0, -1.0))


def at_identity(shape) -> bool:
    """*shape* sits at the identity placement, or has none (its Volume is then its volume in its own frame)."""
    try:
        return _identity(*_pose(shape))
    except Exception:  # noqa: BLE001 - a test double without a Placement: no placement to take out
        return True


def in_own_frame(shape):
    """*shape* at the identity placement: the same TShape (no copy), so its ``Volume`` is the same number for every
    placement of the body (BUG-2374). OCCT integrates a located shape in world coordinates, so the Volume of one
    body differs in the last digits from one translation to the next (pavilion: .4631 against .4622 at 6
    decimals). *shape* itself when it is already there, or when it is not a Part shape."""
    if at_identity(shape):
        return shape
    try:
        import Part  # noqa: PLC0415

        framed = Part.Shape(shape)
        framed.Placement = type(shape.Placement)()
        if framed.isPartner(shape) is True:
            return framed
    except Exception:  # noqa: BLE001 - a test double, or Part not loaded
        pass
    return shape


def remember(document, shape, bbox, volume, frame_volume=False) -> None:
    """Keep the measurement of *shape* (taken at its current placement). *volume* answers for a moved partner only
    when it is the volume in the shape's own frame (`in_own_frame`): *frame_volume*, or measured at the identity
    placement (BUG-2374); otherwise only the box is kept."""
    if document is None or shape is None:
        return
    try:
        base, rotation = _pose(shape)
    except Exception:  # noqa: BLE001 - a test double without a Placement is never memoised
        return
    if not frame_volume and not _identity(base, rotation):
        volume = None
    _ENTRIES[:] = [e for e in _ENTRIES if _alive(e["document"]) and not _partner(e["shape"], shape)]
    _ENTRIES.append({"document": document, "shape": shape, "base": base, "rotation": rotation,
                     "bbox": list(bbox), "volume": volume})
    del _ENTRIES[:-LIMIT]
    stats["stores"] += 1


def _partner(a, b) -> bool:
    try:
        return bool(a.isPartner(b))
    except Exception:  # noqa: BLE001
        return False


def recall(document, shape):
    """``(bbox, volume)`` of *shape* from a remembered partner at another translation, else None."""
    if document is None or shape is None or not _ENTRIES:
        return None
    try:
        base, rotation = _pose(shape)
    except Exception:  # noqa: BLE001
        return None
    for entry in _ENTRIES:
        if entry["document"] is not document and not _same_document(entry["document"], document):
            continue
        if not _same_rotation(entry["rotation"], rotation) or not _partner(entry["shape"], shape):
            continue
        dx, dy, dz = (n - o for n, o in zip(base, entry["base"]))
        x0, y0, z0, x1, y1, z1 = entry["bbox"]
        stats["hits"] += 1
        return [x0 + dx, y0 + dy, z0 + dz, x1 + dx, y1 + dy, z1 + dz], entry["volume"]
    return None


def _same_document(a, b) -> bool:
    try:
        return a.Name == b.Name and _alive(a)
    except Exception:  # noqa: BLE001
        return False


#: Signed ``Shape.Volume`` measured elsewhere in this process (direct.stack.material_volume), for the very same
#: shape: same TShape, location and orientation (``isEqual``). A moved copy is not matched: its volume differs in
#: the last digits. Bounded like the volumes it mirrors.
VOLUME_LIMIT = 8
_VOLUMES: list[tuple] = []


def _equal(a, b) -> bool:
    """The same shape: same TShape and orientation at the same placement. Not ``isEqual`` alone: a document object
    gets a new TopLoc_Location for the same placement on every recompute (BUG-2185, P1 identity_probe2.py), and
    the Volume of the same TShape under the same transform is measured with the same numbers."""
    try:
        if a.isEqual(b):
            return True
        return bool(a.isPartner(b) and a.Orientation == b.Orientation and a.Matrix.A == b.Matrix.A)
    except Exception:  # noqa: BLE001
        return False


def remember_volume(shape, volume) -> None:
    """Keep ``shape.Volume`` (signed, as measured) for `recall_volume` of the same shape."""
    if shape is None:
        return
    _VOLUMES[:] = [entry for entry in _VOLUMES if not _equal(entry[0], shape)]
    _VOLUMES.insert(0, (shape, float(volume)))
    del _VOLUMES[VOLUME_LIMIT:]


def recall_volume(shape):
    """The remembered ``Volume`` of a shape equal to *shape*, else None."""
    for known, volume in _VOLUMES:
        if _equal(known, shape):
            return volume
    return None


def clear() -> None:
    _ENTRIES.clear()
    _VOLUMES.clear()
