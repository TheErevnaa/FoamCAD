# SPDX-License-Identifier: LGPL-2.1-or-later
"""Stage 1 of a face edit's preview (BUG-2403): the cheap shape of the edit, straight from the pick and the values.

`ghost_pieces(document, command_id, params)` returns ``[(role, shape)]`` in document coordinates: ``'added'`` and
``'removed'`` for material a Pull makes or cuts, ``'moved'`` for a face or body in its new place. Each piece is
built from the picked faces alone (one face, one sweep, offset or transform): no Boolean with the body, no
recompute, no validity claim. The exact preview replaces it when it lands. ``[]`` where no such shape stands for
the edit or the values are not usable yet (the exact preview then reports them).

Reads only the picked elements (`getElement`), never the body's face list (BUG-2441), and never copies a whole
body: a moved body is drawn as its bounding box.
"""

from __future__ import annotations

import math

#: Measured on the pavilion (PLAN-021 2A, ghost_kinds.log); a kind slower than this has no ghost.
BUDGET_S = 0.3


def ghost_pieces(document, command_id, params):
    builder = _BUILDERS.get(command_id)
    if builder is None:
        return []
    try:
        return builder(document, params) or []
    except Exception:  # noqa: BLE001 - a value the exact preview will refuse with its own message
        return []


# ----------------------------------------------------------------------------------------------------- helpers


def _base(document, params, key='base'):
    name = params.get(key)
    obj = document.getObject(str(name)) if name else None
    if obj is None or not hasattr(obj, 'Shape') or obj.Shape.isNull():
        return None
    return obj


def _frame(obj):
    """Matrix from the object's parent frame (where its Shape lives) to the document."""
    from ..facade.preview import global_placement  # noqa: PLC0415
    return global_placement(obj).multiply(obj.Placement.inverse()).toMatrix()


def _to_document(pieces, obj):
    matrix = _frame(obj)
    for _role, shape in pieces:
        shape.transformShape(matrix)
    return pieces


def _faces(obj, params):
    """The picked faces, as copies in the object's parent frame; None when there is no explicit pick."""
    indices = params.get('faces')
    if not indices:
        return None
    shape = obj.Shape
    return [shape.getElement('Face%d' % int(i)).copy() for i in indices]


def _mm(value):
    from ..cad.units import to_mm  # noqa: PLC0415
    return to_mm(value)


def _deg(value):
    from ..cad.units import to_deg  # noqa: PLC0415
    return to_deg(value)


def _normal(face):
    from .stack import outward_normal  # noqa: PLC0415
    return outward_normal(face)


def _is_plane(face):
    return type(face.Surface).__name__ == 'Plane'


def _sign_role(distance):
    return 'added' if distance > 0 else 'removed'


def _prism(profile, direction, length, *, symmetric=False, taper=0.0):
    """`profile` swept `length` along unit `direction` (both ways with `symmetric`); a drafted sweep for a non-zero
    `taper` (degrees, positive narrows the far end) is a loft of the outer wire to its offset at the far end."""
    import Part  # noqa: PLC0415
    if symmetric:
        profile = profile.copy()
        profile.translate(direction * -length)
        length *= 2.0
    if taper:
        outer = profile.OuterWire
        far = outer.makeOffset2D(-abs(length) * math.tan(math.radians(taper)), join=1)
        far.translate(direction * length)
        return Part.makeLoft([outer, far], True)
    return profile.extrude(direction * length)


_FREEFORM_MAX_WIRES = 8  # a BSpline face with more holes misses BUDGET_S (pavilion Face2, 328 holes: 1374 ms)


def _offset(face, distance):
    """The solid between a (curved) face and its offset by `distance` along its normal."""
    if type(face.Surface).__name__ in ('BSplineSurface', 'BezierSurface') and len(face.Wires) > _FREEFORM_MAX_WIRES:
        raise ValueError('freeform face with many holes: no stage-1 ghost')
    return face.makeOffsetShape(distance, 1e-3, fill=True)


def _axis(obj, key, faces):
    """(origin, unit direction) in the parent frame: X/Y/Z through the faces' centre, or EdgeN of the base."""
    import FoamApp  # noqa: PLC0415
    key = str(key).strip()
    if key.startswith('Edge') and key[4:].isdigit():
        edge = obj.Shape.getElement(key)
        if type(edge.Curve).__name__ not in ('Line', 'LineSegment'):
            return None
        start, end = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
        return start, (end - start).normalize()
    axes = {'X': (1, 0, 0), 'Y': (0, 1, 0), 'Z': (0, 0, 1)}
    if key.upper() not in axes:
        return None
    area = sum(f.Area for f in faces) or 1.0
    centre = sum((f.CenterOfMass * (f.Area / area) for f in faces), FoamApp.Vector())
    return centre, FoamApp.Vector(*axes[key.upper()])


