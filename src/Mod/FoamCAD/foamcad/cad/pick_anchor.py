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
    grid = [face.valueAt(u0 + (u1 - u0) * i / _GRID, v0 + (v1 - v0) * j / _GRID)
            for i in range(1, _GRID) for j in range(1, _GRID)]
    # BUG-2349: nearest first, so the first sample inside is the answer. Each isInside costs ~2 ms on a trimmed
    # B-spline face: classifying the whole grid took 0.5 s on the GUI thread when Pull or Offset Face re-armed on the
    # pavilion's offset top face.
    for point in sorted(grid, key=lambda p: (p - candidate).Length):
        if face.isInside(point, tol, True):
            return point
    import Part  # noqa: PLC0415
    return face.distToShape(Part.Vertex(com))[1][0][0]


def _edge_middle(edge):
    """The point halfway along the edge's length (a B-spline's parametric middle can sit far off it)."""
    try:
        return edge.valueAt(edge.getParameterByLength(edge.Length / 2))
    except Exception:  # noqa: BLE001 - OCCT raises several types; the parametric middle then
        return edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)


def edge_normal_at(shape, edge, point):
    """BUG-4629: the direction out of the corner at ``point`` on ``edge``, or None when no face of ``shape`` has it.

    Two faces: the bisector of their outward normals, the way a round or chamfer grows. One face (an open
    sheet): the in-face direction across the edge, pointing off the face.
    """
    faces = [face for face in shape.Faces if any(e.isSame(edge) for e in face.Edges)]
    if not faces:
        return None
    normals = [face_normal_at(face, point) for face in faces]
    total = normals[0]
    for normal in normals[1:]:
        total = total + normal
    if len(faces) > 1 and total.Length > 1e-9:
        total.normalize()
        return total
    across = edge.tangentAt(edge.Curve.parameter(point)).cross(normals[0])
    if across.Length < 1e-12:
        return normals[0]
    across.normalize()
    return across if across.dot(point - faces[0].CenterOfMass) >= 0 else across * -1


def edge_handle_direction(shape, edge, point, view_direction=None, readable=0.5):
    """M7 O2: the drag direction of an edge's round/chamfer handle as seen in ``view_direction``, or None.

    The corner bisector (``edge_normal_at``) unless it reads poorly on screen: seen in the iso view, the bisector of
    every edge at the near corner of a box projects exactly along the edge, so the arrow lay on the edge and a drag
    across it did nothing. Then the outward normal of whichever face beside the edge stands most square to the
    edge on screen is used: a drag out of that face, across the edge, as SpaceClaim's edge Pull arrow.
    ``readable`` is the least share of the arrow, on screen, that must stand square to the edge.
    """
    bisector = edge_normal_at(shape, edge, point)
    if bisector is None or view_direction is None:
        return bisector
    view = type(point)(view_direction)
    if view.Length < 1e-12:
        return bisector
    view.normalize()

    def flat(vector):
        return vector - view * vector.dot(view)

    tangent = flat(edge.tangentAt(edge.Curve.parameter(point)))
    if tangent.Length < 1e-9:
        return bisector  # the edge is seen end-on: every direction stands square to it
    tangent.normalize()

    def across(vector):
        shown = flat(vector)
        return (shown - tangent * shown.dot(tangent)).Length

    if across(bisector) >= readable:
        return bisector
    faces = [face for face in shape.Faces if any(e.isSame(edge) for e in face.Edges)]
    best = max((face_normal_at(face, point) for face in faces), key=across, default=None)
    return best if best is not None and across(best) > across(bisector) else bisector


def _corner(shape, edge, point):
    """The body at ``point`` on ``edge`` as a wedge square to the edge: ``(into, inward, width)``, from the way ``into``
    a face beside the edge, turning to ``inward``, ``width`` (radians) wide; 0 for a sheet. None without a face.
    Read from the faces beside the edge alone: asking the whole solid took 0.2 s on a plate with 600 holes."""
    import math  # noqa: PLC0415
    import Part  # noqa: PLC0415

    if edge.Degenerated:  # BUG-5174: the tip of a dome or a cone, an edge with no length and no curve
        return None
    along = edge.tangentAt(edge.Curve.parameter(point))
    ways = []
    for face in shape.ancestorsOfType(edge, Part.Face)[:2]:
        normal = face_normal_at(face, point)
        forward = next(e for e in face.Edges if e.isSame(edge)).Orientation == "Forward"
        ways.append((normal.cross(along if forward else along * -1), normal * -1, face))
    if not ways:
        return None
    into, inward, face = ways[0]
    if not shape.Solids:
        return into, inward, 0.0
    if len(ways) == 1 or edge.isSeam(face):
        return into, inward, math.pi
    other = ways[1][0]
    return into, inward, math.atan2(other.dot(inward), other.dot(into)) % (2 * math.pi)


