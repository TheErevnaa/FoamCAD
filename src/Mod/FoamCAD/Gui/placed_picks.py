# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-10-1, F-10-2: bodies and picks where the window shows them, for the Measure reading, the status chip and
the section caps. A body in a moved container (an App::Part, a Body, an assembly) stands elsewhere than its Shape says."""

from __future__ import annotations

from types import SimpleNamespace

#: (document, object, element) -> (its own shape, frame, placed shape). OCCT compares a placement by identity, so the
#: same body placed anew never `isSame` the last one: the readings and cap files kept per shape need the same object.
_PLACED = {}
_KEEP = 256


def _placed(key, shape, frame):
    import FoamApp  # noqa: PLC0415

    if shape is None or shape.isNull() or frame.isSame(FoamApp.Placement(), 1e-9):
        return shape
    known = _PLACED.get(key)
    if known is not None and known[0].isSame(shape) and known[1].isSame(frame, 1e-9):
        return known[2]
    if len(_PLACED) >= _KEEP:
        _PLACED.clear()
    placed = shape.transformed(frame.toMatrix())  # a rigid frame: the geometry is shared, not copied
    _PLACED[key] = (shape, frame, placed)
    return placed


def placed_shape(obj):
    """`obj.Shape` in the world, read only (`partdesign.world_shape` without its copy, the same object each time)."""
    from foamcad.cad.partdesign import container_frame  # noqa: PLC0415

    return _placed((obj.Document.Name, obj.Name, ""), obj.Shape, container_frame(obj))


def _pick(item, sub):
    """One pick of a full-path selection *item*: the object it is on, its element, and the frame that object's Shape
    is shown through (a copy by a link stands elsewhere than its original)."""
    from foamcad.cad.partdesign import container_frame  # noqa: PLC0415

    top, frame = item.Object, container_frame(item.Object)
    head, dot, element = sub.rpartition(".")
    leaf, path = top, head + dot
    if path and not path.startswith(";"):
        path = ".".join(part for part in path.split(".") if not part.startswith(";"))
        leaf = top.getSubObject(path, retType=1)
        frame = frame.multiply(top.getSubObject(path, retType=3)).multiply(leaf.Placement.inverse())
    return leaf, element, frame


def placed_items(selected):
    """*selected* (``Selection.getSelectionEx()``) as it stands in the world: *selected* itself when nothing in it is
    in a moved container, else one item a pick, with the placed SubObjects and `PlacedShape` and its `Frame`."""
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    try:
        picks = [_pick(item, sub) for item in FoamGui.Selection.getSelectionEx("", 0)
                 for sub in item.SubElementNames or ("",)]
        if all(frame.isSame(FoamApp.Placement(), 1e-9) for _obj, _element, frame in picks):
            return selected
        items = []
        for obj, element, frame in picks:
            key = (obj.Document.Name, obj.Name)
            items.append(SimpleNamespace(
                Object=obj, ObjectName=obj.Name, DocumentName=obj.Document.Name, Frame=frame,
                SubElementNames=(element,) if element else (),
                SubObjects=[_placed(key + (element,), obj.Shape.getElement(element), frame)] if element else [],
                PlacedShape=_placed(key + ("",), getattr(obj, "Shape", None), frame)))
        return items
    except Exception:  # noqa: BLE001 - a pick without a place or shape of its own (an axis): as selected
        return selected


__all__ = ["placed_items", "placed_shape"]