def _solids_box(document, base=None):
    """Document-frame bounding box of the visible solids and `base`, from each shape's own box (no shape copy).

    BUG-2403: the edit's Through all reaches every solid of the document, hidden ones too (`pull_result.
    _document_box`). Boxing them all took 533-593 ms in the GUI on the pavilion (357 objects, 14 hidden
    2000-face Boolean stages at 30-77 ms each, never tessellated), over BUDGET_S. The ghost reaches the far side
    of what the user sees (visible solids are tessellated, so their box is cheap) and of the picked body; the
    exact preview that replaces it goes through every solid."""
    import FoamApp  # noqa: PLC0415
    box = FoamApp.BoundBox()
    for other in getattr(document, 'Objects', ()):
        if other is not base and not getattr(other, 'Visibility', False):
            continue
        shape = getattr(other, 'Shape', None)
        if shape is None or shape.isNull() or not shape.Solids:
            continue
        box.add(shape.BoundBox.transformed(_frame(other)))
    return box


def _reach(box, point, direction):
    """How far along unit `direction` from `point` the far side of `box` lies."""
    import FoamApp  # noqa: PLC0415
    corners = [FoamApp.Vector(x, y, z) for x in (box.XMin, box.XMax) for y in (box.YMin, box.YMax)
               for z in (box.ZMin, box.ZMax)]
    return max((c - point).dot(direction) for c in corners)


# ----------------------------------------------------------------------------------------------------- builders


def _sketch_side(obj):
    """The side a Pull of this sketch area takes as positive, in the object's parent frame, or None (not an area).
    BUG-5131: an area faces the way its outline was drawn; the pull goes along the sketch's own axis."""
    from .pull_result import _sketch_normal  # noqa: PLC0415
    normal = _sketch_normal(obj)
    if normal is None:
        return None
    from ..facade.preview import global_placement  # noqa: PLC0415
    return global_placement(obj).multiply(obj.Placement.inverse()).Rotation.inverted().multVec(normal)


def _pull_planar(document, params):
    """Planar Pull with its options: direction (prism along it, turned to the face's outside), both sides
    (symmetric), Through all (to the far side of every solid's box), Wall thickness (the band inside the face
    boundary), draft (a lofted, tapered prism)."""
    from .pull_result import request_options  # noqa: PLC0415
    obj = _base(document, params)
    faces = _faces(obj, params) if obj is not None else None
    if not faces or params.get('distance') is None or not all(_is_plane(f) for f in faces):
        return []
    distance = _mm(params['distance'])
    if abs(distance) < 1e-9:
        return []
    options = request_options(document, params)
    pieces = []
    side = _sketch_side(obj)
    # BUG-5221: an area adds both ways unless it is pushed into a body; only the exact preview knows that
    role = _sign_role(distance) if obj.Shape.Solids else 'moved'
    for face in faces:
        normal = side or _normal(face)
        direction = options['direction'] or normal
        if direction.dot(normal) < 0:
            direction = direction * -1.0
        length = distance
        if options['through_all']:
            box = _solids_box(document, obj)
            length = math.copysign(_reach(box, face.CenterOfMass, direction * math.copysign(1.0, distance)),
                                   distance)
        profile = face
        if options['thickness']:
            import Part  # noqa: PLC0415
            outer = face.OuterWire
            profile = Part.makeFace([outer, outer.makeOffset2D(-options['thickness'], join=1)],
                                    'Part::FaceMakerBullseye')
        pieces.append((role, _prism(profile, direction, length, symmetric=options['symmetric'], taper=options['taper'])))
    return _to_document(pieces, obj)


def _pull_conical(document, params):
    obj = _base(document, params)
    faces = _faces(obj, params) if obj is not None else None
    if not faces or params.get('distance') is None or not all(_is_plane(f) for f in faces):
        return []
    distance = _mm(params['distance'])
    taper = _deg(params['taper']) if params.get('taper') else 0.0
    if abs(distance) < 1e-9:
        return []
    return _to_document([(_sign_role(distance), _prism(f, _normal(f), distance, taper=taper)) for f in faces], obj)


def _pull_up_to(document, params):
    """Prism along the face normal to the target: a plane is met at the face centre's line; a curved target face
    is reached at the centre of its bounding box (an approximation of where the exact pull ends)."""
    obj = _base(document, params)
    target = _base(document, params, 'target')
    faces = _faces(obj, params) if obj is not None else None
    if not faces or target is None or params.get('target_face') is None or not all(_is_plane(f) for f in faces):
        return []
    goal = target.Shape.getElement('Face%d' % int(params['target_face'])).copy()
    goal.transformShape(_frame(target))
    offset = _mm(params['offset']) if params.get('offset') else 0.0
    pieces = []
    for face in faces:
        face.transformShape(_frame(obj))
        normal, centre = _normal(face), face.CenterOfMass
        if _is_plane(goal):
            across = _normal(goal)
            if abs(normal.dot(across)) < 1e-6:
                return []
            length = (goal.CenterOfMass - centre).dot(across) / normal.dot(across)
        else:
            length = (goal.BoundBox.Center - centre).dot(normal)
        length -= math.copysign(offset, length) if length else offset
        if abs(length) < 1e-9:
            return []
        pieces.append((_sign_role(length), face.extrude(normal * length)))
    return pieces