def _way_out(corners, direction):
    """How far ``direction`` is from clear of the body at its ``corners`` (`_corner`): 0 clear, 1 it runs on a face or
    along the edge, 2 it goes into the material."""
    import math  # noqa: PLC0415

    worst = 0
    for into, inward, width in corners:
        x, y = direction.dot(into), direction.dot(inward)
        angle = math.atan2(y, x) % (2 * math.pi)
        if math.hypot(x, y) < 1e-3 or min(angle, 2 * math.pi - angle, abs(angle - width)) < 1e-3:
            worst = 1
        elif angle < width:
            return 2
    return worst


def edge_pull_directions(shape, edges, view_direction=None):
    """PLAN-037: the ways a surface can be pulled out of the picked ``edges`` (1-based) of a body: ``(choices, best)``,
    ``choices`` a dict of label -> unit vector in the frame of ``shape`` and ``best`` the label to start with.

    A curve in a plane, or a chain of edges in one: the plane's normal. A straight edge: the outward normal of each
    face beside it ("Face6 normal") and, between two faces, their bisector; on the border of an open sheet first the
    way on along the sheet. Always X, Y and Z, unless the edge lies along that axis. A direction with no side of its
    own points to the side away from the body. The best is clear of the body and not along the view; of those a way
    on along the sheet, else the most upright normal, and the bisector when no normal is left.
    """
    import Part  # noqa: PLC0415

    vector = type(shape.BoundBox.Center)
    picked = [shape.Edges[i - 1] for i in edges]
    points = [_edge_middle(edge) for edge in picked[:3]]
    corners = [corner for corner in map(lambda e, p: _corner(shape, e, p), picked, points) if corner]

    def side(direction):  # the side away from the body; when both are the same, up or toward +X / +Y
        direction = vector(direction).normalize()
        if max(direction, key=abs) < 0:
            direction = direction * -1
        return min((direction, direction * -1), key=lambda d: _way_out(corners, d))

    edge, point = picked[0], points[0]
    along = edge.tangentAt(edge.Curve.parameter(point))
    straight = all(e.Curve.TypeId == "Part::GeomLine" and e.tangentAt(e.FirstParameter).cross(along).Length < 1e-6
                   for e in picked)
    choices, first = {}, None
    if straight:
        beside = sorted({shape.findSubShape(face)[1]: face for face in shape.ancestorsOfType(edge, Part.Face)}.items())
        sheet = len(beside) == 1 and not edge.isSeam(beside[0][1])
        if sheet:
            first = "Along the face"
            choices[first] = edge_normal_at(shape, edge, point)
        normals = []
        for index, face in beside:
            normal = face_normal_at(face, point)
            if all((normal - other).Length > 1e-6 for other in normals):
                normals.append(normal)
                choices["Face%d normal" % index] = side(normal) if sheet else normal
        if len(normals) == 2 and (normals[0] + normals[1]).Length > 1e-6:
            choices["Between the faces"] = (normals[0] + normals[1]).normalize()
    else:
        from .surface_create import plane_normal  # noqa: PLC0415
        from .surface_utils import SurfaceUtilityError  # noqa: PLC0415
        try:
            choices["Curve normal"] = side(vector(*plane_normal(Part.Compound(picked))))
        except SurfaceUtilityError:
            pass  # a curve or chain in no plane: the axes
    named = tuple(choices)
    for label, axis in (("X", (1, 0, 0)), ("Y", (0, 1, 0)), ("Z", (0, 0, 1))):
        if not (straight and vector(*axis).cross(along).Length < 1e-6):
            choices[label] = side(vector(*axis))

    def rank(label):
        way = choices[label]
        end_on = view_direction is not None and abs(way.dot(vector(view_direction).normalize())) > 0.92
        return (_way_out(corners, way), end_on, label != first, label == "Between the faces",
                -round(way.z, 6))

    return choices, min(named or tuple(choices), key=rank)


