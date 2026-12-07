# SPDX-License-Identifier: LGPL-2.1-or-later
"""Where an in-canvas handle sits for a picked element (TD-L6-010).

Pure geometry on Part shapes, so it runs headless. Everything is in the frame
of the shape passed in; the caller maps the result to world space.
"""

_GRID = 17

#: BUG-2349: the last few shapes' bounding boxes, newest last, as (shape, box). `shape.BoundBox` walks every face
#: (49 ms on the 2172-face pavilion) and Move reads it three times when it opens (pivots, ghost, triad anchor).
_BOXES = []
_BOXES_HELD = 4


def shape_box(shape):
    """A copy of ``shape.BoundBox``, remembered while the shape is the same one (its TShape): at another rotation
    it is read again, at another translation the remembered box is moved."""
    for held, box in reversed(_BOXES):
        try:
            if not held.isPartner(shape):
                continue
            if held.isEqual(shape):
                return type(box)(box)
            if held.Placement.Rotation.isSame(shape.Placement.Rotation, 0.0):
                moved = type(box)(box)
                moved.move(shape.Placement.Base - held.Placement.Base)
                return moved
        except Exception:  # noqa: BLE001 - not a shape we can compare: read it
            break
    box = shape.BoundBox
    _BOXES.append((shape, box))
    del _BOXES[:-_BOXES_HELD]
    return type(box)(box)


def _snap_to_face(face, point, tol):
    """The nearest face point, or None when ``point`` is farther than ``tol``.

    A viewport pick lands on the tessellation, which sits off a curved face by
    up to the display deflection, so the caller passes a loose tolerance.
    """
    import Part  # noqa: PLC0415
    try:
        distance, pairs, _info = face.distToShape(Part.Vertex(point))
    except Exception:  # noqa: BLE001 - OCCT raises several types
        return None
    return pairs[0][0] if distance <= tol else None


def _face_point(face, tol):
    """A point ON the face near its centre of mass.

    The centre of mass of an annulus or a cylinder wall lies off the face, so
    project it through the surface parameters and, when that lands in a hole,
    take the interior sample nearest to it.
    """
    com = face.CenterOfMass
    surface = face.Surface
    try:
        u, v = surface.parameter(com)
        candidate = face.valueAt(u, v)
        if face.isInside(candidate, tol, True):
            return candidate
    except Exception:  # noqa: BLE001
        candidate = com
    u0, u1, v0, v1 = face.ParameterRange
    best = None
    for i in range(1, _GRID):
        for j in range(1, _GRID):
            point = face.valueAt(u0 + (u1 - u0) * i / _GRID, v0 + (v1 - v0) * j / _GRID)
            if not face.isInside(point, tol, True):
                continue
            distance = (point - candidate).Length
            if best is None or distance < best[0]:
                best = (distance, point)
    if best is not None:
        return best[1]
    import Part  # noqa: PLC0415
    return face.distToShape(Part.Vertex(com))[1][0][0]


def face_normal_at(face, point):
    """The face's outward normal at a point on it."""
    u, v = face.Surface.parameter(point)
    return face.normalAt(u, v)


def face_from_hit(obj, hit):
    """The face of *obj* that one view pick (`View3DInventor.getObjectsInfo` entry) landed on, or None.

    Its name ("Face3") when the pick's leaf object is *obj* itself; else, when *obj* lies on the pick's sub-name path
    (a body inside an App::Part picked through the part, a link picked through itself), that face as a shape in
    *obj*'s Shape frame, read through the path below *obj* (`getSubObject`), so nothing walks *obj*'s faces
    (BUG-2349). The view gives the leaf as ``Object``/``Component`` and the path as ``ParentObject``/``SubName``."""
    component = str(hit.get("Component", "") or "")
    if not component.startswith("Face"):
        return None
    if hit.get("Object") == obj.Name:
        return component
    parent, sub = hit.get("ParentObject"), str(hit.get("SubName", "") or "")
    if parent is None or not sub:
        return None
    chain = [str(getattr(parent, "Name", parent))]
    for part in sub.split(".")[:-1]:
        if not part or part.startswith(";"):   # the element (a mapped name may hold dots) starts here
            break
        chain.append(part)
    if obj.Name not in chain:
        return None
    below = chain[len(chain) - 1 - chain[::-1].index(obj.Name) + 1:]
    if not below:
        return component                       # *obj* is the link itself: its shape has the leaf's faces
    try:
        face = obj.getSubObject(".".join(below + [component]))
    except Exception:  # noqa: BLE001 - a stale path: no face
        return None
    return face if getattr(face, "ShapeType", "") == "Face" else None


