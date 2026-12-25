# SPDX-License-Identifier: LGPL-2.1-or-later
"""Part-level link arrays (PLAN-029 D3, row P29-171).

``CAD.PATTERN.LINK_LINEAR`` / ``LINK_CIRCULAR`` / ``LINK_PATH`` / ``LINK_POINT`` repeat a solid as link instances:
every instance shows the one base shape at its own placement, so a large array of a repeated component costs one
shape definition, not N copies. ``LINK_SUPPRESS`` turns instances off and on; ``LINK_EDIT`` changes counts,
spacing, angle and the like afterwards (the on-view handles commit through it).

Each array is the stock link array of the Draft module (ortho, polar, path or point array with the link
extension). Suppression is the link's own ``VisibilityList``: it is saved with the file and a suppressed instance
is left out of the array's shape (measure, export, booleans) as well as the view. The feature patterns
(``CAD.PATTERN.LINEAR`` / ``CIRCULAR`` / ``DRIVEN``) and the assembly patterns (``CAD.ASSEMBLY.PATTERN``) stay as
they are; these operations reuse their parameter names.

Instance numbers are the ones ``CAD.PATTERN.*`` use: a linear array counts row by row from the seed
(number = i + j * count, i along ``axis``, j along ``axis2``), a circular one from the seed about the axis, a path or
point array in path / point order. The seed (instance 0) of a linear or circular array cannot be suppressed.

The numbering maths at the top is pure (no FoamCAD runtime) so the unit tests reach it.
"""

from __future__ import annotations

KINDS = ("linear", "circular", "path", "point")
#: The facade operation of each kind.
OPERATIONS = {
    "linear": "CAD.PATTERN.LINK_LINEAR",
    "circular": "CAD.PATTERN.LINK_CIRCULAR",
    "path": "CAD.PATTERN.LINK_PATH",
    "point": "CAD.PATTERN.LINK_POINT",
}
#: Keys CAD.PATTERN.LINK_EDIT accepts per kind (besides ``array`` and ``expand``).
EDIT_KEYS = {
    "linear": ("count", "spacing", "axis", "count2", "spacing2", "axis2"),
    "circular": ("count", "angle", "axis", "centre"),
    "path": ("count", "align"),
    "point": (),
}
MAX_INSTANCES = 5000  # as the Count fields of the link array panels
_HAS_SEED = ("linear", "circular")


class LinkArrayError(ValueError):
    """A link array request that cannot be honoured; the message says what to change."""


# ------------------------------------------------------------------ numbering (pure)


def parse_instances(value) -> list[int]:
    """Instance numbers from a list or a string such as "2, 5-7" (the ``skip`` syntax of CAD.PATTERN.*)."""
    if value in (None, "", [], ()):
        return []
    if isinstance(value, (list, tuple)):
        try:
            return sorted({int(v) for v in value})
        except (TypeError, ValueError):
            raise LinkArrayError(f"instance numbers must be whole numbers, got {list(value)!r}") from None
    out: set[int] = set()
    for part in str(value).replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part[1:]:
                low, _, high = part.partition("-")
                low, high = int(low), int(high)
                if high < low:
                    raise LinkArrayError(f"instance range {part!r} runs backwards; write the low number first")
                out.update(range(low, high + 1))
            else:
                out.add(int(part))
        except ValueError:
            raise LinkArrayError(f"instance numbers look like 2, 5-7 (got {part!r})") from None
    return sorted(out)


def total(kind: str, count: int, count2: int = 1) -> int:
    """Instances the array holds (a linear array: count x count2)."""
    return int(count) * (int(count2) if kind == "linear" else 1)


def element_index(kind: str, number: int, count: int, count2: int = 1) -> int:
    """The link element (PlacementList position) that shows instance ``number``.

    The ortho array lists its placements column by column (for each step along the first direction, every step
    along the second), so a linear instance i + j * count is element i * count2 + j. Other kinds list in order.
    """
    if kind != "linear":
        return int(number)
    i, j = int(number) % int(count), int(number) // int(count)
    return i * int(count2) + j


def instance_number(kind: str, index: int, count: int, count2: int = 1) -> int:
    """Inverse of ``element_index``."""
    if kind != "linear":
        return int(index)
    i, j = int(index) // int(count2), int(index) % int(count2)
    return i + j * int(count)