def silhouette_point(face, point, view_direction, limit=0.7):
    """BUG-4631: ``(point, normal)`` where a round face's normal is square to the view, at the pick, or None.

    A radius picked on the front of a cylinder points at the camera and is drawn as a stub; on the silhouette the
    same radial drag reads at full length. None when the normal at ``point`` is already within ``limit`` (|cos|) of
    square to the view, the surface is not a cylinder or sphere, or the silhouette is off the face.
    """
    normal = face_normal_at(face, point)
    view = type(point)(view_direction)
    if view.Length < 1e-12:
        return None
    view.normalize()
    if abs(normal.dot(view)) <= limit:
        return None
    surface = face.Surface
    kind = getattr(surface, "TypeId", "")
    if kind == "Part::GeomCylinder":
        axis = type(point)(surface.Axis)
        axis.normalize()
        side = axis.cross(view)
        foot = surface.Center + axis * (point - surface.Center).dot(axis)
    elif kind == "Part::GeomSphere":
        side = normal - view * normal.dot(view)
        if side.Length < 1e-6:  # dead on: any direction across the view
            side = view.cross(type(point)(0, 0, 1))
            if side.Length < 1e-6:
                side = view.cross(type(point)(0, 1, 0))
        foot = surface.Center
    else:
        return None
    if side.Length < 1e-9:
        return None
    side.normalize()
    if side.dot(point - foot) < 0:
        side = side * -1
    tol = max(1e-4, 1e-6 * face.BoundBox.DiagonalLength)
    for sign in (1, -1):
        spot = foot + side * (sign * surface.Radius)
        if face.isInside(spot, tol, True):
            return spot, face_normal_at(face, spot)
    return None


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
        # BUG-4629: at the click on the edge (a rim picked on its near side), else halfway along its length.
        click = type(element.CenterOfMass)(picked) if picked is not None else None
        if click is not None and click.Length > 0:  # a tree or scripted selection stores exactly (0, 0, 0)
            snapped = _snap_to_face(element, click, max(tol, 0.1 * element.BoundBox.DiagonalLength))
            if snapped is not None:
                return snapped, element
        return _edge_middle(element), element
    # BUG-5149: the tree's (0, 0, 0) is no click: it lies on a box's front and bottom faces, at their corner
    if picked is not None and type(element.CenterOfMass)(picked).Length > 0:
        pick_tol = max(tol, 0.01 * element.BoundBox.DiagonalLength)
        snapped = _snap_to_face(element, type(element.CenterOfMass)(picked), pick_tol)
        if snapped is not None:
            return snapped, element
    return _face_point(element, tol), element


def primitive_handle(kind, name, sizes):
    """BUG-4632: ``(start, direction)`` of a new primitive's size handle in the primitive's own frame, or None.

    The handle sits at ``start + direction * size``: on the face, rim or cap that size moves. The frames are
    Part's: a box from its corner, a cylinder and cone up +Z from the base centre, a sphere and torus about their
    centre. ``sizes`` are the form's lengths in mm.
    """
    def size(key):
        return float(sizes.get(key) or 0.0)
    x, z = (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)
    if kind == "box":
        length, width, height = size("length"), size("width"), size("height")
        table = {"length": ((0.0, width / 2, height / 2), x), "width": ((length / 2, 0.0, height / 2), (0.0, 1.0, 0.0)),
                 "height": ((length / 2, width / 2, 0.0), z)}
    elif kind == "cylinder":
        table = {"radius": ((0.0, 0.0, size("height") / 2), x), "height": ((0.0, 0.0, 0.0), z)}
    elif kind == "cone":
        table = {"radius1": ((0.0, 0.0, 0.0), x), "radius2": ((0.0, 0.0, size("height")), x),
                 "height": ((0.0, 0.0, 0.0), z)}
    elif kind == "sphere":
        table = {"radius": ((0.0, 0.0, 0.0), x)}
    elif kind == "torus":
        table = {"radius1": ((0.0, 0.0, 0.0), x), "radius2": ((size("radius1"), 0.0, 0.0), z)}
    else:
        return None
    return table.get(name)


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