def pick_anchor(shape, subname="", picked=None, tol=1e-4, near="", walk=True):
    """Return ``(point, element)`` where a handle for this pick should sit.

    Face: the picked point, snapped onto the face, when it lies on it; else a
    point on the face near its centre of mass. Edge: its parametric midpoint. Vertex: the vertex.
    No (or an unknown) subelement: element None, at the picked point snapped
    onto the body's skin when there is one on it (a triple click keeps its
    click point), else the shape's bounding-box centre. ``near`` names the face
    under the picked point (the view's pick), or is that face as a shape (`face_from_hit`): the point is snapped
    onto that one face, not onto all of them (BUG-2349: 770 ms on a 2172-face body). ``walk=False`` (the GUI
    thread) never walks every face: with no face named, the click point itself is the anchor when it lies at the
    body (a view pick is on the drawn skin), else the box centre.
    """
    element = None
    if subname and subname.startswith(("Face", "Edge", "Vertex")):
        try:
            element = shape.getElement(subname)
        except Exception:  # noqa: BLE001
            element = None
    if element is None:
        if picked is not None:
            box = shape_box(shape)
            pick_tol = max(tol, 0.01 * box.DiagonalLength)
            skin = None
            if near is not None and not isinstance(near, str):
                skin = near                       # a face resolved through the selection's path
            elif near and near.startswith("Face"):
                try:
                    skin = shape.getElement(near)
                except Exception:  # noqa: BLE001 - a stale name: the whole skin below
                    skin = None
            if skin is None and not walk:
                point, centre = type(box.Center)(picked), box.Center
                box.enlarge(pick_tol)  # a copy (shape_box): the click counts when it lies at the body's box
                return (point if box.isInside(point) else centre), None
            if skin is None and shape.Faces:
                import Part  # noqa: PLC0415
                # distToShape of a solid is 0 anywhere inside it: snap to its skin.
                skin = Part.Compound(shape.Faces)
            if skin is not None:
                snapped = _snap_to_face(skin, type(box.Center)(picked), pick_tol)
                if snapped is not None:
                    return snapped, None
        return shape_box(shape).Center, None
    kind = element.ShapeType
    if kind == "Vertex":
        return element.Point, element
    if kind == "Edge":
        return element.valueAt((element.FirstParameter + element.LastParameter) / 2), element
    if picked is not None:
        pick_tol = max(tol, 0.01 * element.BoundBox.DiagonalLength)
        snapped = _snap_to_face(element, type(element.CenterOfMass)(picked), pick_tol)
        if snapped is not None:
            return snapped, element
    return _face_point(element, tol), element


_ENCLOSURE_SIDES = {"upstream", "downstream", "side", "top", "bottom", "clearance"}
_ZONE_FIELDS = {"base_x", "base_y", "base_z", "height", "radius"}


def _unit(index, sign=1.0):
    return tuple(float(sign) if i == index else 0.0 for i in range(3))


def _along(point, direction, distance):
    return tuple(p + d * distance for p, d in zip(point, direction))