def check_suppressed(kind: str, numbers, count: int, count2: int = 1) -> list[int]:
    """``numbers`` as a sorted list, or LinkArrayError naming the number that cannot be suppressed."""
    numbers = sorted(set(int(n) for n in numbers))
    size = total(kind, count, count2)
    if size > MAX_INSTANCES:
        raise LinkArrayError(f"{size} instances is more than the {MAX_INSTANCES} a link array may hold")
    first = 1 if kind in _HAS_SEED else 0
    bad = [n for n in numbers if not first <= n < size]
    if bad:
        what = "the instances after the seed (0)" if first else "the array's instances"
        raise LinkArrayError(f"instance {bad} is outside {first}..{size - 1} ({what})")
    if len(numbers) >= size:
        raise LinkArrayError("every instance would be suppressed; leave at least one on")
    return numbers


def visibility(kind: str, suppressed, count: int, count2: int = 1) -> list[bool]:
    """The ``VisibilityList`` that hides exactly ``suppressed`` (instance numbers)."""
    hidden = {element_index(kind, n, count, count2) for n in suppressed}
    return [index not in hidden for index in range(total(kind, count, count2))]


def suppressed_from(kind: str, visibility_list, count: int, count2: int = 1) -> list[int]:
    """Instance numbers a ``VisibilityList`` hides (entries past the array are ignored)."""
    size = total(kind, count, count2)
    return sorted(instance_number(kind, index, count, count2)
                  for index, shown in enumerate(visibility_list) if index < size and not shown)


def remap(kind: str, suppressed, old: tuple, new: tuple) -> list[int]:
    """The suppressed instances after the counts change from ``old`` to ``new`` ((count, count2) pairs).

    A linear instance keeps its (i, j) grid place; an instance that no longer exists is dropped. Other kinds keep
    their numbers below the new count.
    """
    if kind != "linear":
        return sorted(n for n in suppressed if n < new[0])
    out = []
    for n in suppressed:
        i, j = n % old[0], n // old[0]
        if i < new[0] and j < new[1]:
            out.append(i + j * new[0])
    return sorted(out)


def instances_from_subelements(names, kind: str, count: int, count2: int = 1) -> list[int]:
    """Instance numbers of view picks on a link array: a pick reads "<element>.FaceN" ("3.Face6"), the element
    being the link element; names without a leading element index are ignored."""
    out = set()
    for name in names or ():
        head, _, _rest = str(name).partition(".")
        if head.isdigit() and int(head) < total(kind, count, count2):
            out.add(instance_number(kind, int(head), count, count2))
    return sorted(out)


def toggled(current, instances, suppressed: bool) -> list[int]:
    """``current`` with ``instances`` suppressed (True) or switched back on (False)."""
    current = set(current)
    return sorted(current | set(instances) if suppressed else current - set(instances))


# ------------------------------------------------------------------ the document side


def kind_of(obj) -> str:
    """'linear', 'circular', 'path' or 'point' for a link array made here (any Draft link array), else ''."""
    proxy = getattr(obj, "Proxy", None)
    if proxy is None or not getattr(proxy, "use_link", False):
        return ""
    proxy_type = getattr(proxy, "Type", "")
    if proxy_type == "Array":
        return {"ortho": "linear", "polar": "circular"}.get(getattr(obj, "ArrayType", ""), "")
    return {"PathArray": "path", "PointArray": "point"}.get(proxy_type, "")


def counts_of(obj, kind: str) -> tuple[int, int]:
    """(count, count2) of an array as the numbering reads them."""
    if kind == "linear":
        return int(obj.NumberX), int(obj.NumberY)
    if kind == "circular":
        return int(obj.NumberPolar), 1
    return int(getattr(obj, "Count", 0) or len(getattr(obj, "PlacementList", ()) or ())), 1


def suppressed_of(obj) -> list[int]:
    """Instance numbers suppressed on a link array."""
    kind = kind_of(obj)
    if not kind:
        return []
    return suppressed_from(kind, list(getattr(obj, "VisibilityList", ()) or ()), *counts_of(obj, kind))