def _pull_curved(document, params):
    """Cylindrical (or any single-face) radius pull: the solid between the face and its offset."""
    obj = _base(document, params)
    faces = _faces(obj, params) if obj is not None else None
    if not faces or params.get('distance') is None:
        return []
    distance = _mm(params['distance'])
    if abs(distance) < 1e-9:
        return []
    return _to_document([(_sign_role(distance), _offset(f, distance)) for f in faces], obj)


def _pull_revolve(document, params):
    """The face swept by the angle about the axis (X/Y/Z through the origin, or EdgeN), as the edit builds it."""
    import FoamApp  # noqa: PLC0415
    obj = _base(document, params)
    faces = _faces(obj, params) if obj is not None else None
    if not faces or not all(_is_plane(f) for f in faces):
        return []
    angle = _deg(params.get('angle')) if params.get('angle') is not None else 360.0
    key = str(params.get('axis', 'Z')).strip()
    if key.startswith('Edge'):
        axis = _axis(obj, key, faces)
    else:
        axes = {'X': (1, 0, 0), 'Y': (0, 1, 0), 'Z': (0, 0, 1)}
        axis = (FoamApp.Vector(), FoamApp.Vector(*axes[key.upper()])) if key.upper() in axes else None
    if axis is None or not 0.0 < abs(angle) <= 360.0:
        return []
    role = 'removed' if params.get('cut') else 'added'
    pieces = []
    for face in faces:
        if params.get('symmetric'):
            face.rotate(axis[0], axis[1], -angle / 2.0)
        pieces.append((role, face.revolve(axis[0], axis[1], angle)))
    return _to_document(pieces, obj)


def _move_face(document, params):
    """A tilt: each face on its tilted plane (rotated about the axis, then offset by the distance). A hole/boss move: the picked wall moved (translation,
    then the rotation about the axis through its centre). A plain move: planar faces swept along the normal by
    the distance, a curved face its offset."""
    import FoamApp  # noqa: PLC0415
    obj = _base(document, params)
    faces = _faces(obj, params) if obj is not None else None
    if not faces:
        return []
    angle = _deg(params['rotation']) if params.get('rotation') not in (None, '', 0, 0.0) else 0.0
    if params.get('feature'):
        wall = faces[0]
        move = params.get('translation')
        if move:
            wall.translate(FoamApp.Vector(*(_mm(c) for c in move)))
        if angle:
            axis = _axis(obj, params.get('axis', 'Z'), [wall])
            if axis is None:
                return []
            wall.rotate(axis[0], axis[1], angle)
        return _to_document([('moved', wall)], obj)
    if angle:
        if not all(_is_plane(f) for f in faces):
            return []
        axis = _axis(obj, params.get('axis', 'X'), faces)
        if axis is None:
            return []
        offset = _mm(params['distance']) if params.get('distance') else 0.0
        tilted = []
        for face in faces:
            face.rotate(axis[0], axis[1], angle)   # the face on its new plane (a sweep about an axis through the
            if offset:                             # face itself would cross itself), then the offset along it
                face.translate(_normal(face) * offset)
            tilted.append(('moved', face))
        return _to_document(tilted, obj)
    if params.get('direction') not in (None, '', 'Normal', 'normal'):
        return _move_faces_along(obj, faces, params)
    return _offset_faces(obj, faces, params)


def _move_faces_along(obj, faces, params):
    """BUG-3671: each planar face swept by its signed share of the move, distance * (normal . direction), as
    `stack.compute_move_face` pulls it; a face parallel to the direction has no ghost."""
    from .handlers import move_direction  # noqa: PLC0415
    if params.get('distance') is None or not all(_is_plane(f) for f in faces):
        return []
    try:
        unit = move_direction(obj.Shape, params['direction'])
    except Exception:  # noqa: BLE001 - a direction the op will refuse has no ghost
        return []
    distance = _mm(params['distance'])
    pieces = []
    for face in faces:
        normal = _normal(face)
        along = distance * (normal.x * unit[0] + normal.y * unit[1] + normal.z * unit[2])
        if abs(along) > 1e-9:
            pieces.append((_sign_role(along), face.extrude(normal * along)))
    return _to_document(pieces, obj)