def cfd_handle(tool_id, name, values, box):
    """``(start, direction)`` of a CFD-region dimension handle, or None.

    The handle is drawn at ``start + direction * value``: on the face, wall or
    point that the value moves, dragging outward (ISSUE-26). ``box`` is the
    world bounding box ``((xmin, ymin, zmin), (xmax, ymax, zmax))`` of the
    bodies the region is sized around; ``values`` are the dock's current
    choices and lengths in mm. Mirrors `foamcad.cfd.domain` and the zone
    cylinder (`Part.makeCylinder(radius, height, base, axis)`).
    """
    from foamcad.cfd.domain import _resolve_axes, parse_axis  # noqa: PLC0415

    low, high = box
    centre = tuple((a + b) / 2.0 for a, b in zip(low, high))
    if tool_id == "Enclosure" and name.startswith("pad_") and len(name) == 8:
        index = "xyz".index(name[4])
        sign = -1.0 if name.endswith("min") else 1.0
        start = list(centre)
        start[index] = low[index] if sign < 0 else high[index]
        return tuple(start), _unit(index, sign)
    if tool_id == "Enclosure" and name in _ENCLOSURE_SIDES:
        flow = values.get("flow_axis") or "+x"
        up = values.get("up_axis") or "Auto"
        if up == "Auto" or values.get("shape") != "Box":
            up = "+y" if flow.endswith("z") else "+z"
        flow_index, flow_sign, up_index, up_sign, side_index = _resolve_axes(flow, up)
        half = [(b - a) / 2.0 for a, b in zip(low, high)]
        if name == "clearance" or values.get("shape") == "Sphere":
            reach = sum(h * h for h in half) ** 0.5
            return _along(centre, _unit(side_index), reach), _unit(side_index)
        if name == "side" and values.get("shape") == "Cylinder":
            reach = (half[up_index] ** 2 + half[side_index] ** 2) ** 0.5
            return _along(centre, _unit(side_index), reach), _unit(side_index)
        index, sign = {
            "upstream": (flow_index, -flow_sign), "downstream": (flow_index, flow_sign),
            "top": (up_index, up_sign), "bottom": (up_index, -up_sign),
            "side": (side_index, 1.0),
        }[name]
        return _along(centre, _unit(index, sign), half[index]), _unit(index, sign)
    if tool_id in ("Rotating Region", "Porous Region") and name in _ZONE_FIELDS:
        base = tuple(float(values.get("base_" + k, c)) for k, c in zip("xyz", centre))
        index, sign = parse_axis(values.get("axis") or "+z")
        axis = _unit(index, sign)
        if name.startswith("base_"):
            i = "xyz".index(name[-1])
            return _along(base, _unit(i), -base[i]), _unit(i)
        if name == "height":
            return base, axis
        middle = _along(base, axis, float(values.get("height", 0.0)) / 2.0)
        return middle, _unit((index + 1) % 3)
    if tool_id == "Refinement Volume" and name.startswith("margin_") and len(name) == 11:
        index = "xyz".index(name[7])
        sign = -1.0 if name.endswith("min") else 1.0
        start = list(centre)
        start[index] = low[index] if sign < 0 else high[index]
        return tuple(start), _unit(index, sign)
    if tool_id == "Refinement Volume" and name in ("extend_upstream", "extend_downstream"):
        # On the flow face of the margined box; values["flow_axis"] is the
        # effective signed axis (a picked reference already snapped).
        flow = values.get("flow_axis") or ""
        if flow.lstrip("+-").lower() not in ("x", "y", "z"):
            return None
        index, sign = parse_axis(flow)
        if name == "extend_upstream":
            sign = -sign
        face = "margin_" + "xyz"[index] + ("max" if sign > 0 else "min")
        margin = float(values.get("margin", 0.0))
        if not values.get("uniform", True):
            margin = float(values.get(face, margin))
        start = list(centre)
        start[index] = (high[index] + margin) if sign > 0 else (low[index] - margin)
        return tuple(start), _unit(index, sign)
    if tool_id in ("Refinement Volume", "Overset Volume") and name == "margin":
        return (centre[0], centre[1], high[2]), (0.0, 0.0, 1.0)
    return None