def set_suppressed(obj, kind: str, numbers) -> None:
    """Write ``numbers`` (instance numbers) as the array's VisibilityList (stock setElementVisible, which keeps
    the link's hidden-element set in step with the property)."""
    count, count2 = counts_of(obj, kind)
    for index, shown in enumerate(visibility(kind, numbers, count, count2)):
        current = list(getattr(obj, "VisibilityList", ()) or ())
        if (current[index] if index < len(current) else True) != shown:
            obj.setElementVisible(str(index), shown)
    obj.touch()


def _helpers():
    from . import features  # noqa: PLC0415 - FoamCAD runtime only
    from .handlers import GeometryError, _doc, _object, _record, _recompute, _require  # noqa: PLC0415

    return features, GeometryError, _doc, _object, _record, _recompute, _require


def _fail(ctx, message):
    from .handlers import GeometryError  # noqa: PLC0415

    return GeometryError(f"{ctx.command.command_id}: {message}")


def _count(ctx, key, minimum, default=None):
    from .features import _count as as_int  # noqa: PLC0415

    value = ctx.command.params.get(key, default)
    if value is None:
        raise _fail(ctx, f"needs {key}")
    number = as_int(value)
    if number < minimum:
        raise _fail(ctx, f"{key} must be at least {minimum}, got {number}")
    return number


def _base(ctx):
    features, _err, _doc, _object, _record, _recompute, _require = _helpers()
    base = _object(ctx, str(_require(ctx, "base")))
    type_id = getattr(base, "TypeId", "")
    if type_id in ("App::Link", "Assembly::AssemblyLink") or type_id.startswith("Assembly::"):
        raise _fail(ctx, f"{base.Label} is an assembly occurrence; pattern occurrences with CAD.ASSEMBLY.PATTERN")
    parent = base.getParentGeoFeatureGroup() if hasattr(base, "getParentGeoFeatureGroup") else None
    parent_type = getattr(parent, "TypeId", "")
    if parent_type.startswith("Assembly::"):
        raise _fail(ctx, f"{base.Label} is a component of {parent.Label}; pattern it with CAD.ASSEMBLY.PATTERN")
    if parent_type == "PartDesign::Body":
        raise _fail(ctx, f"{base.Label} is a feature of {parent.Label}; give the Body as base, or pattern the "
                         f"feature with CAD.PATTERN.LINEAR / CIRCULAR")
    shape = getattr(base, "Shape", None)
    if shape is None or shape.isNull():
        raise _fail(ctx, f"{base.Label} has no shape to repeat")
    if not shape.Edges:  # F-7-15: the points of a point array, picked first
        raise _fail(ctx, f"{base.Label} holds only points; pick the solid to repeat first, then the points")
    return base


def _skip(ctx, kind, count, count2=1):
    try:
        return check_suppressed(kind, parse_instances(ctx.command.params.get("skip")), count, count2)
    except LinkArrayError as exc:
        raise _fail(ctx, f"skip: {exc}") from None


def _new_array(ctx, kind, base, label):
    """A stock link array of ``kind`` named as asked, in the command's document (not the active one)."""
    _f, _err, _doc, *_rest = _helpers()
    if kind in ("linear", "circular"):
        from .link_array_proxy import EdgeArray as proxy  # noqa: PLC0415  # Draft's Array, following edges (BUG-4037)
    elif kind == "path":
        from draftobjects.patharray import PathArray as proxy  # noqa: PLC0415
    else:
        from draftobjects.pointarray import PointArray as proxy  # noqa: PLC0415
    name = str(ctx.command.params.get("name") or label)
    obj = _doc(ctx).addObject("Part::FeaturePython", name, proxy(None), None, True)  # Draft's link-array form
    obj.Label = name
    obj.Base = base
    return obj