def _offset_face(document, params):
    obj = _base(document, params)
    faces = _faces(obj, params) if obj is not None else None
    return _offset_faces(obj, faces, params) if faces else []


def _offset_faces(obj, faces, params):
    if params.get('distance') is None:
        return []
    distance = _mm(params['distance'])
    if abs(distance) < 1e-9:
        return []
    role = _sign_role(distance)
    return _to_document([(role, f.extrude(_normal(f) * distance) if _is_plane(f) else _offset(f, distance))
                         for f in faces], obj)


def _move_body(document, params):
    """The body's bounding box at the new placement (anchor at position, rotation about the axis); never a copy of
    the body. Up-to moves have no ghost (the goal is resolved by the edit)."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415
    from ..cad.features import _place_axis  # noqa: PLC0415
    from ..cad.reference_frames import anchor_in_frame, frame_placement, placed_at_anchor, world_placement  # noqa: PLC0415
    obj = _base(document, params) or _base(document, params, 'target')
    if obj is None or params.get('up_to') or (params.get('position') is None and params.get('rotation') is None):
        return []
    reference = _base(document, params, 'reference')
    frame = frame_placement(obj, str(params.get('frame', 'Local')), reference, FoamApp.Placement, FoamApp.Vector,
                            FoamApp.Rotation)
    anchor = params.get('anchor') or ()
    from .stack import carried  # noqa: PLC0415 - F-2-1: a direct edit moves with the body it was made on
    shown = obj
    obj, anchor, _chain = carried(obj, tuple(_mm(c) for c in anchor))
    anchor = FoamApp.Vector(*anchor) if anchor else FoamApp.Vector()
    position = params.get('position')
    coordinates = (FoamApp.Vector(*(_mm(c) for c in position)) if position is not None
                   else anchor_in_frame(world_placement(obj), frame, anchor))
    placement = placed_at_anchor(obj, frame, coordinates, anchor,
                                 angle=_deg(params['rotation']) if params.get('rotation') is not None else None,
                                 axis=_place_axis(params.get('axis', 'Z')),
                                 relative=bool(params.get('relative_rotation', False)),
                                 placement_type=FoamApp.Placement, rotation_type=FoamApp.Rotation)
    from ..cad.pick_anchor import shape_box  # noqa: PLC0415 - BUG-2349: remembered per shape
    box = shape_box(shown.Shape)        # the shape's box carries the current Placement
    ghost = Part.makeBox(max(box.XLength, 1e-6), max(box.YLength, 1e-6), max(box.ZLength, 1e-6),
                         FoamApp.Vector(box.XMin, box.YMin, box.ZMin))
    ghost.transformShape(placement.multiply(obj.Placement.inverse()).toMatrix())
    return _to_document([('moved', ghost)], obj)


def _sketch_region(document, params):
    """The sketch's closed regions (or the picked faces of a sheet) extruded by the distance along the sketch
    normal (or the direction), both ways when symmetric; a cut policy is removed material."""
    import Part  # noqa: PLC0415
    from .pull_result import resolve_direction  # noqa: PLC0415
    obj = _base(document, params)
    value = params.get('distance', params.get('length'))
    if obj is None or value is None:
        return []
    distance = _mm(value)
    if abs(distance) < 1e-9:
        return []
    shape = obj.Shape
    if shape.Faces:
        regions = _faces(obj, params) or [f.copy() for f in shape.Faces]
    else:
        regions = Part.makeFace(shape.Wires, 'Part::FaceMakerBullseye').Faces
        picked = params.get('profile_faces') or params.get('faces')
        if picked:
            regions = [regions[int(i) - 1] for i in picked if 1 <= int(i) <= len(regions)]
    if not regions:
        return []
    direction = resolve_direction(document, params.get('direction'))
    if params.get('reversed'):
        distance = -distance
    role = 'removed' if params.get('result_policy') == 'cut' else 'added'
    pieces = []
    for region in regions:
        normal = direction or region.normalAt(*region.ParameterRange[::2])
        pieces.append((role, _prism(region, normal, distance, symmetric=bool(params.get('symmetric')))))
    return _to_document(pieces, obj)


_BUILDERS = {
    'DIRECT.PULL.PLANAR': _pull_planar,
    'DIRECT.PULL.CONICAL': _pull_conical,
    'DIRECT.PULL.UP_TO': _pull_up_to,
    'DIRECT.PULL.CYLINDRICAL': _pull_curved,
    'DIRECT.PULL.REVOLVE': _pull_revolve,
    'DIRECT.PULL.SKETCH_REGION': _sketch_region,
    'DIRECT.MOVE.FACE': _move_face,
    'DIRECT.MOVE.BODY': _move_body,
    'DIRECT.OFFSET.FACE': _offset_face,
}
GHOST_COMMANDS = tuple(_BUILDERS)