def _finish(ctx, obj, kind, base, skipped):
    features, _err, _doc, _object, _record, _recompute, _require = _helpers()
    if ctx.command.params.get("expand", False):
        _recompute(ctx, obj)  # the elements take the places the array has when it is expanded
        obj.ExpandArray = True
    if skipped:
        set_suppressed(obj, kind, skipped)
    _recompute(ctx, obj)
    if obj.Shape.isNull():
        raise _fail(ctx, f"{obj.Name} produced no shape")
    import FoamApp  # noqa: PLC0415

    if FoamApp.GuiUp:
        from draftviewproviders.view_draftlink import ViewProviderDraftLink  # noqa: PLC0415

        ViewProviderDraftLink(obj.ViewObject)
    _record(ctx, obj)
    base.Visibility = False  # the array shows the base; as CAD.PATTERN.* (BUG-2504)
    from ..facade.envelope import EntityRef, OperationArtifact  # noqa: PLC0415

    ctx.modified.append(EntityRef("object", base.Name))
    features._relation_group(ctx, "pattern", base, obj)
    ctx.artifacts.append(OperationArtifact(kind="link-array", payload=describe(obj)))


def own_places(obj) -> list:
    """The places the array's own values give its instances; an expanded array does not keep them."""
    proxy, found = obj.Proxy, []
    proxy.props_changed_clear()
    proxy.buildShape = lambda _obj, _placement, places: found.extend(places)
    try:
        proxy.execute(obj)
    finally:
        del proxy.buildShape
    return found


def misplaced(doc) -> list:
    """F-16-2: the expanded arrays whose elements all stand where a new element is put (0, 1, 2 mm ...) and not at
    the places of the array, as Undo and Redo left them up to 1.1.6."""
    import FoamApp  # noqa: PLC0415

    def new_element(i):
        return FoamApp.Placement(FoamApp.Vector(i % 10, i // 10 % 10, i // 100), FoamApp.Rotation())

    out = []
    for obj in doc.Objects:
        if not kind_of(obj) or not getattr(obj, "ExpandArray", False):
            continue
        elements = obj.ElementList
        if len(elements) < 2 or not all(e.Placement.isSame(new_element(i), 1e-7) for i, e in enumerate(elements)):
            continue
        touched = "Touched" in obj.State
        places = own_places(obj)
        if not touched:
            obj.purgeTouched()
        if len(places) == len(elements) and not all(e.Placement.isSame(p, 1e-7) for e, p in zip(elements, places)):
            out.append(obj.Name)
    return out


def _restore_places(ctx, obj) -> None:
    from ..facade.envelope import EntityRef, OperationArtifact  # noqa: PLC0415

    if obj.Name not in misplaced(obj.Document):
        raise _fail(ctx, f"the elements of {obj.Label} do not need to be restored")
    for element, place in zip(obj.ElementList, own_places(obj)):
        element.Placement = place
        ctx.modified.append(EntityRef("object", element.Name))
    _f, _err, _doc, _object, _record, _recompute, _require = _helpers()
    _recompute(ctx, obj)
    _record(ctx, obj, created=False)
    ctx.artifacts.append(OperationArtifact(kind="link-array", payload=describe(obj)))


def describe(obj) -> dict:
    """What a link array is: its kind, instance count, suppressed instances and base."""
    kind = kind_of(obj)
    count, count2 = counts_of(obj, kind) if kind else (0, 1)
    return {"object": obj.Name, "kind": kind, "base": getattr(getattr(obj, "Base", None), "Name", ""),
            "count": count, "count2": count2, "instances": total(kind, count, count2) if kind else 0,
            "suppressed": suppressed_of(obj), "expanded": bool(getattr(obj, "ExpandArray", False))}


def _follow(ctx, obj, prop, axis, prefix="Edge"):
    """Keep ``axis`` as the edge link ``prop`` when it is an edge (or face), clear it for X/Y/Z (BUG-4037)."""
    from .features import _AXES  # noqa: PLC0415
    from .link_array_proxy import EdgeArray  # noqa: PLC0415
    from . import partdesign  # noqa: PLC0415

    if str(axis).upper() in _AXES:
        if prop in obj.PropertiesList:
            setattr(obj, prop, None)
        return
    if not isinstance(getattr(obj, "Proxy", None), EdgeArray):  # an array made before BUG-4037 or by Draft
        obj.Proxy = EdgeArray(None)
    EdgeArray.add_edge_properties(obj)
    sub = str(axis[1]) if isinstance(axis, (list, tuple)) and len(axis) == 2 else str(axis).partition(".")[2]
    ref, sub = partdesign._link_sub(ctx, axis, "axis", "Face" if prefix == "Face" and sub.startswith("Face")
                                    else "Edge")
    setattr(obj, prop, (ref, [sub]))


def _linear_props(ctx, obj, count, count2):
    """Write a linear array's directions, spacings and counts; a key left out keeps the stored value."""
    from .features import _direction, _step  # noqa: PLC0415
    from .units import to_mm  # noqa: PLC0415
    import FoamApp  # noqa: PLC0415

    params = ctx.command.params
    _step(ctx, "spacing", to_mm, count)
    _step(ctx, "spacing2", to_mm, count2)
    old_x, old_y = FoamApp.Vector(obj.IntervalX), FoamApp.Vector(obj.IntervalY)
    direction = _direction(ctx, params["axis"]) if "axis" in params else (
        FoamApp.Vector(old_x).normalize() if old_x.Length > 1e-9 else FoamApp.Vector(1, 0, 0))
    spacing = to_mm(params["spacing"]) if "spacing" in params else old_x.Length
    direction2 = _direction(ctx, params["axis2"]) if "axis2" in params else (
        FoamApp.Vector(old_y).normalize() if old_y.Length > 1e-9 else FoamApp.Vector(0, 1, 0))
    if direction2.cross(direction).Length < 1e-9 and "axis2" not in params:  # axis turned onto the stored axis2
        across = direction.cross(FoamApp.Vector(0, 0, 1))
        direction2 = (across if across.Length > 1e-9 else direction.cross(FoamApp.Vector(1, 0, 0))).normalize()
    if direction2.cross(direction).Length < 1e-9:
        raise _fail(ctx, "axis2 runs along axis; give a second direction across the first")
    spacing2 = to_mm(params["spacing2"]) if "spacing2" in params else (old_y.Length or 10.0)
    obj.ArrayType = "ortho"
    obj.IntervalX = direction * spacing
    obj.IntervalY = direction2 * spacing2
    obj.IntervalZ = direction.cross(direction2).normalize() * 10.0  # unused (NumberZ = 1); kept off the plane
    obj.NumberX, obj.NumberY, obj.NumberZ = count, count2, 1
    for key, prop in (("axis", "AxisEdge"), ("axis2", "Axis2Edge")):
        if key in params:
            _follow(ctx, obj, prop, params[key])


def _circular_props(ctx, obj, count):
    from .features import _axis_line  # noqa: PLC0415
    from .units import to_deg, to_mm  # noqa: PLC0415
    import FoamApp  # noqa: PLC0415

    params = ctx.command.params
    if "axis" in params or not hasattr(obj, "Axis") or obj.Axis.Length < 1e-9:
        direction, point = _axis_line(ctx, params.get("axis", "Z"))
        if point is None:
            centre = params.get("centre")
            point = FoamApp.Vector(*(to_mm(c) for c in centre)) if centre is not None else obj.Center
        obj.Axis, obj.Center = direction, point
        _follow(ctx, obj, "AxisEdge", params.get("axis", "Z"), prefix="Face")
    elif "centre" in params:
        obj.Center = FoamApp.Vector(*(to_mm(c) for c in params["centre"]))
    if "angle" in params:
        angle = to_deg(params["angle"])
        if not 0 < abs(angle) <= 360:
            raise _fail(ctx, f"angle must be within (0, 360] degrees, got {angle:g}")
        obj.Angle = angle
    obj.ArrayType = "polar"
    obj.NumberPolar = count
    obj.IntervalAxis = FoamApp.Vector(0, 0, 0)


def link_linear(ctx) -> None:
    """CAD.PATTERN.LINK_LINEAR: count x count2 link instances along axis (and axis2) at spacing (spacing2)."""
    base = _base(ctx)
    count, count2 = _count(ctx, "count", 1, 2), _count(ctx, "count2", 1, 1)
    if "spacing" not in ctx.command.params:
        raise _fail(ctx, "needs spacing")
    if total("linear", count, count2) < 2:
        raise _fail(ctx, "count x count2 must make at least 2 instances")
    skipped = _skip(ctx, "linear", count, count2)
    obj = _new_array(ctx, "linear", base, "LinkLinearArray")
    import FoamApp  # noqa: PLC0415

    obj.IntervalX, obj.IntervalY = FoamApp.Vector(), FoamApp.Vector()
    _linear_props(ctx, obj, count, count2)
    _finish(ctx, obj, "linear", base, skipped)


def link_circular(ctx) -> None:
    """CAD.PATTERN.LINK_CIRCULAR: count link instances about axis over angle (360 spreads them evenly)."""
    import FoamApp  # noqa: PLC0415

    base = _base(ctx)
    count = _count(ctx, "count", 2)
    skipped = _skip(ctx, "circular", count)
    obj = _new_array(ctx, "circular", base, "LinkCircularArray")
    obj.Axis, obj.Center, obj.Angle = FoamApp.Vector(), FoamApp.Vector(), 360.0
    _circular_props(ctx, obj, count)
    _finish(ctx, obj, "circular", base, skipped)


def _reference(ctx, key="reference"):
    _f, _err, _doc, _object, _record, _recompute, _require = _helpers()
    value = _require(ctx, key)
    name, _, sub = str(value).partition(".")
    obj = _object(ctx, name)
    if sub:
        try:
            obj.Shape.getElement(sub)
        except Exception:  # noqa: BLE001 - a name the shape does not have
            raise _fail(ctx, f"{key} {value!r}: {obj.Label} has no {sub}") from None
    return obj, sub


def link_path(ctx) -> None:
    """CAD.PATTERN.LINK_PATH: count link instances spaced along a curve ('Obj' or 'Obj.EdgeN'), align optional."""
    base = _base(ctx)
    count = _count(ctx, "count", 2)
    path, sub = _reference(ctx)
    if path is base:
        raise _fail(ctx, "the path is the base itself; pick another curve")
    if not getattr(path.Shape, "Edges", None):
        raise _fail(ctx, f"{path.Label} has no edges to follow")
    skipped = _skip(ctx, "path", count)
    obj = _new_array(ctx, "path", base, "LinkPathArray")
    obj.PathObject = path
    obj.PathSubelements = [(path, [sub])] if sub else []
    obj.Count = count
    obj.Align = bool(ctx.command.params.get("align", False))
    _finish(ctx, obj, "path", base, skipped)


def link_point(ctx) -> None:
    """CAD.PATTERN.LINK_POINT: one link instance at each point of a sketch or an object's vertices."""
    base = _base(ctx)
    points, _sub = _reference(ctx)
    if points is base:
        raise _fail(ctx, "the points come from the base itself; pick another object")
    from draftobjects.pointarray import get_point_list  # noqa: PLC0415

    found = len(get_point_list(points))
    if found < 1:
        raise _fail(ctx, f"{points.Label} has no points")
    skipped = _skip(ctx, "point", found)
    obj = _new_array(ctx, "point", base, "LinkPointArray")
    obj.PointObject = points
    _finish(ctx, obj, "point", base, skipped)


def _array(ctx):
    _f, _err, _doc, _object, _record, _recompute, _require = _helpers()
    obj = _object(ctx, str(_require(ctx, "array")))
    kind = kind_of(obj)
    if not kind:
        raise _fail(ctx, f"{obj.Label} is not a link array; make one with CAD.PATTERN.LINK_LINEAR, "
                         f"LINK_CIRCULAR, LINK_PATH or LINK_POINT")
    return obj, kind


def link_suppress(ctx) -> None:
    """CAD.PATTERN.LINK_SUPPRESS: suppress (or, suppressed=false, restore) instances of a link array."""
    _f, _err, _doc, _object, _record, _recompute, _require = _helpers()
    obj, kind = _array(ctx)
    try:
        instances = parse_instances(_require(ctx, "instances"))
    except LinkArrayError as exc:
        raise _fail(ctx, f"instances: {exc}") from None
    if not instances:
        raise _fail(ctx, "instances is empty; name the instance numbers, e.g. '2, 5-7'")
    count, count2 = counts_of(obj, kind)
    before = suppressed_of(obj)
    wanted = toggled(before, instances, bool(ctx.command.params.get("suppressed", True)))
    first, size = (1 if kind in _HAS_SEED else 0), total(kind, count, count2)
    outside = [n for n in instances if not first <= n < size]
    if outside:
        raise _fail(ctx, f"instance {outside} is outside {first}..{size - 1}")
    try:
        wanted = check_suppressed(kind, wanted, count, count2)
    except LinkArrayError as exc:
        raise _fail(ctx, str(exc)) from None
    if wanted == before:
        state = "suppressed" if ctx.command.params.get("suppressed", True) else "on"
        raise _fail(ctx, f"instances {instances} are already {state}; nothing to change")
    set_suppressed(obj, kind, wanted)
    _recompute(ctx, obj)
    _record(ctx, obj, created=False)
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415

    ctx.artifacts.append(OperationArtifact(kind="link-array", payload=describe(obj)))


def link_edit(ctx) -> None:
    """CAD.PATTERN.LINK_EDIT: new counts, spacing, axis, angle, centre or align on a link array; or, with
    ``restore``, only the elements back at the places of the array (F-16-2).

    Suppressed instances keep their place (a linear one its grid row and column) and are dropped when the array
    no longer reaches them.
    """
    _f, _err, _doc, _object, _record, _recompute, _require = _helpers()
    obj, kind = _array(ctx)
    params = dict(ctx.command.params)
    if params.pop("restore", False):
        if set(params) > {"array"}:
            raise _fail(ctx, "restore goes alone; change the array in a step of its own")
        _restore_places(ctx, obj)
        return
    allowed = set(EDIT_KEYS[kind]) | {"array", "expand"}
    refused = sorted(set(params) - allowed)
    if refused:
        raise _fail(ctx, f"a {kind} link array has no {', '.join(refused)}; it takes "
                         f"{', '.join(EDIT_KEYS[kind] + ('expand',))}")
    if set(params) <= {"array"}:
        raise _fail(ctx, "nothing to change; give at least one of " + ", ".join(EDIT_KEYS[kind] + ("expand",)))
    from .drivers import driven_values, refuse_changed  # noqa: PLC0415 - F-12-1

    old = counts_of(obj, kind)
    before = suppressed_of(obj)
    driven = driven_values(obj)
    if kind == "linear":
        count = _count(ctx, "count", 1, old[0])
        count2 = _count(ctx, "count2", 1, old[1])
        if total(kind, count, count2) < 2:
            raise _fail(ctx, "count x count2 must make at least 2 instances")
        _linear_props(ctx, obj, count, count2)
        new = (count, count2)
    elif kind == "circular":
        count = _count(ctx, "count", 2, old[0])
        if "axis" in params or "angle" in params or "centre" in params:
            _circular_props(ctx, obj, count)
        obj.NumberPolar = count
        new = (count, 1)
    elif kind == "path":
        count = _count(ctx, "count", 2, old[0])
        obj.Count = count
        if "align" in params:
            obj.Align = bool(params["align"])
        new = (count, 1)
    else:
        new = old
    if "expand" in params:
        obj.ExpandArray = bool(params["expand"])
    refuse_changed(obj, driven)
    kept = remap(kind, before, old, new)
    try:
        kept = check_suppressed(kind, kept, *new) if kept else []
    except LinkArrayError as exc:
        raise _fail(ctx, str(exc)) from None
    _recompute(ctx, obj)
    if kept != suppressed_of(obj):
        set_suppressed(obj, kind, kept)
        _recompute(ctx, obj)
    if before and kept != before:
        ctx.warnings.append(f"{obj.Label}: suppressed instances {before} are now {kept} after the change")
    _record(ctx, obj, created=False)
    from ..facade.envelope import OperationArtifact  # noqa: PLC0415

    ctx.artifacts.append(OperationArtifact(kind="link-array", payload=describe(obj)))


#: Merged into the facade's handler table at landing (port note, lane-D NOTES.md).
LINK_ARRAY_HANDLERS = {
    "CAD.PATTERN.LINK_LINEAR": link_linear,
    "CAD.PATTERN.LINK_CIRCULAR": link_circular,
    "CAD.PATTERN.LINK_PATH": link_path,
    "CAD.PATTERN.LINK_POINT": link_point,
    "CAD.PATTERN.LINK_SUPPRESS": link_suppress,
    "CAD.PATTERN.LINK_EDIT": link_edit,
}
